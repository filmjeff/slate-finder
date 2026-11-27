#!/usr/bin/env python3
"""Run the Slate Finder app — opens a Mac-style UI in your browser."""

import os
import sys
import threading
import webbrowser
from pathlib import Path

# Ensure package is on path
sys.path.insert(0, str(Path(__file__).parent))

from slate_finder.server import app
from slate_finder.slate_detector import _get_ffmpeg
from slate_finder.slate_reader import available_backends, is_ocr_available
from slate_finder.speech_detector import is_whisper_available


def open_browser():
    import time
    time.sleep(1.2)
    webbrowser.open("http://127.0.0.1:5050")


if __name__ == "__main__":
    print("Starting Slate Finder...")
    try:
        ffmpeg = _get_ffmpeg()
        print(f"ffmpeg: {ffmpeg}")
    except RuntimeError as e:
        print(f"ERROR: {e}")
        sys.exit(1)
    backends = available_backends()
    if backends:
        labels = {"vision_api": "Vision API (OpenAI)", "apple_vision": "Apple Vision (macOS)", "easyocr": "EasyOCR"}
        print("OCR backends: " + ", ".join(labels.get(b, b) for b in backends))
    else:
        print("OCR: no backends found (scene/take disabled)")
        print("  Install one: pip3 install openai  OR  pip3 install easyocr")
    if is_whisper_available():
        print("whisper: available (Action/Cut reject ranges enabled)")
    else:
        print("whisper: not found (reject ranges disabled)")
        print("  Install: pip3 install openai-whisper")
    # The Final Cut workflow extension's companion app starts the server
    # headless; the panel inside Final Cut is the UI in that case.
    if os.environ.get("SLATE_FINDER_NO_BROWSER") == "1":
        print("Serving on http://127.0.0.1:5050 (no browser).")
    else:
        print("Opening http://127.0.0.1:5050 in your browser.")
        print("(If it doesn't open, go there manually.)")
        threading.Timer(1.0, open_browser).start()
    print()
    app.run(host="127.0.0.1", port=5050, debug=False, use_reloader=False)
