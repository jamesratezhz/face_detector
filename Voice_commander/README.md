# Voice Notes

A Python app that turns speech into notes. The browser captures the microphone on whatever device opens the page (phone, laptop, tablet) and sends speech segments to the server, which transcribes them and stores the notes. The server can run on a Raspberry Pi with no microphone attached.

## Features

- Browser microphone capture with automatic speech segmentation (voice activity detection)
- Offline transcription with Whisper (default) or online transcription with Google
- Spoken commands for saving, starting notes, and stopping
- Editable transcript with a saved-notes sidebar
- Responsive web UI that works on phones and desktops
- Optional HTTPS (required for microphone access on non-localhost origins)
- Optional HTTP basic auth for when you expose it beyond your LAN
- Notes stored as plain Markdown in `notes/`

## Quick start (local)

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

Open <http://127.0.0.1:8000>. `localhost` is treated as a secure context, so the microphone works without HTTPS. On Windows you can also double-click `run.bat`.

## Run as a web server

```powershell
.venv\Scripts\python.exe app.py --host 0.0.0.0 --port 8000
```

Options:

| Flag | Default | Meaning |
| --- | --- | --- |
| `--host` | `0.0.0.0` | Address to bind |
| `--port` | `8000` | Port to listen on |
| `--notes-dir` | `./notes` | Where notes are saved |
| `--whisper-model` | `base` | `tiny`, `base`, `small`, `medium`, or `large-v3` |
| `--cert` / `--key` | none | TLS certificate and key (enables HTTPS) |
| `--password` | none | Enable HTTP basic auth with this password |
| `--username` | `admin` | Username for basic auth |
| `--desktop` | off | Run the local tkinter window instead of the web server |

## Microphone access needs HTTPS

Browsers only allow `getUserMedia` (microphone capture) on **secure origins**: `https://` or `http://localhost`. If you open `http://<pi-ip>:8000` from another device, the page will show a warning and the microphone will be blocked.

Three ways to get a secure origin:

1. **Tailscale Serve (recommended for "anywhere" access).** Install Tailscale on the Pi and your devices, then:
   ```bash
   tailscale serve --bg 8000
   ```
   This gives you a valid HTTPS URL like `https://<pi-name>.<tailnet>.ts.net` that proxies to the local HTTP server.
2. **Self-signed certificate (LAN).** On the Pi:
   ```bash
   sh deploy/make-cert.sh
   .venv/bin/python app.py --cert cert.pem --key key.pem --host 0.0.0.0 --port 8000
   ```
   Open `https://<pi-ip>:8000` and accept the browser warning once.
3. **Localhost only.** Open `http://127.0.0.1:8000` on the machine running the server.

## Raspberry Pi setup

Use **64-bit Raspberry Pi OS** (aarch64). The offline Whisper engine depends on `ctranslate2`, which does not publish 32-bit ARM wheels.

```bash
sudo apt update
sudo apt install -y python3-venv libportaudio2 alsa-utils libgomp1
cd ~/voice_commander
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py --host 0.0.0.0 --port 8000 --whisper-model tiny
```

Or run the helper script:

```bash
bash deploy/install-pi.sh
```

No microphone is needed on the Pi. `libportaudio2` is only used by the optional desktop mode.

On a Pi 4, `--whisper-model tiny` is the best balance of speed and accuracy. A Pi 5 can handle `base`.

### Start automatically with systemd

Copy `deploy/voice-notes.service` to `/etc/systemd/system/`, adjust `User`, `WorkingDirectory`, and the model size, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now voice-notes
sudo systemctl status voice-notes
```

If you use a self-signed certificate, add `--cert cert.pem --key key.pem` to the `ExecStart` line after running `sh deploy/make-cert.sh`.

### Open it from anywhere

- **Same network:** `http://<pi-ip>:8000` (microphone blocked unless you use HTTPS, see above)
- **Anywhere, securely (recommended):** [Tailscale](https://tailscale.com/) + `tailscale serve --bg 8000`
- **Public HTTPS URL:** `cloudflared tunnel --url http://localhost:8000` gives a temporary public URL. Anyone with the URL can control the mic, so set `--password` first.
- **Port forwarding:** possible but not recommended without HTTPS and a password.

> **Security:** the app has no login unless you pass `--password`. Basic auth over plain HTTP is not encrypted, so use it together with HTTPS or Tailscale. Do not expose the raw port to the internet without protection.

## Using it

1. Open the page on the device you want to talk into (phone or laptop).
2. Allow microphone access when the browser asks.
3. Pick an **Engine** and **Microphone** in the header (defaults are fine).
4. Click **Start Listening**.
5. Speak normally. After a short pause your words are transcribed and appended to the editor.
6. Say **"save note"** or click **Save Note**. Notes also auto-save when you stop listening, start a new note, or close the server.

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
| `GET` | `/api/state` | Current status, transcript, notes, engine |
| `POST` | `/api/listen/start` | Start a listening session (`{"engine": ...}`) |
| `POST` | `/api/listen/stop` | Stop listening |
| `POST` | `/api/transcribe` | Submit raw 16-bit mono PCM audio (16 kHz) for transcription |
| `POST` | `/api/note/new` | Save current note and start a new one |
| `POST` | `/api/note/save` | Save the current note |
| `POST` | `/api/note/open` | Open a note (`{"id": "<filename>"}`) |
| `POST` | `/api/note/delete` | Delete a note (`{"id": "<filename>"}`) |
| `POST` | `/api/note/text` | Replace the editor text (`{"text": ...}`) |
| `POST` | `/api/settings` | Change the engine |

## Desktop mode

The original local window is still available and uses the local microphone:

```powershell
.venv\Scripts\python.exe app.py --desktop
```

## Troubleshooting

- **Microphone blocked / warning banner** — open the page via `https://` or `localhost` (see above).
- **No microphone in the dropdown** — allow microphone permission in the browser, then reload.
- **First Whisper start is slow** — the model is downloading once. Later starts are fast. Use `--whisper-model tiny` for a smaller download.
- **Google engine returns nothing** — switch to the offline engine.
- **Nothing appears while speaking** — check the status line, make sure the browser tab is active, and speak after clicking **Start Listening**.
- **Can't reach the page from another device** — make sure the server was started with `--host 0.0.0.0` and that the firewall allows the port.
