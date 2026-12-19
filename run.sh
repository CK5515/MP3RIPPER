#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_PY="$SCRIPT_DIR/venv/bin/python"

if [ ! -x "$VENV_PY" ]; then
    echo "YouTube to MP3 Converter is not set up yet. Run setup.sh or install.sh first." >&2
    exit 1
fi

exec "$VENV_PY" "$SCRIPT_DIR/launcher.py" "$@"
