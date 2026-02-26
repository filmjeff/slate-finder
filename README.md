# Slate Finder — Full Pipeline

Detect slates (clapperboards) in video footage and add markers directly to your FCPXML **without creating duplicate clips**. Markers are injected into existing clip elements.

## Workflow

```
FCPXML (export from Final Cut)  →  Scan video for slate claps  →  Add markers to clips  →  Import back to FCP
```

1. **Import FCPXML** — Parse your exported project
2. **Scan footage** — Use audio onset detection to find clap transients (slate is visible at clap)
3. **Add markers** — Inject `<marker>` elements into existing `asset-clip` / `clip` elements
4. **Export** — Output modified FCPXML for import into Final Cut Pro

## Installation

```bash
cd slate-finder
pip3 install -r requirements.txt
```

**Requires:** Python 3.8+, ffmpeg (for audio extraction from video).  
On some systems the command is `pip`; if `pip3` fails, try `python3 -m pip install -r requirements.txt`.

## Usage

### Mac-Style UI (easiest)

**Option A — Double-click:**  
Double-click `Slate Finder.command` in the slate-finder folder. It installs dependencies (if needed), starts the server, and opens the app in your browser.

**Option B — Terminal:**
```bash
cd slate-finder
pip3 install -r requirements.txt
python3 run_server.py
```
Your browser opens to http://127.0.0.1:5050 with a guided 3-step UI: (1) Drop FCPXML or .fcpxmld, (2) Configure options, (3) Run & download.

**Supported formats:** `.fcpxml`, `.xml`, and `.fcpxmld` (FCP package — drag the folder or use "Select .fcpxmld folder").

### CLI

```bash
# Basic — .fcpxml file or .fcpxmld package
python3 -m slate_finder.cli timeline.fcpxml -v
python3 -m slate_finder.cli "My Project.fcpxmld" -v

# Custom output path
python3 -m slate_finder.cli timeline.fcpxml -o output_markers.fcpxml -v

# Media paths in FCPXML may be absolute; if relative, specify root
python3 -m slate_finder.cli timeline.fcpxml --media-root /Volumes/MediaDrive -v

# Tune detection (fewer false positives)
python3 -m slate_finder.cli timeline.fcpxml --onset-delta 0.1 --min-gap 1.0 -v
```

## How It Works

- **Audio-based detection**: Uses librosa onset detection to find sharp transients (claps). The slate clapper produces a distinctive spike that we detect.
- **In-place markers**: Parses your FCPXML, finds all `asset-clip` / `clip` elements that reference each video asset, and adds `<marker>` children only where detections fall within the clip's source range.
- **No duplicates**: Your original event/project structure, assets, and clip refs are preserved. Only marker elements are added.

**Detection vs OCR:** Detection runs once per clip and returns timestamps (e.g. “slate at 7.8s”). OCR does **not** search the video again — it grabs 1–2 frames at those times and sends them to Vision API / Apple Vision. So we use the timestamps we already found; the Vision API only reads the frame we give it. After the first clip, production context (film name, director, etc.) is reused so we often need only one frame per slate, which speeds things up.

## FCPXML Marker Format

Markers use the standard FCPXML format:

```xml
<marker start="180000/90000s" duration="1/30s" value="Slate 1" />
```

`start` is relative to the clip's in-point (rational seconds).

## Optional: YOLO Visual Detection

For visual slate detection (instead of/in addition to audio), you can train or use a YOLOv8 model. Uncomment in `requirements.txt` and extend `slate_detector.py`. The pipeline structure supports plugging in alternative detection backends.

## Troubleshooting

- **`pip: command not found`** — Use `pip3` or `python3 -m pip install -r requirements.txt`.
- **`Could not open requirements file`** — Run the install from inside the project folder: `cd path/to/slate-finder` then `pip3 install -r requirements.txt`.
- **File not found / skipped clips** — FCPXML references media by path. If paths are relative, set **Media root** in the UI (or `--media-root` in CLI) to the folder that contains your footage.
- **Vision API rate limits** — Use fewer parallel workers (e.g. 1–2) when using an OpenAI API key so you stay under tokens-per-minute limits.
- **Whisper not available** — Install with `pip3 install openai-whisper`. First run downloads the model (~140 MB for base).

## License

MIT License — see [LICENSE](LICENSE).
