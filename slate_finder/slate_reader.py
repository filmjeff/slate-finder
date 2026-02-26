"""
Read scene/take metadata from a film slate using AI vision.

Supports three backends in priority order:
  1. Vision API (OpenAI GPT-4o-mini) — most accurate, requires API key
  2. Apple Vision (macOS native)     — good accuracy, local, free
  3. EasyOCR (deep-learning OCR)     — decent, local, free
"""

import base64
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Set, Tuple


# ── Data ─────────────────────────────────────────────────────────────

@dataclass
class SlateInfo:
    """Parsed metadata from a film slate."""
    scene: str = ""
    take: str = ""
    roll: str = ""
    raw_text: str = ""
    method: str = ""

    @property
    def label(self) -> str:
        parts = []
        if self.scene:
            parts.append(f"Sc {self.scene}")
        if self.take:
            parts.append(f"Tk {self.take}")
        return " ".join(parts) if parts else ""

    @property
    def has_data(self) -> bool:
        return bool(self.scene or self.take)


# Pattern for clip names like "1B-1", "2A-3", "1-4" (scene-take)
_CLIP_NAME_SCENE_TAKE_RE = re.compile(r"^(\d+[A-Za-z]*)-(\d+)")


def scene_take_from_clip_name(clip_name: str) -> Optional[Tuple[str, str]]:
    """If the clip name looks like Scene-Take (e.g. 1B-1, 2A-3), return (scene, take).
    Otherwise return None. Use as fallback when OCR finds nothing."""
    if not clip_name or not clip_name.strip():
        return None
    m = _CLIP_NAME_SCENE_TAKE_RE.match(clip_name.strip())
    if not m:
        return None
    return (m.group(1), m.group(2))


@dataclass
class ProductionContext:
    """Production-level metadata — same for every clip in a shoot.

    Populated from the first successful Vision API read and reused for
    all subsequent clips to improve accuracy and reduce API token usage.
    """
    film_name: str = ""
    director: str = ""
    camera_op: str = ""
    date: str = ""

    @property
    def has_data(self) -> bool:
        return bool(self.film_name or self.director)

    def update(self, **kwargs: str) -> None:
        """Set fields that are still empty."""
        for k, v in kwargs.items():
            if v and hasattr(self, k) and not getattr(self, k):
                setattr(self, k, v)


# ── Availability checks ─────────────────────────────────────────────

def _can_import(module: str) -> bool:
    try:
        __import__(module)
        return True
    except ImportError:
        return False


def is_vision_api_available() -> bool:
    return _can_import("openai")


def is_apple_vision_available() -> bool:
    return _can_import("Vision")


def is_easyocr_available() -> bool:
    return _can_import("easyocr")


def is_ocr_available() -> bool:
    """True if any OCR backend can be loaded."""
    return is_vision_api_available() or is_apple_vision_available() or is_easyocr_available()


def available_backends() -> List[str]:
    out: List[str] = []
    if is_vision_api_available():
        out.append("vision_api")
    if is_apple_vision_available():
        out.append("apple_vision")
    if is_easyocr_available():
        out.append("easyocr")
    return out


# ── Helpers ──────────────────────────────────────────────────────────

def _get_ffmpeg() -> str:
    from .slate_detector import _get_ffmpeg as _gf
    return _gf()


def _extract_frame(video_path: Path, time_sec: float) -> Optional[Path]:
    """Extract a single frame at *time_sec*. Returns temp PNG path or None."""
    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp.close()
    out = Path(tmp.name)
    cmd = [
        _get_ffmpeg(),
        "-ss", str(max(0.0, time_sec)),
        "-i", str(video_path),
        "-frames:v", "1", "-q:v", "2",
        "-v", "quiet", "-y",
        str(out),
    ]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=30)
        if out.exists() and out.stat().st_size > 0:
            return out
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        pass
    out.unlink(missing_ok=True)
    return None


def _candidate_times(clap_time: float) -> List[float]:
    """Ordered frame times to try around the clap."""
    seen: set = set()
    times: List[float] = []

    def _add(t: float) -> None:
        t = max(0.0, round(t, 3))
        if t not in seen:
            seen.add(t)
            times.append(t)

    for delta in [2.0, 1.0, 3.0, 0.5]:
        _add(clap_time - delta)
    _add(clap_time)
    _add(clap_time + 0.3)

    if clap_time < 5.0:
        for t in [0.0, 0.5, 1.0]:
            _add(t)
    return times


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Backend 1: Vision API  (OpenAI GPT-4o-mini)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_VISION_PROMPT_INITIAL = (
    "Read the film slate (clapperboard) in this image. "
    "Return a JSON object with these fields:\n"
    '{"scene": "", "take": "", "roll": "", "production": "", "director": "", "camera_op": "", "date": ""}\n'
    "- scene: the scene name or number (labeled SCENE, SC, or SCN)\n"
    "- take: the take number and optional letter (labeled TAKE or TK)\n"
    "- roll: the roll or reel number (labeled ROLL or RL)\n"
    "- production: the film/show title (labeled PROD or shown prominently at top)\n"
    "- director: director name (labeled DIR or DIRECTOR)\n"
    "- camera_op: camera operator or DP name (labeled CAMERA, CAM, or DP)\n"
    "- date: the date on the slate\n"
    "Use empty string for any field you cannot read. "
    "Return ONLY the JSON object."
)

_VISION_PROMPT_SHORT = (
    "Read the film slate (clapperboard) in this image. "
    "Return a JSON object with these fields:\n"
    '{"scene": "", "take": "", "roll": ""}\n'
    "- scene: the scene name or number (labeled SCENE, SC, or SCN on the slate)\n"
    "- take: the take number and optional letter (labeled TAKE or TK)\n"
    "- roll: the roll or reel number (labeled ROLL or RL)\n"
    "Use empty string for any field you cannot read. "
    "Return ONLY the JSON object."
)


def _vision_prompt_with_context(ctx: ProductionContext) -> str:
    """Build a focused prompt that tells GPT about known production info."""
    ctx_parts: List[str] = []
    if ctx.film_name:
        ctx_parts.append(f'Production: "{ctx.film_name}"')
    if ctx.director:
        ctx_parts.append(f"Director: {ctx.director}")
    if ctx.camera_op:
        ctx_parts.append(f"Camera: {ctx.camera_op}")
    if not ctx_parts:
        return _VISION_PROMPT_SHORT
    return (
        "Read the film slate (clapperboard) in this image. "
        f"Known production info (ignore these): {', '.join(ctx_parts)}. "
        "Return ONLY the changing fields as JSON:\n"
        '{"scene": "", "take": "", "roll": ""}\n'
        "- scene: the scene name or number (labeled SCENE, SC, or SCN)\n"
        "- take: the take number and optional letter (labeled TAKE or TK)\n"
        "- roll: the roll or reel number (labeled ROLL or RL)\n"
        "Use empty string for any field you cannot read. "
        "Return ONLY the JSON object."
    )


class _VisionAPIError(Exception):
    """Wraps OpenAI errors with a clean user-facing message."""
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def _read_via_vision_api(
    frame_path: Path,
    api_key: str,
    production: Optional[ProductionContext] = None,
) -> SlateInfo:
    """Send a frame to OpenAI Vision and get structured slate data back.

    On the first call (no production context), uses an expanded prompt that
    also extracts production name, director, DP, and date.  These are cached
    in *production* so subsequent calls use a shorter, focused prompt.
    """
    import openai

    with open(frame_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode()

    use_initial = not (production and production.has_data)
    if use_initial:
        prompt = _VISION_PROMPT_INITIAL
    else:
        prompt = _vision_prompt_with_context(production)

    client = openai.OpenAI(api_key=api_key)
    try:
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {
                        "url": f"data:image/png;base64,{img_b64}",
                    }},
                ],
            }],
            max_tokens=200,
            response_format={"type": "json_object"},
        )
    except openai.AuthenticationError:
        raise _VisionAPIError("Invalid API key", retryable=False)
    except openai.RateLimitError as e:
        msg = "Rate limited"
        if "insufficient_quota" in str(e):
            msg = "No quota — add credits at platform.openai.com/settings/billing"
        raise _VisionAPIError(msg, retryable=False)
    except openai.APIConnectionError:
        raise _VisionAPIError("Cannot reach OpenAI API — check internet", retryable=False)
    except openai.APIError as e:
        raise _VisionAPIError(f"API error ({e.status_code})", retryable=True)

    raw = resp.choices[0].message.content or ""
    data = json.loads(raw)

    if use_initial and production is not None:
        production.update(
            film_name=str(data.get("production", "")).strip(),
            director=str(data.get("director", "")).strip(),
            camera_op=str(data.get("camera_op", "")).strip(),
            date=str(data.get("date", "")).strip(),
        )

    return SlateInfo(
        scene=str(data.get("scene", "")).strip(),
        take=_sanitize_take_roll(str(data.get("take", ""))),
        roll=_sanitize_take_roll(str(data.get("roll", ""))),
        raw_text=raw,
        method="vision_api",
    )


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Backend 2: Apple Vision  (macOS native VNRecognizeTextRequest)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_TAKE_LINE_RE = re.compile(
    r"\b(?:TAKE|TK)\b\s*[:#.\-=]?\s*(\S+)", re.IGNORECASE
)
_SCENE_LINE_RE = re.compile(
    r"\b(?:SCENE|SCN|SC)\b\s*[:#.\-=]?\s*(.+?)$", re.IGNORECASE | re.MULTILINE
)
_ROLL_LINE_RE = re.compile(
    r"\b(?:ROLL|REEL|RL)\b\s*[:#.\-=]?\s*(\S+)", re.IGNORECASE
)

_SLATE_LABELS = frozenset({
    "TAKE", "TK", "SCENE", "SC", "SCN", "SCEN",
    "ROLL", "RL", "REEL", "ROL",
    "DIRECTOR", "DIR", "CAMERA", "CAM", "DP", "DATE",
    "PROD", "PRODUCTION", "SERIES", "MOS",
})

_NOISE_LINE_LABELS = frozenset({
    "DIRECTOR", "DIR", "CAMERA", "CAM", "DP", "DATE",
    "PROD", "PRODUCTION", "SERIES", "MOS",
})


def _is_slate_label(text: str) -> bool:
    """True if *text* is a known slate field label, not a real value."""
    return text.strip().upper() in _SLATE_LABELS


def _looks_like_name(value: str) -> bool:
    """True if value looks like a person's name; Reel/Take should never be a name."""
    t = (value or "").strip()
    if not t:
        return False
    # Multiple words → almost certainly a name
    if " " in t:
        return True
    # Single word, all letters, 4+ chars → likely name fragment (e.g. DELL, RYAN, SPINDELL)
    if len(t) >= 4 and t.replace("-", "").isalpha():
        return True
    return False


def _sanitize_take_roll(value: str) -> str:
    """Return blank if value looks like a name; otherwise return value. Use for Take/Reel."""
    return "" if _looks_like_name(value) else (value or "").strip()


def _is_valid_value(text: str) -> bool:
    """A scene/take/roll value must have at least one alphanumeric char
    and must not be a known slate label."""
    t = text.strip()
    return bool(t) and any(c.isalnum() for c in t) and not _is_slate_label(t)


def _parse_text_lines(
    text: str,
    method: str = "",
    production: Optional[ProductionContext] = None,
) -> SlateInfo:
    """Extract scene/take/roll from OCR text lines using regex.

    Always filters lines that are just noise labels (Director, Camera, etc.)
    so the cross-line regex can't pick them up as scene/take values.
    When *production* is provided, also filters production-specific text
    (film name, director name, DP name).
    """
    original_text = text.strip()

    noise: Set[str] = set(_NOISE_LINE_LABELS)
    if production and production.has_data:
        for val in [production.film_name, production.director,
                    production.camera_op, production.date]:
            if val and len(val) > 2:
                noise.add(re.sub(r"\s+", "", val.upper()))
    text = "\n".join(
        line for line in text.split("\n")
        if re.sub(r"\s+", "", line.strip().upper()) not in noise
    )

    info = SlateInfo(raw_text=original_text, method=method)

    m = _TAKE_LINE_RE.search(text)
    if m and _is_valid_value(m.group(1)):
        info.take = _sanitize_take_roll(m.group(1))

    m = _SCENE_LINE_RE.search(text)
    if m:
        val = m.group(1).strip()
        val = re.split(r"\s+(?:TAKE|TK|ROLL|RL|SERIES|DIR)", val, flags=re.IGNORECASE)[0].strip()
        if _is_valid_value(val):
            info.scene = val

    m = _ROLL_LINE_RE.search(text)
    if m and _is_valid_value(m.group(1)):
        info.roll = _sanitize_take_roll(m.group(1))

    return info


def _read_via_apple_vision(
    frame_path: Path,
    production: Optional[ProductionContext] = None,
) -> SlateInfo:
    """Use macOS Vision framework for on-device text recognition."""
    import Vision
    from Foundation import NSURL

    url = NSURL.fileURLWithPath_(str(frame_path))
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)

    success, error = handler.performRequests_error_([request], None)
    if not success:
        return SlateInfo()

    lines: List[str] = []
    for obs in request.results():
        candidates = obs.topCandidates_(1)
        if candidates:
            lines.append(candidates[0].string())

    if not lines:
        return SlateInfo()

    full_text = "\n".join(lines)
    return _parse_text_lines(full_text, method="apple_vision", production=production)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Backend 3: EasyOCR  (spatial label matching)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_easyocr_reader = None


def _get_easyocr_reader():
    global _easyocr_reader
    if _easyocr_reader is None:
        import easyocr
        _easyocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _easyocr_reader


def _preprocess(image_path: Path, crop_right: bool = True) -> Path:
    """Enhance for EasyOCR: optional crop, contrast boost, 2× upscale."""
    from PIL import Image, ImageEnhance

    img = Image.open(image_path)
    w, h = img.size
    if crop_right:
        img = img.crop((int(w * 0.40), int(h * 0.08),
                         int(w * 0.98), int(h * 0.92)))
    img = ImageEnhance.Contrast(img).enhance(2.0)
    img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)

    out = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    out.close()
    img.save(out.name)
    return Path(out.name)


@dataclass
class _Det:
    text: str
    conf: float
    x0: float; y0: float; x1: float; y1: float

    @property
    def cy(self) -> float: return (self.y0 + self.y1) / 2.0
    @property
    def cx(self) -> float: return (self.x0 + self.x1) / 2.0
    @property
    def h(self) -> float: return max(self.y1 - self.y0, 1.0)


def _run_easyocr(image_path: Path) -> List[_Det]:
    reader = _get_easyocr_reader()
    raw = reader.readtext(str(image_path), detail=1)
    return [
        _Det(text=t.strip(), conf=c,
             x0=min(p[0] for p in b), y0=min(p[1] for p in b),
             x1=max(p[0] for p in b), y1=max(p[1] for p in b))
        for b, t, c in raw
    ]


_NORM_RE = re.compile(r"[^A-Z0-9]")
def _norm(t: str) -> str:
    return _NORM_RE.sub("", t.upper())

_TAKE_LABELS:  Set[str] = {"TAKE", "TK"}
_SCENE_LABELS: Set[str] = {"SCENE", "SC", "SCN", "SCEN"}
_ROLL_LABELS:  Set[str] = {"ROLL", "RL", "REEL", "ROL"}
_ALL_LABELS = (
    _TAKE_LABELS | _SCENE_LABELS | _ROLL_LABELS |
    {"PROD", "DIRECTOR", "DIR", "CAMERA", "CAM", "DATE", "SERIES"}
)


def _find_value(label: _Det, dets: List[_Det]) -> Optional[_Det]:
    """Find the best value detection adjacent to *label*."""
    ref_h = label.h
    candidates: List[Tuple[float, _Det]] = []
    for d in dets:
        if d is label or _norm(d.text) in _ALL_LABELS or not d.text.strip():
            continue
        dy = abs(d.cy - label.cy)
        dx = d.cx - label.cx
        if dy < ref_h * 1.5 and d.x0 > label.cx - ref_h:
            candidates.append(((dx**2 + dy**2)**0.5, d)); continue
        if d.y0 > label.cy and (d.y0 - label.y1) < ref_h * 2.5:
            x_overlap = min(d.x1, label.x1) - max(d.x0, label.x0)
            if x_overlap > 0 or abs(d.cx - label.cx) < ref_h * 3:
                candidates.append(((dx**2 + (d.cy - label.cy)**2)**0.5, d))
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0])
    return candidates[0][1]


_TAKE_VALUE_RE = re.compile(r"^\d{1,3}\s*[A-Za-z]?$")


def _extract_fields_easyocr(dets: List[_Det]) -> SlateInfo:
    raw = "\n".join(f"[{d.conf:.0%}] {d.text}" for d in sorted(dets, key=lambda d: d.y0))
    info = SlateInfo(raw_text=raw, method="easyocr")
    claimed: set = set()

    def _match(label_set: Set[str]) -> Optional[str]:
        available = [d for d in dets if id(d) not in claimed]
        for d in dets:
            if _norm(d.text) in label_set:
                val = _find_value(d, available)
                if val:
                    claimed.add(id(val))
                    return val.text.strip()
        return None

    take_raw = _match(_TAKE_LABELS)
    if take_raw:
        info.take = take_raw.replace(" ", "")
    scene_raw = _match(_SCENE_LABELS)
    if scene_raw:
        info.scene = scene_raw
    roll_raw = _match(_ROLL_LABELS)
    if roll_raw:
        info.roll = roll_raw

    if not info.take:
        for tl in [d for d in dets if _norm(d.text) in _TAKE_LABELS]:
            for d in dets:
                if d is tl or id(d) in claimed:
                    continue
                if _TAKE_VALUE_RE.match(d.text.strip()) and d.conf > 0.3:
                    if abs(d.cy - tl.cy) < tl.h * 2.0:
                        info.take = d.text.strip().replace(" ", "")
                        break
            if info.take:
                break
    return info


def _read_via_easyocr(frame_path: Path) -> SlateInfo:
    processed = _preprocess(frame_path, crop_right=True)
    try:
        dets = _run_easyocr(processed)
    finally:
        processed.unlink(missing_ok=True)
    if not dets:
        return SlateInfo(method="easyocr")
    return _extract_fields_easyocr(dets)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Public API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def read_slate(
    video_path: Path,
    clap_time: float,
    api_key: Optional[str] = None,
    on_log: Optional[Callable[[str], None]] = None,
    production: Optional[ProductionContext] = None,
) -> SlateInfo:
    """Extract scene/take metadata from the clapperboard near *clap_time*.

    Tries backends in priority order:
      1. Vision API  (if *api_key* is provided or OPENAI_API_KEY is set)
      2. Apple Vision (if running on macOS with pyobjc)
      3. EasyOCR      (only when Apple Vision is unavailable)

    *production* is a shared context populated from the first successful
    Vision API read.  Subsequent calls use it to build shorter prompts and
    filter production noise from Apple Vision text parsing.
    """
    if not is_ocr_available():
        return SlateInfo()

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    key = api_key or os.environ.get("OPENAI_API_KEY", "")
    candidates = _candidate_times(clap_time)
    # When we already have production context, one frame is enough (faster)
    max_frames = 1 if (production and production.has_data) else 2

    # Extract candidate frame(s) once — reused across all backends
    raw_frames: List[Tuple[float, Path]] = []
    for t in candidates[:max_frames]:
        frame = _extract_frame(video_path, t)
        if frame:
            raw_frames.append((t, frame))

    if not raw_frames:
        return SlateInfo()

    preprocessed: List[Tuple[float, Path]] = []
    best: Optional[SlateInfo] = None

    had_production = production.has_data if production else False

    try:
        # ── Vision API (most accurate) ────────────────────────────
        if key and is_vision_api_available():
            api_ok = True
            for t, frame in raw_frames:
                if not api_ok:
                    break
                try:
                    info = _read_via_vision_api(frame, key, production=production)
                    log(f"[OCR]   Vision API @ t={t:.1f}s → "
                        f"scene='{info.scene}' take='{info.take}' roll='{info.roll}'")
                    if not had_production and production and production.has_data:
                        parts = []
                        if production.film_name:
                            parts.append(f'"{production.film_name}"')
                        if production.director:
                            parts.append(f"Dir: {production.director}")
                        if production.camera_op:
                            parts.append(f"Cam: {production.camera_op}")
                        log(f"[INFO] Production: {', '.join(parts)} — reusing for remaining clips")
                        had_production = True
                    if info.has_data:
                        return info
                except _VisionAPIError as e:
                    log(f"[OCR]   Vision API: {e} — falling back to local OCR")
                    if not e.retryable:
                        api_ok = False
                except Exception as e:
                    log(f"[OCR]   Vision API error: {e} — falling back to local OCR")
                    api_ok = False

        # ── Preprocess frames once for local backends ─────────────
        use_apple = is_apple_vision_available()
        use_easyocr = is_easyocr_available() and not use_apple

        if use_apple or use_easyocr:
            for t, frame in raw_frames:
                try:
                    p = _preprocess(frame, crop_right=True)
                    preprocessed.append((t, p))
                except Exception:
                    pass

        # ── Apple Vision (fast local) ─────────────────────────────
        if use_apple and preprocessed:
            log("[OCR]   Trying Apple Vision (local macOS)...")
            for t, proc in preprocessed:
                try:
                    info = _read_via_apple_vision(proc, production=production)
                except Exception as e:
                    log(f"[OCR]   Apple Vision frame error at t={t:.1f}s: {e}")
                    continue

                if info.raw_text:
                    lines_n = info.raw_text.count("\n") + 1
                    preview = info.raw_text.replace("\n", " | ")[:100]
                    log(f"[OCR]   Apple Vision @ t={t:.1f}s ({lines_n} lines): \"{preview}\"")
                else:
                    log(f"[OCR]   Apple Vision @ t={t:.1f}s: no text found")

                if info.has_data:
                    return info
                if not best or len(info.raw_text or "") > len(best.raw_text or ""):
                    best = info

        # ── EasyOCR (only when Apple Vision is unavailable) ───────
        if use_easyocr:
            log("[OCR]   Trying EasyOCR (fallback)...")
            for t, frame in raw_frames:
                try:
                    info = _read_via_easyocr(frame)
                except Exception:
                    continue

                if info.raw_text:
                    preview = ", ".join(
                        ln.split("] ", 1)[-1] for ln in info.raw_text.split("\n")[:6]
                    )[:100]
                    log(f"[OCR]   EasyOCR @ t={t:.1f}s: {preview}")

                if info.has_data:
                    return info
                dets_n = info.raw_text.count("\n") + 1 if info.raw_text else 0
                best_n = best.raw_text.count("\n") + 1 if best and best.raw_text else 0
                if dets_n > best_n:
                    best = info

        return best or SlateInfo()
    finally:
        for _, f in raw_frames:
            f.unlink(missing_ok=True)
        for _, f in preprocessed:
            f.unlink(missing_ok=True)
