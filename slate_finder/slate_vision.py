"""
On-device slate recognition with Apple's Vision framework.

Two jobs, both done from the text Vision finds in one frame and *where* it
finds it:

* Decide whether a slate is in the frame at all.  A clapperboard carries
  printed labels (PROD, ROLL, SCENE, TAKE, DIRECTOR, CAMERA, DATE); two or
  more of them, or a scene-and-take shaped pair of values, means a slate.
  The detector uses this to throw out a "clap" that was really a door.

* Read the values.  The handwritten roll / scene / take sit in a row under
  their labels, so they are picked out by position — largest text in the
  band between the labels and the DIRECTOR line, left to right — rather
  than by guessing from a flat run of text.

Nothing here touches the network.
"""

import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_LABELS = ("PROD", "ROLL", "SCENE", "TAKE", "DIRECTOR", "CAMERA", "DATE")
_LABEL_ALIASES = {"PRODUCTION": "PROD", "SLATE": "SCENE", "REEL": "ROLL", "CAM": "CAMERA", "DIR": "DIRECTOR"}
# The three whose values Slate Finder wants; they share one row on a slate.
_VALUE_LABELS = ("ROLL", "SCENE", "TAKE")

_SCENE_RE = re.compile(r"^\d{1,3}[A-Z]{1,2}$")
_NUMBER_RE = re.compile(r"^\d{1,3}$")
_DATE_RE = re.compile(r"\d{1,2}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{2,4}")

# A frame counts as showing a slate at this score (see ``_score``).
VISIBLE_SCORE = 2.0


def is_available() -> bool:
    try:
        import Vision  # noqa: F401
        return True
    except Exception:
        return False


@dataclass
class Word:
    """One recognised word.  Coordinates run 0–1 from the frame's top-left."""
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    line: int = 0          # which line of text (Vision observation) it came from

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def h(self) -> float:
        return max(self.y1 - self.y0, 1e-4)


@dataclass
class FrameReading:
    """What one frame showed."""
    words: List[Word] = field(default_factory=list)
    lines: List[str] = field(default_factory=list)
    labels: Dict[str, Word] = field(default_factory=dict)
    score: float = 0.0
    scene: str = ""
    take: str = ""
    roll: str = ""
    production: str = ""
    director: str = ""
    camera_op: str = ""
    date: str = ""

    @property
    def visible(self) -> bool:
        return self.score >= VISIBLE_SCORE

    @property
    def raw_text(self) -> str:
        return " | ".join(self.lines)


# ── Recognition ──────────────────────────────────────────────────────

def recognize(image_path: Path) -> Tuple[List[Word], List[str]]:
    """Run Vision text recognition; return the words (with boxes) and the lines."""
    import Vision
    from Foundation import NSURL

    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(
        NSURL.fileURLWithPath_(str(image_path)), None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    # Language correction "fixes" 12H and 19B into words; a slate is not prose.
    request.setUsesLanguageCorrection_(False)
    ok, _ = handler.performRequests_error_([request], None)
    if not ok:
        return [], []

    words: List[Word] = []
    lines: List[str] = []
    for index, obs in enumerate(request.results() or []):
        candidates = obs.topCandidates_(1)
        if not candidates:
            continue
        candidate = candidates[0]
        text = str(candidate.string())
        lines.append(text)
        box = obs.boundingBox()
        ox0, oy0 = box.origin.x, 1.0 - box.origin.y - box.size.height
        ox1, oy1 = ox0 + box.size.width, oy0 + box.size.height
        for match in re.finditer(r"[^\s|]+", text):
            x0, y0, x1, y1 = ox0, oy0, ox1, oy1
            try:
                sub, _err = candidate.boundingBoxForRange_error_((match.start(), match.end() - match.start()), None)
                if sub is not None:
                    b = sub.boundingBox()
                    x0, y0 = b.origin.x, 1.0 - b.origin.y - b.size.height
                    x1, y1 = x0 + b.size.width, y0 + b.size.height
            except Exception:
                # No per-word box: share the line's width out by character.
                span = max(len(text), 1)
                x0 = ox0 + (ox1 - ox0) * match.start() / span
                x1 = ox0 + (ox1 - ox0) * match.end() / span
            words.append(Word(match.group(0), float(x0), float(y0), float(x1), float(y1), index))
    return words, lines


def enhance(image_path: Path) -> Optional[Path]:
    """A doubled, contrast-stretched copy for small or dim slates.  Caller deletes it."""
    try:
        from PIL import Image, ImageOps
        with Image.open(image_path) as im:
            im = ImageOps.autocontrast(im.convert("RGB"), cutoff=1)
            im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
            tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
            tmp.close()
            im.save(tmp.name)
            return Path(tmp.name)
    except Exception:
        return None


# ── Interpretation ───────────────────────────────────────────────────

def _letters(text: str) -> str:
    return re.sub(r"[^A-Z]", "", text.upper())


def _label_of(text: str) -> Optional[str]:
    """The slate label *text* is (allowing a dropped or misread letter), if any."""
    head = _letters(re.split(r"[:.,]", text.upper().replace("0", "O"), 1)[0])
    if len(head) < 3:
        return None
    if head in _LABEL_ALIASES:
        return _LABEL_ALIASES[head]
    best, best_ratio = None, 0.0
    for label in _LABELS:
        if head == label:
            return label
        ratio = SequenceMatcher(None, head, label).ratio()
        if ratio > best_ratio:
            best, best_ratio = label, ratio
    # Four letters of a five-letter label, or the tail of a long one ("ECTOR").
    if len(head) >= 4 and best_ratio >= 0.74:
        return best
    return None


def _clean_value(text: str) -> str:
    """Strip the box edges and stray marks Vision reads around a handwritten value."""
    t = text.upper().strip()
    t = re.sub(r"^[^A-Z0-9]+|[^A-Z0-9]+$", "", t)
    return t if re.fullmatch(r"[A-Z0-9]{1,5}", t) else ""


def _value_tokens(words: List[Word], labels: Dict[str, Word], expect_scene: str = "") -> List[Word]:
    """The handwritten values: big text in the row beneath ROLL / SCENE / TAKE."""
    row = [labels[name] for name in _VALUE_LABELS if name in labels]
    label_words = {id(w) for w in labels.values()}
    tokens: List[Word] = []
    if row:
        label_h = sorted(w.h for w in row)[len(row) // 2]
        top = min(w.y0 for w in row) - 0.5 * label_h
        below = [labels[n].y0 for n in ("DIRECTOR", "CAMERA", "DATE") if n in labels]
        bottom = min(below) if below else max(w.y1 for w in row) + 6.0 * label_h
        for w in words:
            if id(w) in label_words or _label_of(w.text):
                continue
            value = _clean_value(w.text)
            # Handwriting stands taller than the printed labels beside it.
            if value and top <= w.cy <= bottom and w.h >= 1.25 * label_h:
                tokens.append(Word(value, w.x0, w.y0, w.x1, w.y1, w.line))
    else:
        # No labels legible (slate small or far off): take a line that is
        # nothing but slate-shaped values, e.g. "13 20E 3".
        by_line: Dict[int, List[Word]] = {}
        for w in words:
            by_line.setdefault(w.line, []).append(w)
        for line_words in by_line.values():
            cleaned = [(_clean_value(w.text), w) for w in line_words]
            if not cleaned or any(not v for v, _ in cleaned):
                continue
            values = [v for v, _ in cleaned]
            # Number, scene, number — or the very scene the file is named for.
            shaped = (len(values) == 3 and _NUMBER_RE.match(values[0])
                      and _SCENE_RE.match(values[1]) and _NUMBER_RE.match(values[2]))
            named = bool(expect_scene) and expect_scene.upper() in values and len(values) >= 2
            if shaped or named:
                tokens = [Word(v, w.x0, w.y0, w.x1, w.y1, w.line) for v, w in cleaned]
                break
    tokens.sort(key=lambda w: w.x0)

    # "19C2" is a scene and a take read as one word.
    split: List[Word] = []
    for tok in tokens:
        m = re.fullmatch(r"(\d{1,3}[A-Z]{1,2})(\d{1,2})", tok.text)
        if m:
            cut = tok.x0 + (tok.x1 - tok.x0) * len(m.group(1)) / len(tok.text)
            split.append(Word(m.group(1), tok.x0, tok.y0, cut, tok.y1, tok.line))
            split.append(Word(m.group(2), cut, tok.y0, tok.x1, tok.y1, tok.line))
        else:
            split.append(tok)
    tokens = split

    # "19 A" is one scene written with a gap.
    merged: List[Word] = []
    for tok in tokens:
        prev = merged[-1] if merged else None
        if (prev and _NUMBER_RE.match(prev.text) and re.fullmatch(r"[A-Z]{1,2}", tok.text)
                and tok.x0 - prev.x1 < 1.5 * prev.h):
            merged[-1] = Word(prev.text + tok.text, prev.x0, min(prev.y0, tok.y0),
                              tok.x1, max(prev.y1, tok.y1), prev.line)
        else:
            merged.append(tok)
    return merged


def _assign(tokens: List[Word], labels: Dict[str, Word]) -> Tuple[str, str, str]:
    """Work out which token is the roll, the scene and the take."""
    if not tokens:
        return "", "", ""
    scene_i: Optional[int] = None
    lettered = [i for i, t in enumerate(tokens) if _SCENE_RE.match(t.text)]
    if lettered:
        if "SCENE" in labels:
            scene_i = min(lettered, key=lambda i: abs(tokens[i].cx - labels["SCENE"].cx))
        else:
            scene_i = lettered[0]
    elif "SCENE" in labels:
        scene_i = min(range(len(tokens)), key=lambda i: abs(tokens[i].cx - labels["SCENE"].cx))
        # …unless that token plainly sits under ROLL or TAKE instead.
        for other in ("ROLL", "TAKE"):
            if other in labels and (abs(tokens[scene_i].cx - labels[other].cx)
                                    < abs(tokens[scene_i].cx - labels["SCENE"].cx)):
                scene_i = None
                break
    elif len(tokens) == 3:
        scene_i = 1

    scene = take = roll = ""
    if scene_i is not None:
        scene = tokens[scene_i].text
        left = [t for t in tokens[:scene_i] if _NUMBER_RE.match(t.text)]
        right = [t for t in tokens[scene_i + 1:] if _NUMBER_RE.match(t.text)]
        roll = left[-1].text if left else ""
        take = right[0].text if right else ""
    else:
        # No scene found; still place a number that sits squarely under a label.
        for name in ("ROLL", "TAKE"):
            if name not in labels:
                continue
            near = [t for t in tokens if _NUMBER_RE.match(t.text)
                    and abs(t.cx - labels[name].cx) < 2.5 * labels[name].h + (t.x1 - t.x0)]
            if near:
                value = min(near, key=lambda t: abs(t.cx - labels[name].cx)).text
                if name == "ROLL":
                    roll = value
                else:
                    take = value
    return scene, take, roll


def _beside(label: str, words: List[Word], lines: List[str], labels: Dict[str, Word]) -> str:
    """Printed text that follows a label on its own line (DIRECTOR: LIEBOWITZ)."""
    anchor = labels.get(label)
    if anchor is None:
        return ""
    same_line = lines[anchor.line] if anchor.line < len(lines) else ""
    after = re.split(r"[:.,]", same_line, 1)
    if len(after) == 2 and after[1].strip():
        return after[1].strip()
    # Otherwise the nearest text to the right at about the same height.
    best, best_dx = "", 1.0
    for index, text in enumerate(lines):
        if index == anchor.line or _label_of(text):
            continue
        members = [w for w in words if w.line == index]
        if not members:
            continue
        x0, cy = min(w.x0 for w in members), sum(w.cy for w in members) / len(members)
        dx = x0 - anchor.x1
        if -0.02 <= dx < best_dx and abs(cy - anchor.cy) < 2.0 * anchor.h:
            best, best_dx = text.strip(), dx
    return best


def interpret(words: List[Word], lines: List[str], expect_scene: str = "") -> FrameReading:
    """Turn recognised words into a reading: is a slate here, and what does it say?"""
    reading = FrameReading(words=words, lines=lines)
    for w in words:
        name = _label_of(w.text)
        if name and name not in reading.labels:
            reading.labels[name] = w

    tokens = _value_tokens(words, reading.labels, expect_scene)
    reading.scene, reading.take, reading.roll = _assign(tokens, reading.labels)

    score = float(len(reading.labels))
    if not reading.labels and reading.scene:
        score += VISIBLE_SCORE          # a bare "13 20E 3" line is slate-shaped on its own
    if expect_scene and any(_clean_value(w.text) == expect_scene.upper() for w in words):
        score += VISIBLE_SCORE          # the scene the file is named for is written in shot
    reading.score = score

    if reading.labels:
        reading.director = _beside("DIRECTOR", words, lines, reading.labels)
        reading.camera_op = _beside("CAMERA", words, lines, reading.labels)
        reading.production = _beside("PROD", words, lines, reading.labels)
        date = _DATE_RE.search(" ".join(lines))
        reading.date = re.sub(r"\s+", "", date.group(0)) if date else ""
    return reading


def _read_cell(image_path: Path, reading: FrameReading, name: str) -> str:
    """Read one value by cropping the box under its label and enlarging it.

    A lone handwritten digit is often skipped when the whole frame is read;
    on its own, filling the picture, it usually is not.
    """
    label = reading.labels.get(name)
    if label is None:
        return ""
    try:
        from PIL import Image, ImageOps
        with Image.open(image_path) as im:
            im = im.convert("RGB")
            W, H = im.size
            lh = label.h * H
            # The boxes sit side by side: this one ends where the next label starts.
            order = [n for n in _VALUE_LABELS if n in reading.labels]
            starts = sorted(reading.labels[n].x0 * W for n in order)
            pitch = min((b - a for a, b in zip(starts, starts[1:])), default=8.0 * lh)
            x0 = label.x0 * W - 0.15 * pitch
            x1 = x0 + 1.05 * pitch
            y0 = label.y1 * H
            below = [reading.labels[n].y0 * H for n in ("DIRECTOR", "CAMERA", "DATE") if n in reading.labels]
            y1 = min(below) if below else y0 + 4.5 * lh
            y1 = min(y1, y0 + 6.0 * lh)
            if x1 - x0 < 8 or y1 - y0 < 8:
                return ""
            cell = im.crop((max(0, int(x0)), max(0, int(y0)), min(W, int(x1)), min(H, int(y1))))
            scale = max(1.0, 360.0 / cell.height)
            cell = ImageOps.autocontrast(cell, cutoff=1).resize(
                (int(cell.width * scale), int(cell.height * scale)), Image.LANCZOS)
            # Vision wants some room around the text.
            cell = ImageOps.expand(cell, border=60, fill=cell.getpixel((2, 2)))
            tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
            tmp.close()
            cell.save(tmp.name)
    except Exception:
        return ""
    try:
        words, _ = recognize(Path(tmp.name))
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    values = [(w.h, _clean_value(w.text)) for w in words if not _label_of(w.text)]
    values = [(h, v) for h, v in values if v]
    if not values:
        return ""
    value = max(values)[1]
    if name == "SCENE":
        return value if re.fullmatch(r"\d{1,3}[A-Z]{0,2}", value) else ""
    return value if _NUMBER_RE.match(value) else ""


def read_frame(image_path: Path, expect_scene: str = "", try_enhanced: bool = True) -> FrameReading:
    """Recognise and interpret one frame.

    If the plain frame shows no slate, or shows one whose scene cannot be
    read, a doubled, contrast-stretched copy is tried as well and the better
    of the two kept.
    """
    words, lines = recognize(image_path)
    reading = interpret(words, lines, expect_scene)
    if try_enhanced and not (reading.visible and reading.scene and reading.take):
        better = enhance(image_path)
        if better is not None:
            try:
                words2, lines2 = recognize(better)
                second = interpret(words2, lines2, expect_scene)
            finally:
                better.unlink(missing_ok=True)
            first_rank = (bool(reading.scene) + bool(reading.take), reading.score)
            second_rank = (bool(second.scene) + bool(second.take), second.score)
            if second_rank > first_rank:
                reading = second
    if try_enhanced and reading.visible:
        # Whatever is still blank, look for in its own box.
        if not reading.take:
            reading.take = _read_cell(image_path, reading, "TAKE")
        if not reading.scene:
            reading.scene = _read_cell(image_path, reading, "SCENE")
        if not reading.roll:
            reading.roll = _read_cell(image_path, reading, "ROLL")
    return reading


def combine(readings: List[FrameReading]) -> FrameReading:
    """Merge several frames of the same slate: each field by majority."""
    seen = [r for r in readings if r.visible]
    if not seen:
        return FrameReading()
    best = max(seen, key=lambda r: r.score)
    out = FrameReading(words=best.words, lines=best.lines, labels=best.labels, score=best.score)
    for name in ("scene", "take", "roll", "production", "director", "camera_op", "date"):
        votes = Counter(getattr(r, name) for r in seen if getattr(r, name))
        if votes:
            top = votes.most_common()
            # On a tie, trust the frame that showed the slate most clearly.
            leaders = [v for v, n in top if n == top[0][1]]
            if name == "scene":
                # 12H over 121: a setup letter misread as a digit is common,
                # the reverse is not.
                lettered = [v for v in leaders if _SCENE_RE.match(v)]
                leaders = lettered or leaders
            value = getattr(best, name) if getattr(best, name) in leaders else leaders[0]
            if name == "scene" and value.isdigit() and len(value) >= 2:
                # "121" from most frames and "12H" from one: the setup letter
                # was taken for a digit.  A letter is never read from nothing.
                for other, _n in top:
                    if _SCENE_RE.match(other) and re.sub(r"[A-Z]+$", "", other) == value[:-1]:
                        value = other
                        break
            setattr(out, name, value)
    return out
