#!/bin/bash
# Builds "Slate Finder.app" (companion app + Final Cut Pro workflow extension)
# into extension/build/ and registers the extension with macOS.
#
#   ./build.sh                 build, sign and register
#   SIGN_IDENTITY="…" ./build.sh   sign with a specific identity (default: first
#                                  "Apple Development" identity, else ad-hoc)
#
# Requires Xcode and the Workflow Extension SDK
# (/Library/Developer/SDKs/WorkflowExtensionSDK.sdk).
set -euo pipefail
cd "$(dirname "$0")"

export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
WF_SDK="/Library/Developer/SDKs/WorkflowExtensionSDK.sdk"
[ -d "$WF_SDK" ] || { echo "Workflow Extension SDK not found at $WF_SDK"; exit 1; }

MACOS_SDK="$(xcrun --sdk macosx --show-sdk-path)"
TARGET="$(uname -m)-apple-macos13.0"
PROJECT_DIR="$(cd .. && pwd)"
APP="build/Slate Finder.app"
APPEX="$APP/Contents/PlugIns/SlateFinderExtension.appex"

if [ -z "${SIGN_IDENTITY:-}" ]; then
    SIGN_IDENTITY="$(security find-identity -v -p codesigning | awk '/Apple Development/ {print $2; exit}')"
    SIGN_IDENTITY="${SIGN_IDENTITY:--}"
fi

rm -rf build
mkdir -p "$APP/Contents/MacOS" "$APPEX/Contents/MacOS"

echo "Compiling companion app…"
xcrun swiftc -O -swift-version 5 -sdk "$MACOS_SDK" -target "$TARGET" \
    -module-name SlateFinderHost \
    Host/main.swift Host/Welcome.swift Host/Support.swift Host/Updates.swift -o "$APP/Contents/MacOS/Slate Finder"

echo "Compiling workflow extension…"
# Entry point comes from Apple's libProExtension.a (_ProExtensionMain), which
# instantiates the view controller named in the extension's Info.plist.
xcrun swiftc -O -swift-version 5 -sdk "$MACOS_SDK" -target "$TARGET" \
    -module-name SlateFinderExtension -parse-as-library -application-extension \
    -import-objc-header Extension/Bridging-Header.h \
    -I "$WF_SDK/usr/include" -L "$WF_SDK/usr/lib" -lProExtension \
    -Xlinker -e -Xlinker _ProExtensionMain \
    Extension/SlateFinderViewController.swift \
    -o "$APPEX/Contents/MacOS/SlateFinderExtension"

cp Host/Info.plist "$APP/Contents/Info.plist"
mkdir -p "$APP/Contents/Resources"
cp Host/icon/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
# Final Cut shows the extension's own icon in its Extensions menu.
mkdir -p "$APPEX/Contents/Resources"
cp Host/icon/ExtensionIcon.icns "$APPEX/Contents/Resources/ExtensionIcon.icns"
cp Extension/Info.plist "$APPEX/Contents/Info.plist"
# A distribution build carries its own backend (see bundle_backend.sh).
if [ "${BUNDLE_BACKEND:-0}" = "1" ]; then
    [ -x backend/python/bin/python3 ] || { echo "No backend/ — run ./bundle_backend.sh first"; exit 1; }
    [ -f backend/models/base.pt ] || { echo "No speech model in backend/ — run ./bundle_backend.sh again"; exit 1; }
    echo "Copying bundled backend…"
    mkdir -p "$APP/Contents/Resources"
    # Refresh the source so the bundle always matches the project.
    rm -rf backend/app && mkdir -p backend/app
    rsync -a --exclude __pycache__ ../slate_finder ../static ../run_server.py ../LICENSE backend/app/
    rsync -a backend/ "$APP/Contents/Resources/backend/"
    # Licences of everything the app carries, and Slate Finder's own.
    backend/python/bin/python3 -I make_notices.py backend/bin/FFMPEG-LICENSE.txt \
        "$APP/Contents/Resources/Acknowledgements.txt"
    cp ../LICENSE "$APP/Contents/Resources/LICENSE.txt"
fi
# Tell the companion app where run_server.py lives.
/usr/libexec/PlistBuddy -c "Set :SlateFinderProjectPath $PROJECT_DIR" "$APP/Contents/Info.plist"

echo "Signing with: $SIGN_IDENTITY"
codesign --force --sign "$SIGN_IDENTITY" --entitlements Extension/Extension.entitlements "$APPEX"
codesign --force --sign "$SIGN_IDENTITY" "$APP"

echo "Registering extension…"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
"$LSREGISTER" -f "$APP" || true
pluginkit -a "$APPEX" || true

echo
echo "Built: $(pwd)/$APP"
pluginkit -m -v -p com.apple.FinalCut.WorkflowExtension | grep -i slatefinder \
    || echo "Extension not listed yet — open the app once, then restart Final Cut Pro."
