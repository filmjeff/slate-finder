"""
Read a film slate with Claude (Anthropic API).

A vision-language model reads a slate the way a person does — handwritten
marker, odd angles, partial glare — and can also say when the frame holds no
slate at all, which a plain OCR engine cannot.

This module only talks to the API.  ``slate_reader.read_slate`` decides when
to call it and turns the result into a ``SlateInfo``.
"""

import base64
import json
from pathlib import Path
from typing import Dict

MODEL = "claude-opus-5-5"

_MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

_PROMPT = (
    "This is a frame from raw film footage, taken at the moment the slate "
    "(clapperboard) should be in shot. Read the slate.\n\n"
    "Productions slate as <scene number><setup letter> and a take number: "
    "scene 12, setup G, take 3 is written SCENE \"12G\", TAKE \"3\". The values "
    "are usually handwritten in marker. Setup letters I and O are normally "
    "skipped because they look like 1 and 0.\n\n"
    "Report exactly what is written. Use an empty string for any field that is "
    "absent or that you cannot read with confidence — do not guess. If there "
    "is no slate in the frame, set slate_visible to false and leave every "
    "other field empty."
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "slate_visible": {"type": "boolean"},
        "scene": {"type": "string"},
        "take": {"type": "string"},
        "roll": {"type": "string"},
        "production": {"type": "string"},
        "director": {"type": "string"},
        "camera_op": {"type": "string"},
        "date": {"type": "string"},
    },
    "required": ["slate_visible", "scene", "take", "roll",
                 "production", "director", "camera_op", "date"],
    "additionalProperties": False,
}


class ClaudeReadError(Exception):
    """A failed read, with a message fit for the log.

    *retryable* is False when trying another frame cannot help (bad key, no
    credit, no network), so the caller can stop and fall back to local OCR.
    """
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def is_available() -> bool:
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def _clean_key(api_key: str) -> str:
    """Remove whitespace a paste can carry (line breaks, spaces, tabs).

    A key with a stray newline or space cannot be sent as an HTTP header; the
    SDK reports that as a connection error, which looks like a network fault.
    """
    key = "".join((api_key or "").split())
    key = "".join(c for c in key if c.isprintable())
    if not key.isascii():
        raise ClaudeReadError(
            "The Anthropic API key contains characters that cannot be part of a key — "
            "paste it again", retryable=False)
    return key


def read_slate_frame(frame_path: Path, api_key: str) -> Dict:
    """Send one frame to Claude and return the slate fields as a dict.

    Keys: ``slate_visible`` (bool) and ``scene``, ``take``, ``roll``,
    ``production``, ``director``, ``camera_op``, ``date`` (strings, possibly
    empty).  Raises ``ClaudeReadError`` on any failure.
    """
    import anthropic

    media_type = _MEDIA_TYPES.get(Path(frame_path).suffix.lower(), "image/png")
    with open(frame_path, "rb") as f:
        image_b64 = base64.standard_b64encode(f.read()).decode("utf-8")

    key = _clean_key(api_key)
    client = anthropic.Anthropic(api_key=key)
    try:
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            # Reading a slate is a simple extraction; low effort keeps it quick.
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": _SCHEMA},
            },
            # If a safety classifier declines the request, let the API re-run
            # it on a fallback model rather than fail the clip.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {
                        "type": "base64", "media_type": media_type, "data": image_b64,
                    }},
                    {"type": "text", "text": _PROMPT},
                ],
            }],
        )
    except anthropic.AuthenticationError:
        # Describe the key's shape (never its content) so a wrong paste is obvious.
        if not key.startswith("sk-ant-"):
            hint = " (it does not start with sk-ant-, so it is not an Anthropic key)"
        else:
            # "sk-ant-api03-…" is a Console API key; "sk-ant-oat…" is an OAuth
            # token from a Claude subscription, which the API does not accept
            # as a key.  The type tag is not secret; the rest is never shown.
            kind = key[len("sk-ant-"):].split("-", 1)[0][:8]
            if kind.startswith("oat"):
                hint = (" (this is a Claude subscription sign-in token, not an API key — "
                        "create a key at console.anthropic.com)")
            else:
                hint = (f" (Anthropic rejected it; key type '{kind}', {len(key)} characters — "
                        "a Console API key is normally 108)")
        raise ClaudeReadError("Invalid Anthropic API key" + hint, retryable=False)
    except anthropic.PermissionDeniedError:
        raise ClaudeReadError("This Anthropic API key is not allowed to use " + MODEL, retryable=False)
    except anthropic.RateLimitError:
        raise ClaudeReadError("Rate limited by the Anthropic API", retryable=False)
    except anthropic.APIStatusError as e:
        message = getattr(e, "message", "") or str(e)
        raise ClaudeReadError(f"Anthropic API error ({e.status_code}): {message[:160]}",
                              retryable=e.status_code >= 500)
    except anthropic.APIConnectionError as e:
        # Name the underlying fault, but never its text: for a malformed
        # header the text contains the key itself.
        cause = type(e.__cause__).__name__ if e.__cause__ is not None else type(e).__name__
        if cause == "LocalProtocolError":
            raise ClaudeReadError("The Anthropic API key is malformed and could not be sent — "
                                  "paste it again", retryable=False)
        raise ClaudeReadError(f"Cannot reach the Anthropic API ({cause}) — check internet",
                              retryable=False)

    if response.stop_reason == "refusal":
        raise ClaudeReadError("Claude declined to read this frame", retryable=True)
    if response.stop_reason == "max_tokens":
        raise ClaudeReadError("Claude's reply was cut off", retryable=True)

    text = next((block.text for block in response.content if block.type == "text"), "")
    try:
        data = json.loads(text)
    except ValueError:
        raise ClaudeReadError("Claude returned an unreadable reply", retryable=True)

    result = {key: str(data.get(key, "") or "").strip() for key in _SCHEMA["properties"] if key != "slate_visible"}
    result["slate_visible"] = bool(data.get("slate_visible", False))
    return result
