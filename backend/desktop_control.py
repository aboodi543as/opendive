"""DPI-aware Windows desktop input executor (native Win32 + pyautogui fallback).

Features:
- Per-Monitor V2 DPI awareness for pixel-exact coordinates at 100%/125%/150%/200%.
- Native Win32 SetCursorPos + mouse_event on Windows for accurate clicks across all apps.
- Smooth animated virtual cursor updates synced with Electron overlay.
- Reliable Arabic & English Unicode typing via clipboard paste with safe settle delay.
- Instant Windows app launching (open_app), window listing, and window focusing.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import subprocess
import sys
import time
from typing import Awaitable, Callable

from config import ActionSpeed

try:
    import pyautogui

    pyautogui.FAILSAFE = False  # Never crash on top-left corner / Start button!
    pyautogui.PAUSE = 0.015
except ImportError:  # pragma: no cover
    pyautogui = None

try:
    import pyperclip
except ImportError:  # pragma: no cover
    pyperclip = None


IS_WINDOWS = sys.platform == "win32"

# Win32 mouse_event flags
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800


def enable_windows_dpi_awareness() -> None:
    """Ensure accurate screen coordinates on Windows 125%/150%/200% display scaling."""
    if not IS_WINDOWS:
        return
    try:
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


def _win32_get_cursor_pos() -> tuple[int, int]:
    if IS_WINDOWS:
        try:
            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            return int(pt.x), int(pt.y)
        except Exception:
            pass
    if pyautogui is not None:
        pos = pyautogui.position()
        return int(pos.x), int(pos.y)
    return 0, 0


def _win32_set_cursor_pos(x: int, y: int) -> None:
    if IS_WINDOWS:
        try:
            ctypes.windll.user32.SetCursorPos(int(x), int(y))
            return
        except Exception:
            pass
    if pyautogui is not None:
        pyautogui.moveTo(int(x), int(y))


def _win32_click(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    _win32_set_cursor_pos(x, y)
    if IS_WINDOWS:
        try:
            down_up = {
                "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
                "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
                "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
            }.get(button, (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
            u32 = ctypes.windll.user32
            for i in range(max(1, min(3, clicks))):
                u32.mouse_event(down_up[0], 0, 0, 0, 0)
                time.sleep(0.025)
                u32.mouse_event(down_up[1], 0, 0, 0, 0)
                if i + 1 < clicks:
                    time.sleep(0.06)
            return
        except Exception:
            pass
    if pyautogui is not None:
        pyautogui.click(x=int(x), y=int(y), clicks=max(1, min(3, clicks)), button=button)


def _win32_scroll(delta_y: int) -> None:
    if IS_WINDOWS:
        try:
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(delta_y), 0)
            return
        except Exception:
            pass
    if pyautogui is not None:
        pyautogui.scroll(int(delta_y))


# Common Windows app aliases (Arabic + English -> launch target)
APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "المفكرة": "notepad.exe",
    "مفكرة": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "الحاسبة": "calc.exe",
    "حاسبة": "calc.exe",
    "paint": "mspaint.exe",
    "الرسام": "mspaint.exe",
    "explorer": "explorer.exe",
    "الملفات": "explorer.exe",
    "مستكشف الملفات": "explorer.exe",
    "cmd": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "chrome": "chrome",
    "كروم": "chrome",
    "قوقل كروم": "chrome",
    "جوجل كروم": "chrome",
    "edge": "msedge",
    "ايدج": "msedge",
    "firefox": "firefox",
    "فايرفوكس": "firefox",
    "vscode": "code",
    "vs code": "code",
    "settings": "ms-settings:",
    "الاعدادات": "ms-settings:",
    "الإعدادات": "ms-settings:",
    "task manager": "taskmgr.exe",
    "مدير المهام": "taskmgr.exe",
    "spotify": "spotify:",
    "سبوتيفاي": "spotify:",
    "discord": "discord:",
    "ديسكورد": "discord:",
    "word": "winword",
    "وورد": "winword",
    "excel": "excel",
    "اكسل": "excel",
    "إكسل": "excel",
    "powerpoint": "powerpnt",
    "بوربوينت": "powerpnt",
}


def list_open_windows() -> list[dict]:
    """List visible top-level Windows app windows with titles."""
    if not IS_WINDOWS:
        return []
    windows: list[dict] = []
    try:
        u32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def enum_cb(hwnd, _lparam):
            if u32.IsWindowVisible(hwnd):
                length = u32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    u32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip()
                    if title and title not in ("aboodi", "aboodi Overlay", "Program Manager"):
                        windows.append({"hwnd": int(hwnd), "title": title})
            return True

        u32.EnumWindows(enum_cb, 0)
    except Exception:
        pass
    return windows[:40]


def focus_window_by_title(query: str) -> str:
    """Bring the first matching visible Windows app window to the foreground."""
    if not IS_WINDOWS:
        return "Window focusing is only supported on Windows."
    needle = query.strip().lower()
    if not needle:
        return "Empty window title."
    u32 = ctypes.windll.user32
    SW_RESTORE = 9
    for win in list_open_windows():
        if needle in win["title"].lower():
            hwnd = win["hwnd"]
            try:
                if u32.IsIconic(hwnd):
                    u32.ShowWindow(hwnd, SW_RESTORE)
                # Ensure Windows allows foreground activation
                u32.SetForegroundWindow(hwnd)
                return f"Focused window: {win['title']}"
            except Exception as exc:
                return f"Failed to focus '{win['title']}': {exc}"
    return f"No visible window matching '{query}'."


def open_app_or_url(target: str) -> str:
    """Launch a Windows application by name/alias or open a URL/file path."""
    cleaned = target.strip()
    if not cleaned:
        return "Empty app name."
    lower = cleaned.lower()

    # Open URLs directly in default browser
    if lower.startswith(("http://", "https://", "www.")):
        url = cleaned if lower.startswith("http") else f"https://{cleaned}"
        if IS_WINDOWS:
            os.startfile(url)
            return f"Opened URL: {url}"
        return f"Would open URL: {url}"

    mapped = APP_ALIASES.get(lower, cleaned)

    if IS_WINDOWS:
        # URI protocol launches (ms-settings:, spotify:, discord:, etc.)
        if mapped.endswith(":") and len(mapped) > 2:
            try:
                os.startfile(mapped)
                return f"Launched {mapped}"
            except Exception as exc:
                return f"Failed to launch {mapped}: {exc}"

        # Try direct os.startfile / shell start (works for PATH apps & App Paths registry)
        try:
            subprocess.Popen(
                f'start "" "{mapped}"',
                shell=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return f"Launched {mapped}"
        except Exception:
            pass

        # Try Windows AppsFolder PowerShell lookup as fallback
        try:
            ps_cmd = (
                f"$app = Get-StartApps | Where-Object {{ $_.Name -like '*{cleaned}*' }} | Select-Object -First 1; "
                f"if ($app) {{ Start-Process ('shell:AppsFolder\\' + $app.AppID); Write-Output $app.Name }} "
                f"else {{ exit 1 }}"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0:
                return f"Launched Start App: {proc.stdout.strip() or cleaned}"
        except Exception:
            pass

        return f"Could not directly launch '{cleaned}'. Try pressing Win key and searching for it."

    return f"open_app simulated for '{mapped}' (non-Windows)."


SPEED_PROFILES: dict[ActionSpeed, dict[str, float]] = {
    "deliberate": {
        "move_duration": 0.42,
        "pre_click_delay": 0.16,
        "post_action_delay": 0.35,
        "type_interval": 0.035,
        "tween_steps": 20,
    },
    "balanced": {
        "move_duration": 0.18,
        "pre_click_delay": 0.06,
        "post_action_delay": 0.22,
        "type_interval": 0.012,
        "tween_steps": 10,
    },
    "fast": {
        "move_duration": 0.03,
        "pre_click_delay": 0.01,
        "post_action_delay": 0.12,
        "type_interval": 0.0,
        "tween_steps": 2,
    },
}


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


def normalized_to_screen(nx: float, ny: float, bounds: dict) -> tuple[int, int]:
    """Convert 0..1000 normalized coordinates to absolute virtual desktop pixels."""
    x_clamped = max(0.0, min(1000.0, float(nx)))
    y_clamped = max(0.0, min(1000.0, float(ny)))
    px = int(round(bounds["left"] + (x_clamped / 1000.0) * bounds["width"]))
    py = int(round(bounds["top"] + (y_clamped / 1000.0) * bounds["height"]))
    return px, py


class DesktopController:
    """Executes accurate real mouse/keyboard actions and broadcasts virtual cursor updates."""

    def __init__(
        self,
        action_speed: ActionSpeed = "balanced",
        on_cursor_event: Callable[[dict], Awaitable[None]] | None = None,
        on_synthetic_input: Callable[[float, tuple[int, int] | None], None] | None = None,
    ) -> None:
        self.action_speed: ActionSpeed = action_speed
        self.on_cursor_event = on_cursor_event
        self.on_synthetic_input = on_synthetic_input
        enable_windows_dpi_awareness()

    def _mark_synthetic(
        self, duration_s: float = 0.6, target_pos: tuple[int, int] | None = None
    ) -> None:
        if self.on_synthetic_input:
            try:
                self.on_synthetic_input(duration_s, target_pos)
            except TypeError:
                self.on_synthetic_input(duration_s)

    def _profile(self) -> dict[str, float]:
        return SPEED_PROFILES.get(self.action_speed, SPEED_PROFILES["balanced"])

    async def _emit_cursor(
        self,
        x: int,
        y: int,
        bounds: dict,
        state: str = "moving",
        label: str = "روزي",
    ) -> None:
        if not self.on_cursor_event:
            return
        rel_x = ((x - bounds["left"]) / max(1, bounds["width"])) * 100.0
        rel_y = ((y - bounds["top"]) / max(1, bounds["height"])) * 100.0
        await self.on_cursor_event(
            {
                "type": "agent_cursor",
                "x": round(rel_x, 3),
                "y": round(rel_y, 3),
                "state": state,
                "label": label or "روزي",
                "visible": True,
                "bounds": bounds,
            }
        )

    async def hide_cursor(self) -> None:
        if self.on_cursor_event:
            await self.on_cursor_event({"type": "agent_cursor", "visible": False})

    async def move_to(
        self, nx: float, ny: float, bounds: dict, label: str = ""
    ) -> tuple[int, int]:
        tx, ty = normalized_to_screen(nx, ny, bounds)
        prof = self._profile()
        duration = prof["move_duration"]
        steps = max(1, int(prof["tween_steps"]))

        sx, sy = _win32_get_cursor_pos()
        self._mark_synthetic(duration + 0.75, (tx, ty))

        if duration <= 0.04:
            _win32_set_cursor_pos(tx, ty)
            await self._emit_cursor(tx, ty, bounds, "moving", label)
            return tx, ty

        step_sleep = duration / steps
        for i in range(1, steps + 1):
            t = i / steps
            eased = 1 - pow(1 - t, 3)
            cx = int(round(sx + (tx - sx) * eased))
            cy = int(round(sy + (ty - sy) * eased))
            self._mark_synthetic(0.65, (cx, cy))
            _win32_set_cursor_pos(cx, cy)
            await self._emit_cursor(cx, cy, bounds, "moving", label)
            await asyncio.sleep(step_sleep)
        self._mark_synthetic(0.75, (tx, ty))
        _win32_set_cursor_pos(tx, ty)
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
        self._mark_synthetic(0.85, (tx, ty))
        await self._emit_cursor(tx, ty, bounds, "clicking", label)
        btn = button if button in ("left", "right", "middle") else "left"
        _win32_click(tx, ty, button=btn, clicks=clicks)
        await asyncio.sleep(prof["post_action_delay"])
        return f"Clicked {btn} ({clicks}x) at screen ({tx}, {ty}) [norm ({int(nx)}, {int(ny)})]"

    async def drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        bounds: dict,
        button: str = "left",
    ) -> str:
        await self.move_to(x1, y1, bounds, label="سحب")
        tx, ty = normalized_to_screen(x2, y2, bounds)
        prof = self._profile()
        duration = max(0.22, prof["move_duration"] * 1.4)
        self._mark_synthetic(duration + 0.85, (tx, ty))
        await self._emit_cursor(tx, ty, bounds, "clicking", "سحب")
        if pyautogui is not None:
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
            await self.move_to(nx, ny, bounds, label="تمرير")
        self._mark_synthetic(0.65)
        _win32_scroll(int(delta_y))
        await asyncio.sleep(self._profile()["post_action_delay"])
        return f"Scrolled by {delta_y}"

    async def type_text(self, text: str, press_enter: bool = False) -> str:
        """Type ASCII or Arabic/Unicode reliably (clipboard paste with safe settle delay)."""
        if pyautogui is None:
            raise RuntimeError("pyautogui is not installed.")
        prof = self._profile()
        is_ascii = all(ord(ch) < 128 for ch in text)

        self._mark_synthetic(max(0.9, len(text) * 0.03 + 0.8))

        if is_ascii and len(text) <= 24 and prof["type_interval"] <= 0.04:
            pyautogui.write(text, interval=prof["type_interval"])
        elif pyperclip is not None:
            old_clip = None
            try:
                old_clip = pyperclip.paste()
            except Exception:
                pass
            pyperclip.copy(text)
            await asyncio.sleep(0.08)
            pyautogui.hotkey("ctrl", "v")
            # Generous settle wait so Chrome/Word/Discord paste new text before restore
            await asyncio.sleep(0.28)
            if old_clip is not None:
                try:
                    pyperclip.copy(old_clip)
                except Exception:
                    pass
        else:
            pyautogui.write(text, interval=prof["type_interval"])

        if press_enter:
            self._mark_synthetic(0.65)
            await asyncio.sleep(0.05)
            pyautogui.press("enter")

        await asyncio.sleep(prof["post_action_delay"])
        return f"Typed {len(text)} characters" + (" + Enter" if press_enter else "")

    async def press_keys(self, keys: list[str]) -> str:
        if pyautogui is None:
            raise RuntimeError("pyautogui is not installed.")
        if not keys:
            return "No keys provided"
        norm = [normalize_key(k) for k in keys if k.strip()]
        self._mark_synthetic(0.7)
        if len(norm) == 1:
            pyautogui.press(norm[0])
        else:
            pyautogui.hotkey(*norm)
        await asyncio.sleep(self._profile()["post_action_delay"])
        return f"Pressed {'+'.join(norm)}"
