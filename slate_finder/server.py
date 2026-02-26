#!/usr/bin/env python3
"""
Flask API server for Slate Finder — serves UI and streams processing events.
"""

import json
import queue
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path

from lxml import etree
from flask import Flask, Response, request, jsonify, send_from_directory, stream_with_context
from flask_cors import CORS

from .pipeline import run_pipeline

STATIC_DIR = Path(__file__).parent.parent / "static"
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
    api_key = request.form.get("api_key", "").strip()
    reject_ranges = request.form.get("reject_ranges", "false").lower() == "true"
    whisper_model = request.form.get("whisper_model", "base")
    workers = int(request.form.get("workers", "2"))
    media_root = request.form.get("media_root") or None
    output_name = request.form.get("output_name") or None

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
                on_log=on_log,
            )
            fcpxml_content = output_path.read_text(encoding="utf-8")
            log_q.put(json.dumps({
                "type": "result",
                "markers_count": count,
                "fcpxml": fcpxml_content,
                "filename": out_filename,
            }))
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
