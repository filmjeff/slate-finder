"""
Slate/clap detection from video or audio.
Uses audio onset detection (clap transients) - the slate is visible when the clapper closes.
"""

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import librosa
import numpy as np


def _resolve_ffmpeg() -> str:
    """Resolve ffmpeg path once at startup. Supports FFMPEG_PATH env override."""
    path = os.environ.get("FFMPEG_PATH")
    if path and os.path.isfile(path):
        return path
    path = shutil.which("ffmpeg")
    if path:
        return path
    for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if os.path.isfile(p):
            return p
    raise RuntimeError(
        "ffmpeg not found. Install via Homebrew: brew install ffmpeg, "
        "or set FFMPEG_PATH to the absolute path."
    )


def _get_ffmpeg() -> str:
    """Return resolved ffmpeg path, validating once at first use."""
    if not hasattr(_get_ffmpeg, "_path"):
        path = _resolve_ffmpeg()
        subprocess.run(
            [path, "-version"],
            capture_output=True,
            check=True,
            timeout=5,
        )
        _get_ffmpeg._path = path
    return _get_ffmpeg._path


def extract_audio_from_video(
    video_path: Path,
    sample_rate: int = 22050,
    *,
    duration: Optional[float] = None,
) -> tuple[np.ndarray, int]:
    """Extract audio from video using ffmpeg.

    When *duration* is set, only the first *duration* seconds are read —
    dramatically faster for long clips where only the head is needed.
    """
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)

    try:
        cmd = [_get_ffmpeg(), "-y", "-err_detect", "ignore_err"]
        if duration is not None:
            cmd += ["-t", str(duration)]
        cmd += [
            "-i", str(video_path),
            "-vn",
            "-acodec", "pcm_s16le",
            "-ar", str(sample_rate),
            "-ac", "1",
            str(wav_path),
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=300)
        y, sr = librosa.load(str(wav_path), sr=sample_rate, mono=True)
        return y, sr
    finally:
        wav_path.unlink(missing_ok=True)


def _find_strongest_onset(
    y: np.ndarray,
    sr: int,
    hop_length: int = 512,
    threshold_std: float = 3.0,
) -> Optional[float]:
    """Find the single strongest onset in an audio segment.

    Returns the timestamp (seconds) of the peak onset, or None if nothing
    exceeds *threshold_std* standard deviations above the mean.
    """
    if len(y) < hop_length:
        return None

    o_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop_length)
    if len(o_env) == 0:
        return None

    mean = np.mean(o_env)
    std = np.std(o_env)
    if std == 0:
        return None

    threshold = mean + threshold_std * std
    peak_frame = int(np.argmax(o_env))
    if o_env[peak_frame] < threshold:
        return None

    peak_time = librosa.frames_to_time(peak_frame, sr=sr, hop_length=hop_length)
    return float(peak_time)


def detect_slates(
    y: np.ndarray,
    sr: int,
    head_seconds: float = 15.0,
    tail_seconds: float = 10.0,
    threshold_std: float = 3.0,
    hop_length: int = 512,
) -> list[float]:
    """Detect head and tail slate claps in an audio track.

    Only examines the first *head_seconds* and last *tail_seconds* of the
    recording.  In each window it looks for the single strongest transient
    that significantly exceeds the local noise floor.

    Returns 0, 1, or 2 timestamps (seconds, file-time).
    """
    total_dur = len(y) / sr
    results: list[float] = []

    head_samples = int(min(head_seconds, total_dur) * sr)
    if head_samples > 0:
        t = _find_strongest_onset(y[:head_samples], sr, hop_length, threshold_std)
        if t is not None:
            results.append(t)

    if tail_seconds > 0 and total_dur > head_seconds + tail_seconds:
        tail_samples = int(tail_seconds * sr)
        tail_audio = y[-tail_samples:]
        t = _find_strongest_onset(tail_audio, sr, hop_length, threshold_std)
        if t is not None:
            tail_offset = total_dur - tail_seconds
            results.append(tail_offset + t)

    return results


def _extract_frames(
    video_path: Path,
    start: float,
    duration: float,
    fps: float = 8.0,
    width: int = 160,
    height: int = 90,
) -> np.ndarray:
    """Extract low-res grayscale frames from a video region via ffmpeg pipe."""
    cmd = [
        _get_ffmpeg(),
        "-ss", str(start),
        "-t", str(duration),
        "-i", str(video_path),
        "-vf", f"fps={fps},scale={width}:{height}",
        "-f", "rawvideo",
        "-pix_fmt", "gray",
        "-v", "quiet",
        "pipe:1",
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=120)
    frame_size = width * height
    raw = result.stdout
    n_frames = len(raw) // frame_size
    if n_frames < 2:
        return np.array([])
    return np.frombuffer(raw[: n_frames * frame_size], dtype=np.uint8).reshape(
        n_frames, height, width
    )


def _find_visual_clap(
    frames: np.ndarray,
    fps: float,
    threshold_std: float = 3.0,
    grid: tuple = (4, 6),
) -> Optional[float]:
    """Find the single largest localised frame-to-frame change.

    Divides each frame into a *grid* of blocks and scores each frame
    transition by the **maximum block-average difference**.  This lets a
    small clapperboard in a wide shot still produce a strong signal even
    though most of the frame is static.

    Returns the timestamp (seconds, relative to the first frame) or None.
    """
    if len(frames) < 2:
        return None

    n, h, w = frames.shape
    gh, gw = grid
    # Trim frame dimensions to be evenly divisible by the grid
    bh, bw = h // gh, w // gw
    trimmed = frames[:, : gh * bh, : gw * bw]

    # Reshape into grid blocks: (n, gh, bh, gw, bw)
    blocked = trimmed.reshape(n, gh, bh, gw, bw)

    # Frame-to-frame abs difference per block, then mean within each block
    block_diffs = np.abs(
        blocked[1:].astype(np.float32) - blocked[:-1].astype(np.float32)
    )
    # -> (n-1, gh, gw)  mean pixel diff per block per frame transition
    block_means = block_diffs.mean(axis=(2, 4))

    # Score each frame transition by its hottest block
    diffs = block_means.max(axis=(1, 2))  # (n-1,)

    mean_d = np.mean(diffs)
    std_d = np.std(diffs)
    if std_d == 0:
        return None

    peak_idx = int(np.argmax(diffs))
    if diffs[peak_idx] < mean_d + threshold_std * std_d:
        return None

    return (peak_idx + 1) / fps


def detect_slates_visual(
    video_path: Path,
    head_seconds: float = 15.0,
    tail_seconds: float = 0.0,
    threshold_std: float = 3.0,
    analysis_fps: float = 8.0,
) -> list[float]:
    """Detect slate claps using video frame-differencing.

    Extracts low-res grayscale frames from the head (and optionally tail) of
    the clip and looks for the single largest sudden visual change — the
    moment the clapperboard sticks close.

    Returns 0-2 timestamps (seconds, file-time).
    """
    results: list[float] = []

    head_frames = _extract_frames(
        video_path, start=0, duration=head_seconds, fps=analysis_fps
    )
    if len(head_frames) >= 2:
        t = _find_visual_clap(head_frames, analysis_fps, threshold_std)
        if t is not None:
            results.append(t)

    if tail_seconds > 0:
        # Use ffmpeg's -sseof to seek from the end without knowing duration
        cmd = [
            _get_ffmpeg(),
            "-sseof", str(-tail_seconds),
            "-i", str(video_path),
            "-vf", f"fps={analysis_fps},scale=160:90",
            "-f", "rawvideo",
            "-pix_fmt", "gray",
            "-v", "quiet",
            "pipe:1",
        ]
        result = subprocess.run(cmd, capture_output=True, timeout=120)
        frame_size = 160 * 90
        raw = result.stdout
        n = len(raw) // frame_size
        if n >= 2:
            tail_frames = np.frombuffer(
                raw[: n * frame_size], dtype=np.uint8
            ).reshape(n, 90, 160)
            t = _find_visual_clap(tail_frames, analysis_fps, threshold_std)
            if t is not None:
                # Approximate: tail region starts at (total_dur - tail_seconds)
                # We have n frames at analysis_fps, so tail duration ≈ n/fps
                actual_tail_dur = n / analysis_fps
                tail_offset_approx = actual_tail_dur - (n / analysis_fps)
                # The offset within the file is unknown without duration,
                # but we know the frame is t seconds into a tail_seconds window.
                # Use ffprobe to get duration for accurate offset.
                dur = _get_video_duration(video_path)
                if dur is not None:
                    results.append(dur - actual_tail_dur + t)

    return results


def _get_video_duration(video_path: Path) -> Optional[float]:
    """Get video duration in seconds using ffprobe."""
    ffmpeg = _get_ffmpeg()
    ffprobe = ffmpeg.replace("ffmpeg", "ffprobe")
    if not os.path.isfile(ffprobe):
        return None
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-show_entries", "format=duration",
        "-of", "csv=p=0",
        str(video_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=10, text=True)
        return float(result.stdout.strip())
    except (ValueError, subprocess.TimeoutExpired):
        return None


def _merge_detections(times: list[float], tolerance: float = 1.5) -> list[float]:
    """Deduplicate detections that are within *tolerance* seconds of each other."""
    if not times:
        return []
    times = sorted(times)
    merged = [times[0]]
    for t in times[1:]:
        if t - merged[-1] > tolerance:
            merged.append(t)
    return merged


def _drop_tail_if_head_present(
    times: list[float],
    duration: float,
    head_seconds: float,
    tail_seconds: float,
) -> list[float]:
    """If any detection is in the head window, drop detections in the tail window (avoids false positives at end)."""
    if not times or tail_seconds <= 0 or duration <= 0:
        return times
    head_cut = head_seconds
    tail_start = duration - tail_seconds
    if tail_start <= head_cut:
        return times
    has_head = any(t < head_cut for t in times)
    if not has_head:
        return times
    return [t for t in times if t <= tail_start]


def detect_slates_from_video(
    video_path: Path,
    sample_rate: int = 22050,
    head_seconds: float = 15.0,
    tail_seconds: float = 0.0,
    threshold_std: float = 3.0,
    method: str = "both",
    **_kwargs,
) -> list[float]:
    """Detect slate claps from a video file.

    *method*: ``"audio"`` (clap sound), ``"visual"`` (frame differencing),
    or ``"both"`` (run both and merge, best accuracy).
    """
    results: list[float] = []

    if method in ("audio", "both"):
        extract_dur = head_seconds + 2.0 if tail_seconds <= 0 else None
        try:
            y, sr = extract_audio_from_video(
                video_path, sample_rate, duration=extract_dur,
            )
            results.extend(detect_slates(
                y, sr,
                head_seconds=head_seconds,
                tail_seconds=tail_seconds,
                threshold_std=threshold_std,
            ))
        except subprocess.CalledProcessError as e:
            if e.returncode != 234:
                raise

    if method in ("visual", "both"):
        results.extend(detect_slates_visual(
            video_path,
            head_seconds=head_seconds,
            tail_seconds=tail_seconds,
            threshold_std=threshold_std,
        ))

    merged = _merge_detections(results)
    # If we found a slate at the head, ignore tail detections (often false positives)
    if tail_seconds > 0:
        dur = _get_video_duration(video_path)
        if dur is not None:
            merged = _drop_tail_if_head_present(
                merged, dur, head_seconds, tail_seconds
            )
    return merged


def _audio_transient_candidates(
    y: np.ndarray,
    sr: int,
    threshold_std: float = 3.0,
    hop_length: int = 512,
    max_candidates: int = 8,
    min_gap: float = 1.0,
) -> list[tuple[float, float]]:
    """Find the strongest sharp transients anywhere in an audio track.

    Returns up to *max_candidates* ``(time_sec, strength)`` pairs, strongest
    first, at least *min_gap* seconds apart.  *strength* is the number of
    standard deviations the onset sits above the whole-clip mean.
    """
    if len(y) < hop_length * 4:
        return []
    o_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop_length)
    if len(o_env) == 0:
        return []
    std = float(np.std(o_env))
    if std == 0:
        return []
    z = (o_env - float(np.mean(o_env))) / std

    picked: list[tuple[float, float]] = []
    for frame in np.argsort(z)[::-1]:
        if z[frame] < threshold_std or len(picked) >= max_candidates:
            break
        t = float(librosa.frames_to_time(int(frame), sr=sr, hop_length=hop_length))
        if all(abs(t - other) >= min_gap for other, _ in picked):
            picked.append((t, float(z[frame])))
    return picked


def _visual_change_near(video_path: Path, t: float, fps: float = 12.0, half_window: float = 1.0) -> bool:
    """True if the picture changes abruptly within ~0.35 s of *t* (sticks closing)."""
    start = max(0.0, t - half_window)
    try:
        frames = _extract_frames(video_path, start=start, duration=2 * half_window, fps=fps)
    except Exception:
        return False
    if len(frames) < 4:
        return False
    # Short window, so a lower bar than the whole-head search uses.
    hit = _find_visual_clap(frames, fps, threshold_std=2.0)
    return hit is not None and abs((start + hit) - t) <= 0.35


def auto_search_zones(duration: float) -> tuple[float, float]:
    """Head and tail zone lengths (seconds) where a slate is expected.

    The head zone grows with the clip (long takes often have a long roll-up)
    but is never less than 30 s or more than 2 minutes.
    """
    head = min(max(30.0, 0.25 * duration), 120.0)
    tail = min(20.0, 0.15 * duration)
    return head, tail


def detect_slate_auto(
    video_path: Path,
    sample_rate: int = 22050,
    threshold_std: float = 3.0,
    method: str = "both",
) -> list[float]:
    """Find the slate clap without being told where to look.

    Scans the whole clip's audio for sharp transients, then ranks them by
    loudness, by where they fall (a clap near the head is most likely, near
    the tail next, mid-take least) and — for ``method="both"`` — by whether
    the picture changes abruptly at the same instant.  Returns the single
    best candidate, or an empty list.
    """
    ranked = _ranked_candidates(video_path, sample_rate, threshold_std, method)
    return ranked[:1]


def _ranked_candidates(
    video_path: Path,
    sample_rate: int = 22050,
    threshold_std: float = 3.0,
    method: str = "both",
) -> list[float]:
    """Every plausible clap in the clip, most likely first."""
    duration = _get_video_duration(video_path) or 0.0

    if method == "visual":
        head, tail = auto_search_zones(duration) if duration > 0 else (30.0, 0.0)
        found = detect_slates_visual(
            video_path, head_seconds=head, tail_seconds=tail, threshold_std=threshold_std,
        )
        return found

    try:
        y, sr = extract_audio_from_video(video_path, sample_rate)
    except subprocess.CalledProcessError as e:
        if e.returncode != 234:
            raise
        return []
    if duration <= 0:
        duration = len(y) / sr
    head, tail = auto_search_zones(duration)

    scored: list[tuple[float, float]] = []
    for t, strength in _audio_transient_candidates(y, sr, threshold_std):
        if t <= head:
            weight = 1.0
        elif t >= duration - tail:
            weight = 0.7
        else:
            weight = 0.35
        scored.append((strength * weight, t))
    scored.sort(reverse=True)

    if method == "both":
        # Only the leading few are worth an ffmpeg call each.
        checked = []
        for score, t in scored[:4]:
            if _visual_change_near(video_path, t):
                score *= 1.6
            checked.append((score, t))
        scored = sorted(checked + scored[4:], reverse=True)

    return [t for _, t in scored]


@dataclass
class SlateFind:
    """Where the slate is, and whether it was actually seen there."""
    time: float
    seen: bool = False                      # a slate was recognised in the picture
    checked: bool = False                   # the picture was looked at at all
    frame_times: list = field(default_factory=list)   # frames showing it, clearest first


# Frames looked at around a clap, in seconds from it.  The board is usually
# in shot just before the sticks close and for a moment after.
_LOOK_OFFSETS = (0.0, 0.15, -0.4, -1.0, -2.0)
_MAX_CLAPS_CHECKED = 6


def find_slate_auto(
    video_path: Path,
    sample_rate: int = 22050,
    threshold_std: float = 3.0,
    method: str = "both",
    see: Optional[Callable[[Path, float], float]] = None,
    visible_score: float = 2.0,
) -> Optional[SlateFind]:
    """Find the slate, and confirm it by looking at the picture.

    A loud, sharp sound is only a candidate: doors, props and dropped
    equipment make the same noise.  *see(video_path, time)* scores how
    clearly a slate shows in the frame at that time; candidates are tried
    most likely first and the first one with a slate in shot wins.

    With no *see* (nothing on this machine can read a frame) the most likely
    clap is returned unchecked.  If the picture was checked and no candidate
    showed a slate, the most likely clap is still returned, with
    ``seen=False``, so the caller can say so.
    """
    times = _ranked_candidates(video_path, sample_rate, threshold_std, method)
    # Clips are often cut right at the clap, so look at the very start even
    # when nothing was heard there.
    if not any(t < 1.0 for t in times):
        times.insert(min(1, len(times)), 0.0)
    if not times:
        return None
    if see is None:
        return SlateFind(time=times[0])

    duration = _get_video_duration(video_path) or 0.0
    looked: set = set()
    for t in times[:_MAX_CLAPS_CHECKED]:
        hits: list = []
        for offset in _LOOK_OFFSETS:
            # A clap in the first moments of the file: look at the first frame too.
            at = round(max(0.0, t + offset), 2)
            if (duration and at > duration - 0.05) or at in looked:
                continue
            looked.add(at)
            try:
                score = see(video_path, at)
            except Exception:
                continue
            if score >= visible_score:
                hits.append((score, at))
        if hits:
            hits.sort(reverse=True)
            return SlateFind(time=t, seen=True, checked=True, frame_times=[at for _, at in hits])
    return SlateFind(time=times[0], seen=False, checked=True)


def detect_slates_from_audio(audio_path: Path, **kwargs) -> list[float]:
    """Detect slate claps from an audio file."""
    y, sr = librosa.load(str(audio_path), sr=None, mono=True)
    return detect_slates(y, sr, **kwargs)
