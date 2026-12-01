#!/bin/bash
# Builds extension/backend/ — the self-contained engine a distribution build
# of Slate Finder carries, so the recipient needs no Python, Homebrew or ffmpeg:
#
#   backend/python/   a relocatable CPython with the dependencies installed
#   backend/bin/      ffmpeg and ffprobe, built here from source (LGPL)
#   backend/models/   the Base speech model, so the app works with no internet
#   backend/app/      the Slate Finder source (refreshed by build.sh)
#
# Run once (it downloads about 180 MB plus the Python packages and compiles
# ffmpeg), then:  BUNDLE_BACKEND=1 ./build.sh
set -euo pipefail
cd "$(dirname "$0")"

[ "$(uname -m)" = "arm64" ] || { echo "This script builds for Apple silicon only."; exit 1; }

PY_TAG="20261124"
PY_FILE="cpython-3.12.16+${PY_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PY_FILE//+/%2B}"
PY_SHA="9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f"

FF_VER="8.0.1"
FF_FILE="ffmpeg-${FF_VER}.tar.xz"
FF_URL="https://ffmpeg.org/releases/${FF_FILE}"

CACHE="$(pwd)/backend-cache"
OUT="$(pwd)/backend"
mkdir -p "$CACHE" "$OUT/bin"

# ── Python ────────────────────────────────────────────────────────────────
if [ ! -x "$OUT/python/bin/python3" ]; then
    [ -f "$CACHE/$PY_FILE" ] || curl -fL --progress-bar -o "$CACHE/$PY_FILE" "$PY_URL"
    echo "$PY_SHA  $CACHE/$PY_FILE" | shasum -a 256 -c -
    tar -xzf "$CACHE/$PY_FILE" -C "$OUT"          # unpacks to backend/python
fi
PY="$OUT/python/bin/python3"
"$PY" -I -m pip install --no-warn-script-location --upgrade pip
"$PY" -I -m pip install --no-warn-script-location -r requirements-app.txt
cp "$("$PY" -I -c 'import certifi; print(certifi.where())')" "$OUT/cacert.pem"

# ── ffmpeg (LGPL: no --enable-gpl, no --enable-nonfree) ───────────────────
if [ ! -x "$OUT/bin/ffmpeg" ]; then
    [ -f "$CACHE/$FF_FILE" ] || curl -fL --progress-bar -o "$CACHE/$FF_FILE" "$FF_URL"
    rm -rf "$CACHE/ffmpeg-$FF_VER" && tar -xJf "$CACHE/$FF_FILE" -C "$CACHE"
    ( cd "$CACHE/ffmpeg-$FF_VER"
      # Native decoders only, so there is nothing else to link or license.
      # zlib is the one exception: it ships with macOS and PNG needs it.
      ./configure --prefix="$CACHE/ffmpeg-out" \
          --disable-debug --disable-doc --disable-ffplay \
          --disable-shared --enable-static \
          --disable-autodetect --enable-videotoolbox --enable-audiotoolbox \
          --enable-zlib \
          --disable-x86asm --extra-cflags="-mmacosx-version-min=13.0" \
          --extra-ldflags="-mmacosx-version-min=13.0" >/dev/null
      make -j"$(sysctl -n hw.ncpu)" >/dev/null
      make install >/dev/null )
    cp "$CACHE/ffmpeg-out/bin/ffmpeg" "$CACHE/ffmpeg-out/bin/ffprobe" "$OUT/bin/"
    cp "$CACHE/ffmpeg-$FF_VER/COPYING.LGPLv2.1" "$OUT/bin/FFMPEG-LICENSE.txt"
fi

# ── Speech model ──────────────────────────────────────────────────────────
# Whisper "base" (MIT licence), the default.  Carrying it means nothing is
# downloaded when the app is first used.  The checksum is part of its address.
MODEL_SHA="ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e"
MODEL_URL="https://openaipublic.azureedge.net/main/whisper/models/${MODEL_SHA}/base.pt"
mkdir -p "$OUT/models"
if [ ! -f "$OUT/models/base.pt" ]; then
    if [ ! -f "$CACHE/base.pt" ]; then
        if [ -f "$HOME/.cache/whisper/base.pt" ]; then
            cp "$HOME/.cache/whisper/base.pt" "$CACHE/base.pt"
        else
            curl -fL --progress-bar -o "$CACHE/base.pt" "$MODEL_URL"
        fi
    fi
    echo "$MODEL_SHA  $CACHE/base.pt" | shasum -a 256 -c -
    cp "$CACHE/base.pt" "$OUT/models/base.pt"
fi

# ── Trim ──────────────────────────────────────────────────────────────────
find "$OUT/python" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$OUT/python" -type d \( -name tests -o -name test \) -path "*site-packages*" -prune -exec rm -rf {} + 2>/dev/null || true

echo
"$OUT/bin/ffmpeg" -version | head -1
# Slate frames are written as PNG; without zlib ffmpeg cannot, and every
# slate reader then fails silently.
"$OUT/bin/ffmpeg" -hide_banner -encoders 2>/dev/null | grep -q " png " \
    || { echo "ERROR: this ffmpeg build cannot write PNG"; exit 1; }
[ -f "$OUT/models/base.pt" ] || { echo "ERROR: the speech model is missing"; exit 1; }
"$PY" -I -c 'import whisper, librosa, lxml, flask, anthropic, openai, Vision, PIL; print("python deps: ok")'
du -sh "$OUT"
