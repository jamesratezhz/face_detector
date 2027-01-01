"""Entry point for Voice Notes.

Runs the web server by default so the app can be hosted on a Raspberry Pi and
opened from any browser. Use ``--desktop`` for the local tkinter window.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Voice Notes — dictate notes with your voice."
    )
    parser.add_argument(
        "--notes-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "notes",
        help="Directory where notes are saved (default: ./notes)",
    )
    parser.add_argument(
        "--whisper-model",
        default="base",
        choices=["tiny", "base", "small", "medium", "large-v3"],
        help="Whisper model size for the offline engine (default: base)",
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Address to bind the web server (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port for the web server (default: 8000)",
    )
    parser.add_argument(
        "--username",
        default="admin",
        help="Username for optional HTTP basic auth (default: admin)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Enable HTTP basic auth with this password",
    )
    parser.add_argument(
        "--cert",
        type=Path,
        default=None,
        help="TLS certificate file (enables HTTPS; required for browser microphone access)",
    )
    parser.add_argument(
        "--key",
        type=Path,
        default=None,
        help="TLS private key file",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Run the local tkinter window instead of the web server",
    )
    args = parser.parse_args()

    if args.desktop:
        from voice_notes.gui import VoiceNotesApp

        VoiceNotesApp(
            notes_dir=args.notes_dir,
            whisper_model=args.whisper_model,
        ).mainloop()
        return

    from voice_notes.server import create_app, serve

    app = create_app(
        notes_dir=args.notes_dir,
        whisper_model=args.whisper_model,
        username=args.username,
        password=args.password,
    )
    serve(app, host=args.host, port=args.port, cert=args.cert, key=args.key)


if __name__ == "__main__":
    main()
