"""Ties microphone capture and transcription together on a worker thread."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable

from .audio import MicrophoneRecorder, Segment
from .transcriber import Transcriber


class VoiceSession:
    """Captures speech segments and transcribes them asynchronously."""

    def __init__(
        self,
        transcriber: Transcriber,
        on_text: Callable[[str], None],
        on_error: Callable[[str], None] | None = None,
        device: int | None = None,
    ) -> None:
        self._transcriber = transcriber
        self._on_text = on_text
        self._on_error = on_error or (lambda _message: None)
        self._segments: queue.Queue[Segment | None] = queue.Queue()
        self._recorder = MicrophoneRecorder(
            on_segment=self._segments.put,
            on_error=self._handle_error,
            device=device,
        )
        self._worker = threading.Thread(target=self._run, name="transcribe", daemon=True)
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._worker.start()
        try:
            self._recorder.start()
        except Exception:
            self._running = False
            self._segments.put(None)
            raise

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._recorder.stop()
        self._segments.put(None)
        # A spoken "stop listening" command arrives on the worker thread, so
        # only join when called from another thread.
        if self._worker is not threading.current_thread():
            self._worker.join(timeout=2.0)

    def _run(self) -> None:
        while True:
            segment = self._segments.get()
            if segment is None:
                break
            try:
                text = self._transcriber.transcribe(segment.audio)
            except Exception as exc:
                self._handle_error(exc)
                continue
            if text:
                self._on_text(text)

    def _handle_error(self, exc: Exception) -> None:
        self._on_error(str(exc))
