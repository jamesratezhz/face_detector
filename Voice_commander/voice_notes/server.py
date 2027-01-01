"""Flask web server for Voice Notes.

The server owns the microphone, the transcription session and the current
note, so any browser can control it and watch the live transcript.
"""

from __future__ import annotations

import atexit
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from .audio import list_input_devices
from .commands import parse_command
from .notes import Note, NoteStore
from .session import VoiceSession
from .transcriber import GoogleTranscriber, Transcriber, WhisperTranscriber

ENGINES = ["Offline (Whisper)", "Online (Google)"]


class VoiceNotesState:
    """Thread-safe application state shared by all web clients."""

    def __init__(self, notes_dir: Path, whisper_model: str = "base") -> None:
        self._store = NoteStore(notes_dir)
        self._whisper_model = whisper_model
        self._lock = threading.RLock()
        self._session: VoiceSession | None = None
        self._transcribers: dict[str, Transcriber] = {}
        self._current_path: Path | None = None
        self._text = ""
        self._dirty = False
        self._last_utterance = ""
        self._listening = False
        self._starting = False
        self._start_token = 0
        self._status_text = "Idle"
        self._status_state = "idle"
        self._engine = ENGINES[0]
        self._device: int | None = None
        self._revision = 0
        self._server_id = uuid.uuid4().hex
        self._devices = list_input_devices()

    # ------------------------------------------------------------- helpers

    def _bump(self) -> None:
        self._revision += 1

    def _set_status(self, text: str, state: str = "idle") -> None:
        self._status_text = text
        self._status_state = state
        self._bump()

    # ------------------------------------------------------------ snapshot

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            notes = [
                {
                    "id": summary.path.name,
                    "title": summary.title,
                    "modified": summary.modified.strftime("%Y-%m-%d %H:%M"),
                }
                for summary in self._store.list_notes()
            ]
            return {
                "server_id": self._server_id,
                "revision": self._revision,
                "status": {"text": self._status_text, "state": self._status_state},
                "listening": self._listening,
                "starting": self._starting,
                "text": self._text,
                "current": self._current_path.name if self._current_path else None,
                "dirty": self._dirty,
                "notes": notes,
                "engine": self._engine,
                "device": self._device,
                "engines": ENGINES,
                "devices": [{"id": index, "name": name} for index, name in self._devices],
            }

    # ----------------------------------------------------------- listening

    def start_listening(
        self,
        engine: str | None = None,
        device: int | None = None,
        device_provided: bool = False,
    ) -> None:
        with self._lock:
            if self._listening or self._starting:
                return
            if engine in ENGINES:
                self._engine = engine
            if device_provided:
                self._device = device
            self._starting = True
            self._start_token += 1
            token = self._start_token
            self._set_status("Starting…", "busy")
        threading.Thread(target=self._start_worker, args=(token,), daemon=True).start()

    def _start_worker(self, token: int) -> None:
        try:
            transcriber = self._get_transcriber(self._engine)
            session = VoiceSession(
                transcriber,
                on_text=self._on_text,
                on_error=self._on_error,
                device=self._device,
            )
            session.start()
            with self._lock:
                stale = token != self._start_token
                if not stale:
                    self._session = session
                    self._starting = False
                    self._listening = True
                    self._set_status("Listening…", "listening")
            if stale:
                session.stop()
        except Exception as exc:
            with self._lock:
                if token == self._start_token:
                    self._starting = False
                    self._listening = False
                    self._set_status(f"Could not start listening: {exc}", "error")

    def _get_transcriber(self, engine: str) -> Transcriber:
        with self._lock:
            transcriber = self._transcribers.get(engine)
        if transcriber is None:
            if engine == "Offline (Whisper)":
                with self._lock:
                    self._set_status(
                        "Loading Whisper model (first run downloads ~150 MB)…", "busy"
                    )
            transcriber = self._create_transcriber(engine)
            with self._lock:
                self._transcribers[engine] = transcriber
        return transcriber

    def _create_transcriber(self, engine: str) -> Transcriber:
        if engine == "Offline (Whisper)":
            return WhisperTranscriber(model_size=self._whisper_model)
        return GoogleTranscriber(language="en-US")

    def stop_listening(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._start_token += 1
        self._starting = False
        session, self._session = self._session, None
        self._listening = False
        self._set_status("Idle", "idle")
        if session is not None:
            threading.Thread(target=session.stop, daemon=True).start()
        threading.Thread(target=self._delayed_save, daemon=True).start()

    def _delayed_save(self) -> None:
        # Give the worker a moment to finish a segment that was in flight.
        time.sleep(0.6)
        with self._lock:
            self._save_locked(silent=True)

    # --------------------------------------------------------------- text

    def _on_text(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        with self._lock:
            command = parse_command(text)
            if command is not None:
                self._run_command_locked(command.kind)
                return
            self._append_text_locked(text)

    def _on_error(self, message: str) -> None:
        with self._lock:
            self._set_status(message, "error")

    def _append_text_locked(self, text: str) -> None:
        prefix = " " if self._text and not self._text.endswith((" ", "\n")) else ""
        chunk = prefix + text + " "
        self._text += chunk
        self._last_utterance = chunk
        self._dirty = True
        self._bump()

    def _run_command_locked(self, kind: str) -> None:
        if kind == "new_note":
            self._new_note_locked()
        elif kind == "save_note":
            self._save_locked(silent=False)
        elif kind == "stop":
            self._stop_locked()
        elif kind == "new_line":
            self._text += "\n"
            self._last_utterance = ""
            self._dirty = True
            self._bump()
        elif kind == "scratch":
            self._scratch_locked()

    def _scratch_locked(self) -> None:
        if not self._last_utterance:
            return
        if self._text.endswith(self._last_utterance):
            self._text = self._text[: -len(self._last_utterance)]
            self._dirty = True
            self._bump()
        self._last_utterance = ""

    def set_text(self, text: str) -> bool:
        with self._lock:
            if self._listening or self._starting:
                return False
            self._text = text
            self._dirty = True
            self._last_utterance = ""
            self._bump()
            return True

    # -------------------------------------------------------------- notes

    def new_note(self) -> None:
        with self._lock:
            self._new_note_locked()

    def _new_note_locked(self) -> None:
        if self._dirty and self._text.strip():
            self._save_locked(silent=True)
        self._current_path = None
        self._text = ""
        self._last_utterance = ""
        self._dirty = False
        self._set_status("New note", "idle")

    def save_note(self) -> None:
        with self._lock:
            self._save_locked(silent=False)

    def _save_locked(self, silent: bool = False) -> Path | None:
        body = self._text.strip()
        if not body:
            if not silent:
                self._set_status("Nothing to save yet", "idle")
            return None
        title = self._derive_title(body)
        note = Note(title=title, body=body)
        try:
            path = self._store.save(note, existing=self._current_path)
        except OSError as exc:
            self._set_status(f"Could not save note: {exc}", "error")
            return None
        self._current_path = path
        self._dirty = False
        if silent:
            self._bump()
        else:
            self._set_status(f"Saved “{title}”", "idle")
        return path

    @staticmethod
    def _derive_title(body: str) -> str:
        first_line = body.strip().splitlines()[0].strip()
        words = first_line.split()
        title = " ".join(words[:7])
        if len(words) > 7:
            title += "…"
        title = title.rstrip(".,;:!? ")
        return title[:60] or "Untitled note"

    def _resolve(self, note_id: str) -> Path | None:
        name = Path(note_id).name
        if not name.endswith(".md"):
            return None
        path = self._store.directory / name
        return path if path.exists() else None

    def open_note(self, note_id: str) -> bool:
        path = self._resolve(note_id)
        if path is None:
            return False
        with self._lock:
            if self._dirty and self._text.strip():
                self._save_locked(silent=True)
            try:
                note = self._store.load(path)
            except OSError as exc:
                self._set_status(f"Could not open note: {exc}", "error")
                return False
            self._current_path = path
            self._text = note.body
            self._last_utterance = ""
            self._dirty = False
            self._set_status(f"Opened “{note.title}”", "idle")
            return True

    def delete_note(self, note_id: str) -> bool:
        path = self._resolve(note_id)
        if path is None:
            return False
        with self._lock:
            try:
                self._store.delete(path)
            except OSError as exc:
                self._set_status(f"Could not delete note: {exc}", "error")
                return False
            if self._current_path == path:
                self._current_path = None
                self._text = ""
                self._dirty = False
            self._bump()
            return True

    # ----------------------------------------------------------- settings

    def set_settings(
        self,
        engine: str | None = None,
        device: int | None = None,
        device_provided: bool = False,
    ) -> None:
        with self._lock:
            changed = False
            if engine in ENGINES and engine != self._engine:
                self._engine = engine
                changed = True
            if device_provided and device != self._device:
                self._device = device
                changed = True
            if not changed:
                return
            if self._listening or self._starting:
                self._stop_locked()
                self._set_status("Settings changed — press Start Listening", "idle")
            else:
                self._bump()

    # ----------------------------------------------------------- shutdown

    def shutdown(self) -> None:
        with self._lock:
            self._start_token += 1
            session, self._session = self._session, None
            self._listening = False
            self._starting = False
        if session is not None:
            try:
                session.stop()
            except Exception:
                pass
        for transcriber in self._transcribers.values():
            try:
                transcriber.close()
            except Exception:
                pass


def _parse_device(data: dict[str, Any]) -> tuple[int | None, bool]:
    if "device" not in data:
        return None, False
    device = data.get("device")
    if device is None or device == "":
        return None, True
    try:
        return int(device), True
    except (TypeError, ValueError):
        return None, True


def create_app(
    notes_dir: Path,
    whisper_model: str = "base",
    username: str = "admin",
    password: str | None = None,
) -> Flask:
    app = Flask(__name__)
    state = VoiceNotesState(notes_dir, whisper_model)
    app.config["VOICE_STATE"] = state
    atexit.register(state.shutdown)

    if password:

        @app.before_request
        def _require_auth():
            auth = request.authorization
            if auth is None or auth.username != username or auth.password != password:
                return Response(
                    "Authentication required",
                    401,
                    {"WWW-Authenticate": 'Basic realm="Voice Notes"'},
                )
            return None

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/state")
    def api_state():
        return jsonify(state.snapshot())

    @app.post("/api/listen/start")
    def api_listen_start():
        data = request.get_json(silent=True) or {}
        device, device_provided = _parse_device(data)
        state.start_listening(
            engine=data.get("engine"),
            device=device,
            device_provided=device_provided,
        )
        return jsonify(state.snapshot())

    @app.post("/api/listen/stop")
    def api_listen_stop():
        state.stop_listening()
        return jsonify(state.snapshot())

    @app.post("/api/note/new")
    def api_note_new():
        state.new_note()
        return jsonify(state.snapshot())

    @app.post("/api/note/save")
    def api_note_save():
        state.save_note()
        return jsonify(state.snapshot())

    @app.post("/api/note/open")
    def api_note_open():
        data = request.get_json(silent=True) or {}
        ok = state.open_note(str(data.get("id", "")))
        return jsonify({"ok": ok, **state.snapshot()})

    @app.post("/api/note/delete")
    def api_note_delete():
        data = request.get_json(silent=True) or {}
        ok = state.delete_note(str(data.get("id", "")))
        return jsonify({"ok": ok, **state.snapshot()})

    @app.post("/api/note/text")
    def api_note_text():
        data = request.get_json(silent=True) or {}
        ok = state.set_text(str(data.get("text", "")))
        return jsonify({"ok": ok, **state.snapshot()})

    @app.post("/api/settings")
    def api_settings():
        data = request.get_json(silent=True) or {}
        device, device_provided = _parse_device(data)
        state.set_settings(
            engine=data.get("engine"),
            device=device,
            device_provided=device_provided,
        )
        return jsonify(state.snapshot())

    return app


def _local_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        return "127.0.0.1"


def serve(app: Flask, host: str = "0.0.0.0", port: int = 8000) -> None:
    if host in ("0.0.0.0", "::"):
        print(f"Voice Notes is running at http://{_local_ip()}:{port}", flush=True)
        print(f"Local: http://127.0.0.1:{port}", flush=True)
    else:
        print(f"Voice Notes is running at http://{host}:{port}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        from waitress import serve as waitress_serve
    except ImportError:
        app.run(host=host, port=port, threaded=True)
        return
    waitress_serve(app, host=host, port=port, threads=8)
