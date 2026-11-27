"""
Aim a result FCPXML back at the library and event its clips came from.

Clips dragged out of the Final Cut Pro browser arrive as bare ``<asset-clip>``
elements with no library or event around them, so re-importing that XML makes
Final Cut ask "Which library do you want to import into?".  This module works
out where each clip lives and rewrites the XML so the import needs no answer:

* ``<import-options>`` gets a ``library location`` option naming the library.
* The loose clips are wrapped in ``<event name="…">`` for their source event.

A library keeps a link (or a copy) of every imported file in
``<Library>.fcpbundle/<Event>/Original Media/``, which is how the source event
is recognised.  Only libraries Final Cut Pro currently has open are searched.
"""

import os
import subprocess
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from lxml import etree

# Top-level elements that are event items (story elements living in an event).
_EVENT_ITEM_TAGS = {
    "asset-clip", "clip", "mc-clip", "ref-clip", "sync-clip", "audition",
    "collection-folder", "keyword-collection", "smart-collection", "project",
}


def _local(elem) -> str:
    tag = elem.tag
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def open_libraries() -> List[Path]:
    """Libraries Final Cut Pro has open right now (it holds each one's .lock)."""
    try:
        out = subprocess.run(
            ["/usr/sbin/lsof", "-Fn", "-c", "Final Cut"],
            capture_output=True, text=True, timeout=15,
        ).stdout
    except Exception:
        return []
    libs: List[Path] = []
    for line in out.splitlines():
        if line.startswith("n") and line.endswith(".fcpbundle/.lock"):
            lib = Path(line[1:]).parent
            if lib not in libs and lib.is_dir():
                libs.append(lib)
    return libs


def _library_of_managed_media(media: Path) -> Optional[Tuple[Path, str]]:
    """If *media* sits inside a library bundle, return (library, event)."""
    parts = media.parts
    for i, part in enumerate(parts):
        if part.endswith(".fcpbundle") and i + 1 < len(parts) - 1:
            return Path(*parts[: i + 1]), parts[i + 1]
    return None


def _events_holding(media: Path, library: Path) -> List[str]:
    """Names of events in *library* whose Original Media contains *media*."""
    try:
        target = os.path.realpath(media)
        size = os.path.getsize(target)
    except OSError:
        return []
    found: List[str] = []
    try:
        event_dirs = [d for d in library.iterdir() if (d / "CurrentVersion.fcpevent").exists()]
    except OSError:
        return []
    for event_dir in event_dirs:
        candidate = event_dir / "Original Media" / media.name
        if not candidate.exists():
            continue
        try:
            same = os.path.realpath(candidate) == target or (
                not candidate.is_symlink() and os.path.getsize(candidate) == size
            )
        except OSError:
            same = False
        if same:
            found.append(event_dir.name)
    return found


def _asset_paths(root) -> Dict[str, Path]:
    """Map asset id → media file path."""
    paths: Dict[str, Path] = {}
    for asset in root.iter():
        if _local(asset) != "asset" or not asset.get("id"):
            continue
        src = asset.get("src", "")
        if not src:
            for rep in asset.iter():
                if _local(rep) == "media-rep" and rep.get("src"):
                    src = rep.get("src")
                    break
        if src.startswith("file://"):
            paths[asset.get("id")] = Path(urllib.parse.unquote(urllib.parse.urlparse(src).path))
    return paths


def _first_asset_ref(item, asset_ids) -> Optional[str]:
    for elem in item.iter():
        ref = elem.get("ref") if isinstance(elem.tag, str) else None
        if ref in asset_ids:
            return ref
    return None


def target_source_event(xml_text: str, log=lambda msg: None) -> str:
    """Return *xml_text* rewritten to import into its clips' own library/event.

    If the source cannot be worked out the text is returned unchanged, and
    Final Cut Pro will ask where to import as before.
    """
    try:
        parser = etree.XMLParser(remove_blank_text=True)
        root = etree.fromstring(xml_text.encode("utf-8"), parser)
    except Exception as e:
        log(f"[WARN] Could not re-read result to target the source event: {e}")
        return xml_text

    if any(_local(child) == "library" for child in root):
        return xml_text  # a library export already says where it belongs

    assets = _asset_paths(root)
    loose = [child for child in root if _local(child) in _EVENT_ITEM_TAGS]
    existing_events = [child for child in root if _local(child) == "event"]
    libraries = open_libraries()

    # Where does each asset live?  (library, event) per asset id.
    homes: Dict[str, Tuple[Path, str]] = {}
    for asset_id, media in assets.items():
        managed = _library_of_managed_media(media)
        if managed:
            homes[asset_id] = managed
            continue
        for library in libraries:
            events = _events_holding(media, library)
            if events:
                if len(events) > 1:
                    log(f"[IMPORT] {media.name} is in several events of {library.stem} "
                        f"({', '.join(events)}); using {events[0]}")
                homes[asset_id] = (library, events[0])
                break

    if not homes:
        if libraries:
            log("[IMPORT] Could not find these clips in an open library; Final Cut will ask where to import.")
        else:
            log("[IMPORT] No open Final Cut library found; Final Cut will ask where to import.")
        return xml_text

    library = Counter(lib for lib, _ in homes.values()).most_common(1)[0][0]
    default_event = Counter(ev for lib, ev in homes.values() if lib == library).most_common(1)[0][0]

    # Wrap loose clips in their event.  Insert where the first loose clip was.
    if loose:
        insert_at = list(root).index(loose[0])
        events: Dict[str, etree._Element] = {}
        for item in loose:
            home = homes.get(_first_asset_ref(item, assets))
            name = home[1] if home and home[0] == library else default_event
            if name not in events:
                event = etree.Element("event")
                event.set("name", name)
                events[name] = event
            root.remove(item)
            events[name].append(item)
        for offset, event in enumerate(events.values()):
            root.insert(insert_at + offset, event)
        names = ", ".join(events)
    else:
        names = ", ".join(e.get("name", "?") for e in existing_events) or default_event

    # <import-options> must be the first child of <fcpxml>.
    for child in list(root):
        if _local(child) == "import-options":
            root.remove(child)
    options = etree.Element("import-options")
    for key, value in (
        ("library location", library.as_uri() + "/"),
        ("copy assets", "0"),
        ("suppress warnings", "1"),
    ):
        option = etree.SubElement(options, "option")
        option.set("key", key)
        option.set("value", value)
    root.insert(0, options)

    log(f"[IMPORT] Target: library “{library.stem}”, event “{names}”")
    body = etree.tostring(root, pretty_print=True, encoding="unicode")
    return "<?xml version='1.0' encoding='UTF-8'?>\n<!DOCTYPE fcpxml>\n" + body
