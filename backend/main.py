"""Entry point for the aboodi Python backend (fixes Windows PyInstaller console=False Errno 22!)."""

from __future__ import annotations

import asyncio
import ctypes
import io
import os
import sys
import traceback
from pathlib import Path


def _enable_dpi_awareness_early() -> None:
    """Enable Per-Monitor V2 DPI awareness BEFORE importing mss/pyautogui/win32 modules."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class _SafeStream(io.TextIOBase):
    """Stream wrapper that writes to a log file and never throws Errno 22 on invalid Windows handles."""

    def __init__(self, log_path: Path, fallback=None) -> None:
        self._log_path = log_path
        self._fallback = fallback
        self._file = None
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self._log_path, "a", encoding="utf-8", errors="replace")
        except Exception:
            self._file = None

    def write(self, s: str) -> int:
        if not s:
            return 0
        if self._fallback is not None:
            try:
                self._fallback.write(s)
            except Exception:
                pass
        if self._file is not None:
            try:
                self._file.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self) -> None:
        if self._fallback is not None:
            try:
                self._fallback.flush()
            except Exception:
                pass
        if self._file is not None:
            try:
                self._file.flush()
            except Exception:
                pass


def _install_safe_stdio() -> None:
    """Prevent OSError: [Errno 22] Invalid argument when PyInstaller runs with console=False."""
    base = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "aboodi"
    log_path = base / "backend.log"

    def _is_broken(stream) -> bool:
        if stream is None:
            return True
        if getattr(sys, "frozen", False):
            # In Windows GUI builds (console=False), stdout/stderr handles can be invalid
            try:
                stream.write("")
                stream.flush()
            except Exception:
                return True
        return False

    if _is_broken(sys.stdout):
        sys.stdout = _SafeStream(log_path)
    if _is_broken(sys.stderr):
        sys.stderr = _SafeStream(log_path)


_enable_dpi_awareness_early()
_install_safe_stdio()

from server import create_server  # noqa: E402


def main() -> None:
    server = create_server()
    try:
        asyncio.run(server.serve())
    except KeyboardInterrupt:
        print("[aboodi] Shutting down.", flush=True)
        sys.exit(0)
    except Exception:
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
