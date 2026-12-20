"""Remove speaker audio from the microphone before sending it to Live.

The regular microphone stream contains both the user's voice and anything the
computer is playing. EchoGuard handles JARVIS's own output only; it has no
reference for Chrome/YouTube. This module supplies the system output reference
to WebRTC AEC3 and keeps all processing local to the machine.

System audio capture is optional at runtime. If the platform, permission, or
native dependencies are unavailable, the microphone continues unmodified.
"""

from __future__ import annotations

import queue
import threading
from typing import Callable

import numpy as np


class SystemAudioAEC:
    """Real-time mic echo cancellation using a local system-output reference."""

    SAMPLE_RATE = 16_000
    _MAX_QUEUED_CHUNKS = 8

    def __init__(self, on_status: Callable[[str], None] | None = None) -> None:
        self._on_status = on_status or (lambda _message: None)
        self._chunks: queue.Queue[np.ndarray] = queue.Queue(
            maxsize=self._MAX_QUEUED_CHUNKS
        )
        self._remainder = np.empty(0, dtype=np.int16)
        self._processor = None
        self._recorder = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._ready = False
        self._status_lock = threading.Lock()
        self._status_sent: set[str] = set()

    @property
    def available(self) -> bool:
        return self._ready

    def _status_once(self, message: str) -> None:
        with self._status_lock:
            if message in self._status_sent:
                return
            self._status_sent.add(message)
        try:
            self._on_status(message)
        except Exception:
            pass

    def start(self) -> None:
        if self._running:
            return
        try:
            from pywebrtc_audio import AudioProcessor

            self._processor = AudioProcessor(
                sample_rate=self.SAMPLE_RATE,
                num_channels=1,
                echo_cancellation=True,
                noise_suppression=True,
                ns_level=1,
                auto_gain_control=True,
                agc_gain_db=0.0,
                agc_max_gain_db=18.0,
                # Hint for the capture, speaker, and room delay. AEC3 keeps
                # adapting to the actual device path after startup.
                stream_delay_ms=80,
            )
        except Exception as exc:
            self._status_once(
                f"Mic echo cancellation unavailable ({type(exc).__name__}); "
                "continuing with the selected microphone."
            )
            return

        self._running = True
        self._thread = threading.Thread(
            target=self._capture_loop,
            daemon=True,
            name="SystemAudioReference",
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        recorder = self._recorder
        if recorder is not None:
            try:
                recorder.stop_recording()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
        self._ready = False

    def _capture_loop(self) -> None:
        try:
            from pysysaudio import SystemAudioRecorder

            recorder = SystemAudioRecorder(
                sample_rate=self.SAMPLE_RATE,
                channels=1,
                format="numpy",
                dtype="int16",
                buffer_seconds=0.25,
            )
            self._recorder = recorder
            recorder.start_recording()
            self._ready = True
            self._status_once(
                "Local system-audio echo cancellation is active."
            )
            for chunk in recorder.stream(timeout=0.02):
                if not self._running:
                    break
                samples = np.asarray(chunk, dtype=np.int16).reshape(-1).copy()
                if not samples.size:
                    continue
                try:
                    self._chunks.put_nowait(samples)
                except queue.Full:
                    # Preserve the newest render reference so a stalled reader
                    # does not build seconds of stale audio latency.
                    try:
                        self._chunks.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self._chunks.put_nowait(samples)
                    except queue.Full:
                        pass
        except Exception as exc:
            self._ready = False
            self._status_once(
                "System-audio echo cancellation could not start "
                f"({type(exc).__name__}: {str(exc)[:180]}). "
                "Allow it in System Settings → Privacy & Security → "
                "Screen & System Audio Recording if macOS asks."
            )
        finally:
            self._ready = False
            self._running = False

    def _take_reference(self, count: int) -> np.ndarray:
        """Read the next reference frame without blocking the mic callback."""
        while self._remainder.size < count:
            try:
                chunk = self._chunks.get_nowait()
            except queue.Empty:
                break
            if self._remainder.size:
                self._remainder = np.concatenate((self._remainder, chunk))
            else:
                self._remainder = chunk

        if self._remainder.size >= count:
            out = self._remainder[:count]
            self._remainder = self._remainder[count:]
            return out

        # Keep available samples aligned at the end of the current frame. The
        # AEC's delay estimator can then converge as the render tap warms up.
        out = np.zeros(count, dtype=np.int16)
        have = self._remainder.size
        if have:
            out[-have:] = self._remainder
            self._remainder = np.empty(0, dtype=np.int16)
        return out

    def process(self, microphone: np.ndarray) -> np.ndarray:
        """Return cleaned PCM with the same shape and dtype as the mic frame."""
        source = np.asarray(microphone)
        if self._processor is None:
            return source
        try:
            flat = np.asarray(source, dtype=np.int16).reshape(-1)
            reference = (self._take_reference(flat.size) if self._ready
                         else np.zeros(flat.size, dtype=np.int16))
            cleaned = self._processor.process(flat, reference)
            return np.asarray(cleaned, dtype=np.int16).reshape(source.shape)
        except Exception:
            # Never let an optional audio filter interrupt microphone capture.
            return source
