# Voice Notes

A Python desktop app that turns your speech into notes. Click **Start Listening**, talk, and your words appear in the editor. Notes are saved as Markdown files.

## Features

- Live dictation with automatic speech segmentation (voice activity detection)
- Offline transcription with Whisper (default) or online transcription with Google
- Spoken commands for saving, starting notes, and stopping
- Editable transcript with a saved-notes sidebar
- Notes stored as plain Markdown in `notes/`

## Requirements

- Python 3.10+ (tested on 3.13)
- A working microphone
- tkinter (included with the standard Windows/macOS Python installers)

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run

```powershell
.venv\Scripts\python.exe app.py
```

On Windows you can also double-click `run.bat`, which creates the virtual environment and installs dependencies on first run.

Options:

```powershell
.venv\Scripts\python.exe app.py --notes-dir "D:\Notes" --whisper-model small
```

- `--notes-dir` — where notes are saved (default: `./notes`)
- `--whisper-model` — `tiny`, `base`, `small`, `medium`, or `large-v3` (default: `base`)

## Using it

1. Pick an **Engine** and **Mic** in the header (defaults are fine).
2. Click **Start Listening**.
3. Speak normally. After a short pause your words are transcribed and appended to the editor.
4. Say **"save note"** or click **Save Note**. Notes also auto-save when you stop listening, start a new note, or close the app.

You can edit the transcript by hand at any time.

## Voice commands

| Say | Action |
| --- | --- |
| "new note" | Save the current note and start a fresh one |
| "save note" / "save" | Save the current note |
| "new line" / "new paragraph" | Insert a line break |
| "scratch that" / "delete that" | Remove the last dictated phrase |
| "stop listening" / "stop" | Stop the microphone |

Commands only trigger when the whole utterance matches, so ordinary dictation like "save the file" is left alone.

## Engines

- **Offline (Whisper)** — default. Uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper). The model downloads on first use (~150 MB for `base`) and then works without an internet connection.
- **Online (Google)** — uses the free Google Web Speech API. No download, but it needs internet and is best-effort; it may occasionally return no text.

## Where notes are stored

By default, in `notes/` next to `app.py`. Each note is a Markdown file named `YYYY-MM-DD_HHMMSS_title.md`, for example:

```markdown
# Meeting with Alex

Discussed the roadmap. Follow up on Friday.
```

## Troubleshooting

- **No microphone / device error** — choose a different device in the **Mic** dropdown.
- **First Whisper start is slow** — the model is downloading once. Later starts are fast. Use `--whisper-model tiny` for a smaller download.
- **Google engine returns nothing** — switch to the offline engine.
- **Nothing appears while speaking** — check the status line, make sure the mic is not muted, and speak after clicking **Start Listening**.
