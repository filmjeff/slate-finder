"""
Find "resets" inside a take: the camera keeps rolling, the actors go back to
their start marks and the scene is played again without a new slate.

Three kinds of evidence are read from a transcript of the whole clip:

* "Action" being called again after the first time.
* The dialogue itself repeating — the same run of words heard again later.
* Someone calling the reset ("reset", "back to one", "going again", …).

The analysis (``find_resets``) works on plain ``(word, time)`` pairs so it can
be tested without audio; ``detect_resets`` runs Whisper and feeds it.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .speech_detector import (
    _extract_audio_segment,
    _get_model,
    _get_video_duration,
    _is_action_word,
    _is_cut_word,
    _preprocess_audio_for_speech,
    is_whisper_available,
)

# Whole-clip transcription is skipped beyond this length (seconds).
MAX_RESET_SCAN_SECONDS = 20 * 60

_PROMPT = ("Action. Cut. Reset. Resetting. Back to one. Going again. Still rolling. "
           "Don't cut. Keep rolling. First positions. From the top. Scene. Take.")

# Spoken cues that a reset is being called.  "Strong" ones are reported even
# when nothing else confirms them; the rest only support other evidence,
# because they can just as easily be lines of dialogue.
_STRONG_CUES = [
    ("reset",), ("resetting",), ("resets",),
    ("back", "to", "one"), ("back", "to", "ones"), ("back", "to", "first"),
    ("first", "positions"), ("first", "position"), ("starting", "positions"),
    ("going", "again"), ("we'll", "go", "again"), ("let's", "go", "again"),
    ("going", "right", "away"), ("go", "right", "away"), ("going", "straight", "away"),
    ("still", "rolling"), ("keep", "rolling"), ("keep", "it", "rolling"),
    ("we're", "rolling"), ("stay", "rolling"),
    ("don't", "cut"), ("do", "not", "cut"), ("no", "cut"),
    ("starting", "over"), ("start", "over"),
]
_WEAK_CUES = [
    ("go", "again"), ("again", "please"), ("from", "the", "top"), ("take", "it", "from"),
    ("one", "more", "time"), ("one", "more"), ("once", "more"),
    ("start", "again"), ("take", "it", "again"), ("do", "it", "again"),
    ("try", "it", "again"), ("try", "that", "again"), ("do", "that", "again"),
    ("pick", "it", "up"), ("picking", "it", "up"), ("pick", "up", "from"),
    # An actor stopping themselves after a fluffed line.
    ("i'm", "sorry"), ("sorry",), ("my", "bad"), ("my", "fault"), ("i", "messed", "up"),
    ("let", "me", "start"), ("can", "i", "start"), ("can", "we", "start"), ("can", "i", "go"),
]

_MIN_REPEAT_WORDS = 5      # a repeated run must be at least this many words
_MIN_REPEAT_GAP = 8.0      # …and recur at least this many seconds later
_ACTION_GAP = 5.0          # a later "Action" must be this long after the first
_MAX_CUE_TO_RESTART = 45.0  # a reset call only belongs to a restart this soon after it
_MAX_WEAK_CUE_TO_RESTART = 15.0  # …and an ambiguous one only this soon
_WORD_LENGTH = 0.6         # assumed length of the last word before a pause


@dataclass
class ResetEvent:
    """One restart within a take.  Times are seconds from the start of the file."""
    time: float                        # where the take restarts
    kind: str                          # "action", "dialogue" or "cue"
    cue_time: Optional[float] = None   # when the reset was called, if heard
    cue_strong: bool = False           # the call was unambiguous ("reset", "back to one")
    pause_start: Optional[float] = None  # end of the last words spoken before the restart
    detail: str = ""

    @property
    def label(self) -> str:
        return {
            "action": "Reset: Action called again",
            "dialogue": "Reset? Dialogue repeats",
            "cue": "Reset called",
        }.get(self.kind, "Reset")


def _norm(word: str) -> str:
    return re.sub(r"[^a-z0-9']", "", word.lower().replace("\u2019", "'"))


def _find_cues(tokens: List[str], times: List[float], phrases) -> List[Tuple[float, str]]:
    # Longest phrase first, so "let's go again" is reported rather than the
    # "go again" inside it, and each spot yields one cue.
    ordered = sorted(phrases, key=len, reverse=True)
    found = []
    i = 0
    while i < len(tokens):
        for phrase in ordered:
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                found.append((times[i], " ".join(phrase)))
                i += len(phrase) - 1
                break
        i += 1
    return found


def _repeated_runs(tokens: List[str], times: List[float]) -> List[Tuple[float, float, str]]:
    """Runs of words heard again later: ``(time_of_repeat, time_of_original, phrase)``."""
    n = _MIN_REPEAT_WORDS
    first_seen: Dict[Tuple[str, ...], int] = {}
    runs: List[Tuple[float, float, str]] = []
    j = 0
    while j + n <= len(tokens):
        gram = tuple(tokens[j:j + n])
        i = first_seen.get(gram)
        if i is not None and times[j] - times[i] >= _MIN_REPEAT_GAP and len(set(gram)) >= 3:
            length = n
            while (j + length < len(tokens) and i + length < j
                   and tokens[i + length] == tokens[j + length]):
                length += 1
            runs.append((times[j], times[i], " ".join(tokens[j:j + length])))
            j += length
            continue
        first_seen.setdefault(gram, j)
        j += 1
    return runs


def find_resets(
    words: List[Tuple[str, float]],
    first_action: Optional[float] = None,
    cut_time: Optional[float] = None,
) -> List[ResetEvent]:
    """Analyse a whole-clip transcript for restarts.

    *words* is ``(word, start_seconds)`` in order.  *first_action* and
    *cut_time* (from the normal Action/Cut search) bound the performance.
    """
    tokens: List[str] = []
    times: List[float] = []
    for word, t in words:
        w = _norm(word)
        if w:
            tokens.append(w)
            times.append(float(t))
    if not tokens:
        return []

    action_times = [t for w, t in zip(tokens, times) if _is_action_word(w)]
    if first_action is None and action_times:
        first_action = action_times[0]
    start = first_action if first_action is not None else times[0] - 1.0
    end = cut_time if cut_time is not None else times[-1] + 1.0

    # 1. "Action" called again.
    later_actions: List[float] = []
    for t in action_times:
        if t < start + _ACTION_GAP or t > end - 1.0:
            continue
        if not later_actions or t - later_actions[-1] > 3.0:
            later_actions.append(t)

    # 2. Dialogue repeating, within the performance and ignoring set calls.
    perf = [(w, t) for w, t in zip(tokens, times)
            if start < t < end and not _is_action_word(w) and not _is_cut_word(w)]
    runs = _repeated_runs([w for w, _ in perf], [t for _, t in perf])
    # A replayed scene produces many repeated runs in order; each time the
    # original position jumps backwards, the scene has been restarted again.
    restarts: List[Tuple[float, float, str]] = []
    last_original = None
    for repeat_t, original_t, phrase in runs:
        if last_original is None or original_t <= last_original:
            restarts.append((repeat_t, original_t, phrase))
        last_original = original_t

    events: List[ResetEvent] = [ResetEvent(time=t, kind="action") for t in later_actions]
    for repeat_t, original_t, phrase in restarts:
        detail = f"“{phrase[:60]}” first heard at {original_t:.1f}s"
        near = [e for e in events if e.kind == "action" and repeat_t - 30.0 <= e.time <= repeat_t]
        if near:
            near[-1].detail = near[-1].detail or f"dialogue repeats: {detail}"
        else:
            events.append(ResetEvent(time=repeat_t, kind="dialogue", detail=detail))
    events.sort(key=lambda e: e.time)

    # 3. Spoken reset cues: attach to the restart they precede.
    strong = [(t, p) for t, p in _find_cues(tokens, times, _STRONG_CUES) if start < t < end]
    weak = [(t, p) for t, p in _find_cues(tokens, times, _WEAK_CUES) if start < t < end]
    used: set = set()
    previous = start
    for event in events:
        strong_before = [(t, p) for t, p in strong
                         if previous < t < event.time and event.time - t <= _MAX_CUE_TO_RESTART]
        weak_before = [(t, p) for t, p in weak
                       if previous < t < event.time and event.time - t <= _MAX_WEAK_CUE_TO_RESTART]
        before = strong_before + weak_before
        # Whatever was said last before the restart: with no call heard, the
        # dead time is taken to start when that stops.
        earlier = [t for t in times if previous < t < event.time - 0.05]
        if earlier:
            event.pause_start = earlier[-1] + _WORD_LENGTH
        if before:
            # The first unambiguous call starts the dead time.  An ambiguous
            # phrase may be dialogue, so only the one nearest the restart counts.
            cue_t, phrase = min(strong_before) if strong_before else max(weak_before)
            event.cue_time = cue_t
            event.cue_strong = any(t == cue_t for t, _ in strong)
            event.detail = (event.detail + "; " if event.detail else "") + f"“{phrase}” called at {cue_t:.1f}s"
            used.update(t for t, _ in before)
        previous = event.time
    for cue_t, phrase in strong:
        if cue_t not in used and all(abs(cue_t - e.time) > 3.0 for e in events):
            events.append(ResetEvent(time=cue_t, kind="cue", detail=f"“{phrase}”"))
            used.add(cue_t)

    events.sort(key=lambda e: e.time)
    return events


def detect_resets(
    video_path: Path,
    model_name: str = "base",
    on_log: Optional[Callable[[str], None]] = None,
    first_action: Optional[float] = None,
    cut_time: Optional[float] = None,
) -> Tuple[List[ResetEvent], Optional[float]]:
    """Transcribe the whole clip and look for restarts within the take.

    Returns ``(events, first_action)``.  The returned *first_action* is the
    one passed in unless the whole-clip transcript heard "Action" called
    clearly earlier — the windowed search starts at the slate, so it misses
    an "Action" that precedes a misplaced or missing slate.
    """
    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    if not is_whisper_available():
        return [], first_action
    duration = _get_video_duration(video_path)
    if duration <= 20.0:
        return [], first_action  # too short to hold two passes at a scene
    if duration > MAX_RESET_SCAN_SECONDS:
        log(f"[RESET] Skipped: clip is {duration / 60:.0f} min, over the "
            f"{MAX_RESET_SCAN_SECONDS // 60} min limit for whole-clip transcription")
        return [], first_action

    wav = _extract_audio_segment(video_path, 0.0, duration)
    if not wav:
        return [], first_action
    wav_use = _preprocess_audio_for_speech(wav)
    try:
        transcript = _get_model(model_name, on_log).transcribe(
            str(wav_use),
            word_timestamps=True,
            language="en",
            fp16=False,
            initial_prompt=_PROMPT,
            temperature=0.0,
            # Without this Whisper can loop the same sentence through silence,
            # which would look exactly like repeated dialogue.
            condition_on_previous_text=False,
        )
    except Exception as e:
        log(f"[RESET] Transcription error: {e}")
        return [], first_action
    finally:
        wav.unlink(missing_ok=True)
        if wav_use != wav:
            wav_use.unlink(missing_ok=True)

    words: List[Tuple[str, float]] = []
    for seg in transcript.get("segments", []):
        for info in seg.get("words") or []:
            words.append((info.get("word") or "", float(info.get("start", seg.get("start", 0.0)))))

    heard = [t for w, t in words if _is_action_word(_norm(w))]
    if heard and (first_action is None or heard[0] < first_action - 3.0):
        if first_action is not None:
            log(f"[RESET] \"Action\" was first called at {heard[0]:.1f}s, "
                f"before the {first_action:.1f}s found after the slate; using {heard[0]:.1f}s")
        first_action = heard[0]

    events = find_resets(words, first_action=first_action, cut_time=cut_time)
    for event in events:
        log(f"[RESET] {event.label} at {event.time:.1f}s" + (f" — {event.detail}" if event.detail else ""))
    if not events:
        log("[RESET] No reset found")
    return events, first_action
