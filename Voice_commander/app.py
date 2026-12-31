"""Entry point for the Voice Notes desktop app."""

from __future__ import annotations

import argparse
from pathlib import Path

from voice_notes.gui import VoiceNotesApp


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
    args = parser.parse_args()
    app = VoiceNotesApp(notes_dir=args.notes_dir, whisper_model=args.whisper_model)
    app.mainloop()


if __name__ == "__main__":
    main()
