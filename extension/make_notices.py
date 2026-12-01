"""Write the acknowledgements file a distribution build ships with.

Run with the bundled Python, so it lists exactly the packages inside the app:
    backend/python/bin/python3 -I make_notices.py <ffmpeg licence> <output.txt>

Each package's licence text is copied from its own metadata.
"""
import sys
from importlib import metadata
from pathlib import Path

ffmpeg_licence, output = Path(sys.argv[1]), Path(sys.argv[2])
RULE = "=" * 78

parts = [
    "Slate Finder — Acknowledgements",
    "",
    "Slate Finder includes the open-source software listed below. Each is",
    "the work of its own authors and is distributed under its own licence,",
    "reproduced here.",
    "",
    RULE, "FFmpeg 8.0.1 (ffmpeg, ffprobe)", RULE,
    "Licence: GNU Lesser General Public License, version 2.1 or later.",
    "Built without GPL or non-free components. Source code:",
    "https://ffmpeg.org/releases/ffmpeg-8.0.1.tar.xz",
    "The build configuration is in extension/bundle_backend.sh of the Slate",
    "Finder source. ffmpeg and ffprobe are separate programs inside the app",
    "(Contents/Resources/backend/bin) and may be replaced with your own build.",
    "",
    ffmpeg_licence.read_text(errors="replace") if ffmpeg_licence.exists() else "",
    RULE, f"Python {sys.version.split()[0]}", RULE,
]
py_licence = Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt"
parts.append(py_licence.read_text(errors="replace") if py_licence.exists()
             else "Python Software Foundation License. https://docs.python.org/3/license.html")

SKIP = {"pip", "setuptools", "wheel"}
dists = sorted(metadata.distributions(), key=lambda d: (d.metadata["Name"] or "").lower())
seen = set()
for dist in dists:
    name = dist.metadata["Name"]
    if not name or name.lower() in SKIP or name.lower() in seen:
        continue
    seen.add(name.lower())
    declared = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
    if len(declared) > 200 or "\n" in declared:
        declared = ""       # a whole licence pasted into the field; the file follows
    if not declared:
        declared = "; ".join(c.split("::")[-1].strip() for c in dist.metadata.get_all("Classifier") or []
                             if c.startswith("License ::"))
    parts += ["", RULE, f"{name} {dist.version}", RULE]
    if declared:
        parts.append(f"Licence: {declared}")
    home = dist.metadata.get("Home-page") or next(
        (u.split(",", 1)[1].strip() for u in dist.metadata.get_all("Project-URL") or [] if "," in u), "")
    if home:
        parts.append(home)
    texts = []
    for f in dist.files or []:
        parts_lower = [p.lower() for p in f.parts]
        if ".dist-info" in str(f) and any(
                p.startswith(("license", "licence", "copying", "notice")) for p in parts_lower[-1:]):
            try:
                texts.append(Path(dist.locate_file(f)).read_text(errors="replace").strip())
            except OSError:
                pass
    for f in dist.files or []:
        if ".dist-info" in str(f) and "licenses" in [p.lower() for p in f.parts[:-1]]:
            try:
                t = Path(dist.locate_file(f)).read_text(errors="replace").strip()
                if t not in texts:
                    texts.append(t)
            except OSError:
                pass
    if texts:
        parts += [""] + ["\n\n".join(texts)]

output.write_text("\n".join(parts) + "\n")
print(f"Acknowledgements: {len(seen)} Python packages, {output.stat().st_size // 1024} KB")
