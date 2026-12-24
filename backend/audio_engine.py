"""Low-latency PCM audio engine (16kHz input, 24kHz output) for Gemini Live API.

Privacy guarantee: microphone audio is streamed live in RAM and never saved to disk.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover
    sd = None

MIC_SAMPLE_RATE = 16000
SPK_SAMPLE_RATE = 24000
CHANNELS = 1
CHUNK_SAMPLES = 1024  # ~64ms frames for snappy barge-in & VAD


def list_audio_devices() -> dict:
    """List available input and output audio devices."""
    if sd is None:
        return {"inputs": [], "outputs": []}
    inputs = []
    outputs = []
    try:
        for idx, dev in enumerate(sd.query_devices()):
            entry = {"index": idx, "name": dev["name"]}
            if dev.get("max_input_channels", 0) > 0:
                inputs.append(entry)
            if dev.get("max_output_channels", 0) > 0:
                outputs.append(entry)
    except Exception:
        pass
    return {"inputs": inputs, "outputs": outputs}


class AudioEngine:
    """Handles bidirectional raw 16-bit PCM streaming with mute & barge-in support."""

    def __init__(
        self,
        mic_device: int | None = None,
        speaker_device: int | None = None,
        echo_guard: bool = True,
        on_level: Callable[[float, float], None] | None = None,
    ) -> None:
        self.mic_device = mic_device
        self.speaker_device = speaker_device
        self.echo_guard = echo_guard
        self.on_level = on_level

        self.muted: bool = False
        self._running: bool = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._mic_queue: asyncio.Queue[bytes] | None = None

        self._play_lock = threading.Lock()
        self._play_buffer = bytearray()
        self._last_output_time: float = 0.0
        self._last_level_emit: float = 0.0
        self._mic_level: float = 0.0
        self._spk_level: float = 0.0

        self._in_stream = None
        self._out_stream = None

    @property
    def is_playing(self) -> bool:
        with self._play_lock:
            return len(self._play_buffer) > 0 or (time.monotonic() - self._last_output_time) < 0.25

    def start(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[bytes]:
        """Start audio capture and playback streams."""
        if sd is None:
            raise RuntimeError("sounddevice is not installed. Run: pip install sounddevice")

        self._loop = loop
        self._mic_queue = asyncio.Queue(maxsize=64)
        self._running = True

        self._in_stream = sd.RawInputStream(
            samplerate=MIC_SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=CHUNK_SAMPLES,
            device=self.mic_device,
            callback=self._input_callback,
        )
        self._out_stream = sd.RawOutputStream(
            samplerate=SPK_SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=CHUNK_SAMPLES,
            device=self.speaker_device,
            callback=self._output_callback,
        )
        self._in_stream.start()
        self._out_stream.start()
        return self._mic_queue

    def _compute_rms(self, pcm_bytes: bytes) -> float:
        if not pcm_bytes:
            return 0.0
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(samples * samples))) / 32768.0
        return min(1.0, rms * 4.5)

    def _emit_levels_throttled(self) -> None:
        if self.on_level is None:
            return
        now = time.monotonic()
        if (now - self._last_level_emit) >= 0.06:
            self._last_level_emit = now
            self.on_level(self._mic_level, self._spk_level)

    def _input_callback(self, indata, frames, time_info, status) -> None:
        if not self._running or self._loop is None or self._mic_queue is None:
            return

        if self.muted:
            self._mic_level = 0.0
            self._emit_levels_throttled()
            return

        raw = bytes(indata)
        level = self._compute_rms(raw)

        # Basic echo guard: avoid feeding speaker playback back into mic when no AEC
        if self.echo_guard and self.is_playing and level < 0.22:
            self._mic_level = 0.0
            self._emit_levels_throttled()
            return

        self._mic_level = level
        self._emit_levels_throttled()

        def _enqueue():
            if self._mic_queue is None:
                return
            if self._mic_queue.full():
                try:
                    self._mic_queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                self._mic_queue.put_nowait(raw)
            except asyncio.QueueFull:
                pass

        self._loop.call_soon_threadsafe(_enqueue)

    def _output_callback(self, outdata, frames, time_info, status) -> None:
        needed = frames * 2  # int16 mono = 2 bytes/sample
        with self._play_lock:
            if len(self._play_buffer) >= needed:
                chunk = bytes(self._play_buffer[:needed])
                del self._play_buffer[:needed]
                self._last_output_time = time.monotonic()
            elif self._play_buffer:
                chunk = bytes(self._play_buffer) + bytes(needed - len(self._play_buffer))
                self._play_buffer.clear()
                self._last_output_time = time.monotonic()
            else:
                chunk = bytes(needed)
        outdata[:] = chunk
        self._spk_level = self._compute_rms(chunk)
        self._emit_levels_throttled()

    def enqueue_output(self, pcm_24k: bytes) -> None:
        """Push 24kHz 16-bit mono PCM audio chunk to playback buffer."""
        if not pcm_24k:
            return
        with self._play_lock:
            self._play_buffer.extend(pcm_24k)

    def clear_output(self) -> None:
        """Immediately stop playing queued audio (used on user barge-in / Stop)."""
        with self._play_lock:
            self._play_buffer.clear()
        self._spk_level = 0.0

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self._mic_level = 0.0
            self._emit_levels_throttled()

    def stop(self) -> None:
        self._running = False
        self.clear_output()
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
