# Voice Notes

A Python app that turns speech into notes. It runs as a small web server, so you can host it on a Raspberry Pi and open the page from any browser. Click **Start Listening**, talk, and your words appear in the editor. Notes are saved as Markdown files.

The microphone is the one attached to the machine running the server (the Pi). The browser is the remote control and live view.

## Features

- Live dictation with automatic speech segmentation (voice activity detection)
- Offline transcription with Whisper (default) or online transcription with Google
- Spoken commands for saving, starting notes, and stopping
- Editable transcript with a saved-notes sidebar
- Responsive web UI that works on phones and desktops
- Optional HTTP basic auth for when you expose it beyond your LAN
- Notes stored as plain Markdown in `notes/`

## Quick start (local)

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

Then open <http://127.0.0.1:8000>. On Windows you can also double-click `run.bat`.

## Run as a web server

```powershell
.venv\Scripts\python.exe app.py --host 0.0.0.0 --port 8000
```

Options:

| Flag | Default | Meaning |
| --- | --- | --- |
| `--host` | `0.0.0.0` | Address to bind (use `0.0.0.0` to allow other devices) |
| `--port` | `8000` | Port to listen on |
| `--notes-dir` | `./notes` | Where notes are saved |
| `--whisper-model` | `base` | `tiny`, `base`, `small`, `medium`, or `large-v3` |
| `--password` | none | Enable HTTP basic auth with this password |
| `--username` | `admin` | Username for basic auth |
| `--desktop` | off | Run the local tkinter window instead of the web server |

## Raspberry Pi setup

Use **64-bit Raspberry Pi OS** (aarch64). The offline Whisper engine depends on `ctranslate2`, which does not publish 32-bit ARM wheels.

```bash
sudo apt update
sudo apt install -y python3-venv libportaudio2
git clone <your-repo> ~/voice_commander   # or copy the project folder
cd ~/voice_commander
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py --host 0.0.0.0 --port 8000 --whisper-model tiny
```

The server prints the address to open, for example `http://192.168.1.42:8000`.

On a Pi 4, `--whisper-model tiny` is the best balance of speed and accuracy. A Pi 5 can handle `base`.

### Start automatically with systemd

Copy `deploy/voice-notes.service` to `/etc/systemd/system/`, adjust `User`, `WorkingDirectory`, and the model size, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now voice-notes
sudo systemctl status voice-notes
```

### Open it from anywhere

- **Same network:** `http://<pi-ip>:8000`
- **Anywhere, securely (recommended):** install [Tailscale](https://tailscale.com/) on the Pi and on your phone/laptop, then open `http://<pi-tailscale-ip>:8000`. No port forwarding and traffic is encrypted.
- **Public HTTPS URL:** `cloudflared tunnel --url http://localhost:8000` gives a temporary public URL. Anyone with the URL can control the mic, so set `--password` first.
- **Port forwarding:** possible but not recommended without HTTPS and a password.

> **Security:** the app has no login unless you pass `--password`. Basic auth over plain HTTP is not encrypted, so use it together with Tailscale or HTTPS. Do not expose the raw port to the internet without protection.

## Using it

1. Pick an **Engine** and **Mic** in the header (defaults are fine).
2. Click **Start Listening**.
3. Speak normally. After a short pause your words are transcribed and appended to the editor.
4. Say **"save note"** or click **Save Note**. Notes also auto-save when you stop listening, start a new note, or close the server.

You can edit the transcript by hand while not listening.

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

- **Offline (Whisper)** — default. Uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper). The model downloads on first use (~150 MB for `base`, ~75 MB for `tiny`) and then works without an internet connection.
- **Online (Google)** — uses the free Google Web Speech API. No download, but it needs internet and is best-effort; it may occasionally return no text.

## Where notes are stored

By default, in `notes/` next to `app.py`. Each note is a Markdown file named `YYYY-MM-DD_HHMMSS_title.md`, for example:

```markdown
# Meeting with Alex

Discussed the roadmap. Follow up on Friday.
```

## HTTP API

The web page uses these endpoints; you can script them too.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/state` | Current status, transcript, notes, engine, devices |
| `POST` | `/api/listen/start` | Start listening (`{"engine": ..., "device": ...}`) |
| `POST` | `/api/listen/stop` | Stop listening |
| `POST` | `/api/note/new` | Save current note and start a new one |
| `POST` | `/api/note/save` | Save the current note |
| `POST` | `/api/note/open` | Open a note (`{"id": "<filename>"}`) |
| `POST` | `/api/note/delete` | Delete a note (`{"id": "<filename>"}`) |
| `POST` | `/api/note/text` | Replace the editor text (`{"text": ...}`) |
| `POST` | `/api/settings` | Change engine or microphone |

## Desktop mode

The original local window is still available:

```powershell
.venv\Scripts\python.exe app.py --desktop
```

## Troubleshooting

- **No microphone / device error** — on the Pi install `libportaudio2`; then pick a device in the **Mic** dropdown.
- **First Whisper start is slow** — the model is downloading once. Later starts are fast. Use `--whisper-model tiny` for a smaller download.
- **Google engine returns nothing** — switch to the offline engine.
- **Nothing appears while speaking** — check the status line, make sure the mic is not muted, and speak after clicking **Start Listening**.
- **Can't reach the page from another device** — make sure the server was started with `--host 0.0.0.0` and that the firewall allows the port.
