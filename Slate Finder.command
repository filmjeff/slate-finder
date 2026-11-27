#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

# Navigate to the folder containing this script
cd "$(dirname "$0")"
APP_DIR="$(pwd)"

# Show a starting notification (non-blocking)
osascript -e 'display notification "Checking dependencies…" with title "Slate Finder"' 2>/dev/null

echo "Slate Finder"
echo "============"
echo ""

# Check for Python 3
if ! command -v python3 &>/dev/null; then
    osascript -e 'display alert "Python 3 required" message "Slate Finder needs Python 3.\n\nInstall it from:\nhttps://www.python.org/downloads/\n\nOr install Homebrew and run: brew install python3" as critical'
    echo "ERROR: python3 not found. Install Python 3 from https://www.python.org/downloads/"
    read -p "Press Enter to close…"
    exit 1
fi

# Check for pip (pip3 or python3 -m pip)
PIP_CMD=""
if command -v pip3 &>/dev/null; then
    PIP_CMD="pip3"
elif python3 -m pip --version &>/dev/null 2>&1; then
    PIP_CMD="python3 -m pip"
else
    osascript -e 'display alert "pip not found" message "Slate Finder needs pip to install dependencies.\n\nTry: python3 -m ensurepip --upgrade\n\nOr reinstall Python 3 with pip included." as critical'
    echo "ERROR: pip3 not found. Run: python3 -m ensurepip --upgrade"
    read -p "Press Enter to close…"
    exit 1
fi

# Kill any existing server on port 5050
if lsof -ti:5050 &>/dev/null; then
    lsof -ti:5050 | xargs kill -9 2>/dev/null
    echo "Stopped previous server."
    sleep 1
fi

# Clear bytecode cache
find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null

# Install dependencies
echo "Installing dependencies…"
if ! $PIP_CMD install -q -r requirements.txt 2>/dev/null; then
    # Try without -q to see errors
    echo ""
    echo "Dependency install failed. Trying again with output:"
    if ! $PIP_CMD install -r requirements.txt; then
        osascript -e "display alert \"Install failed\" message \"Could not install dependencies. Make sure you're connected to the internet.\n\nOpen Terminal and run:\ncd \"$APP_DIR\"\n$PIP_CMD install -r requirements.txt\n\nThen double-click Slate Finder again.\" as critical"
        echo ""
        read -p "Press Enter to close…"
        exit 1
    fi
fi
echo "Dependencies OK."
echo ""

# Start the server (opens browser automatically)
osascript -e 'display notification "Opening Slate Finder…" with title "Slate Finder"' 2>/dev/null
python3 run_server.py
EXIT_CODE=$?

echo ""
if [ $EXIT_CODE -ne 0 ]; then
    osascript -e "display alert \"Slate Finder stopped\" message \"The server exited with an error. Check the Terminal for details.\n\nCommon fix: Install ffmpeg — brew install ffmpeg\" as warning"
    read -p "Press Enter to close…"
fi
echo "Server stopped. You can close this window."
exit $EXIT_CODE
