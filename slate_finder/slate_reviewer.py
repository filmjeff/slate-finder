"""
AI batch review of slate OCR results.

Sends all clip names + OCR values to GPT-4o-mini (text only, no vision)
in a single call.  The model can see patterns across the entire project
and correct misreads, fill gaps from clip names, and flag inconsistencies.
"""

import json
from typing import Callable, Dict, List, Optional


def _ascii_safe(text: str) -> str:
    """Normalize to ASCII so the review API payload never triggers codec errors
    (e.g. em dash in 'ROOT OF THE PROBLEM' or other OCR Unicode)."""
    if not text:
        return text
    # Replace common Unicode that appears in slates/OCR
    text = text.replace("\u2014", "-").replace("\u2013", "-")  # em/en dash
    text = text.replace("\u2018", "'").replace("\u2019", "'")  # curly quotes
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    return text.encode("ascii", "replace").decode("ascii")


_REVIEW_SYSTEM = (
    "You are reviewing OCR results from automated film slate (clapperboard) "
    "detection in video clips. Each row shows a clip name and the scene/take/roll "
    "values that OCR extracted from the clapperboard.\n\n"
    "Fill in missing values and correct OCR errors using these signals:\n"
    "- Clip names often encode Scene-Take (e.g. '1A-2' = Scene 1A, Take 2; "
    "'2B-1' = Scene 2B, Take 1)\n"
    "- OCR commonly misreads numbers (e.g. '202' on clip '2-2' likely means Scene 2)\n"
    "- Takes within a scene usually increment: 1, 2, 3…\n"
    "- Roll numbers are usually consistent within groups of related clips\n"
    "- Only fill values you are confident about; use empty string for uncertain\n"
    "- Do NOT override a value that looks correct just because it differs from the clip name — "
    "the slate is the ground truth\n\n"
    'Return JSON: {"corrections": [{"row": N, "scene": "…", "take": "…", "roll": "…"}]}\n'
    "Include ONLY rows that need changes. "
    "Omit scene/take/roll keys that are already correct."
)


def review_slate_results(
    entries: List[Dict],
    api_key: str,
    on_log: Optional[Callable[[str], None]] = None,
) -> List[Dict]:
    """Review all OCR results in one GPT-4o-mini text call.

    *entries*: list of {"row": int, "name": str, "scene": str, "take": str, "roll": str}

    Returns a list of corrections:
      [{"row": N, "scene": "…", "take": "…", "roll": "…"}, …]
    """
    try:
        import openai
    except ImportError:
        return []

    if not entries or not api_key:
        return []

    log = on_log or (lambda _: None)

    lines = []
    for e in entries:
        sc = _ascii_safe(e.get("scene", "") or "")
        tk = _ascii_safe(e.get("take", "") or "")
        rl = _ascii_safe(e.get("roll", "") or "")
        name = _ascii_safe(e.get("name", "") or "")
        lines.append(
            f"Row {e['row']} | Clip: {name} | Scene: {sc} | Take: {tk} | Roll: {rl}"
        )

    data_text = "\n".join(lines)
    log(f"[REVIEW] Sending {len(entries)} entries to GPT-4o-mini for review…")

    client = openai.OpenAI(api_key=api_key)
    try:
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": _REVIEW_SYSTEM},
                {"role": "user", "content": data_text},
            ],
            max_tokens=4096,
            temperature=0.1,
            response_format={"type": "json_object"},
        )
    except Exception as e:
        log(f"[REVIEW] API error: {e}")
        return []

    raw = resp.choices[0].message.content or ""
    try:
        data = json.loads(raw)
        corrections = data.get("corrections", [])
        return [c for c in corrections if isinstance(c, dict) and "row" in c]
    except (json.JSONDecodeError, KeyError, AttributeError):
        log("[REVIEW] Could not parse AI response")
        return []
