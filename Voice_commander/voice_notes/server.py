"""Flask web server for Voice Notes.

The browser captures the microphone and posts speech segments to
``/api/transcribe``. The server owns transcription, the current note and the
saved notes, so the machine running the server does not need a microphone.
"""

from __future__ import annotations

import atexit
import queue
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from .commands import parse_command
from .notes import Note, NoteStore
from .transcriber import GoogleTranscriber, Transcriber, WhisperTranscriber

ENGINES = ["Offline (Whisper)", "Online (Google)"]


class VoiceNotesState:
    """Thread-safe application state shared by all web clients."""

    def __init__(self, notes_dir: Path, whisper_model: str = "base") -> None:
        self._store = NoteStore(notes_dir)
        self._whisper_model = whisper_model
        self._lock = threading.RLock()
        self._transcribers: dict[str, Transcriber] = {}
        self._current_path: Path | None = None
        self._text = ""
        self._dirty = False
        self._last_utterance = ""
        self._listening = False
        self._status_text = "Idle"
        self._status_state = "idle"
        self._engine = ENGINES[0]
        self._revision = 0
        self._server_id = uuid.uuid4().hex
        self._audio_queue: queue.Queue[tuple[bytes, int] | None] = queue.Queue()
        self._worker = threading.Thread(
            target=self._audio_worker, name="transcribe", daemon=True
        )
        self._worker.start()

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
                "text": self._text,
                "current": self._current_path.name if self._current_path else None,
                "dirty": self._dirty,
                "notes": notes,
                "engine": self._engine,
                "engines": ENGINES,
            }

    # ----------------------------------------------------------- listening

    def start_listening(self, engine: str | None = None) -> None:
        with self._lock:
            if self._listening:
                return
            if engine in ENGINES:
                self._engine = engine
            self._listening = True
            self._set_status("Listening…", "listening")

    def stop_listening(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._listening = False
        self._set_status("Idle", "idle")
        threading.Thread(target=self._delayed_save, daemon=True).start()

    def _delayed_save(self) -> None:
        # Give the worker a moment to finish a segment that was in flight.
        time.sleep(0.6)
        with self._lock:
            self._save_locked(silent=True)

    # ------------------------------------------------------------- audio

    def submit_audio(self, audio: bytes, sample_rate: int = 16000) -> bool:
        """Queue a speech segment captured by a browser for transcription."""
        if not audio:
            return False
        with self._lock:
            if not self._listening:
                return False
        self._audio_queue.put((audio, sample_rate))
        return True

    def _audio_worker(self) -> None:
        while True:
            item = self._audio_queue.get()
            if item is None:
                break
            audio, sample_rate = item
            with self._lock:
                self._set_status("Transcribing…", "busy")
            try:
                transcriber = self._get_transcriber(self._engine)
                text = transcriber.transcribe(audio, sample_rate=sample_rate)
            except Exception as exc:
                with self._lock:
                    self._set_status(f"Transcription failed: {exc}", "error")
                continue
            with self._lock:
                if text:
                    self._on_text(text)
                if self._audio_queue.empty():
                    if self._listening:
                        self._set_status("Listening…", "listening")
                    else:
                        self._set_status("Idle", "idle")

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
            if self._listening:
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

    def set_settings(self, engine: str | None = None) -> None:
        with self._lock:
            if engine in ENGINES and engine != self._engine:
                self._engine = engine
                if self._listening:
                    self._stop_locked()
                    self._set_status("Engine changed — press Start Listening", "idle")
                else:
                    self._bump()

    # ----------------------------------------------------------- shutdown

    def shutdown(self) -> None:
        with self._lock:
            self._listening = False
        self._audio_queue.put(None)
        if self._worker is not threading.current_thread():
            self._worker.join(timeout=2.0)
        for transcriber in self._transcribers.values():
            try:
                transcriber.close()
            except Exception:
                pass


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
        state.start_listening(engine=data.get("engine"))
        return jsonify(state.snapshot())

    @app.post("/api/listen/stop")
    def api_listen_stop():
        state.stop_listening()
        return jsonify(state.snapshot())

    @app.post("/api/transcribe")
    def api_transcribe():
        audio = request.get_data(cache=False)
        try:
            sample_rate = int(request.headers.get("X-Sample-Rate", "16000"))
        except (TypeError, ValueError):
            sample_rate = 16000
        ok = state.submit_audio(audio, sample_rate)
        return jsonify({"ok": ok, **state.snapshot()})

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
        state.set_settings(engine=data.get("engine"))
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


def serve(
    app: Flask,
    host: str = "0.0.0.0",
    port: int = 8000,
    cert: str | None = None,
    key: str | None = None,
) -> None:
    scheme = "https" if cert and key else "http"
    if host in ("0.0.0.0", "::"):
        print(f"Voice Notes is running at {scheme}://{_local_ip()}:{port}", flush=True)
        print(f"Local: {scheme}://127.0.0.1:{port}", flush=True)
    else:
        print(f"Voice Notes is running at {scheme}://{host}:{port}", flush=True)
    if not (cert and key):
        print(
            "Note: browsers only allow microphone access on https:// or localhost.",
            flush=True,
        )
        print(
            "For remote use, pass --cert/--key (see deploy/make-cert.sh) or use Tailscale Serve.",
            flush=True,
        )
    print("Press Ctrl+C to stop.", flush=True)

    if cert and key:
        from werkzeug.serving import make_server

        server = make_server(
            host, port, app, threaded=True, ssl_context=(str(cert), str(key))
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return

    try:
        from waitress import serve as waitress_serve
    except ImportError:
        app.run(host=host, port=port, threaded=True)
        return
    waitress_serve(app, host=host, port=port, threads=8)
