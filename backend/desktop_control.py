"""DPI-aware Windows desktop input executor with smooth cursor animation & Arabic Unicode typing."""

from __future__ import annotations

import asyncio
import ctypes
import sys
import time
from typing import Awaitable, Callable

from config import ActionSpeed

try:
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.02
except ImportError:  # pragma: no cover
    pyautogui = None

try:
    import pyperclip
except ImportError:  # pragma: no cover
    pyperclip = None


def enable_windows_dpi_awareness() -> None:
    """Ensure accurate screen coordinates on Windows 125%/150%/200% display scaling."""
    if sys.platform != "win32":
        return
    try:
        # Per-Monitor V2 DPI Awareness
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


SPEED_PROFILES: dict[ActionSpeed, dict[str, float]] = {
    "deliberate": {
        "move_duration": 0.48,
        "pre_click_delay": 0.22,
        "post_action_delay": 0.35,
        "type_interval": 0.045,
        "tween_steps": 24,
    },
    "balanced": {
        "move_duration": 0.20,
        "pre_click_delay": 0.08,
        "post_action_delay": 0.14,
        "type_interval": 0.015,
        "tween_steps": 12,
    },
    "fast": {
        "move_duration": 0.04,
        "pre_click_delay": 0.01,
        "post_action_delay": 0.05,
        "type_interval": 0.0,
        "tween_steps": 3,
    },
}


# Normalize common key aliases emitted by LLMs to pyautogui key names
KEY_ALIASES = {
    "control": "ctrl",
    "cmd": "win",
    "command": "win",
    "super": "win",
    "meta": "win",
    "windows": "win",
    "return": "enter",
    "escape": "esc",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "del": "delete",
    "bs": "backspace",
}


def normalize_key(key: str) -> str:
    cleaned = key.strip().lower()
    return KEY_ALIASES.get(cleaned, cleaned)


def normalized_to_screen(
    nx: float, ny: float, bounds: dict
) -> tuple[int, int]:
    """Convert 0..1000 normalized coordinates to absolute virtual desktop pixels."""
    x_clamped = max(0.0, min(1000.0, float(nx)))
    y_clamped = max(0.0, min(1000.0, float(ny)))
    px = int(round(bounds["left"] + (x_clamped / 1000.0) * bounds["width"]))
    py = int(round(bounds["top"] + (y_clamped / 1000.0) * bounds["height"]))
    return px, py


class DesktopController:
    """Executes real mouse/keyboard actions and broadcasts virtual cursor updates."""

    def __init__(
        self,
        action_speed: ActionSpeed = "balanced",
        on_cursor_event: Callable[[dict], Awaitable[None]] | None = None,
        on_synthetic_input: Callable[[float], None] | None = None,
    ) -> None:
        self.action_speed: ActionSpeed = action_speed
        self.on_cursor_event = on_cursor_event
        self.on_synthetic_input = on_synthetic_input
        enable_windows_dpi_awareness()

    def _mark_synthetic(self, duration_s: float = 0.25) -> None:
        if self.on_synthetic_input:
            self.on_synthetic_input(duration_s)

    def _profile(self) -> dict[str, float]:
        return SPEED_PROFILES.get(self.action_speed, SPEED_PROFILES["balanced"])

    async def _emit_cursor(
        self,
        x: int,
        y: int,
        bounds: dict,
        state: str = "moving",
        label: str = "",
    ) -> None:
        if not self.on_cursor_event:
            return
        # Convert to monitor-relative normalized coordinates for Electron overlay
        rel_x = ((x - bounds["left"]) / max(1, bounds["width"])) * 100.0
        rel_y = ((y - bounds["top"]) / max(1, bounds["height"])) * 100.0
        await self.on_cursor_event(
            {
                "type": "agent_cursor",
                "x": round(rel_x, 3),
                "y": round(rel_y, 3),
                "state": state,
                "label": label,
                "visible": True,
            }
        )

    async def hide_cursor(self) -> None:
        if self.on_cursor_event:
            await self.on_cursor_event({"type": "agent_cursor", "visible": False})

    async def move_to(
        self, nx: float, ny: float, bounds: dict, label: str = ""
    ) -> tuple[int, int]:
        if pyautogui is None:
            raise RuntimeError("pyautogui is not installed.")
        tx, ty = normalized_to_screen(nx, ny, bounds)
        prof = self._profile()
        duration = prof["move_duration"]
        steps = max(1, int(prof["tween_steps"]))

        sx, sy = pyautogui.position()
        self._mark_synthetic(duration + 0.35)

        if duration <= 0.05:
            pyautogui.moveTo(tx, ty)
            await self._emit_cursor(tx, ty, bounds, "moving", label)
            return tx, ty

        step_sleep = duration / steps
        for i in range(1, steps + 1):
            t = i / steps
            # Smooth ease-out cubic motion
            eased = 1 - pow(1 - t, 3)
            cx = int(round(sx + (tx - sx) * eased))
            cy = int(round(sy + (ty - sy) * eased))
            self._mark_synthetic(0.25)
            pyautogui.moveTo(cx, cy)
            await self._emit_cursor(cx, cy, bounds, "moving", label)
            await asyncio.sleep(step_sleep)
        return tx, ty

    async def click(
        self,
        nx: float,
        ny: float,
        bounds: dict,
        button: str = "left",
        clicks: int = 1,
        label: str = "",
    ) -> str:
        tx, ty = await self.move_to(nx, ny, bounds, label=label)
        prof = self._profile()
        await asyncio.sleep(prof["pre_click_delay"])
        self._mark_synthetic(0.35)
        await self._emit_cursor(tx, ty, bounds, "clicking", label)
        btn = button if button in ("left", "right", "middle") else "left"
        pyautogui.click(x=tx, y=ty, clicks=max(1, min(3, clicks)), button=btn)
        await asyncio.sleep(prof["post_action_delay"])
        return f"Clicked {btn} ({clicks}x) at ({tx}, {ty})"

    async def drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        bounds: dict,
        button: str = "left",
    ) -> str:
        await self.move_to(x1, y1, bounds, label="drag")
        tx, ty = normalized_to_screen(x2, y2, bounds)
        prof = self._profile()
        duration = max(0.18, prof["move_duration"] * 1.4)
        self._mark_synthetic(duration + 0.4)
        await self._emit_cursor(tx, ty, bounds, "clicking", "drag")
        pyautogui.dragTo(tx, ty, duration=duration, button=button)
        await asyncio.sleep(prof["post_action_delay"])
        return f"Dragged to ({tx}, {ty})"

    async def scroll(
        self,
        nx: float | None,
        ny: float | None,
        delta_y: int,
        bounds: dict,
    ) -> str:
        if nx is not None and ny is not None:
            await self.move_to(nx, ny, bounds, label="scroll")
        self._mark_synthetic(0.3)
        pyautogui.scroll(int(delta_y))
        await asyncio.sleep(self._profile()["post_action_delay"])
        return f"Scrolled by {delta_y}"

    async def type_text(
        self, text: str, press_enter: bool = False
    ) -> str:
        """Type ASCII directly or use clipboard paste for Arabic/Unicode text."""
        if pyautogui is None:
            raise RuntimeError("pyautogui is not installed.")
        prof = self._profile()
        is_ascii = all(ord(ch) < 128 for ch in text)

        self._mark_synthetic(max(0.5, len(text) * prof["type_interval"] + 0.4))

        if is_ascii and prof["type_interval"] <= 0.05:
            pyautogui.write(text, interval=prof["type_interval"])
        elif pyperclip is not None:
            # Preserve existing clipboard safely
            old_clip = None
            try:
                old_clip = pyperclip.paste()
            except Exception:
                pass
            pyperclip.copy(text)
            await asyncio.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
            await asyncio.sleep(0.1)
            if old_clip is not None:
                try:
                    pyperclip.copy(old_clip)
                except Exception:
                    pass
        else:
            pyautogui.write(text, interval=prof["type_interval"])

        if press_enter:
            self._mark_synthetic(0.3)
            pyautogui.press("enter")

        await asyncio.sleep(prof["post_action_delay"])
        return f"Typed {len(text)} characters" + (" + Enter" if press_enter else "")

    async def press_keys(self, keys: list[str]) -> str:
        """Press a single key or a hotkey combination (e.g. ['ctrl', 'c'])."""
        if pyautogui is None:
            raise RuntimeError("pyautogui is not installed.")
        if not keys:
            return "No keys provided"
        norm = [normalize_key(k) for k in keys if k.strip()]
        self._mark_synthetic(0.35)
        if len(norm) == 1:
            pyautogui.press(norm[0])
        else:
            pyautogui.hotkey(*norm)
        await asyncio.sleep(self._profile()["post_action_delay"])
        return f"Pressed {'+'.join(norm)}"
