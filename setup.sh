#!/bin/bash
echo "Setting up YouTube to MP3 Converter..."

# Create virtual environment if not exists
if [ ! -d "venv" ]; then
    python3 -m venv venv
    echo "✓ Virtual environment created"
else
    echo "✓ Virtual environment already exists"
fi

# Activate and install packages
source venv/bin/activate
pip install --upgrade pip

# Install Python dependencies
pip install flask pytubefix qrcode pillow yt-dlp
echo "✓ Python packages installed"

# Check for ffmpeg (required for yt-dlp audio conversion)
if ! command -v ffmpeg &> /dev/null; then
    echo "⚠️ ffmpeg is not installed. Please install it:"
    echo "   Ubuntu/Debian: sudo apt install ffmpeg"
    echo "   macOS: brew install ffmpeg"
    echo "   Windows: download from ffmpeg.org"
else
    echo "✓ ffmpeg found"
fi

# Check for Deno (required for yt-dlp JavaScript execution)
if ! command -v deno &> /dev/null; then
    echo "⚠️ Deno is not installed. Please install it:"
    echo "   Linux/macOS: curl -fsSL https://deno.land/install.sh | sh"
    echo "   Windows: winget install --id=DenoLand.Deno"
    echo "   After installation, restart your terminal or add ~/.deno/bin to PATH"
else
    echo "✓ Deno found ($(deno --version | head -1))"
fi

# Optional: check Node.js (alternative runtime)
if command -v node &> /dev/null; then
    echo "✓ Node.js found ($(node --version))"
else
    echo "ℹ️ Node.js not found (optional, Deno is preferred)"
fi

echo ""
echo "Setup complete! You can now run: ./run.sh"
read -p "Press Enter to exit..."
