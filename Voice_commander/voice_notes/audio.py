"""Microphone capture and voice-activity segmentation."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000  # rate expected by the speech backends
FRAME_MS = 30


@dataclass
class Segment:
    """A chunk of speech, 16-bit mono PCM at :data:`SAMPLE_RATE`."""

    audio: bytes
    duration: float


class VADSegmenter:
    """Energy-based voice activity detector that emits speech segments.

    Frames are fed one at a time. A segment starts when the frame energy rises
    above an adaptive noise floor and ends after a run of silence (or when the
    segment reaches ``max_segment_ms``).
    """

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        frame_ms: int = FRAME_MS,
        noise_ratio: float = 2.5,
        min_threshold: float = 0.012,
        silence_ms: int = 700,
        min_speech_ms: int = 250,
        max_segment_ms: int = 15000,
        pre_roll_ms: int = 300,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.noise_ratio = noise_ratio
        self.min_threshold = min_threshold
        self._silence_frames = max(1, silence_ms // frame_ms)
        self._min_speech_frames = max(1, min_speech_ms // frame_ms)
        self._max_segment_frames = max(1, max_segment_ms // frame_ms)
        self._pre_roll_frames = max(0, pre_roll_ms // frame_ms)
        self.reset()

    def reset(self) -> None:
        # Start low so speech that begins immediately is still detected; the
        # floor adapts to the real background level while idle.
        self._noise_floor: float = 0.003
        self._pre_roll: deque[np.ndarray] = deque(maxlen=self._pre_roll_frames)
        self._frames: list[np.ndarray] = []
        self._in_speech = False
        self._silence_run = 0
        self._speech_frames = 0

    def feed(self, frame: np.ndarray) -> list[Segment]:
        """Feed one int16 frame; returns zero or one completed segment."""
        rms = self._rms(frame)
        threshold = max(self.min_threshold, self._noise_floor * self.noise_ratio)
        is_speech = rms > threshold

        if not self._in_speech:
            if is_speech:
                self._in_speech = True
                self._frames = list(self._pre_roll)
                self._frames.append(frame)
                self._speech_frames = 1
                self._silence_run = 0
            else:
                self._pre_roll.append(frame)
                # Track the background level only while idle so loud speech
                # does not drag the threshold up. Clamp so a noisy room cannot
                # push the floor above quiet speech.
                self._noise_floor = 0.98 * self._noise_floor + 0.02 * min(rms, 0.05)
            return []

        self._frames.append(frame)
        if is_speech:
            self._speech_frames += 1
            self._silence_run = 0
        else:
            self._silence_run += 1

        if (
            self._silence_run >= self._silence_frames
            or len(self._frames) >= self._max_segment_frames
        ):
            return self._finish()
        return []

    def _finish(self) -> list[Segment]:
        frames = self._frames
        speech_frames = self._speech_frames
        trailing = self._silence_run
        self._frames = []
        self._in_speech = False
        self._silence_run = 0
        self._speech_frames = 0
        self._pre_roll.clear()
        if speech_frames < self._min_speech_frames:
            return []
        # Keep only a short tail of silence so the clip stays tight.
        if trailing > 5:
            frames = frames[: len(frames) - (trailing - 5)]
        pcm = np.concatenate(frames).astype(np.int16).tobytes()
        return [Segment(audio=pcm, duration=len(pcm) / (2 * self.sample_rate))]

    @staticmethod
    def _rms(frame: np.ndarray) -> float:
        x = frame.astype(np.float32) / 32768.0
        return float(np.sqrt(np.mean(x * x)))


def list_input_devices() -> list[tuple[int, str]]:
    """Return ``(index, name)`` for every device that can record audio."""
    devices: list[tuple[int, str]] = []
    try:
        for index, info in enumerate(sd.query_devices()):
            if info.get("max_input_channels", 0) > 0:
                devices.append((index, str(info.get("name", f"Device {index}"))))
    except Exception:
        pass
    return devices


def _resample(frame: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Linear-interpolation resample of an int16 frame."""
    if src_rate == dst_rate or len(frame) == 0:
        return frame
    n_out = max(1, int(round(len(frame) * dst_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, num=len(frame), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, frame.astype(np.float32)).astype(np.int16)


class MicrophoneRecorder:
    """Captures microphone audio and emits speech segments via a callback."""

    def __init__(
        self,
        on_segment: Callable[[Segment], None],
        on_error: Callable[[Exception], None] | None = None,
        device: int | None = None,
        sample_rate: int = SAMPLE_RATE,
    ) -> None:
        self._on_segment = on_segment
        self._on_error = on_error
        self._device = device
        self._sample_rate = sample_rate
        self._native_rate = sample_rate
        self._vad = VADSegmenter(sample_rate=sample_rate)
        self._stream: sd.InputStream | None = None
        self._lock = threading.Lock()
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            info = sd.query_devices(self._device, "input")
            native_rate = round(float(info["default_samplerate"]))
            blocksize = max(1, int(native_rate * FRAME_MS / 1000))
            self._native_rate = native_rate
            self._vad.reset()
            self._stream = sd.InputStream(
                samplerate=native_rate,
                channels=1,
                dtype="int16",
                blocksize=blocksize,
                device=self._device,
                callback=self._callback,
            )
            self._stream.start()
            self._running = True

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _callback(self, indata, frames, time_info, status) -> None:
        if not self._running:
            return
        try:
            # PortAudio reuses the input buffer, so copy before keeping it.
            frame = indata[:, 0].copy()
            if self._native_rate != self._sample_rate:
                frame = _resample(frame, self._native_rate, self._sample_rate)
            for segment in self._vad.feed(frame):
                self._on_segment(segment)
        except Exception as exc:  # pragma: no cover - defensive
            if self._on_error is not None:
                self._on_error(exc)
