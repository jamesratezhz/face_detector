#!/bin/sh
# Install Voice Notes on a Raspberry Pi (64-bit Raspberry Pi OS).
# Run from anywhere:  sh deploy/install-pi.sh
set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_DIR"

ARCH="$(uname -m)"
if [ "$ARCH" != "aarch64" ]; then
    echo "WARNING: detected architecture '$ARCH'."
    echo "The offline Whisper engine needs 64-bit Raspberry Pi OS (aarch64)."
    echo "On 32-bit systems the install will fail at faster-whisper."
    echo
fi

echo "Installing Voice Notes in $PROJECT_DIR"

sudo apt update
sudo apt install -y python3-venv libportaudio2 alsa-utils libgomp1

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo
echo "Done. Start the server with:"
echo "  cd $PROJECT_DIR"
echo "  .venv/bin/python app.py --host 0.0.0.0 --port 8000 --whisper-model tiny"
