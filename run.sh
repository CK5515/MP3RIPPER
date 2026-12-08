#!/bin/bash
# Get the directory where this script lives
cd "$(dirname "$0")"
export PATH="$HOME/.deno/bin:$PATH"

if [ ! -d "venv" ]; then
    echo "Please run setup.sh first."
    read -p "Press Enter to close..."
    exit 1
fi

# Activate virtual environment
source venv/bin/activate

# YouTube changes often; yt-dlp ships fixes within days. Keep it current.
echo "Checking for yt-dlp updates..."
timeout 60 pip install -U -q --disable-pip-version-check "yt-dlp[default]" \
    || echo "(update check skipped - offline?)"

# Run the Flask app
python main.py

# When Flask stops, keep terminal open (so user sees any error)
read -p "Press Enter to close..."
