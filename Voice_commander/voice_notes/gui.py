"""Tkinter desktop UI for Voice Notes."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .audio import list_input_devices
from .commands import parse_command
from .notes import Note, NoteStore
from .session import VoiceSession
from .transcriber import GoogleTranscriber, Transcriber, WhisperTranscriber

BACKENDS: list[str] = [
    "Offline (Whisper)",
    "Online (Google)",
]

COLORS = {
    "bg": "#f4f5f7",
    "panel": "#ffffff",
    "border": "#d9dde3",
    "text": "#1f2328",
    "muted": "#6b7280",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "danger": "#dc2626",
    "danger_hover": "#b91c1c",
    "ok": "#16a34a",
    "ok_soft": "#86efac",
    "warn": "#d97706",
    "button": "#e9ecf1",
    "button_hover": "#dde1e8",
}


class VoiceNotesApp(tk.Tk):
    """Main application window."""

    def __init__(self, notes_dir: Path, whisper_model: str = "base") -> None:
        super().__init__()
        self.title("Voice Notes")
        self.geometry("1000x660")
        self.minsize(780, 500)
        self.configure(bg=COLORS["bg"])

        self._store = NoteStore(notes_dir)
        self._whisper_model = whisper_model
        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._session: VoiceSession | None = None
        self._transcribers: dict[str, Transcriber] = {}
        self._current_path: Path | None = None
        self._note_paths: list[Path] = []
        self._dirty = False
        self._last_utterance = ""
        self._listening = False
        self._starting = False
        self._start_token = 0
        self._pulse = False

        self._build_ui()
        self._refresh_notes()
        self._new_note(confirm=False)
        self._animate_status()
        self.after(50, self._poll_events)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        self._build_header()
        body = tk.Frame(self, bg=COLORS["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=14)
        self._build_sidebar(body)
        self._build_main(body)

    def _build_header(self) -> None:
        header = tk.Frame(self, bg=COLORS["panel"], height=58)
        header.pack(fill="x")
        header.pack_propagate(False)

        tk.Label(
            header,
            text="Voice Notes",
            font=("Segoe UI Semibold", 16),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).pack(side="left", padx=18)

        controls = tk.Frame(header, bg=COLORS["panel"])
        controls.pack(side="right", padx=16)

        tk.Label(
            controls, text="Engine", font=("Segoe UI", 9),
            bg=COLORS["panel"], fg=COLORS["muted"],
        ).pack(side="left")
        self._backend_var = tk.StringVar(value=BACKENDS[0])
        backend_box = ttk.Combobox(
            controls, textvariable=self._backend_var,
            values=BACKENDS, state="readonly", width=17,
        )
        backend_box.pack(side="left", padx=(6, 16))
        backend_box.bind("<<ComboboxSelected>>", self._on_engine_change)

        tk.Label(
            controls, text="Mic", font=("Segoe UI", 9),
            bg=COLORS["panel"], fg=COLORS["muted"],
        ).pack(side="left")
        self._mic_var = tk.StringVar(value="System default")
        self._mic_ids: dict[str, int | None] = {"System default": None}
        for index, name in list_input_devices():
            self._mic_ids[f"{index}: {name}"] = index
        mic_box = ttk.Combobox(
            controls, textvariable=self._mic_var,
            values=list(self._mic_ids), state="readonly", width=30,
        )
        mic_box.pack(side="left", padx=(6, 0))
        mic_box.bind("<<ComboboxSelected>>", self._on_engine_change)

    def _build_sidebar(self, parent: tk.Frame) -> None:
        sidebar = tk.Frame(
            parent, bg=COLORS["panel"], width=260,
            highlightbackground=COLORS["border"], highlightthickness=1,
        )
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(
            sidebar, text="SAVED NOTES", font=("Segoe UI Semibold", 9),
            bg=COLORS["panel"], fg=COLORS["muted"],
        ).pack(anchor="w", padx=14, pady=(14, 8))

        buttons = tk.Frame(sidebar, bg=COLORS["panel"])
        buttons.pack(side="bottom", fill="x", padx=10, pady=12)
        self._make_button(buttons, "New Note", lambda: self._new_note(), primary=True).pack(side="left")
        self._make_button(buttons, "Delete", self._delete_note).pack(side="left", padx=(8, 0))

        list_frame = tk.Frame(sidebar, bg=COLORS["panel"])
        list_frame.pack(fill="both", expand=True, padx=10)

        self._notes_list = tk.Listbox(
            list_frame,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            selectbackground=COLORS["accent"],
            selectforeground="white",
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            font=("Segoe UI", 10),
            exportselection=False,
        )
        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self._notes_list.yview)
        self._notes_list.configure(yscrollcommand=scrollbar.set)
        self._notes_list.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._notes_list.bind("<<ListboxSelect>>", self._on_note_select)

    def _build_main(self, parent: tk.Frame) -> None:
        main = tk.Frame(
            parent, bg=COLORS["panel"],
            highlightbackground=COLORS["border"], highlightthickness=1,
        )
        main.pack(side="left", fill="both", expand=True, padx=(14, 0))

        status_row = tk.Frame(main, bg=COLORS["panel"])
        status_row.pack(fill="x", padx=18, pady=(14, 0))

        self._status_dot = tk.Canvas(
            status_row, width=12, height=12,
            bg=COLORS["panel"], highlightthickness=0,
        )
        self._status_dot.pack(side="left")
        self._status_label = tk.Label(
            status_row, text="Idle", font=("Segoe UI", 10),
            bg=COLORS["panel"], fg=COLORS["muted"],
        )
        self._status_label.pack(side="left", padx=(8, 0))
        tk.Label(
            status_row,
            text="Say “new note”, “save note”, “new line”, “scratch that”, “stop listening”",
            font=("Segoe UI", 9), bg=COLORS["panel"], fg=COLORS["muted"],
        ).pack(side="right")

        # Pack the action bar before the editor so it keeps its space when the
        # window is short; the editor absorbs the remaining height.
        controls = tk.Frame(main, bg=COLORS["panel"])
        controls.pack(side="bottom", fill="x", padx=18, pady=(0, 16))

        self._listen_btn = tk.Button(
            controls,
            text="●  Start Listening",
            command=self._toggle_listening,
            font=("Segoe UI Semibold", 11),
            bg=COLORS["accent"],
            fg="white",
            activebackground=COLORS["accent_hover"],
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=18,
            pady=9,
            cursor="hand2",
            highlightthickness=0,
        )
        self._listen_btn.pack(side="left")
        self._make_button(controls, "Save Note", lambda: self._save_current()).pack(side="left", padx=(10, 0))

        editor_frame = tk.Frame(main, bg=COLORS["panel"])
        editor_frame.pack(fill="both", expand=True, padx=18, pady=(12, 12))

        self._editor = tk.Text(
            editor_frame,
            wrap="word",
            font=("Segoe UI", 12),
            bg=COLORS["panel"],
            fg=COLORS["text"],
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            undo=True,
            padx=4,
            pady=4,
            insertbackground=COLORS["text"],
        )
        editor_scroll = ttk.Scrollbar(editor_frame, orient="vertical", command=self._editor.yview)
        self._editor.configure(yscrollcommand=editor_scroll.set)
        self._editor.pack(side="left", fill="both", expand=True)
        editor_scroll.pack(side="right", fill="y")
        self._editor.bind("<<Modified>>", self._on_editor_modified)

    def _make_button(self, parent, text, command, primary=False):
        bg = COLORS["accent"] if primary else COLORS["button"]
        fg = "white" if primary else COLORS["text"]
        active_bg = COLORS["accent_hover"] if primary else COLORS["button_hover"]
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=("Segoe UI Semibold", 10),
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            padx=14,
            pady=8,
            cursor="hand2",
            highlightthickness=0,
        )

    # -------------------------------------------------------------- status

    def _set_status(self, text: str, state: str = "idle") -> None:
        colors = {
            "idle": COLORS["muted"],
            "listening": COLORS["ok"],
            "busy": COLORS["warn"],
            "error": COLORS["danger"],
        }
        self._status_dot.delete("all")
        self._status_dot.create_oval(2, 2, 10, 10, fill=colors.get(state, COLORS["muted"]), outline="")
        self._status_label.config(
            text=text,
            fg=COLORS["text"] if state != "idle" else COLORS["muted"],
        )

    def _animate_status(self) -> None:
        if self._listening:
            self._pulse = not self._pulse
            self._status_dot.delete("all")
            self._status_dot.create_oval(
                2, 2, 10, 10,
                fill=COLORS["ok"] if self._pulse else COLORS["ok_soft"],
                outline="",
            )
        self.after(500, self._animate_status)

    # ------------------------------------------------------------ listening

    def _toggle_listening(self) -> None:
        if self._listening or self._starting:
            self._stop_listening()
        else:
            self._start_listening()

    def _start_listening(self) -> None:
        if self._listening or self._starting:
            return
        self._starting = True
        self._start_token += 1
        token = self._start_token
        backend = self._backend_var.get()
        device = self._mic_ids.get(self._mic_var.get())
        self._listen_btn.config(text="Starting…", state="disabled")
        self._set_status("Starting…", "busy")
        threading.Thread(
            target=self._start_worker,
            args=(backend, device, token),
            daemon=True,
        ).start()

    def _start_worker(self, backend: str, device: int | None, token: int) -> None:
        try:
            transcriber = self._get_transcriber(backend)
            session = VoiceSession(
                transcriber,
                on_text=lambda text: self._events.put(("text", text)),
                on_error=lambda message: self._events.put(("error", message)),
                device=device,
            )
            session.start()
            if token != self._start_token:
                session.stop()
                return
            self._session = session
            self._events.put(("listening", (True, token)))
        except Exception as exc:
            if token == self._start_token:
                self._events.put(("listening", (False, token)))
                self._events.put(("error", f"Could not start listening: {exc}"))

    def _get_transcriber(self, backend: str) -> Transcriber:
        transcriber = self._transcribers.get(backend)
        if transcriber is None:
            if backend == "Offline (Whisper)":
                self._events.put(
                    ("status", ("Loading Whisper model (first run downloads ~150 MB)…", "busy"))
                )
            transcriber = self._create_transcriber(backend)
            self._transcribers[backend] = transcriber
        return transcriber

    def _create_transcriber(self, backend: str) -> Transcriber:
        if backend == "Offline (Whisper)":
            return WhisperTranscriber(model_size=self._whisper_model)
        return GoogleTranscriber(language="en-US")

    def _stop_listening(self) -> None:
        self._start_token += 1
        self._starting = False
        session, self._session = self._session, None
        if session is not None:
            threading.Thread(target=session.stop, daemon=True).start()
        self._apply_listening_state(False)
        self._set_status("Idle", "idle")
        self.after(400, lambda: self._save_current(silent=True))

    def _apply_listening_state(self, active: bool) -> None:
        self._starting = False
        self._listening = active
        if active:
            self._listen_btn.config(
                text="■  Stop Listening",
                state="normal",
                bg=COLORS["danger"],
                activebackground=COLORS["danger_hover"],
            )
            self._set_status("Listening…", "listening")
        else:
            self._listen_btn.config(
                text="●  Start Listening",
                state="normal",
                bg=COLORS["accent"],
                activebackground=COLORS["accent_hover"],
            )

    def _on_engine_change(self, _event=None) -> None:
        if self._listening or self._starting:
            self._stop_listening()
            self._set_status("Engine changed — press Start Listening", "idle")

    # --------------------------------------------------------------- events

    def _poll_events(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "text":
                    self._handle_text(str(payload))
                elif kind == "status":
                    text, state = payload  # type: ignore[misc]
                    self._set_status(str(text), str(state))
                elif kind == "error":
                    self._set_status(str(payload), "error")
                elif kind == "listening":
                    active, token = payload  # type: ignore[misc]
                    if token == self._start_token:
                        self._apply_listening_state(bool(active))
        except queue.Empty:
            pass
        self.after(50, self._poll_events)

    def _handle_text(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        command = parse_command(text)
        if command is not None:
            self._run_command(command.kind)
            return
        self._append_text(text)

    def _append_text(self, text: str) -> None:
        content = self._editor.get("1.0", "end-1c")
        prefix = " " if content and not content.endswith((" ", "\n")) else ""
        chunk = prefix + text + " "
        self._editor.insert("end", chunk)
        self._editor.see("end")
        self._last_utterance = chunk
        self._dirty = True

    def _run_command(self, kind: str) -> None:
        if kind == "new_note":
            self._new_note()
        elif kind == "save_note":
            self._save_current()
        elif kind == "stop":
            self._stop_listening()
        elif kind == "new_line":
            self._editor.insert("end", "\n")
            self._editor.see("end")
            self._last_utterance = ""
            self._dirty = True
        elif kind == "scratch":
            self._scratch_last()

    def _scratch_last(self) -> None:
        if not self._last_utterance:
            return
        content = self._editor.get("1.0", "end-1c")
        if content.endswith(self._last_utterance):
            start = len(content) - len(self._last_utterance)
            self._editor.delete(f"1.0+{start}c", "end")
            self._dirty = True
        self._last_utterance = ""

    # ---------------------------------------------------------------- notes

    def _on_editor_modified(self, _event=None) -> None:
        if self._editor.edit_modified():
            self._dirty = True
            self._editor.edit_modified(False)

    def _new_note(self, confirm: bool = True) -> None:
        if confirm and self._dirty and self._editor.get("1.0", "end-1c").strip():
            self._save_current(silent=True)
        self._current_path = None
        self._last_utterance = ""
        self._editor.delete("1.0", "end")
        self._editor.edit_modified(False)
        self._dirty = False
        self._notes_list.selection_clear(0, "end")
        self._set_status("New note", "idle")

    def _save_current(self, silent: bool = False) -> Path | None:
        body = self._editor.get("1.0", "end-1c").strip()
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
        self._refresh_notes(select=path)
        if not silent:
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

    def _refresh_notes(self, select: Path | None = None) -> None:
        self._notes_list.delete(0, "end")
        self._note_paths = []
        for summary in self._store.list_notes():
            title = summary.title
            if len(title) > 28:
                title = title[:27] + "…"
            stamp = summary.modified.strftime("%b %d, %H:%M")
            self._notes_list.insert("end", f"{title}  ·  {stamp}")
            self._note_paths.append(summary.path)
        if select is not None:
            try:
                index = self._note_paths.index(Path(select))
            except ValueError:
                return
            self._notes_list.selection_set(index)
            self._notes_list.see(index)

    def _on_note_select(self, _event=None) -> None:
        selection = self._notes_list.curselection()
        if not selection:
            return
        path = self._note_paths[selection[0]]
        if self._current_path == path:
            return
        if self._dirty and self._editor.get("1.0", "end-1c").strip():
            self._save_current(silent=True)
        self._load_note(path)

    def _load_note(self, path: Path) -> None:
        try:
            note = self._store.load(path)
        except OSError as exc:
            self._set_status(f"Could not open note: {exc}", "error")
            return
        self._current_path = path
        self._last_utterance = ""
        self._editor.delete("1.0", "end")
        self._editor.insert("1.0", note.body)
        self._editor.edit_modified(False)
        self._dirty = False
        self._set_status(f"Opened “{note.title}”", "idle")

    def _delete_note(self) -> None:
        selection = self._notes_list.curselection()
        if not selection:
            return
        path = self._note_paths[selection[0]]
        if not messagebox.askyesno("Delete note", f"Delete “{path.stem}”?", parent=self):
            return
        try:
            self._store.delete(path)
        except OSError as exc:
            self._set_status(f"Could not delete note: {exc}", "error")
            return
        if self._current_path == path:
            self._current_path = None
            self._editor.delete("1.0", "end")
            self._dirty = False
        self._refresh_notes()

    # ------------------------------------------------------------- shutdown

    def _on_close(self) -> None:
        if self._dirty and self._editor.get("1.0", "end-1c").strip():
            self._save_current(silent=True)
        session, self._session = self._session, None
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
        self.destroy()
