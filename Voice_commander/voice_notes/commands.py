"""Voice command detection for spoken control phrases."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    kind: str
    raw: str


# Exact (normalized) utterance -> command kind. Matching the whole utterance
# keeps ordinary dictation such as "save the file" from triggering commands.
_COMMANDS: dict[str, str] = {
    "new note": "new_note",
    "start a new note": "new_note",
    "start new note": "new_note",
    "save note": "save_note",
    "save": "save_note",
    "stop listening": "stop",
    "stop": "stop",
    "new line": "new_line",
    "new paragraph": "new_line",
    "scratch that": "scratch",
    "delete that": "scratch",
    "delete last line": "scratch",
}


def parse_command(text: str) -> Command | None:
    """Return a :class:`Command` if ``text`` is a control phrase, else ``None``."""
    normalized = re.sub(r"[^\w\s]", "", text.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    kind = _COMMANDS.get(normalized)
    return Command(kind=kind, raw=text) if kind else None
