#!/usr/bin/env bash
set -euo pipefail

REPO_URL="https://github.com/CK5515/MP3RIPPER.git"
BRANCH="master"
APP_NAME="YouTube to MP3 Converter"
DESKTOP_ID="youtube-to-mp3-converter.desktop"

main() {
    local install_dir="${XDG_DATA_HOME:-$HOME/.local/share}/youtube-to-mp3-converter"
    local with_pot="ask"
    local use_here=0
    local script_dir=""

    if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
        script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    fi

    while [ $# -gt 0 ]; do
        case "$1" in
            --with-pot) with_pot="yes" ;;
            --no-pot) with_pot="no" ;;
            --here) use_here=1 ;;
            --dir)
                if [ $# -lt 2 ]; then
                    echo "Error: --dir requires a path." >&2
                    exit 1
                fi
                install_dir="$2"
                shift
                ;;
            -h|--help)
                cat <<'USAGE'
Usage: install.sh [--with-pot | --no-pot] [--here] [--dir <path>]

Installs YouTube to MP3 Converter (Music RIPPER), auto-installs missing
prerequisites, and creates Desktop and Applications menu shortcuts.
USAGE
                exit 0
                ;;
            *)
                echo "Unknown option: $1" >&2
                exit 1
                ;;
        esac
        shift
    done

    if [ "$use_here" -eq 1 ]; then
        if [ -z "$script_dir" ] || [ ! -f "$script_dir/main.py" ]; then
            echo "Error: --here must be run from inside the repository directory." >&2
            exit 1
        fi
        install_dir="$script_dir"
    fi

    echo "============================================================"
    echo "  Installing $APP_NAME"
    echo "  Install folder: $install_dir"
    echo "============================================================"
    echo ""

    export PATH="$HOME/.deno/bin:$HOME/.local/bin:$PATH"

    install_system_prereqs
    install_deno
    sync_repository "$install_dir" "$use_here"
    install_python_env "$install_dir"
    maybe_install_pot "$install_dir" "$with_pot"

    chmod +x "$install_dir/launcher.py" "$install_dir/install.sh" "$install_dir/setup.sh" \
             "$install_dir/run.sh" "$install_dir/uninstall.sh" 2>/dev/null || true

    create_shortcuts "$install_dir"

    echo ""
    echo "============================================================"
    echo "  Installation complete!"
    echo "  Double-click '$APP_NAME' on your Desktop"
    echo "  or find it in your Applications menu."
    echo "  Updates from GitHub are checked automatically on launch."
    echo "============================================================"
}

run_as_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        echo "Error: root privileges are needed to run: $*" >&2
        return 1
    fi
}

python_venv_ok() {
    command -v python3 >/dev/null 2>&1 \
        && python3 -c "import venv, ensurepip" >/dev/null 2>&1
}

install_system_prereqs() {
    local need_git=0 need_py=0 need_ffmpeg=0
    command -v git >/dev/null 2>&1 || need_git=1
    python_venv_ok || need_py=1
    command -v ffmpeg >/dev/null 2>&1 || need_ffmpeg=1

    if [ "$need_git" -eq 0 ] && [ "$need_py" -eq 0 ] && [ "$need_ffmpeg" -eq 0 ]; then
        echo "✓ git, python3 (with venv), and ffmpeg found"
        return 0
    fi

    echo "Installing missing system packages..."
    if command -v apt-get >/dev/null 2>&1; then
        local pkgs=()
        [ "$need_git" -eq 1 ] && pkgs+=(git)
        [ "$need_py" -eq 1 ] && pkgs+=(python3 python3-venv python3-pip)
        [ "$need_ffmpeg" -eq 1 ] && pkgs+=(ffmpeg)
        run_as_root apt-get update -qq
        run_as_root apt-get install -y "${pkgs[@]}"
    elif command -v dnf >/dev/null 2>&1; then
        local pkgs=()
        [ "$need_git" -eq 1 ] && pkgs+=(git)
        [ "$need_py" -eq 1 ] && pkgs+=(python3 python3-pip)
        [ "$need_ffmpeg" -eq 1 ] && pkgs+=(ffmpeg)
        run_as_root dnf install -y "${pkgs[@]}"
    elif command -v pacman >/dev/null 2>&1; then
        local pkgs=()
        [ "$need_git" -eq 1 ] && pkgs+=(git)
        [ "$need_py" -eq 1 ] && pkgs+=(python python-pip)
        [ "$need_ffmpeg" -eq 1 ] && pkgs+=(ffmpeg)
        run_as_root pacman -Sy --noconfirm --needed "${pkgs[@]}"
    elif command -v zypper >/dev/null 2>&1; then
        local pkgs=()
        [ "$need_git" -eq 1 ] && pkgs+=(git)
        [ "$need_py" -eq 1 ] && pkgs+=(python3 python3-pip)
        [ "$need_ffmpeg" -eq 1 ] && pkgs+=(ffmpeg)
        run_as_root zypper --non-interactive install "${pkgs[@]}"
    else
        echo "Error: Could not detect a supported package manager (apt, dnf, pacman, zypper)." >&2
        echo "Please install git, python3 (with venv), and ffmpeg manually, then re-run this installer." >&2
        exit 1
    fi

    command -v git >/dev/null 2>&1 || { echo "Error: git is still missing." >&2; exit 1; }
    python_venv_ok || { echo "Error: python3 venv support is still missing." >&2; exit 1; }
    command -v ffmpeg >/dev/null 2>&1 || { echo "Error: ffmpeg is still missing." >&2; exit 1; }
    echo "✓ System packages installed"
}

install_deno() {
    if command -v deno >/dev/null 2>&1; then
        echo "✓ Deno found ($(deno --version | head -1))"
        return 0
    fi
    echo "Installing Deno (required by yt-dlp for YouTube JS challenges)..."
    curl -fsSL https://deno.land/install.sh | sh -s -- -y --no-modify-path
    export PATH="$HOME/.deno/bin:$PATH"
    if command -v deno >/dev/null 2>&1; then
        echo "✓ Deno installed ($(deno --version | head -1))"
    else
        echo "⚠ Deno installation did not finish cleanly; downloads may fail until Deno is installed." >&2
    fi
}

sync_repository() {
    local install_dir="$1"
    local use_here="$2"

    if [ "$use_here" -eq 1 ]; then
        echo "✓ Using existing repository at $install_dir"
        return 0
    fi

    if [ -d "$install_dir/.git" ]; then
        echo "Updating existing installation..."
        git -C "$install_dir" remote set-url origin "$REPO_URL"
        if git -C "$install_dir" fetch --quiet origin "$BRANCH"; then
            if git -C "$install_dir" diff --quiet \
                && git -C "$install_dir" diff --cached --quiet \
                && git -C "$install_dir" merge-base --is-ancestor HEAD "origin/$BRANCH"; then
                git -C "$install_dir" merge --ff-only --quiet "origin/$BRANCH"
                echo "✓ Updated repository to latest $BRANCH"
            else
                echo "⚠ Existing install has local tracked changes or diverged history; keeping current files."
            fi
        else
            echo "⚠ Could not fetch updates; continuing with existing files."
        fi
    elif [ -e "$install_dir" ] && [ -n "$(ls -A "$install_dir" 2>/dev/null || true)" ]; then
        echo "Error: $install_dir already exists and is not a git clone of this repo." >&2
        echo "Move it aside or pass --dir <other-path>." >&2
        exit 1
    else
        mkdir -p "$(dirname "$install_dir")"
        echo "Cloning repository..."
        git clone --branch "$BRANCH" "$REPO_URL" "$install_dir"
        echo "✓ Repository cloned"
    fi
}

install_python_env() {
    local install_dir="$1"
    local venv_py="$install_dir/venv/bin/python"

    if [ ! -x "$venv_py" ]; then
        echo "Creating Python virtual environment..."
        rm -rf "$install_dir/venv"
        python3 -m venv "$install_dir/venv"
        echo "✓ Virtual environment created"
    else
        echo "✓ Virtual environment already exists"
    fi

    echo "Installing/updating Python packages..."
    "$venv_py" -m pip install --upgrade pip -q
    if [ -f "$install_dir/requirements.txt" ]; then
        "$venv_py" -m pip install -U --disable-pip-version-check -r "$install_dir/requirements.txt"
    else
        "$venv_py" -m pip install -U --disable-pip-version-check \
            flask qrcode pillow "yt-dlp[default]" bgutil-ytdlp-pot-provider
    fi
    echo "✓ Python packages ready"
}

maybe_install_pot() {
    local install_dir="$1"
    local mode="$2"
    local pot_dir="$install_dir/bgutil-ytdlp-pot-provider"

    if [ -d "$pot_dir" ]; then
        echo "✓ PO-token helper already installed"
        return 0
    fi
    if ! command -v deno >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1; then
        return 0
    fi
    if [ "$mode" = "no" ]; then
        return 0
    fi

    local do_install=0
    if [ "$mode" = "yes" ]; then
        do_install=1
    elif [ -r /dev/tty ] && [ -w /dev/tty ]; then
        echo ""
        local ans=""
        printf "Install the optional PO-token helper (helps if YouTube blocks downloads)? [y/N] " > /dev/tty
        read -r ans < /dev/tty || true
        if [[ "$ans" =~ ^[Yy] ]]; then
            do_install=1
        fi
    else
        echo "Skipping optional PO-token helper (re-run with --with-pot to install it later)."
    fi

    if [ "$do_install" -eq 1 ]; then
        local pv
        pv="$("$install_dir/venv/bin/python" -m pip show bgutil-ytdlp-pot-provider 2>/dev/null | awk '/^Version:/{print $2}' || true)"
        if [ -n "$pv" ] \
            && git clone --depth 1 --branch "$pv" https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git "$pot_dir" \
            && (cd "$pot_dir/server" && deno install --allow-scripts=npm:canvas --frozen); then
            echo "✓ PO-token helper installed (starts automatically with the app)"
        else
            echo "⚠ PO-token helper install failed; the app still works without it."
            rm -rf "$pot_dir"
        fi
    fi
}

create_shortcuts() {
    local install_dir="$1"
    local apps_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
    local desktop_dir="$HOME/Desktop"

    if command -v xdg-user-dir >/dev/null 2>&1; then
        local detected
        detected="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
        if [ -n "$detected" ]; then
            desktop_dir="$detected"
        fi
    fi

    mkdir -p "$apps_dir" "$desktop_dir"

    local exec_line="\"$install_dir/venv/bin/python\" \"$install_dir/launcher.py\""
    local icon_path="$install_dir/static/icon.png"
    local app_entry="$apps_dir/$DESKTOP_ID"
    local desktop_entry="$desktop_dir/$APP_NAME.desktop"

    local content
    content="[Desktop Entry]
Type=Application
Version=1.0
Name=$APP_NAME
Comment=Download YouTube and Spotify music as tagged MP3s
Exec=$exec_line
Path=$install_dir
Icon=$icon_path
Terminal=false
StartupNotify=true
Categories=AudioVideo;Audio;
"

    printf '%s' "$content" > "$app_entry"
    printf '%s' "$content" > "$desktop_entry"
    chmod +x "$app_entry" "$desktop_entry"

    # Mark Desktop launcher as trusted on GNOME / Cinnamon / Mint desktops
    if command -v gio >/dev/null 2>&1; then
        gio set "$desktop_entry" metadata::trusted true 2>/dev/null || true
    fi
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$apps_dir" 2>/dev/null || true
    fi

    echo "✓ Created Applications menu entry: $app_entry"
    echo "✓ Created Desktop shortcut: $desktop_entry"
}

main "$@"
