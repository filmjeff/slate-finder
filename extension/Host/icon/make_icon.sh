#!/bin/bash
# Regenerates the icons from make_icon.swift:
#   AppIcon.icns        the app (clapperboard on a rounded square)
#   ExtensionIcon.icns  the Final Cut extension (grey clapperboard alone)
set -euo pipefail
cd "$(dirname "$0")"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"

make_icns() {   # <1024 png> <output icns>
    local set; set="$(mktemp -d)/Icon.iconset"; mkdir -p "$set"
    for s in 16 32 128 256 512; do
        sips -z $s $s "$1" --out "$set/icon_${s}x${s}.png" >/dev/null
        d=$((s * 2)); sips -z $d $d "$1" --out "$set/icon_${s}x${s}@2x.png" >/dev/null
    done
    iconutil -c icns "$set" -o "$2"
    echo "Wrote $(pwd)/$2"
}

xcrun swift make_icon.swift
make_icns icon_1024.png AppIcon.icns
xcrun swift make_icon.swift glyph
make_icns glyph_1024.png ExtensionIcon.icns

# Disk image window background, as one file holding the 1x and 2x pictures.
xcrun swift make_dmg_background.swift 1 dmg_background.png
xcrun swift make_dmg_background.swift 2 dmg_background@2x.png
tiffutil -cathidpicheck dmg_background.png dmg_background@2x.png -out dmg_background.tiff 2>/dev/null
echo "Wrote $(pwd)/dmg_background.tiff"
