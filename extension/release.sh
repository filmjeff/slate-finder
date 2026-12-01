#!/bin/bash
# Makes the copy of Slate Finder you can send to other people:
# a self-contained app, signed with a Developer ID, in a notarized disk image.
#
#   ./bundle_backend.sh      once, to build the engine the app carries
#   ./release.sh             build, sign, package → dist/Slate Finder.dmg
#
# Notarization needs Apple credentials, stored once in the keychain with:
#   xcrun notarytool store-credentials slate-finder-notary \
#       --apple-id <your Apple ID> --team-id <team id>
# (it asks for an app-specific password from account.apple.com).
# Without that profile the script still produces a signed disk image, but
# other Macs will refuse to open it until it has been notarized.
set -euo pipefail
cd "$(dirname "$0")"

IDENTITY="${SIGN_IDENTITY:-$(security find-identity -v -p codesigning | awk -F'"' '/Developer ID Application/ {print $2; exit}')}"
[ -n "$IDENTITY" ] || { echo "No Developer ID Application certificate found."; exit 1; }
PROFILE="${NOTARY_PROFILE:-slate-finder-notary}"
APP="build/Slate Finder.app"
APPEX="$APP/Contents/PlugIns/SlateFinderExtension.appex"
DMG="dist/Slate Finder.dmg"

BUNDLE_BACKEND=1 ./build.sh

echo "Signing the bundled engine…"
BACKEND="$APP/Contents/Resources/backend"
find "$BACKEND" -name __pycache__ -type d -prune -exec rm -rf {} +
# Every compiled file inside must carry the signature, libraries first.
find "$BACKEND" -type f \( -name "*.so" -o -name "*.dylib" \) -print0 \
    | xargs -0 -n 40 -P 6 codesign --force --timestamp --options runtime --sign "$IDENTITY" 2>/dev/null
find "$BACKEND" -type f -perm +111 ! -name "*.so" ! -name "*.dylib" -print0 \
    | while IFS= read -r -d '' f; do
        if file -b "$f" | grep -q "Mach-O"; then
            codesign --force --timestamp --options runtime \
                --entitlements Host/Backend.entitlements --sign "$IDENTITY" "$f"
        fi
      done

echo "Signing the app with: $IDENTITY"
codesign --force --timestamp --options runtime \
    --entitlements Extension/Extension.entitlements --sign "$IDENTITY" "$APPEX"
codesign --force --timestamp --options runtime --sign "$IDENTITY" "$APP"
codesign --verify --deep --strict "$APP"

echo "Building the disk image…"
VOLUME="Slate Finder"
STAGE="$(mktemp -d)"
RW="$(mktemp -d)/rw.dmg"
trap 'rm -rf "$STAGE" "$(dirname "$RW")"' EXIT
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
mkdir "$STAGE/.background"
cp Host/icon/dmg_background.tiff "$STAGE/.background/background.tiff"
mkdir -p dist && rm -f "$DMG"

# A writable image first, so Finder can be asked to lay the window out:
# the app on the left, Applications on the right, the arrow between them.
[ -d "/Volumes/$VOLUME" ] && hdiutil detach -quiet "/Volumes/$VOLUME" || true
hdiutil create -quiet -volname "$VOLUME" -srcfolder "$STAGE" -format UDRW -fs HFS+ "$RW"
hdiutil attach -quiet -noautoopen "$RW"
if ! osascript <<APPLESCRIPT
tell application "Finder"
    tell disk "$VOLUME"
        open
        delay 1
        set current view of container window to icon view
        set toolbar visible of container window to false
        set statusbar visible of container window to false
        set bounds of container window to {200, 140, 860, 568}
        set opts to icon view options of container window
        set arrangement of opts to not arranged
        set icon size of opts to 128
        set text size of opts to 13
        set background picture of opts to file ".background:background.tiff"
        set position of item "Slate Finder.app" of container window to {180, 180}
        set position of item "Applications" of container window to {480, 180}
        close
        open
        update without registering applications
        delay 2
        close
    end tell
end tell
APPLESCRIPT
then
    echo "WARNING: Finder could not lay out the window; the disk image will open as a plain folder."
fi
sync
hdiutil detach -quiet "/Volumes/$VOLUME"
hdiutil convert -quiet "$RW" -format ULMO -o "$DMG"
codesign --force --timestamp --sign "$IDENTITY" "$DMG"

if xcrun notarytool history --keychain-profile "$PROFILE" >/dev/null 2>&1; then
    echo "Notarizing (this takes a few minutes)…"
    xcrun notarytool submit "$DMG" --keychain-profile "$PROFILE" --wait
    xcrun stapler staple "$DMG"
    spctl --assess --type open --context context:primary-signature -v "$DMG" || true
else
    echo
    echo "NOT NOTARIZED: no '$PROFILE' keychain profile. See the top of this script."
fi

echo
ls -lh "$DMG"
