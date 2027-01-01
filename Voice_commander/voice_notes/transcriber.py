"""Speech-to-text backends."""

from __future__ import annotations

import numpy as np
import speech_recognition as sr
from speech_recognition.recognizers.google import recognize_legacy


class TranscriptionError(RuntimeError):
    """Raised when a transcription backend cannot produce a result."""


class Transcriber:
    """Base class for speech-to-text backends."""

    name = "base"

    def transcribe(self, audio: bytes, sample_rate: int = 16000) -> str:
        """Transcribe 16-bit mono PCM audio and return the text (may be empty)."""
        raise NotImplementedError

    def close(self) -> None:
        """Release any resources held by the backend."""


class GoogleTranscriber(Transcriber):
    """Uses the free Google Web Speech API (requires an internet connection)."""

    name = "Online (Google)"

    def __init__(self, language: str = "en-US") -> None:
        self._recognizer = sr.Recognizer()
        self._language = language

    def transcribe(self, audio: bytes, sample_rate: int = 16000) -> str:
        data = sr.AudioData(audio, sample_rate, 2)
        try:
            return recognize_legacy(self._recognizer, data, language=self._language)
        except sr.UnknownValueError:
            return ""
        except sr.RequestError as exc:
            raise TranscriptionError(f"Google speech service unavailable: {exc}") from exc


class WhisperTranscriber(Transcriber):
    """Runs a local faster-whisper model (works offline after first download)."""

    name = "Offline (Whisper)"

    def __init__(self, model_size: str = "base", language: str | None = None) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionError(
                "faster-whisper is not installed. Run: pip install faster-whisper"
            ) from exc
        try:
            # int8 keeps memory low on CPU; "auto" would pick int8_float16,
            # which spikes RAM during inference.
            self._model = WhisperModel(model_size, device="auto", compute_type="int8")
        except Exception:
            # CUDA can be present without the required cuDNN libraries; fall
            # back to CPU rather than failing to start.
            self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
        self._language = language

    def transcribe(self, audio: bytes, sample_rate: int = 16000) -> str:
        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        try:
            segments, _info = self._model.transcribe(
                samples,
                language=self._language,
                beam_size=1,
                best_of=1,
                temperature=0.0,
                vad_filter=False,
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            return " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as exc:
            raise TranscriptionError(f"Whisper failed: {exc}") from exc
