#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")"
echo "Slate Finder"
echo "============"
echo ""

# Kill any existing server on port 5050
lsof -ti:5050 | xargs kill -9 2>/dev/null && echo "Stopped previous server." && sleep 1

# Clear bytecode cache
find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null

pip3 install -q -r requirements.txt 2>/dev/null
python3 run_server.py
echo ""
echo "Server stopped. You can close this window."
