"""
Detect "Action" and "Cut" in video audio using OpenAI Whisper.

Extracts audio, runs local speech-to-text with word-level timestamps,
and returns the timestamps of the first "Action" and last "Cut" found
within configurable head/tail windows.
"""

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

_whisper_available: Optional[bool] = None


def is_whisper_available() -> bool:
    """Check if openai-whisper is importable."""
    global _whisper_available
    if _whisper_available is None:
        try:
            import whisper  # noqa: F401
            _whisper_available = True
        except ImportError:
            _whisper_available = False
    return _whisper_available


@dataclass
class ActionCutResult:
    """Timestamps for Action and Cut detected in a clip's audio."""
    action_time: Optional[float] = None
    cut_time: Optional[float] = None

    @property
    def has_action(self) -> bool:
        return self.action_time is not None

    @property
    def has_cut(self) -> bool:
        return self.cut_time is not None


# Prime Whisper for film set vocabulary so "Action" and "Cut" are recognized more reliably
_WHISPER_INITIAL_PROMPT = "Action. Cut. Scene. Take. Slate. Director. Camera. Sound. Roll."

# Match "action", "action!", "actions"; accept "axion" as common mishear; reject "actually"
def _is_action_word(w: str) -> bool:
    w = w.strip().lower().rstrip(".,!?;:")
    if w == "actually":
        return False
    return w == "action" or w.startswith("action") or w == "axion"

def _is_cut_word(w: str) -> bool:
    w = w.strip().lower().rstrip(".,!?;:")
    return w == "cut" or (w.startswith("cut") and len(w) <= 5)

# Lifts quiet speech towards the level of the loud speech (see _hear_quiet).
_LEVEL_FILTER = "highpass=f=100,compand=attacks=0.02:decays=0.3:points=-80/-80|-50/-20|-20/-8|0/-3"

_model_cache = {}


_MODEL_LABELS = {"tiny": "Tiny", "base": "Base", "small": "Small"}


def _model_file(model_name: str, on_log: Optional[Callable[[str], None]] = None) -> str:
    """Where the model's weights are on this Mac, downloading them if need be.

    The app carries the Base model (SLATE_FINDER_MODELS points at it), so the
    default setup never goes online.  Any other model is downloaded once to
    ~/.cache/whisper, with progress reported in the log.
    """
    import hashlib
    import os
    import urllib.request
    import whisper

    url = whisper._MODELS.get(model_name)
    if not url:
        return model_name                      # not a stock model: let Whisper resolve it
    file_name = os.path.basename(url)
    bundled = os.environ.get("SLATE_FINDER_MODELS", "")
    cache = Path(os.path.expanduser("~/.cache/whisper"))
    for folder in ([Path(bundled)] if bundled else []) + [cache]:
        if (folder / file_name).is_file():
            return str(folder / file_name)

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    label = _MODEL_LABELS.get(model_name, model_name)
    cache.mkdir(parents=True, exist_ok=True)
    target, part = cache / file_name, cache / (file_name + ".part")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=30) as response, open(part, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            size = f"{total / 1e6:.0f} MB" if total else "size unknown"
            log(f"[SPEECH] Downloading the {label} speech model ({size}). This happens once; "
                f"it is kept on this Mac afterwards.")
            done, next_mark = 0, 10
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if total and done * 100 // total >= next_mark:
                    log(f"[SPEECH] Downloading the {label} speech model… {min(next_mark, 100)}%")
                    next_mark += 10
    except Exception as e:
        part.unlink(missing_ok=True)
        raise RuntimeError(
            f"Could not download the {label} speech model ({e}). Check the internet connection, "
            f"or choose the Base model, which is built in.") from e
    # The address of each model contains the checksum of its file.
    if digest.hexdigest() != url.split("/")[-2]:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"The {label} speech model did not download correctly. Please try again.")
    part.replace(target)
    log(f"[SPEECH] {label} speech model ready")
    return str(target)


def _get_model(model_name: str = "base", on_log: Optional[Callable[[str], None]] = None):
    """Load and cache a Whisper model."""
    if model_name not in _model_cache:
        import whisper
        _model_cache[model_name] = whisper.load_model(_model_file(model_name, on_log))
    return _model_cache[model_name]


def _extract_audio_segment(
    video_path: Path,
    start_sec: float,
    duration_sec: float,
    level: bool = False,
) -> Optional[Path]:
    """Extract a segment of audio as WAV for Whisper.

    With *level*, quiet passages are lifted towards the loud ones, so a word
    called from behind the camera is not lost under the dialogue.
    """
    from .slate_detector import _get_ffmpeg
    ffmpeg = _get_ffmpeg()

    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    out_path = Path(tmp.name)

    cmd = [
        ffmpeg,
        "-ss", str(max(0.0, start_sec)),
        "-t", str(duration_sec),
        "-i", str(video_path),
        "-vn",
        *(["-af", _LEVEL_FILTER] if level else []),
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        "-v", "quiet",
        "-y",
        str(out_path),
    ]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=60)
        if out_path.exists() and out_path.stat().st_size > 0:
            return out_path
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        pass

    out_path.unlink(missing_ok=True)
    return None


def _preprocess_audio_for_speech(wav_path: Path) -> Path:
    """Apply light cleanup to help Whisper: high-pass filter (remove rumble) + normalize.
    Returns path to a new WAV file; caller should unlink when done. On failure returns original path.
    """
    try:
        import numpy as np
        import soundfile as sf
    except ImportError:
        return wav_path

    try:
        y, sr = sf.read(str(wav_path), dtype="float32")
        if y.size == 0:
            return wav_path
        if y.ndim > 1:
            y = y.mean(axis=1)

        # High-pass filter at ~80 Hz to remove rumble, HVAC, camera noise (speech is above ~85 Hz)
        try:
            from scipy.signal import butter, filtfilt
            nyq = sr / 2.0
            high = 80.0 / nyq
            if high < 1.0:
                b, a = butter(2, high, btype="high")
                y = filtfilt(b, a, y)
        except ImportError:
            pass

        # Normalize so quiet "Action" and loud "Cut" are both clear
        peak = np.abs(y).max()
        if peak > 1e-6:
            y = y / peak * 0.95

        out = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        out.close()
        out_path = Path(out.name)
        sf.write(str(out_path), y, sr, subtype="PCM_16")
        return out_path
    except Exception:
        return wav_path


def _get_video_duration(video_path: Path) -> float:
    """Get video duration in seconds using ffprobe."""
    from .slate_detector import _get_ffmpeg
    ffprobe = _get_ffmpeg().replace("ffmpeg", "ffprobe")

    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        str(video_path),
    ]
    try:
        import json
        r = subprocess.run(cmd, capture_output=True, timeout=30)
        info = json.loads(r.stdout.decode("utf-8", errors="replace"))
        return float(info.get("format", {}).get("duration", 0))
    except Exception:
        return 0.0


def _find_action_in_transcript(transcript: dict, segment_start_offset: float = 0.0) -> Optional[float]:
    """Return timestamp of first 'Action' (word or in segment text)."""
    for seg in transcript.get("segments", []):
        words = seg.get("words") or []
        if words:
            for word_info in words:
                w = (word_info.get("word") or "").strip()
                if _is_action_word(w):
                    return segment_start_offset + float(word_info.get("start", seg.get("start", 0)))
        # Fallback: no word timestamps, check segment text
        text = (seg.get("text") or "").lower()
        if "action" in text:
            return segment_start_offset + float(seg.get("start", 0))
    return None


def _find_last_cut_in_transcript(transcript: dict, segment_start_offset: float = 0.0) -> Optional[float]:
    """Return timestamp of last 'Cut' (word or in segment text)."""
    last_cut: Optional[float] = None
    for seg in transcript.get("segments", []):
        words = seg.get("words") or []
        if words:
            for word_info in words:
                w = (word_info.get("word") or "").strip()
                if _is_cut_word(w):
                    last_cut = segment_start_offset + float(word_info.get("start", seg.get("start", 0)))
        else:
            text = (seg.get("text") or "").lower()
            if "cut" in text:
                last_cut = segment_start_offset + float(seg.get("start", 0))
    return last_cut


def _transcribe_segment(
    model, wav_path: Path, on_log: Optional[Callable[[str], None]] = None
) -> Optional[dict]:
    """Run Whisper on a WAV file. Returns transcript dict or None.
    Uses initial_prompt to bias toward film set terms (Action, Cut) for better accuracy.
    """
    try:
        return model.transcribe(
            str(wav_path),
            word_timestamps=True,
            language="en",
            fp16=False,
            initial_prompt=_WHISPER_INITIAL_PROMPT,
            temperature=0.0,
        )
    except Exception as e:
        if on_log:
            on_log(f"[SPEECH] Transcription error: {e}")
        return None


def _looks_looped(transcript: dict, is_word: Callable[[str], bool]) -> bool:
    """True when the word being looked for comes three or more times in a row.

    Whisper does this when it is given noise: it repeats a word from its
    prompt ("Action. Action. Action…"), so none of them can be trusted.
    """
    run = 0
    for seg in transcript.get("segments", []):
        for word_info in seg.get("words") or []:
            run = run + 1 if is_word(word_info.get("word") or "") else 0
            if run >= 3:
                return True
    return False


def _snap_to_sound(video_path: Path, t: float) -> Optional[float]:
    """Where the sound nearest after *t* actually starts, or None if it is silent there.

    Whisper places a word that follows a silence too early, sometimes by more
    than a second, and can invent one where there is nothing at all.
    """
    try:
        import numpy as np
        import soundfile as sf
    except ImportError:
        return t
    start = max(0.0, t - 3.0)
    wav = _extract_audio_segment(video_path, start, 7.0)
    if not wav:
        return t
    try:
        y, sr = sf.read(str(wav), dtype="float32")
    except Exception:
        return t
    finally:
        wav.unlink(missing_ok=True)
    if y.ndim > 1:
        y = y.mean(axis=1)
    hop = max(1, sr // 20)          # 50 ms
    if len(y) < hop * 4:
        return t
    rms = np.array([np.sqrt(np.mean(y[i:i + hop] ** 2)) for i in range(0, len(y) - hop + 1, hop)])
    floor = max(float(np.percentile(rms, 20)), 1e-6)
    first = max(0, int((t - 0.3 - start) * 20))
    last = min(len(rms), int((t + 2.5 - start) * 20) + 1)
    for i in range(first, last):
        if rms[i] >= floor * 3.2:   # 10 dB above the quiet around it
            return max(t - 0.3, start + i / 20.0)
    return None


def _hear_quiet(
    model, video_path: Path, start: float, dur: float,
    find: Callable[[dict, float], Optional[float]],
    is_word: Callable[[str], bool],
    on_log: Optional[Callable[[str], None]] = None,
) -> Optional[float]:
    """Listen to a stretch again with the levels evened out.

    "Action" and "Cut" are often called from well off the microphone and sit
    far below the dialogue.  Evening the levels lets Whisper hear them, but
    also makes it more willing to invent words in silence, so a result is
    only kept when the word is not looping and there is real sound there.
    """
    wav = _extract_audio_segment(video_path, start, dur, level=True)
    if not wav:
        return None
    try:
        transcript = _transcribe_segment(model, wav, on_log)
    finally:
        wav.unlink(missing_ok=True)
    if not transcript or _looks_looped(transcript, is_word):
        return None
    t = find(transcript, start)
    if t is None:
        return None
    return _snap_to_sound(video_path, t)


def detect_action_cut(
    video_path: Path,
    head_seconds: float = 30.0,
    tail_seconds: float = 15.0,
    model_name: str = "base",
    on_log: Optional[Callable[[str], None]] = None,
    action_after_slate: Optional[float] = None,
    action_window: float = 15.0,
    head_cap: float = 12.0,
    tail_cap_max: float = 15.0,
    tail_slate_aware: bool = False,
) -> ActionCutResult:
    """Detect "Action" and "Cut" spoken words in video audio.

    Action: when *action_after_slate* is set, we search 15 seconds starting at
    that time; otherwise we search the first head_seconds. Cut: we only search
    the end of the clip (last *tail_seconds*). Returns timestamps in file-time.

    *action_window*, *head_cap* and *tail_cap_max* bound how much audio is
    transcribed after the slate, at the head, and at the tail.  With
    *tail_slate_aware*, a slate in the last quarter of the clip is treated as
    a tail slate: "Action" is looked for at the head and "Cut" in the seconds
    leading up to the slate instead of after it.
    """
    if not is_whisper_available():
        return ActionCutResult()

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    duration = _get_video_duration(video_path)
    if duration <= 0:
        log("[SPEECH] Could not determine video duration")
        return ActionCutResult()

    result = ActionCutResult()
    model = _get_model(model_name, on_log)

    tail_cap = min(tail_seconds, tail_cap_max)
    tail_slate = (
        tail_slate_aware
        and action_after_slate is not None
        and duration > 35.0
        and action_after_slate > 0.75 * duration
    )
    # Short clips: one transcript for whole clip (faster than head + tail)
    if duration <= 35.0 and duration > 2:
        wav = _extract_audio_segment(video_path, 0.0, duration)
        if wav:
            wav_use = _preprocess_audio_for_speech(wav)
            try:
                transcript = _transcribe_segment(model, wav_use, on_log)
                if transcript:
                    result.action_time = _find_action_in_transcript(transcript, 0.0)
                    if result.action_time is not None:
                        log(f"[SPEECH] \"Action\" at {result.action_time:.2f}s")
                    last_cut = _find_last_cut_in_transcript(transcript, 0.0)
                    if last_cut is not None:
                        result.cut_time = last_cut
                        log(f"[SPEECH] \"Cut\" at {result.cut_time:.2f}s")
            finally:
                wav.unlink(missing_ok=True)
                if wav_use != wav:
                    wav_use.unlink(missing_ok=True)
    else:
        # --- Action: 15 seconds starting at slate time ---
        if action_after_slate is not None and action_after_slate >= 0 and not tail_slate:
            action_start = max(0.0, action_after_slate)
            action_dur = min(action_window, head_seconds, duration - action_start)
            if action_dur > 0.5:
                head_wav = _extract_audio_segment(video_path, action_start, action_dur)
                if head_wav:
                    head_use = _preprocess_audio_for_speech(head_wav)
                    try:
                        transcript = _transcribe_segment(model, head_use, on_log)
                        if transcript:
                            t = _find_action_in_transcript(transcript, action_start)
                            if t is not None:
                                result.action_time = t
                                log(f"[SPEECH] \"Action\" at {result.action_time:.2f}s")
                    finally:
                        head_wav.unlink(missing_ok=True)
                        if head_use != head_wav:
                            head_use.unlink(missing_ok=True)
        if not result.has_action:
            head_dur = min(min(head_seconds, head_cap), duration)
            head_wav = _extract_audio_segment(video_path, 0.0, head_dur)
            if head_wav:
                head_use = _preprocess_audio_for_speech(head_wav)
                try:
                    transcript = _transcribe_segment(model, head_use, on_log)
                    if transcript:
                        t = _find_action_in_transcript(transcript, 0.0)
                        if t is not None:
                            result.action_time = t
                            log(f"[SPEECH] \"Action\" at {result.action_time:.2f}s")
                finally:
                    head_wav.unlink(missing_ok=True)
                    if head_use != head_wav:
                        head_use.unlink(missing_ok=True)

        if tail_cap > 0 and duration > 2:
            # With a tail slate, "Cut" is called before the sticks, not after.
            tail_end = action_after_slate if tail_slate else duration
            tail_start = max(0.0, tail_end - tail_cap)
            tail_dur = tail_end - tail_start
            tail_wav = _extract_audio_segment(video_path, tail_start, tail_dur)
            if tail_wav:
                tail_use = _preprocess_audio_for_speech(tail_wav)
                try:
                    transcript = _transcribe_segment(model, tail_use, on_log)
                    if transcript:
                        last_cut = _find_last_cut_in_transcript(transcript, tail_start)
                        if last_cut is not None:
                            result.cut_time = last_cut
                            log(f"[SPEECH] \"Cut\" at {result.cut_time:.2f}s")
                finally:
                    tail_wav.unlink(missing_ok=True)
                    if tail_use != tail_wav:
                        tail_use.unlink(missing_ok=True)

    # Second listen, levels evened out, for whichever word was not heard.
    short = 2 < duration <= 35.0
    if not result.has_action:
        if short:
            a_start, a_dur = 0.0, duration
        elif action_after_slate is not None and action_after_slate >= 0 and not tail_slate:
            a_start = max(0.0, action_after_slate)
            a_dur = min(action_window, head_seconds, duration - a_start)
        else:
            a_start, a_dur = 0.0, min(head_seconds, head_cap, duration)
        if a_dur > 0.5:
            t = _hear_quiet(model, video_path, a_start, a_dur, _find_action_in_transcript, _is_action_word, on_log)
            if t is not None:
                result.action_time = t
                log(f"[SPEECH] \"Action\" at {t:.2f}s (called quietly)")
    if not result.has_cut and tail_cap > 0 and duration > 2:
        if short:
            c_start, c_end = 0.0, duration
        else:
            c_end = action_after_slate if tail_slate else duration
            c_start = max(0.0, c_end - tail_cap)
        if c_end - c_start > 0.5:
            t = _hear_quiet(model, video_path, c_start, c_end - c_start, _find_last_cut_in_transcript, _is_cut_word, on_log)
            if t is not None and (result.action_time is None or t > result.action_time):
                result.cut_time = t
                log(f"[SPEECH] \"Cut\" at {t:.2f}s (called quietly)")

    if not result.has_action and not result.has_cut:
        log("[SPEECH] No \"Action\" or \"Cut\" heard; nothing rejected on this clip")
    elif not result.has_action:
        log("[SPEECH] No \"Action\" heard; the start of the clip is left as it is")
    elif not result.has_cut:
        log("[SPEECH] No \"Cut\" heard; the end of the clip is left as it is")

    return result
