#!/bin/bash
cd "$(dirname "$0")"
echo "Setting up YouTube to MP3 Converter..."
export PATH="$HOME/.deno/bin:$PATH"

# Create virtual environment if not exists
if [ ! -d "venv" ]; then
    python3 -m venv venv || { echo "❌ Could not create venv. On Ubuntu/Debian: sudo apt install python3-venv"; read -p "Press Enter to exit..."; exit 1; }
    echo "✓ Virtual environment created"
else
    echo "✓ Virtual environment already exists"
fi

source venv/bin/activate
pip install --upgrade pip -q

# yt-dlp[default] includes yt-dlp-ejs, which solves YouTube's JavaScript
# challenges (required since late 2025). bgutil-ytdlp-pot-provider lets
# yt-dlp fetch PO tokens if the optional token server is installed below.
pip install -U flask qrcode pillow "yt-dlp[default]" bgutil-ytdlp-pot-provider
echo "✓ Python packages installed"

# ffmpeg (required for MP3 conversion)
if ! command -v ffmpeg &> /dev/null; then
    echo "❌ ffmpeg is not installed (required). Install it with:"
    echo "   Ubuntu/Debian: sudo apt install ffmpeg"
    echo "   Fedora:        sudo dnf install ffmpeg"
    echo "   macOS:         brew install ffmpeg"
else
    echo "✓ ffmpeg found"
fi

# Deno (required: yt-dlp uses it to solve YouTube's JS challenges)
if ! command -v deno &> /dev/null; then
    echo "Deno is required and not installed."
    read -p "Install Deno now from deno.land? [Y/n] " ans
    if [[ ! "$ans" =~ ^[Nn] ]]; then
        curl -fsSL https://deno.land/install.sh | sh -s -- -y --no-modify-path
        export PATH="$HOME/.deno/bin:$PATH"
    fi
fi
if command -v deno &> /dev/null; then
    echo "✓ Deno found ($(deno --version | head -1))"
else
    echo "❌ Deno missing. Install: curl -fsSL https://deno.land/install.sh | sh"
fi

# Optional: PO-token server. Only needed if YouTube starts answering
# "Sign in to confirm you're not a bot" / HTTP 403 for your connection.
if command -v deno &> /dev/null && command -v git &> /dev/null && [ ! -d "bgutil-ytdlp-pot-provider" ]; then
    echo ""
    read -p "Install the optional PO-token helper (recommended if downloads get blocked)? [y/N] " ans
    if [[ "$ans" =~ ^[Yy] ]]; then
        PV=$(pip show bgutil-ytdlp-pot-provider | awk '/^Version/{print $2}')
        if git clone --depth 1 --branch "$PV" https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git \
           && (cd bgutil-ytdlp-pot-provider/server && deno install --allow-scripts=npm:canvas --frozen); then
            echo "✓ PO-token helper installed (starts automatically with run.sh)"
        else
            echo "⚠️ PO-token helper install failed; the app still works without it"
            rm -rf bgutil-ytdlp-pot-provider
        fi
    fi
fi

chmod +x run.sh 2>/dev/null
echo ""
echo "Setup complete! You can now run: ./run.sh"
read -p "Press Enter to exit..."
