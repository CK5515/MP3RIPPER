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
pip install flask pytubefix
pip install qrcode
echo ""
echo "Setup complete! You can now run: ./run.sh"
read -p "Press Enter to exit..."
