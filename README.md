# Slate Finder — Full Pipeline

Detect slates (clapperboards) in video footage and add markers directly to your FCPXML **without creating duplicate clips**. Markers are injected into existing clip elements.

Slate Finder is free. If it saves you time, you can [buy me a coffee](https://buymeacoffee.com/b2fhmmps6yc).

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

## Final Cut Pro Workflow Extension

`extension/` contains a panel that runs inside Final Cut Pro (Window ▸ Extensions ▸ Slate Finder), so there is no export / browser / re-import round trip.

```bash
cd extension
./build.sh
```

This builds `extension/build/Slate Finder.app` and registers the extension. Restart Final Cut Pro the first time.

- **Slate Finder.app** is the companion app. It starts `run_server.py` (no browser) and must stay running; the panel's **Start Server** button opens it for you.
- **The panel** is sandboxed and does no analysis itself. Drag clips or an event from the Final Cut browser onto it; it posts their FCPXML to the local server and shows the log. The slate, "Action" and "Cut" are located automatically (no search window to set).
- **Results** are saved to `~/Movies/Slate Finder/` and imported into the library and event the clips came from (found by matching the media in the open libraries), in the copy of Final Cut Pro the panel is running in. Untick *Import the result automatically* to drag the result chip onto an event yourself instead.

**Slate reader.** The panel's *Slate reader* menu chooses who reads the slate:

- **Apple Vision** — on this Mac, free, no key. Weak on handwritten slates.
- **Claude** — needs an Anthropic API key (`slate_finder/claude_reader.py`, model `claude-opus-5-5`). Also reports when no slate is in the frame.
- **OpenAI** — needs an OpenAI API key (the original GPT-4o-mini backend, plus its batch review).

Keys are typed into the panel and stored in the login Keychain, one per provider; they are sent only to the local server, which passes them to the provider. If a call fails, the clip falls back to Apple Vision.

Requires Xcode and Apple's Workflow Extension SDK.

### Resets within a take

*When a take resets* chooses what happens: **Do nothing** (resets are not looked for), **Add a marker**, or **Reject between the reset and the restart** (marker plus a reject range over the dead time). For the last two, the whole clip is transcribed (clips up to 20 minutes) to find restarts where the camera kept rolling:

- **"Action" called again** → marker `Reset: Action called again`. If a reset call ("reset", "back to one", "going again", "still rolling") was heard before it, the stretch from that call to the new "Action" is rejected.
- **Dialogue repeating** (the same run of five or more words, at least 8 seconds later) → marker `Reset? Dialogue repeats`. In reject mode the dead time runs from the reset call, or an actor stopping themselves ("I'm sorry", "my bad"), to one second before the restart. If nothing of the kind was heard, it runs from where the talking stopped before the restart.
- Earlier attempts are never rejected, only the gap between them.

### Scene / take correction

Slate readings are repaired toward `<scene number><setup letter>` / `<take>` (e.g. `1ŽĞ` → `12G`), then checked against the clip and file name. When the name reads as scene-take (`12G-3`), it fills gaps, fixes look-alike misreads (`126` → `12G`) and wins outright conflicts, with a warning in the log.

### Sending Slate Finder to someone else

The development build runs this folder with the Mac's own Python and Homebrew's ffmpeg, so it only works here. A distribution build carries its own engine instead (Apple silicon only):

```bash
cd extension
./bundle_backend.sh   # once: standalone Python + packages, and an LGPL ffmpeg built from source
./release.sh          # build, sign with the Developer ID, package → dist/Slate Finder.dmg
```

`release.sh` notarizes the disk image when a `slate-finder-notary` keychain profile exists (see the top of the script for the one-time `notarytool store-credentials` command). Without notarization other Macs will refuse to open it.

The recipient drags Slate Finder to Applications, opens it once, and finds it in Final Cut Pro under Window ▸ Extensions. The speech model (about 140 MB for Base) downloads the first time a clip is processed. `./build.sh` on its own goes back to the development build.
