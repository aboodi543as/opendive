"""Lightweight voice wake-word listener for Rosy ("يا روزي" / "روزي" / "Hey Rosy" / "Rosy").

How it works:
- Runs ONLY while the live session is idle (zero screen video tokens used!).
- Uses local RMS Voice Activity Detection (CPU < 0.5% when quiet).
- Never writes audio to disk: short speech bursts (0.45s-4.5s) are checked in RAM via Gemini.
- When triggered, emits wake callback with any trailing command (e.g. "افتح كروم").
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import threading
import time
import wave
from typing import Awaitable, Callable

import numpy as np

from config import OpenDiveSettings

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover
    sd = None

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover
    genai = None
    types = None

SAMPLE_RATE = 16000
BLOCK_SAMPLES = 1024  # 64ms chunks
MIN_SPEECH_S = 0.45
MAX_SPEECH_S = 4.5
SILENCE_END_S = 0.65


def play_wake_chime(speaker_device: int | None = None) -> None:
    """Play a gentle two-note rising chime when Rosy wakes up."""
    if sd is None:
        return
    try:
        sr = 24000
        t1 = np.linspace(0, 0.09, int(sr * 0.09), False)
        t2 = np.linspace(0, 0.14, int(sr * 0.14), False)
        tone1 = np.sin(2 * np.pi * 587.33 * t1) * np.linspace(0.0, 1.0, t1.size) * np.linspace(1.0, 0.1, t1.size)
        tone2 = np.sin(2 * np.pi * 880.0 * t2) * np.linspace(0.0, 1.0, t2.size) * np.linspace(1.0, 0.0, t2.size)
        wave_data = (np.concatenate([tone1, tone2]) * 0.18).astype(np.float32)
        sd.play(wave_data, samplerate=sr, device=speaker_device, blocking=False)
    except Exception:
        pass


def pcm_to_wav_bytes(pcm_int16: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_int16)
    return buf.getvalue()


def parse_wake_json(text: str) -> tuple[bool, str]:
    """Parse JSON wake check output cleanly even if wrapped in code fences."""
    cleaned = text.strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not m:
        return False, ""
    try:
        obj = json.loads(m.group(0))
        return bool(obj.get("wake", False)), str(obj.get("command", "") or "").strip()
    except Exception:
        return False, ""


class WakeWordListener:
    """Standby energy-VAD listener that activates Rosy when she hears her name."""

    def __init__(
        self,
        settings_getter: Callable[[], OpenDiveSettings],
        on_wake: Callable[[str], Awaitable[None]],
    ) -> None:
        self._get_settings = settings_getter
        self._on_wake = on_wake

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread_lock = threading.Lock()
        self._stream = None
        self._running = False
        self._suspended = False
        self._checking = False
        self._last_check_time = 0.0

        self._speaking = False
        self._speech_bytes = bytearray()
        self._speech_start = 0.0
        self._last_voice_time = 0.0

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._suspended = False
        self._ensure_stream()

    def set_suspended(self, suspended: bool) -> None:
        """Pause mic capture while the active Gemini Live session owns the microphone."""
        self._suspended = suspended
        if suspended:
            self._close_stream()
            self._reset_buffer()
        else:
            self._ensure_stream()

    def stop(self) -> None:
        self._running = False
        self._close_stream()
        self._reset_buffer()

    def _reset_buffer(self) -> None:
        self._speaking = False
        self._speech_bytes.clear()

    def _ensure_stream(self) -> None:
        if sd is None or self._suspended:
            return
        settings = self._get_settings()
        if not settings.wake_word_enabled:
            self._close_stream()
            return
        with self._thread_lock:
            if self._stream is not None:
                return
            try:
                self._running = True
                self._stream = sd.RawInputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=BLOCK_SAMPLES,
                    device=settings.mic_device,
                    callback=self._audio_callback,
                )
                self._stream.start()
            except Exception as exc:
                self._stream = None
                self._running = False
                print(f"[aboodi] Wake word mic unavailable: {exc}", flush=True)

    def _close_stream(self) -> None:
        with self._thread_lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        if not self._running or self._suspended or self._checking or self._loop is None:
            return
        settings = self._get_settings()
        if not settings.wake_word_enabled or not settings.gemini_api_key:
            return

        raw = bytes(indata)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return
        rms = float(np.sqrt(np.mean(samples * samples))) / 32768.0
        now = time.monotonic()

        if rms >= settings.wake_sensitivity:
            if not self._speaking:
                self._speaking = True
                self._speech_bytes.clear()
                self._speech_start = now
            self._last_voice_time = now
            self._speech_bytes.extend(raw)
        elif self._speaking:
            self._speech_bytes.extend(raw)
            duration = now - self._speech_start
            silence_for = now - self._last_voice_time
            if silence_for >= SILENCE_END_S or duration >= MAX_SPEECH_S:
                utterance = bytes(self._speech_bytes)
                self._reset_buffer()
                if duration >= MIN_SPEECH_S and (now - self._last_check_time) >= 1.2:
                    self._last_check_time = now
                    self._checking = True
                    asyncio.run_coroutine_threadsafe(
                        self._verify_wake_phrase(utterance), self._loop
                    )

    async def _verify_wake_phrase(self, pcm_bytes: bytes) -> None:
        try:
            if genai is None or types is None:
                return
            settings = self._get_settings()
            if not settings.gemini_api_key or settings.gemini_api_key == "your_gemini_api_key_here":
                return

            wav_bytes = pcm_to_wav_bytes(pcm_bytes)
            phrases_str = ", ".join(f'"{p}"' for p in settings.wake_phrases)

            prompt = (
                f"Listen to this short audio clip. Did the speaker address the assistant by saying any wake phrase like: {phrases_str} "
                "(or close Arabic/English variants such as يا روزي, روزي, هلا روزي, هاي روزي, Hey Rosy, Rosy, Rosie)? "
                'Reply with strict JSON ONLY: {"wake": true/false, "command": "any request spoken after the name, or empty string"}.'
            )

            def _call():
                client = genai.Client(api_key=settings.gemini_api_key)
                resp = client.models.generate_content(
                    model=settings.wake_model,
                    contents=[
                        types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=120),
                )
                return getattr(resp, "text", "") or ""

            text = await asyncio.to_thread(_call)
            woke, command = parse_wake_json(text)
            if woke and not self._suspended:
                play_wake_chime(settings.speaker_device)
                await self._on_wake(command)
        except Exception as exc:
            print(f"[aboodi] Wake check skipped: {exc}", flush=True)
        finally:
            self._checking = False
