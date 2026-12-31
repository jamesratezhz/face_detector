"""Markdown note storage."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class Note:
    title: str
    body: str
    created: datetime = field(default_factory=datetime.now)
    path: Path | None = None

    def to_markdown(self) -> str:
        title = self.title.strip() or "Untitled note"
        body = self.body.strip()
        return f"# {title}\n\n{body}\n" if body else f"# {title}\n"


@dataclass
class NoteSummary:
    path: Path
    title: str
    modified: datetime


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:max_len].strip("-") or "note"


class NoteStore:
    """Saves notes as markdown files inside a directory."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, note: Note, existing: Path | None = None) -> Path:
        content = note.to_markdown()
        if existing is not None and Path(existing).exists():
            path = Path(existing)
            path.write_text(content, encoding="utf-8")
            note.path = path
            return path

        stamp = note.created.strftime("%Y-%m-%d_%H%M%S")
        base = f"{stamp}_{_slugify(note.title)}"
        path = self.directory / f"{base}.md"
        counter = 2
        while path.exists():
            path = self.directory / f"{base}-{counter}.md"
            counter += 1
        path.write_text(content, encoding="utf-8")
        note.path = path
        return path

    def list_notes(self) -> list[NoteSummary]:
        items: list[NoteSummary] = []
        for path in self.directory.glob("*.md"):
            try:
                title = self._read_title(path)
                modified = datetime.fromtimestamp(path.stat().st_mtime)
            except OSError:
                continue
            items.append(NoteSummary(path=path, title=title, modified=modified))
        items.sort(key=lambda summary: summary.modified, reverse=True)
        return items

    def load(self, path: Path) -> Note:
        text = Path(path).read_text(encoding="utf-8")
        lines = text.splitlines()
        title = "Untitled note"
        body_lines = lines
        if lines and lines[0].startswith("# "):
            title = lines[0][2:].strip() or title
            body_lines = lines[1:]
        body = "\n".join(body_lines).strip("\n")
        return Note(title=title, body=body, path=Path(path))

    def delete(self, path: Path) -> None:
        Path(path).unlink(missing_ok=True)

    @staticmethod
    def _read_title(path: Path) -> str:
        with path.open(encoding="utf-8") as handle:
            first = handle.readline().strip()
        if first.startswith("# "):
            return first[2:].strip() or "Untitled note"
        return "Untitled note"
