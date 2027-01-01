#!/bin/sh
# Generate a self-signed certificate for Voice Notes.
# Usage: sh deploy/make-cert.sh [ip-or-hostname]
set -eu

HOST="${1:-$(hostname -I | awk '{print $1}')}"
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout key.pem -out cert.pem -days 3650 \
  -subj "/CN=voice-notes" \
  -addext "subjectAltName=IP:${HOST},DNS:raspberrypi.local,DNS:localhost,IP:127.0.0.1"
echo "Created cert.pem and key.pem for ${HOST}"
echo "Run: .venv/bin/python app.py --cert cert.pem --key key.pem --host 0.0.0.0 --port 8000"
