#!/usr/bin/env python3
"""
Flask API server for Slate Finder — serves UI and streams processing events.
"""

import json
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

from lxml import etree
from flask import Flask, Response, request, jsonify, send_from_directory, stream_with_context
from flask_cors import CORS

from .fcp_target import target_source_event
from .pipeline import run_pipeline

STATIC_DIR = Path(__file__).parent.parent / "static"

# Where results are kept when the Final Cut workflow extension asks the server
# to hand the finished FCPXML straight back to Final Cut Pro.
RESULTS_DIR = Path.home() / "Movies" / "Slate Finder"
_FCP_BUNDLE_ID = re.compile(r"^com\.apple\.FinalCut[A-Za-z0-9.\-]*$")


def _save_and_open_in_fcp(fcpxml_content: str, filename: str, bundle_id: str) -> Path:
    """Save the result under ~/Movies/Slate Finder and open it in Final Cut Pro.

    ``bundle_id`` is the host the extension is running in, so the import goes
    to the same copy of Final Cut when more than one is installed.
    """
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[/\\:\0]", "_", filename).strip() or "output_slatemarkers.fcpxml"
    dest = RESULTS_DIR / safe
    dest.write_text(fcpxml_content, encoding="utf-8")
    if not _FCP_BUNDLE_ID.match(bundle_id or ""):
        bundle_id = "com.apple.FinalCut"
    subprocess.run(["/usr/bin/open", "-b", bundle_id, str(dest)], check=True, timeout=30)
    return dest
app = Flask(__name__, static_folder=str(STATIC_DIR))
CORS(app)


@app.route("/")
def index():
    """Serve the Mac-style guided UI."""
    return send_from_directory(STATIC_DIR, "index.html")


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/process", methods=["POST"])
def process():
    """Accept FCPXML, run pipeline, stream progress via SSE."""

    if "fcpxml" not in request.files:
        return jsonify({"error": "No fcpxml file"}), 400

    f = request.files["fcpxml"]
    if f.filename == "":
        return jsonify({"error": "No file selected"}), 400

    fn = (f.filename or "").lower()
    if fn.endswith(".fcpxmld"):
        return jsonify({
            "error": "Selecting .fcpxmld as a file doesn't work. "
                     "Use 'Select .fcpxmld folder' to choose the package."
        }), 400

    method = request.form.get("method", "both")
    head_seconds = float(request.form.get("head_seconds", "15.0"))
    tail_seconds = float(request.form.get("tail_seconds", "0"))
    threshold_std = float(request.form.get("threshold_std", "3.0"))
    read_metadata = request.form.get("read_metadata", "true").lower() == "true"
    # A pasted key can carry line breaks or spaces, which cannot go in an HTTP
    # header and surface as misleading "connection" errors; drop all whitespace.
    api_key = "".join(request.form.get("api_key", "").split())
    ocr_provider = request.form.get("ocr_provider", "auto").strip().lower()
    if ocr_provider not in ("auto", "apple", "openai", "claude"):
        ocr_provider = "auto"
    reject_ranges = request.form.get("reject_ranges", "false").lower() == "true"
    whisper_model = request.form.get("whisper_model", "base")
    workers = int(request.form.get("workers", "2"))
    media_root = request.form.get("media_root") or None
    output_name = request.form.get("output_name") or None
    open_in_fcp = request.form.get("open_in_fcp", "false").lower() == "true"
    auto_search = request.form.get("auto_search", "false").lower() == "true"
    find_resets = request.form.get("find_resets", "false").lower() == "true"
    # none / marker / reject.  Older clients send only find_resets.
    reset_action = request.form.get("reset_action", "").lower()
    if reset_action not in ("none", "marker", "reject"):
        reset_action = "reject" if find_resets else "none"
    find_resets = reset_action != "none"
    host_bundle_id = request.form.get("host_bundle_id", "")

    tmpdir = tempfile.mkdtemp()
    tmp = Path(tmpdir)
    input_path = tmp / "input.fcpxml"
    output_path = tmp / "output.fcpxml"

    saved = tmp / "upload"
    f.save(str(saved))

    # Extract .zip if needed
    if fn.endswith(".zip"):
        found = None
        try:
            with zipfile.ZipFile(saved, "r") as zf:
                for name in zf.namelist():
                    n = name.replace("\\", "/")
                    if n.endswith("Info.fcpxml") or "/Info.fcpxml" in n:
                        zf.extract(name, tmp)
                        found = (tmp / name).resolve()
                        break
        except zipfile.BadZipFile:
            shutil.rmtree(tmpdir, ignore_errors=True)
            return jsonify({"error": "Uploaded file is not a valid ZIP archive."}), 400
        if not found or not found.exists():
            shutil.rmtree(tmpdir, ignore_errors=True)
            return jsonify({
                "error": "ZIP doesn't contain a .fcpxmld package (no Info.fcpxml found). "
                         "Unzip the file first, then use 'Select .fcpxmld folder'."
            }), 400
        found.rename(input_path)
    else:
        saved.rename(input_path)

    # Validate FCPXML before starting the pipeline
    try:
        tree = etree.parse(str(input_path), etree.XMLParser(recover=False))
        if "fcpxml" not in (tree.getroot().tag or "").lower():
            raise ValueError("Root element is not fcpxml")
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return jsonify({
            "error": "File doesn't appear to be valid FCPXML. "
                     "If using .fcpxmld, use 'Select .fcpxmld folder' and choose the package."
        }), 400

    media_path = Path(media_root) if media_root else None

    base = (output_name or
            f.filename.replace(".fcpxml", "").replace(".xml", "")
            .replace(".zip", "").replace(".fcpxmld", ""))
    out_filename = f"{base or 'output'}_slatemarkers.fcpxml"

    # --- SSE streaming ---
    log_q: queue.Queue = queue.Queue()

    def on_log(msg: str) -> None:
        log_q.put(json.dumps({"type": "log", "msg": msg}))

    def pipeline_thread() -> None:
        try:
            count = run_pipeline(
                input_path, output_path,
                media_root=media_path,
                method=method,
                head_seconds=head_seconds,
                tail_seconds=tail_seconds,
                threshold_std=threshold_std,
                read_metadata=read_metadata,
                api_key=api_key,
                reject_ranges=reject_ranges,
                whisper_model=whisper_model,
                workers=workers,
                auto_search=auto_search,
                find_resets=find_resets,
                reset_action=reset_action,
                ocr_provider=ocr_provider,
                on_log=on_log,
            )
            fcpxml_content = output_path.read_text(encoding="utf-8")
            result = {
                "type": "result",
                "markers_count": count,
                "fcpxml": fcpxml_content,
                "filename": out_filename,
            }
            if open_in_fcp:
                # Point the import at the clips' own library and event so
                # Final Cut Pro does not have to ask.
                fcpxml_content = target_source_event(fcpxml_content, on_log)
                result["fcpxml"] = fcpxml_content
                try:
                    dest = _save_and_open_in_fcp(fcpxml_content, out_filename, host_bundle_id)
                    result["saved_path"] = str(dest)
                    result["opened_in_fcp"] = True
                    on_log(f"[IMPORT] Sent {dest.name} to Final Cut Pro")
                    on_log("[IMPORT] If Final Cut asks, choose Replace to update the clips in place. "
                           "Keep Both makes duplicates.")
                except Exception as e:  # result is still returned to the caller
                    result["opened_in_fcp"] = False
                    result["open_error"] = str(e)
                    on_log(f"[WARN] Could not open result in Final Cut Pro: {e}")
            log_q.put(json.dumps(result))
        except Exception as e:
            log_q.put(json.dumps({"type": "error", "msg": str(e)}))
        finally:
            log_q.put(None)  # sentinel

    t = threading.Thread(target=pipeline_thread, daemon=True)
    t.start()

    @stream_with_context
    def generate():
        try:
            while True:
                item = log_q.get(timeout=600)
                if item is None:
                    break
                yield f"data: {item}\n\n"
        except queue.Empty:
            yield f'data: {json.dumps({"type": "error", "msg": "Processing timed out (10 min)"})}\n\n'
        finally:
            t.join(timeout=10)
            shutil.rmtree(tmpdir, ignore_errors=True)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )
