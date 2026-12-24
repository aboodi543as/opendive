"""In-memory live screen capture stream with smart frame-diff gating.

Privacy guarantee: screenshots are held only in RAM and never written to disk.
"""

from __future__ import annotations

import io
import time
from typing import Tuple

import numpy as np
from PIL import Image

try:
    import mss
except ImportError:  # pragma: no cover
    mss = None


class ScreenStreamer:
    """Captures the active Windows monitor continuously for Gemini Live API."""

    def __init__(
        self,
        monitor_index: int = 1,
        max_width: int = 1280,
        jpeg_quality: int = 72,
        diff_threshold: float = 0.015,
    ) -> None:
        self.monitor_index = monitor_index
        self.max_width = max_width
        self.jpeg_quality = jpeg_quality
        self.diff_threshold = diff_threshold
        self._sct = None
        self._last_thumb: np.ndarray | None = None
        self._last_send_time: float = 0.0
        self.last_monitor_bounds: dict = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    def _ensure_sct(self):
        if mss is None:
            raise RuntimeError("mss is not installed. Run: pip install mss")
        if self._sct is None:
            self._sct = mss.mss()
        return self._sct

    def list_monitors(self) -> list[dict]:
        """Return available monitors (1-based indices matching mss)."""
        try:
            sct = self._ensure_sct()
            result = []
            for idx, mon in enumerate(sct.monitors):
                if idx == 0:
                    continue
                result.append(
                    {
                        "index": idx,
                        "left": mon["left"],
                        "top": mon["top"],
                        "width": mon["width"],
                        "height": mon["height"],
                    }
                )
            return result
        except Exception:
            return [{"index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080}]

    def _pick_monitor(self) -> dict:
        sct = self._ensure_sct()
        monitors = sct.monitors
        idx = self.monitor_index
        if idx < 1 or idx >= len(monitors):
            idx = 1 if len(monitors) > 1 else 0
        mon = monitors[idx]
        self.last_monitor_bounds = {
            "left": int(mon["left"]),
            "top": int(mon["top"]),
            "width": int(mon["width"]),
            "height": int(mon["height"]),
        }
        return mon

    def capture_frame(
        self, force: bool = False, min_keepalive_s: float = 4.0
    ) -> Tuple[bytes | None, dict]:
        """Capture a JPEG frame if screen changed significantly or forced.

        Returns (jpeg_bytes_or_None, monitor_bounds).
        """
        sct = self._ensure_sct()
        mon = self._pick_monitor()
        raw = sct.grab(mon)

        # Build RGB image in memory only
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        # Downscale thumbnail for fast diff comparison
        thumb_arr = np.asarray(img.resize((160, 90), Image.Resampling.BILINEAR), dtype=np.int16)
        now = time.monotonic()

        should_send = force or self._last_thumb is None or (now - self._last_send_time) >= min_keepalive_s
        if not should_send and self._last_thumb is not None:
            mean_diff = float(np.mean(np.abs(thumb_arr - self._last_thumb))) / 255.0
            if mean_diff >= self.diff_threshold:
                should_send = True

        if not should_send:
            return None, self.last_monitor_bounds

        self._last_thumb = thumb_arr
        self._last_send_time = now

        # Resize proportionally for low-latency Live API streaming
        if img.width > self.max_width:
            ratio = self.max_width / float(img.width)
            new_h = max(1, int(img.height * ratio))
            img = img.resize((self.max_width, new_h), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=True)
        return buf.getvalue(), self.last_monitor_bounds

    def reset_diff(self) -> None:
        self._last_thumb = None

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None
