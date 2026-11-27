"""
FCPXML parsing and manipulation for in-place marker injection.
Preserves full document structure - no duplicate clips.
"""

import re
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Set

from lxml import etree


@dataclass
class MediaAsset:
    """Video asset from FCPXML resources."""
    id: str
    name: str
    src: str
    file_path: Optional[Path] = None
    has_video: bool = False
    has_audio: bool = False
    start: float = 0.0  # source start offset
    duration: float = 0.0


@dataclass
class ClipRef:
    """Reference to a clip element that uses an asset - for marker injection."""
    elem: etree._Element
    asset_id: str
    start: float  # source in-point (seconds)
    duration: float  # clip duration (seconds)
    timescale: int = 90000  # for marker output


def parse_rational(rational: str) -> float:
    """Parse FCPXML rational like '102810/24s' or '180000/90000s' -> seconds."""
    if not rational or rational == "0s":
        return 0.0
    rational = rational.strip().rstrip("s")
    if "/" in rational:
        num, denom = rational.split("/")
        return float(num) / float(denom)
    return float(rational)


def format_rational(seconds: float, timescale: int = 90000) -> str:
    """Format seconds as FCPXML rational e.g. '180000/90000s'."""
    num = int(round(seconds * timescale))
    return f"{num}/{timescale}s"


def get_fcpxml_version(tree: etree._ElementTree) -> tuple:
    """Parse the FCPXML version from the root element. Returns (major, minor) tuple."""
    root = tree.getroot()
    tag = _local_tag(root) if hasattr(root, 'tag') else ""
    ver_str = root.get("version", "1.0")
    parts = ver_str.split(".")
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return (1, 0)


def _local_tag(elem: etree._Element) -> str:
    """Get local tag name (strip XML namespace)."""
    tag = elem.tag
    return tag.split("}")[-1] if isinstance(tag, str) and "}" in tag else (tag or "")


def _elem_namespace(elem: etree._Element) -> Optional[str]:
    """Return the namespace URI of the element, or None if no namespace."""
    tag = elem.tag
    if isinstance(tag, str) and tag.startswith("{") and "}" in tag:
        return tag[1 : tag.index("}")]
    return None


def _find_child_by_local_tag(parent: etree._Element, local_name: str) -> Optional[etree._Element]:
    """Find a direct child element by local tag name (ignores namespace)."""
    for child in parent:
        if _local_tag(child) == local_name:
            return child
    return None


def _make_element(parent: etree._Element, local_name: str) -> etree._Element:
    """Create a child element with the same namespace as parent (if any)."""
    ns = _elem_namespace(parent)
    tag = f"{{{ns}}}{local_name}" if ns else local_name
    return etree.SubElement(parent, tag)


def _get_media_path(src: str) -> Optional[Path]:
    """Convert file:// URL to local path."""
    if not src or not src.startswith("file://"):
        return None
    path = urllib.parse.unquote(src[7:])
    return Path(path)


def _find_asset_start_duration(asset_elem: etree._Element) -> tuple[float, float]:
    """Extract start and duration from asset element."""
    start = 0.0
    duration = 0.0
    if asset_elem.get("start"):
        start = parse_rational(asset_elem.get("start"))
    if asset_elem.get("duration"):
        duration = parse_rational(asset_elem.get("duration"))
    return start, duration


def extract_video_assets(tree: etree._ElementTree) -> dict[str, MediaAsset]:
    """Extract all video assets from resources."""
    assets = {}
    VIDEO_EXTS = {".mov", ".mp4", ".mxf", ".r3d", ".m4v"}
    for elem in tree.iter():
        if _local_tag(elem) != "asset":
            continue
        asset = elem
        aid = asset.get("id")
        name = asset.get("name", "")
        src = asset.get("src", "")
        if not src:
            for mr in asset.iter():
                if _local_tag(mr) == "media-rep":
                    src = mr.get("src", "")
                    if src:
                        break
        has_video = asset.get("hasVideo") == "1"
        if not has_video and src:
            # Fallback: treat as video if file has video extension
            has_video = any(src.lower().endswith(ext) for ext in VIDEO_EXTS)
        if not has_video:
            continue
        
        if not aid or not src:
            continue
        
        start, duration = _find_asset_start_duration(asset)
        has_audio = asset.get("hasAudio") == "1"
        
        assets[aid] = MediaAsset(
            id=aid,
            name=name,
            src=src,
            file_path=_get_media_path(src),
            has_video=True,
            has_audio=has_audio,
            start=start,
            duration=duration,
        )
    
    return assets


def _get_clip_times(elem: etree._Element) -> tuple[float, float]:
    """Get source in-point and duration from clip-like element.

    ``start`` = source in-point in asset timecode space.
    ``offset`` = timeline position (irrelevant for source matching).
    When ``start`` is absent the in-point defaults to 0; the caller must
    adjust using asset_start when comparing with file-time detections.
    """
    raw_start = elem.get("start")
    start = parse_rational(raw_start) if raw_start else None
    duration = parse_rational(elem.get("duration", "0s") or "0s")
    return start if start is not None else 0.0, duration


def _build_ref_to_asset(tree: etree._ElementTree) -> Dict[str, Set[str]]:
    """Build mapping from ref id (asset, format, etc) to set of asset ids it resolves to."""
    ref_to_assets: Dict[str, Set[str]] = {}
    asset_ids = set()

    for elem in tree.iter():
        if _local_tag(elem) != "asset":
            continue
        aid = elem.get("id")
        if not aid:
            continue
        asset_ids.add(aid)
        ref_to_assets.setdefault(aid, set()).add(aid)
        fmt_ref = elem.get("format") or elem.get("ref")
        if fmt_ref:
            ref_to_assets.setdefault(fmt_ref, set()).add(aid)

    for elem in tree.iter():
        if _local_tag(elem) != "format":
            continue
        fid = elem.get("id")
        if not fid:
            continue
        for a in tree.iter():
            if _local_tag(a) != "asset":
                continue
            if a.get("format") == fid or a.get("ref") == fid:
                ref_to_assets.setdefault(fid, set()).add(a.get("id", ""))
                break
    return ref_to_assets


def find_clips_for_asset(tree: etree._ElementTree, asset_id: str, ref_to_asset: Optional[Dict[str, Set[str]]] = None) -> list[ClipRef]:
    """
    Find all clip elements (asset-clip, clip, ref-clip) that reference this asset.
    Handles direct ref and indirect ref via format. Returns elements we can inject markers into.
    """
    if ref_to_asset is None:
        ref_to_asset = _build_ref_to_asset(tree)
    clips = []
    for elem in tree.iter():
        ref = elem.get("ref")
        if not ref:
            continue
        resolved = ref_to_asset.get(ref, {ref})
        if asset_id not in resolved:
            continue
        tag = _local_tag(elem)
        if tag in ("asset-clip", "clip", "ref-clip"):
            start, duration = _get_clip_times(elem)
            clips.append(ClipRef(elem=elem, asset_id=asset_id, start=start, duration=duration))
    return clips


_TAGS_AFTER_MARKER = frozenset({
    "chapter-marker", "rating", "keyword", "metadata",
})
_TAGS_AFTER_RATING = frozenset({
    "keyword", "metadata",
})


def _insert_in_dtd_order(
    parent: etree._Element,
    new_elem: etree._Element,
    must_precede_tags: frozenset,
) -> None:
    """Insert *new_elem* just before the first child whose tag is in
    *must_precede_tags*.  Falls back to appending at the end."""
    for i, child in enumerate(parent):
        if _local_tag(child) in must_precede_tags:
            parent.insert(i, new_elem)
            return
    parent.append(new_elem)


_OWN_MARKER_RE = re.compile(
    r"^(Slate: |Slate \d+$|Reset: Action called again$|Reset\? Dialogue repeats$|Reset called$)")


def remove_previous_markers(tree: etree._ElementTree) -> int:
    """Drop markers an earlier Slate Finder run left on the clips.

    Clips dragged back out of Final Cut after a first pass still carry that
    pass's markers; without this each run would stack another set on top.
    """
    removed = 0
    for elem in list(tree.getroot().iter()):
        if (isinstance(elem.tag, str) and _local_tag(elem) == "marker"
                and _OWN_MARKER_RE.match(elem.get("value", ""))):
            parent = elem.getparent()
            if parent is not None:
                parent.remove(elem)
                removed += 1
    return removed


def inject_marker(clip_elem: etree._Element, seconds: float, label: str, timescale: int = 90000, note: str = "") -> None:
    """Add a marker child to a clip element. seconds is relative to clip start.

    DTD order: marker must come before chapter-marker, rating, keyword, metadata.
    """
    marker = etree.Element("marker")
    marker.set("start", format_rational(seconds, timescale))
    marker.set("duration", "1/30s")
    marker.set("value", label)
    if note:
        marker.set("note", note)
    _insert_in_dtd_order(clip_elem, marker, _TAGS_AFTER_MARKER)


def inject_rating(
    clip_elem: etree._Element,
    start_sec: float,
    duration_sec: float,
    value: str = "reject",
    timescale: int = 90000,
) -> None:
    """Add a <rating> child to a clip element.

    DTD order: rating must come after marker/chapter-marker but
    before keyword and metadata.
    """
    if duration_sec <= 0:
        return

    # A clip that was processed before already carries these ranges.
    frame = 1.0 / 24.0
    for child in clip_elem:
        if _local_tag(child) != "rating" or child.get("value") != value:
            continue
        try:
            same = (abs(parse_rational(child.get("start", "0s")) - start_sec) < frame
                    and abs(parse_rational(child.get("duration", "0s")) - duration_sec) < frame)
        except Exception:
            same = False
        if same:
            return

    rating = etree.Element("rating")
    rating.set("start", format_rational(start_sec, timescale))
    rating.set("duration", format_rational(duration_sec, timescale))
    rating.set("value", value)
    _insert_in_dtd_order(clip_elem, rating, _TAGS_AFTER_RATING)


def _set_clip_note(clip_elem: etree._Element, text: str) -> None:
    """Set or append a <note> on a clip element.

    The FCPXML DTD requires ``<note>`` to be the **first** child of
    clip-like elements, so we insert at position 0.
    """
    existing = clip_elem.find("note")
    if existing is not None:
        if text not in (existing.text or ""):
            existing.text = f"{existing.text or ''}\n{text}".strip()
    else:
        note_el = etree.Element("note")
        note_el.text = text
        clip_elem.insert(0, note_el)


_META_SCENE = "com.apple.proapps.studio.scene"
# Final Cut calls the inspector's "Take" field "shot" in FCPXML.
_META_TAKE = "com.apple.proapps.studio.shot"
_META_TAKE_WRONG = "com.apple.proapps.studio.take"  # written by older versions; ignored by Final Cut
_META_REEL = "com.apple.proapps.studio.reel"


def _looks_like_name(value: str) -> bool:
    """True if value looks like a person's name; Reel/Take must never be a name."""
    t = (value or "").strip()
    if not t:
        return False
    if " " in t:
        return True
    if len(t) >= 4 and t.replace("-", "").isalpha():
        return True
    return False


def _sanitize_take_roll(value: str) -> str:
    """Return blank if value looks like a name; use for Take/Reel metadata."""
    return "" if _looks_like_name(value) else (value or "").strip()


def _set_clip_metadata(
    clip_elem: etree._Element,
    scene: str = "",
    take: str = "",
    roll: str = "",
) -> None:
    """Write scene/take/roll into FCPXML <metadata><md> elements.

    These populate FCP's metadata inspector fields (Scene, Take, Reel).
    Reel/Take are never set to name-like values (default to blank).
    Uses parent namespace so FCP sees the metadata.

    DTD order: <metadata> must be the very last child of the clip element.
    """
    take = _sanitize_take_roll(take)
    roll = _sanitize_take_roll(roll)
    fields = []
    if scene:
        fields.append((_META_SCENE, scene))
    if take:
        fields.append((_META_TAKE, take))
    if roll:
        fields.append((_META_REEL, roll))
    if not fields:
        return

    meta_el = _find_child_by_local_tag(clip_elem, "metadata")
    if meta_el is None:
        meta_el = _make_element(clip_elem, "metadata")
    else:
        # Move to end so it stays last per DTD
        clip_elem.remove(meta_el)
        clip_elem.append(meta_el)

    for md in list(meta_el):
        if _local_tag(md) == "md" and md.get("key") == _META_TAKE_WRONG:
            meta_el.remove(md)

    existing_keys = {
        md.get("key"): md for md in meta_el if _local_tag(md) == "md"
    }

    for key, value in fields:
        if key in existing_keys:
            if not existing_keys[key].get("value"):
                existing_keys[key].set("value", value)
        else:
            md = _make_element(meta_el, "md")
            md.set("key", key)
            md.set("value", value)


def inject_markers_into_fcpxml(
    tree: etree._ElementTree,
    asset_id: str,
    detections: list,
    timescale: int = 90000,
    asset_start: float = 0.0,
    ref_to_asset: Optional[Dict[str, Set[str]]] = None,
    fcpxml_version: tuple = (1, 0),
) -> int:
    """
    For each detection, find clips that contain it and add a marker.

    *detections* is a list of ``(time_seconds, slate_info_or_none)`` tuples
    or plain floats (for backwards compatibility).

    FCPXML >= 1.12: clip ``start`` is in the asset's timecode space, so we
    subtract *asset_start* to convert to file-time for comparison, and write
    markers back in timecode space.

    FCPXML < 1.12: clip ``start`` is already in file-time (no offset needed),
    and markers are written relative to clip start.
    """
    clips = find_clips_for_asset(tree, asset_id, ref_to_asset)
    if not clips:
        return 0

    use_tc_offset = fcpxml_version >= (1, 12)

    added = 0
    first_slate_with_data = None  # use to set metadata on all clips if time match missed
    for i, det in enumerate(detections):
        if isinstance(det, (list, tuple)):
            det_sec, slate_info = det[0], det[1]
        else:
            det_sec, slate_info = det, None
        if slate_info and getattr(slate_info, "has_data", False) and first_slate_with_data is None:
            first_slate_with_data = slate_info

        if slate_info and hasattr(slate_info, "label") and slate_info.label:
            label = f"Slate: {slate_info.label}"
        else:
            label = f"Slate {i + 1}"

        note = ""
        if slate_info and hasattr(slate_info, "raw_text") and slate_info.raw_text:
            note = slate_info.raw_text[:200]

        for clip in clips:
            if use_tc_offset:
                clip_file_start = clip.start - asset_start
                clip_file_end = clip_file_start + clip.duration
                if clip_file_start <= det_sec < clip_file_end:
                    marker_tc = det_sec + asset_start
                    inject_marker(clip.elem, marker_tc, label, timescale, note)
                    if slate_info and hasattr(slate_info, "has_data") and slate_info.has_data:
                        _set_clip_note(clip.elem, label)
                        _set_clip_metadata(
                            clip.elem,
                            scene=getattr(slate_info, "scene", ""),
                            take=getattr(slate_info, "take", ""),
                            roll=getattr(slate_info, "roll", ""),
                        )
                    added += 1
            else:
                clip_end = clip.start + clip.duration
                if clip.start <= det_sec < clip_end:
                    rel_sec = det_sec - clip.start
                    inject_marker(clip.elem, rel_sec, label, timescale, note)
                    if slate_info and hasattr(slate_info, "has_data") and slate_info.has_data:
                        _set_clip_note(clip.elem, label)
                        _set_clip_metadata(
                            clip.elem,
                            scene=getattr(slate_info, "scene", ""),
                            take=getattr(slate_info, "take", ""),
                            roll=getattr(slate_info, "roll", ""),
                        )
                    added += 1

    # Ensure scene/take/roll metadata is on every clip for this asset when we have it
    # (covers clip_name fallback and cases where time match failed)
    if clips and first_slate_with_data:
        for clip in clips:
            _set_clip_metadata(
                clip.elem,
                scene=getattr(first_slate_with_data, "scene", ""),
                take=getattr(first_slate_with_data, "take", ""),
                roll=getattr(first_slate_with_data, "roll", ""),
            )
    return added


def inject_reject_ranges(
    tree: etree._ElementTree,
    asset_id: str,
    action_time: Optional[float],
    cut_time: Optional[float],
    timescale: int = 90000,
    asset_start: float = 0.0,
    ref_to_asset: Optional[Dict[str, Set[str]]] = None,
    fcpxml_version: tuple = (1, 0),
) -> int:
    """Inject <rating value="reject"> ranges before Action and after Cut.

    Returns the number of rating elements added.
    """
    clips = find_clips_for_asset(tree, asset_id, ref_to_asset)
    if not clips:
        return 0

    use_tc_offset = fcpxml_version >= (1, 12)
    added = 0

    for clip in clips:
        if use_tc_offset:
            clip_file_start = clip.start - asset_start
        else:
            clip_file_start = clip.start

        clip_file_end = clip_file_start + clip.duration

        # Reject range BEFORE "Action"
        if action_time is not None and action_time > clip_file_start:
            reject_start = clip.start if use_tc_offset else clip_file_start
            reject_dur = min(action_time - clip_file_start, clip.duration)
            if reject_dur > 0.05:
                inject_rating(clip.elem, reject_start, reject_dur, "reject", timescale)
                added += 1

        # Reject range AFTER "Cut"
        if cut_time is not None and cut_time < clip_file_end:
            after_cut = cut_time - clip_file_start
            if use_tc_offset:
                reject_start = cut_time + asset_start
            else:
                reject_start = cut_time
            reject_dur = clip_file_end - cut_time
            if reject_dur > 0.05:
                inject_rating(clip.elem, reject_start, reject_dur, "reject", timescale)
                added += 1

    return added


def inject_reset_events(
    tree: etree._ElementTree,
    asset_id: str,
    events: list,
    timescale: int = 90000,
    asset_start: float = 0.0,
    ref_to_asset: Optional[Dict[str, Set[str]]] = None,
    fcpxml_version: tuple = (1, 0),
    reject_gaps: bool = True,
) -> tuple:
    """Mark restarts within a take and reject the dead time before each.

    With *reject_gaps* False only the markers are added.

    Each event gets a marker where the take restarts.  When the reset was
    heard being called (``cue_time``), the stretch from that call to the
    restart is rated reject.  Earlier attempts are left alone — they may
    still hold usable material.

    Returns ``(markers_added, ratings_added)``.
    """
    clips = find_clips_for_asset(tree, asset_id, ref_to_asset)
    if not clips:
        return (0, 0)

    use_tc_offset = fcpxml_version >= (1, 12)
    markers = ratings = 0
    for event in events:
        for clip in clips:
            clip_file_start = clip.start - asset_start if use_tc_offset else clip.start
            clip_file_end = clip_file_start + clip.duration
            if not (clip_file_start <= event.time < clip_file_end):
                continue
            # Same time bases as the slate markers and Action/Cut ratings above.
            marker_at = event.time + asset_start if use_tc_offset else event.time - clip.start
            inject_marker(clip.elem, marker_at, event.label, timescale, event.detail[:200])
            markers += 1

            # A second "Action" is an exact restart point.  Repeated dialogue
            # is approximate, so one second is left as a handle before it.
            cue = getattr(event, "cue_time", None)
            kind = getattr(event, "kind", "")
            gap_end = None
            if kind == "action":
                gap_end = event.time
            elif kind == "dialogue":
                gap_end = event.time - 1.0
            # With no reset call heard, the dead time starts where the talking
            # stopped before the restart.
            if cue is None:
                cue = getattr(event, "pause_start", None)
            if reject_gaps and cue is not None and gap_end is not None and cue < gap_end:
                gap_start = max(cue, clip_file_start)
                gap_dur = gap_end - gap_start
                if gap_dur > 0.5:
                    rating_at = gap_start + asset_start if use_tc_offset else gap_start
                    inject_rating(clip.elem, rating_at, gap_dur, "reject", timescale)
                    ratings += 1
    return (markers, ratings)


def get_sequence_format_timescale(tree: etree._ElementTree) -> int:
    """Infer timescale from format frameDuration. Default 90000."""
    for elem in tree.iter():
        if _local_tag(elem) != "format":
            continue
        fd = elem.get("frameDuration")
        if fd:
            r = parse_rational(fd)
            if r > 0:
                return int(1 / r)
    return 90000
