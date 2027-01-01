#!/usr/bin/env bash
# Install Voice Notes on a Raspberry Pi (64-bit Raspberry Pi OS).
# Run from anywhere:  bash deploy/install-pi.sh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "Installing Voice Notes in $PROJECT_DIR"

sudo apt update
sudo apt install -y python3-venv libportaudio2 alsa-utils

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo
echo "Done. Start the server with:"
echo "  cd $PROJECT_DIR"
echo "  .venv/bin/python app.py --host 0.0.0.0 --port 8000 --whisper-model tiny"
