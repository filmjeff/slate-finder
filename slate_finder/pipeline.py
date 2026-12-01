"""
Full Slate Finder pipeline: FCPXML in → detect slates → inject markers → FCPXML out.

Runs in four phases:
  1a. Detect + OCR   (parallel, user-configurable workers)
  1b. Speech         (sequential — Whisper is CPU-heavy)
  2.  AI Review      (one API call, fills gaps / corrects errors)
  3.  Inject markers (fast XML manipulation)
"""

import concurrent.futures
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from lxml import etree

from .fcpxml_parser import (
    _build_ref_to_asset,
    extract_video_assets,
    get_fcpxml_version,
    remove_previous_markers,
    inject_markers_into_fcpxml,
    inject_reject_ranges,
    inject_reset_events,
    MediaAsset,
)
from .slate_detector import SlateFind, detect_slates_from_video, find_slate_auto
from .slate_reader import (
    apply_slate_conventions,
    reconcile_with_clip_name,
    ProductionContext,
    SlateInfo,
    available_backends,
    can_see_slates,
    normalize_scene,
    normalize_take,
    is_ocr_available,
    slate_score_at,
    scene_take_from_clip_name,
    read_slate,
    _sanitize_take_roll,
)
from .reset_detector import detect_resets
from .speech_detector import ActionCutResult, detect_action_cut, is_whisper_available


def run_pipeline(
    input_fcpxml: Path,
    output_fcpxml: Path,
    *,
    media_root: Optional[Path] = None,
    method: str = "both",
    head_seconds: float = 15.0,
    tail_seconds: float = 0.0,
    threshold_std: float = 3.0,
    read_metadata: bool = True,
    api_key: str = "",
    reject_ranges: bool = False,
    whisper_model: str = "base",
    workers: int = 2,
    auto_search: bool = False,
    find_resets: bool = False,
    reset_action: str = "reject",
    ocr_provider: str = "auto",
    on_log: Optional[Callable[[str], None]] = None,
) -> int:
    """Run full pipeline. Returns total markers added.

    With *auto_search*, ``head_seconds`` / ``tail_seconds`` are ignored: the
    slate is looked for across the whole clip and the Action/Cut search is
    positioned from wherever the slate was found.

    With *find_resets* (needs Whisper), the whole clip is transcribed to spot
    restarts within a take: "Action" called again, or the dialogue repeating.
    """
    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    log("[PARSE] Loading FCPXML...")
    parser = etree.XMLParser(remove_blank_text=True)
    tree = etree.parse(str(input_fcpxml), parser)
    stale = remove_previous_markers(tree)

    fcpxml_version = get_fcpxml_version(tree)
    log(f"[PARSE] FCPXML version {'.'.join(str(v) for v in fcpxml_version)}")

    assets = extract_video_assets(tree)
    log(f"[PARSE] Found {len(assets)} video asset(s)")
    if stale:
        log(f"[PARSE] Replacing {stale} marker(s) left by an earlier run")
    ref_to_asset = _build_ref_to_asset(tree)

    if not assets:
        log("[WARN] No video assets found in FCPXML")
        tree.write(str(output_fcpxml), pretty_print=True, xml_declaration=True, encoding="UTF-8")
        return 0

    ocr_ok = read_metadata and is_ocr_available()
    if read_metadata and not ocr_ok:
        log("[WARN] No OCR backend found — scene/take disabled. "
            "Install: pip3 install openai (best) or easyocr (local)")
    elif ocr_ok:
        backends = available_backends()
        if ocr_provider == "claude" and api_key and "claude" in backends:
            active = "claude"
        elif ocr_provider in ("auto", "openai") and api_key and "vision_api" in backends:
            active = "vision_api"
        elif "apple_vision" in backends:
            active = "apple_vision"
        elif backends:
            active = backends[0]
        else:
            active = "none"
        log(f"[INFO] OCR available — backends: {', '.join(backends)} (using {active})")

    speech_ok = reject_ranges and is_whisper_available()
    if reject_ranges and not speech_ok:
        log("[WARN] Whisper not available — reject ranges disabled. Install: pip install openai-whisper")
    elif speech_ok:
        log(f"[INFO] Whisper ({whisper_model}) — will detect Action/Cut for reject ranges")

    total_assets = len(assets)
    tally = {"slate": 0, "name": 0, "none": 0}   # where scene/take came from

    production_ctx = ProductionContext()

    # ── Build work items (skip invalid clips up front) ────────────
    work_items: List[Tuple] = []
    for idx, (asset_id, asset) in enumerate(assets.items(), 1):
        tag = f"({idx}/{total_assets})"

        if not asset.file_path:
            log(f"[SKIP] {tag} No file path for {asset.name}")
            continue

        path = asset.file_path
        if media_root and not path.is_absolute():
            path = media_root / path

        if not path.exists():
            log(f"[SKIP] {tag} File not found: {path}")
            continue

        work_items.append((idx, asset_id, asset, path, tag))

    pipeline_start = time.perf_counter()

    # ── Phase 1a: Detect + OCR (parallel) ─────────────────────────
    def _detect_and_ocr(
        clip_idx: int,
        asset_id: str,
        asset: MediaAsset,
        path: Path,
        tag: str,
    ) -> Optional[Tuple]:
        """Detect slates and read metadata — no speech."""
        log(f"[DETECT] {tag} Scanning {asset.name}...")

        named = scene_take_from_clip_name(asset.name) or scene_take_from_clip_name(path.stem)
        expect_scene = named[0] if named else ""
        find: Optional[SlateFind] = None
        try:
            if auto_search:
                # Each candidate clap is checked against the picture, so a
                # door slam is not taken for the sticks.
                see = None
                if can_see_slates():
                    see = lambda p, t: slate_score_at(p, t, expect_scene)  # noqa: E731
                find = find_slate_auto(path, threshold_std=threshold_std, method=method, see=see)
                detections = [find.time] if find else []
            else:
                detections = detect_slates_from_video(
                    path,
                    head_seconds=head_seconds,
                    tail_seconds=tail_seconds,
                    threshold_std=threshold_std,
                    method=method,
                )
        except Exception as e:
            log(f"[ERROR] {tag} Detection failed for {asset.name}: {e}")
            return None

        where = ", ".join(f"{d:.1f}s" for d in detections)
        if find is not None and find.checked and not find.seen:
            log(f"[DETECT] {tag} {asset.name}: no slate recognised in the picture at any clap; "
                f"marking the likeliest clap, {find.time:.1f}s, unconfirmed")
        elif find is not None and find.seen:
            log(f"[DETECT] {tag} Slate seen in {asset.name} at {find.time:.1f}s")
        else:
            log(f"[DETECT] {tag} Found {len(detections)} slate(s) in {asset.name}"
                + (f" at {where}" if where else ""))

        det_with_info: list = []
        for det_sec in detections:
            slate_info = None
            if ocr_ok:
                try:
                    slate_info = read_slate(
                        path, det_sec, api_key=api_key, on_log=log,
                        production=production_ctx, provider=ocr_provider,
                        frame_times=find.frame_times if find and find.seen else None,
                        expect_scene=expect_scene)
                except Exception as e:
                    log(f"[OCR] {tag} {asset.name} @ {det_sec:.1f}s → error: {e}")
            if slate_info is None:
                slate_info = SlateInfo()

            # Repair OCR slips using slating conventions (<scene><letter> / <take>),
            # then check the result against the clip name and the file name.
            read_scene, read_take = slate_info.scene, slate_info.take
            notes = apply_slate_conventions(slate_info)
            notes += reconcile_with_clip_name(slate_info, asset.name, path.stem)
            for note in notes:
                if note.startswith("[WARN]"):
                    log(f"[WARN] {tag} {asset.name}: {note[7:]}")
                else:
                    log(f"[OCR] {tag} {asset.name}: {note}")

            # Say plainly where the scene and take came from.
            if ocr_ok:
                if (read_scene and read_take and slate_info.scene == normalize_scene(read_scene)
                        and slate_info.take == normalize_take(read_take)):
                    tally["slate"] += 1
                elif slate_info.has_data:
                    tally["name"] += 1
                    what = "part of the slate" if (read_scene or read_take) else "the slate"
                    log(f"[OCR] {tag} {asset.name}: could not read {what}; "
                        "the rest comes from the clip name")
                else:
                    tally["none"] += 1
                    log(f"[OCR] {tag} {asset.name}: could not read the slate, and the clip name "
                        "carries no scene/take — Scene and Take are left blank"
                        + ("" if ocr_provider == "claude" else
                           ". Claude (Slate reader menu) reads handwritten slates more reliably"))
            if find is not None and find.checked and not find.seen and not slate_info.raw_text:
                slate_info.raw_text = "Clap heard here; no slate recognised in the picture"

            if slate_info.has_data:
                log(f"[OCR] {tag} {asset.name} @ {det_sec:.1f}s → {slate_info.label} ({slate_info.method})")
            else:
                if not slate_info.raw_text:
                    slate_info = None
            det_with_info.append((det_sec, slate_info))

        return (clip_idx, asset_id, asset, path, det_with_info, tag)

    all_clip_data: List[Tuple] = []
    effective_workers = min(workers, len(work_items)) if work_items else 1

    if effective_workers > 1:
        log(f"[INFO] Processing {len(work_items)} clips with {effective_workers} parallel workers")

    with concurrent.futures.ThreadPoolExecutor(max_workers=effective_workers) as executor:
        futures = [
            executor.submit(_detect_and_ocr, *item)
            for item in work_items
        ]
        for future in concurrent.futures.as_completed(futures):
            try:
                result = future.result()
                if result is not None:
                    all_clip_data.append(result)
            except Exception as e:
                log(f"[ERROR] Unexpected error: {e}")

    all_clip_data.sort(key=lambda x: x[0])

    # ── Phase 1b: Speech detection (sequential) ──────────────────
    speech_results: Dict[str, object] = {}
    reset_results: Dict[str, list] = {}
    # reset_action: "none" (do not look), "marker" (mark each restart) or
    # "reject" (mark it and reject the dead time between the attempts).
    if reset_action not in ("marker", "reject"):
        find_resets = False
    resets_ok = find_resets and is_whisper_available()
    if find_resets and not resets_ok:
        log("[WARN] Whisper not available — reset detection disabled.")
    if speech_ok:
        n_speech = len(all_clip_data)
        log(f"[SPEECH] Scanning {n_speech} clips for Action/Cut…")
        for speech_idx, (clip_idx, asset_id, asset, path, det_with_info, tag) in enumerate(all_clip_data, 1):
            log(f"[SPEECH] ({speech_idx}/{n_speech}) {asset.name}…")
            try:
                # Use first slate time to narrow Action search (much faster)
                first_slate_sec = None
                if det_with_info:
                    first_slate_sec = det_with_info[0][0]
                if auto_search:
                    ac = detect_action_cut(
                        path,
                        head_seconds=45.0,
                        tail_seconds=20.0,
                        model_name=whisper_model,
                        on_log=log,
                        action_after_slate=first_slate_sec,
                        action_window=30.0,
                        head_cap=45.0,
                        tail_cap_max=20.0,
                        tail_slate_aware=True,
                    )
                else:
                    ac = detect_action_cut(
                        path,
                        head_seconds=head_seconds,
                        tail_seconds=15.0,
                        model_name=whisper_model,
                        on_log=log,
                        action_after_slate=first_slate_sec,
                    )
                if ac.has_action or ac.has_cut:
                    speech_results[asset_id] = ac
            except Exception as e:
                log(f"[SPEECH] {tag} Error on {asset.name}: {e}")

    # ── Phase 1c: Resets within a take (sequential, whole-clip transcript) ──
    if resets_ok:
        n_reset = len(all_clip_data)
        log(f"[RESET] Checking {n_reset} clips for resets within the take…")
        for reset_idx, (clip_idx, asset_id, asset, path, det_with_info, tag) in enumerate(all_clip_data, 1):
            log(f"[RESET] ({reset_idx}/{n_reset}) {asset.name}…")
            ac = speech_results.get(asset_id)
            try:
                events, first_action = detect_resets(
                    path,
                    model_name=whisper_model,
                    on_log=log,
                    first_action=ac.action_time if ac else None,
                    cut_time=ac.cut_time if ac else None,
                )
                # The whole-clip transcript may hear "Action" earlier than the
                # slate-anchored search did; reject only up to that one.
                if speech_ok and first_action is not None and (ac is None or ac.action_time != first_action):
                    if ac is None:
                        ac = ActionCutResult()
                        speech_results[asset_id] = ac
                    ac.action_time = first_action
                if events:
                    reset_results[asset_id] = events
            except Exception as e:
                log(f"[RESET] {tag} Error on {asset.name}: {e}")

    # ── Build review entries ──────────────────────────────────────
    review_entries: List[Dict] = []
    row_map: Dict[int, Tuple[list, int]] = {}
    row_counter = 0

    for _, asset_id, asset, path, det_with_info, tag in all_clip_data:
        for mi, (det_sec, slate_info) in enumerate(det_with_info):
            row_counter += 1
            review_entries.append({
                "row": row_counter,
                "name": asset.name,
                "scene": slate_info.scene if slate_info else "",
                "take": slate_info.take if slate_info else "",
                "roll": slate_info.roll if slate_info else "",
            })
            row_map[row_counter] = (det_with_info, mi)

    # ── Phase 2: AI Review ────────────────────────────────────────
    # The batch review is an OpenAI text call, so it only runs with an OpenAI key.
    if api_key and ocr_ok and review_entries and ocr_provider in ("auto", "openai"):
        _run_ai_review(review_entries, row_map, api_key, log)

    # ── Phase 3: Inject markers + reject ranges ──────────────────
    total_markers = 0
    for _, asset_id, asset, path, det_with_info, tag in all_clip_data:
        added = inject_markers_into_fcpxml(
            tree, asset_id, det_with_info,
            asset_start=asset.start,
            ref_to_asset=ref_to_asset,
            fcpxml_version=fcpxml_version,
        )
        total_markers += added
        log(f"[EMIT] {tag} Added {added} marker(s) for {asset.name}")

        ac = speech_results.get(asset_id)
        if ac:
            n_ratings = inject_reject_ranges(
                tree, asset_id,
                action_time=ac.action_time,
                cut_time=ac.cut_time,
                asset_start=asset.start,
                ref_to_asset=ref_to_asset,
                fcpxml_version=fcpxml_version,
            )
            log(f"[REJECT] {tag} Added {n_ratings} reject range(s) for {asset.name}")

        resets = reset_results.get(asset_id)
        if resets:
            n_markers, n_gaps = inject_reset_events(
                tree, asset_id, resets,
                asset_start=asset.start,
                ref_to_asset=ref_to_asset,
                fcpxml_version=fcpxml_version,
                reject_gaps=reset_action == "reject",
            )
            log(f"[RESET] {tag} Added {n_markers} reset marker(s)"
                + (f" and rejected {n_gaps} gap(s)" if n_gaps else "") + f" for {asset.name}")
            if reset_action == "reject" and n_gaps < n_markers:
                log(f"[RESET] {tag} {n_markers - n_gaps} reset(s) marked only: "
                    "no pause was found before the restart")

    log("[DONE] Writing output file...")
    tree.write(str(output_fcpxml), pretty_print=True, xml_declaration=True, encoding="UTF-8")
    elapsed = time.perf_counter() - pipeline_start
    mins, secs = divmod(int(round(elapsed)), 60)
    if mins > 0:
        time_str = f"{mins}m {secs}s"
    else:
        time_str = f"{secs}s"
    log(f"[DONE] Complete — {total_markers} marker(s) added")
    if ocr_ok and sum(tally.values()):
        parts = []
        if tally["slate"]:
            parts.append(f"{tally['slate']} read from the slate")
        if tally["name"]:
            parts.append(f"{tally['name']} completed from the clip name")
        if tally["none"]:
            parts.append(f"{tally['none']} left blank")
        log("[DONE] Scene/take: " + ", ".join(parts))
    log(f"[DONE] Processing time: {time_str}")

    return total_markers


def _run_ai_review(
    review_entries: List[Dict],
    row_map: Dict[int, Tuple[list, int]],
    api_key: str,
    log: Callable[[str], None],
) -> None:
    """Phase 2: batch-review all OCR results with GPT and apply corrections."""
    from .slate_reviewer import review_slate_results

    log("[REVIEW] Running AI review of OCR results…")
    corrections = review_slate_results(review_entries, api_key, log)

    n_applied = 0
    for corr in corrections:
        row = corr.get("row")
        if row not in row_map:
            continue
        det_list, idx = row_map[row]
        det_sec, old_info = det_list[idx]

        if old_info is None:
            old_info = SlateInfo(method="ai_review")

        changed = []
        for field in ("scene", "take", "roll"):
            if field not in corr:
                continue
            new_val = str(corr[field]).strip()
            if field in ("take", "roll"):
                new_val = _sanitize_take_roll(new_val)
            old_val = getattr(old_info, field, "")
            if new_val and new_val != old_val:
                changed.append(f"{field}: '{old_val}' → '{new_val}'")
                setattr(old_info, field, new_val)

        if changed:
            if "ai_review" not in (old_info.method or ""):
                old_info.method = f"{old_info.method}+ai_review" if old_info.method else "ai_review"
            entry_name = next(
                (e["name"] for e in review_entries if e["row"] == row), "?"
            )
            log(f"[REVIEW] {entry_name}: {', '.join(changed)}")
            n_applied += 1

        det_list[idx] = (det_sec, old_info)

    if n_applied:
        log(f"[REVIEW] Applied {n_applied} correction(s)")
    else:
        log("[REVIEW] No corrections needed")
