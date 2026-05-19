#!/bin/bash
# Get the directory where this script lives
cd "$(dirname "$0")"

# Activate virtual environment
source venv/bin/activate

# Run the Flask app (make sure main.py is in the same folder)
python main.py

# When Flask stops, keep terminal open (so user sees any error)
read -p "Press Enter to close..."
