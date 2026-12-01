# Slate Finder

**Logs your takes inside Final Cut Pro, so you don't have to.**

Drag clips onto the Slate Finder panel in Final Cut Pro and it:

- **Reads the slate.** Finds the clapperboard in each clip and fills in Scene, Take and Reel.
- **Sets aside the dead time.** Listens for "Action" and "Cut" and marks everything outside them as rejected. Nothing is deleted.
- **Spots resets.** Marks where a take starts over without a new slate, and can reject the gap in between.

Slate Finder is free. If it saves you time, you can [buy me a coffee](https://buymeacoffee.com/b2fhmmps6yc).

## It runs on your Mac

As it comes, everything happens on your Mac: finding the slate, reading it, listening for "Action" and "Cut", and writing the result back to Final Cut Pro. There is no account, it works with no internet connection, and your footage is never uploaded.

It goes online only in these cases:

| When | What happens | How to avoid it |
|---|---|---|
| You choose **Claude** or **OpenAI** as the slate reader | Still frames of the slate are sent to that service with your own API key. No audio or video is sent. | Keep the default reader, Apple Vision. |
| You choose the **Tiny** or **Small** speech model | That model is downloaded once and kept on your Mac. | Keep the default, Base, which is built in. |
| Once a day, to look for a new version | It asks GitHub for the latest version number. Nothing about you or your footage is sent, and nothing is installed. | Untick *Check for Updates Automatically* in the Slate Finder menu. |

<img src="docs/welcome.png" width="420" alt="The Slate Finder welcome screen">

## What you need

- A Mac with Apple silicon (M1 or later), macOS 13 or later
- Final Cut Pro

## Install

1. Download the latest `Slate-Finder-….dmg` from the [Releases page](https://github.com/filmjeff/slate-finder/releases/latest).
2. Open it and drag **Slate Finder** to **Applications**.
3. Open Slate Finder once. It explains what it does and starts its engine.
4. Restart Final Cut Pro if it was open.

To update, download the new version and drag it to Applications again, replacing the old one.

## Use

1. Keep the Slate Finder app running. It is the engine; the panel in Final Cut Pro talks to it.
2. In Final Cut Pro, choose **Window ▸ Extensions ▸ Slate Finder**.
3. Drag clips, or a whole event, from the browser onto the panel.
4. When Final Cut Pro asks, choose **Replace** so the clips are updated in place. *Keep Both* makes duplicates.

The panel shows a log as it works, and ends with a tally of where Scene and Take came from: read from the slate, or completed from the clip name.

### Options

| Option | What it does |
|---|---|
| **Slate reader** | *Apple Vision* (default) reads on your Mac. *Claude* and *OpenAI* are better with handwriting but need your own API key, which is kept in your Keychain. |
| **Reject before "Action" and after "Cut"** | Marks the dead time at each end of a take as rejected. |
| **Speech model** | *Base* is built in. *Tiny* is faster, *Small* is more accurate; each downloads once. |
| **When a take resets** | *Do nothing*, *Add a marker*, or *Reject between the reset and the restart*. |

### How it decides

- **The slate** is found by the clap in the audio, then confirmed in the picture. If no slate is seen at any clap, the likeliest one is kept and marked unconfirmed in the log.
- **Scene and Take** are read from the slate and checked against the clip name. When the name reads as scene-take (`12G-3`), it fills gaps and settles disagreements, with a note in the log.
- **"Action" and "Cut"** called quietly, well off the microphone, are listened for a second time with the levels evened out. If either is not heard, that end of the clip is left alone and the log says so.
- **Resets** are found where "Action" is called again, or where the same run of dialogue repeats. Earlier attempts are never rejected, only the gap between them.

## If something goes wrong

- **The panel says the server is not running.** Click **Start Server** in the panel, or open the Slate Finder app, and leave the app open.
- **Slate Finder is not in Window ▸ Extensions.** Open the app once, then restart Final Cut Pro.
- **Scene or Take is blank or wrong.** The log says whether the slate was seen and read. Dark, distant or handwritten slates are the hard ones; naming clips `scene-take`, or choosing Claude as the reader, fills them in.
- **Clips were duplicated.** Choose **Replace**, not *Keep Both*, when Final Cut Pro asks.
- **Nothing was rejected on a clip.** "Action" or "Cut" was not heard on it; the log names which.

## For developers

The project is a Python engine (`slate_finder/`) with a local web server (`run_server.py`), and a Final Cut Pro workflow extension with its companion app (`extension/`).

Run the engine on its own, with a browser interface at http://127.0.0.1:5050 (needs Python 3 and ffmpeg):

```bash
pip3 install -r requirements.txt
```

```bash
python3 run_server.py
```

Or from the command line, on an exported `.fcpxml` or `.fcpxmld`:

```bash
python3 -m slate_finder.cli timeline.fcpxml --reject-ranges -v
```

Build the extension for development (needs Xcode and Apple's Workflow Extension SDK). This build runs the project folder with the Mac's own Python and ffmpeg:

```bash
cd extension && ./build.sh
```

Build the copy that is sent to other people. It carries its own Python, an LGPL ffmpeg built from source and the Base speech model, so the recipient needs nothing else:

```bash
cd extension && ./bundle_backend.sh
```

```bash
cd extension && ./release.sh
```

`release.sh` signs with a Developer ID and notarizes the disk image when a `slate-finder-notary` keychain profile exists; the one-time setup command is at the top of the script.

## License

MIT License. See [LICENSE](LICENSE). The licences of the software the app carries are listed in the app under *Slate Finder ▸ Acknowledgements…*.
