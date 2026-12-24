"""Safety guardrails matching OpenAI Skydive:

1. User input always supersedes agent input (moving mouse or typing pauses agent).
2. Double-Esc within 1 second kills the active task immediately.
3. Risky actions trigger a live countdown confirmation card before execution.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Awaitable, Callable

from config import OpenDiveSettings

try:
    from pynput import keyboard, mouse
except ImportError:  # pragma: no cover
    keyboard = None
    mouse = None


def is_risky_action(
    tool_name: str, args: dict, settings: OpenDiveSettings
) -> tuple[bool, str]:
    """Check if an action requires human review before executing."""
    if not settings.confirm_risky_actions:
        return False, ""

    keywords = [k.lower() for k in settings.always_confirm_keywords]
    text_parts = []

    if tool_name == "type_text":
        text_parts.append(str(args.get("text", "")))
        if args.get("press_enter"):
            text_parts.append("enter")
    elif tool_name == "press_keys":
        keys = args.get("keys", [])
        joined = "+".join(str(k).lower() for k in keys)
        if any(
            combo in joined
            for combo in (
                "shift+delete",
                "alt+f4",
                "ctrl+alt+delete",
                "win+r",
                "win+x",
            )
        ):
            return True, f"اختصار حساس / Sensitive shortcut: {joined}"
    elif tool_name == "click":
        text_parts.append(str(args.get("label", "")))
        text_parts.append(str(args.get("reason", "")))
    elif tool_name == "run_powershell":
        return True, f"أمر PowerShell: {str(args.get('command', ''))[:120]}"

    combined = " ".join(text_parts).lower()
    for kw in keywords:
        if kw and kw in combined:
            return True, f"إجراء يحتاج مراجعة ({kw}): {combined[:100]}"

    return False, ""


class SafetyMonitor:
    """Monitors physical user mouse/keyboard input to yield control instantly."""

    def __init__(
        self,
        settings_getter: Callable[[], OpenDiveSettings],
        on_user_interrupt: Callable[[str], None],
        on_double_esc: Callable[[], None],
    ) -> None:
        self._get_settings = settings_getter
        self._on_user_interrupt = on_user_interrupt
        self._on_double_esc = on_double_esc

        self._synthetic_until: float = 0.0
        self._agent_active: bool = False
        self._last_esc_time: float = 0.0
        self._last_mouse_pos: tuple[int, int] | None = None
        self._mouse_listener = None
        self._key_listener = None

        # Pending confirmation futures keyed by confirmation id
        self._pending_confirms: dict[str, asyncio.Future[bool]] = {}

    def mark_synthetic(self, duration_s: float = 0.3) -> None:
        """Ignore input events triggered by OpenDive's own mouse/keyboard calls."""
        target = time.monotonic() + max(0.1, duration_s)
        if target > self._synthetic_until:
            self._synthetic_until = target

    def set_agent_active(self, active: bool) -> None:
        self._agent_active = active
        if active:
            self._last_mouse_pos = None

    def _is_synthetic(self) -> bool:
        return time.monotonic() < self._synthetic_until

    def start(self) -> None:
        if mouse is None or keyboard is None:
            return
        try:
            self._mouse_listener = mouse.Listener(on_move=self._on_mouse_move)
            self._key_listener = keyboard.Listener(on_press=self._on_key_press)
            self._mouse_listener.start()
            self._key_listener.start()
        except Exception:
            # Headless Linux or restricted environments skip global hooks cleanly
            self._mouse_listener = None
            self._key_listener = None

    def stop(self) -> None:
        for listener in (self._mouse_listener, self._key_listener):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._mouse_listener = None
        self._key_listener = None
        self.cancel_all_confirmations()

    def _on_mouse_move(self, x: int, y: int) -> None:
        if not self._agent_active or self._is_synthetic():
            self._last_mouse_pos = (x, y)
            return
        if not self._get_settings().pause_on_user_input:
            return
        if self._last_mouse_pos is None:
            self._last_mouse_pos = (x, y)
            return
        dx = abs(x - self._last_mouse_pos[0])
        dy = abs(y - self._last_mouse_pos[1])
        self._last_mouse_pos = (x, y)
        # Ignore tiny sensor jitter; trigger on deliberate human mouse movement
        if dx + dy > 18:
            self._agent_active = False
            self._on_user_interrupt("mouse")

    def _on_key_press(self, key) -> None:
        if keyboard is None:
            return
        # Double-Esc check always works (even while agent is running)
        if key == keyboard.Key.esc:
            now = time.monotonic()
            if (now - self._last_esc_time) <= 1.0:
                self._last_esc_time = 0.0
                self._agent_active = False
                self.cancel_all_confirmations()
                self._on_double_esc()
                return
            self._last_esc_time = now
            return

        if not self._agent_active or self._is_synthetic():
            return
        if self._get_settings().pause_on_user_input:
            self._agent_active = False
            self._on_user_interrupt("keyboard")

    async def request_confirmation(
        self,
        reason: str,
        tool_name: str,
        args: dict,
        countdown_seconds: int,
        broadcast: Callable[[dict], Awaitable[None]],
    ) -> bool:
        """Pause and ask user in the floating bar to approve or cancel a risky action."""
        confirm_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending_confirms[confirm_id] = fut

        await broadcast(
            {
                "type": "confirm_request",
                "id": confirm_id,
                "reason": reason,
                "tool": tool_name,
                "args": args,
                "countdown": countdown_seconds,
            }
        )

        try:
            # Wait for explicit Approve / Cancel; default to False (safe!) on timeout
            return await asyncio.wait_for(fut, timeout=float(countdown_seconds))
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending_confirms.pop(confirm_id, None)
            await broadcast({"type": "confirm_resolved", "id": confirm_id})

    def resolve_confirmation(self, confirm_id: str, approved: bool) -> bool:
        fut = self._pending_confirms.get(confirm_id)
        if fut and not fut.done():
            fut.set_result(bool(approved))
            return True
        return False

    def cancel_all_confirmations(self) -> None:
        for fut in list(self._pending_confirms.values()):
            if not fut.done():
                fut.set_result(False)
        self._pending_confirms.clear()
