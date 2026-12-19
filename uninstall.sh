#!/usr/bin/env bash
set -euo pipefail

APP_NAME="YouTube to MP3 Converter"
DESKTOP_ID="youtube-to-mp3-converter.desktop"
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/youtube-to-mp3-converter"
STATE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/youtube-to-mp3-converter"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_DIR="$HOME/Desktop"
ASSUME_YES=0

while [ $# -gt 0 ]; do
    case "$1" in
        -y|--yes) ASSUME_YES=1 ;;
        --dir)
            if [ $# -lt 2 ]; then echo "Error: --dir requires a path." >&2; exit 1; fi
            INSTALL_DIR="$2"
            shift
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
    shift
done

if command -v xdg-user-dir >/dev/null 2>&1; then
    detected="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
    [ -n "$detected" ] && DESKTOP_DIR="$detected"
fi

rm -f "$APPS_DIR/$DESKTOP_ID" "$DESKTOP_DIR/$APP_NAME.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" 2>/dev/null || true
fi
rm -rf "$STATE_DIR"
echo "✓ Removed shortcuts and launcher cache"

if [ -d "$INSTALL_DIR" ]; then
    if [ "$ASSUME_YES" -eq 1 ]; then
        rm -rf "$INSTALL_DIR"
        echo "✓ Removed $INSTALL_DIR"
    elif [ -r /dev/tty ] && [ -w /dev/tty ]; then
        printf "Delete install folder %s? [y/N] " "$INSTALL_DIR" > /dev/tty
        read -r ans < /dev/tty || true
        if [[ "$ans" =~ ^[Yy] ]]; then
            rm -rf "$INSTALL_DIR"
            echo "✓ Removed $INSTALL_DIR"
        else
            echo "Kept $INSTALL_DIR"
        fi
    else
        echo "Kept $INSTALL_DIR (re-run with --yes to remove it)"
    fi
fi

echo "Uninstall complete. Shared tools (python3, git, ffmpeg, deno) were left installed."
