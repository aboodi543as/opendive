"""Gemini Live function declarations and tool router for OpenDive.

All coordinates use normalized 0..1000 space (0,0 = top-left, 1000,1000 = bottom-right)
so they remain accurate across any Windows monitor resolution and DPI scaling.
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from typing import Awaitable, Callable

from config import OpenDiveSettings
from desktop_control import DesktopController
from safety import SafetyMonitor, is_risky_action
from screen_stream import ScreenStreamer


def build_tool_declarations(behavior: str = "NON_BLOCKING") -> list[dict]:
    """Return Gemini Live function declarations with requested sync/async behavior."""
    decls = [
        # --- Desktop action tools ---
        {
            "name": "click",
            "description": "Move the cursor and click on a screen element using normalized 0..1000 coordinates.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "NUMBER", "description": "Horizontal position 0..1000 (left to right)."},
                    "y": {"type": "NUMBER", "description": "Vertical position 0..1000 (top to bottom)."},
                    "button": {"type": "STRING", "enum": ["left", "right", "middle"]},
                    "clicks": {"type": "INTEGER", "description": "1 for single click, 2 for double click."},
                    "label": {"type": "STRING", "description": "Short label of what is being clicked (used for UI & safety checks)."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "move_cursor",
            "description": "Move the cursor smoothly to normalized coordinates without clicking (useful to hover or point).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "label": {"type": "STRING"},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "drag",
            "description": "Drag mouse from (x1, y1) to (x2, y2) in normalized 0..1000 coordinates.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x1": {"type": "NUMBER"},
                    "y1": {"type": "NUMBER"},
                    "x2": {"type": "NUMBER"},
                    "y2": {"type": "NUMBER"},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
        {
            "name": "scroll",
            "description": "Scroll vertically at optional (x, y). Positive delta_y scrolls UP, negative scrolls DOWN.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "delta_y": {"type": "INTEGER", "description": "Scroll amount, e.g. -500 to scroll down, 500 to scroll up."},
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                },
                "required": ["delta_y"],
            },
        },
        {
            "name": "type_text",
            "description": "Type text (supports Arabic and English Unicode) into the currently focused field.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING"},
                    "press_enter": {"type": "BOOLEAN"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "press_keys",
            "description": "Press a key or keyboard shortcut combination, e.g. ['ctrl', 'c'] or ['enter'] or ['win'].",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "keys": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["keys"],
            },
        },
        {
            "name": "run_powershell",
            "description": "Execute a Windows PowerShell command (always asks the user for confirmation before running).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "command": {"type": "STRING"},
                },
                "required": ["command"],
            },
        },
        # --- On-screen Skydive overlay guidance tools ---
        {
            "name": "draw_pointer",
            "description": "Place a glowing animated pointer/beacon on the screen overlay to show the user where to look or click.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "label": {"type": "STRING", "description": "Optional short text label next to the pointer."},
                    "color": {"type": "STRING", "description": "Hex color like #38bdf8 or #fbbf24."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "draw_shape",
            "description": "Draw a circle, highlight rectangle, or arrow on top of the screen to guide or teach the user.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "shape": {"type": "STRING", "enum": ["circle", "rect", "arrow"]},
                    "x": {"type": "NUMBER", "description": "Start/center X (0..1000)."},
                    "y": {"type": "NUMBER", "description": "Start/center Y (0..1000)."},
                    "x2": {"type": "NUMBER", "description": "End X for rect/arrow or radius reference."},
                    "y2": {"type": "NUMBER", "description": "End Y for rect/arrow."},
                    "label": {"type": "STRING"},
                    "color": {"type": "STRING"},
                },
                "required": ["shape", "x", "y"],
            },
        },
        {
            "name": "show_note",
            "description": "Display a crisp floating text note card on the screen overlay (faster than long voice answers). Supports customizable text & background colors.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING"},
                    "x": {"type": "NUMBER", "description": "Optional X (0..1000), defaults to 500."},
                    "y": {"type": "NUMBER", "description": "Optional Y (0..1000), defaults to 140."},
                    "text_color": {"type": "STRING", "description": "Optional hex text color, e.g. #f8fafc."},
                    "bg_color": {"type": "STRING", "description": "Optional hex background color, e.g. #0f172a."},
                },
                "required": ["text"],
            },
        },
        {
            "name": "clear_overlay",
            "description": "Clear all pointers, shapes, drawings, and notes from the screen overlay.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {},
            },
        },
    ]
    return [{"function_declarations": decls}]


ACT_TOOLS = {"click", "move_cursor", "drag", "scroll", "type_text", "press_keys", "run_powershell"}


class ToolExecutor:
    """Routes Gemini Live tool calls to Windows desktop control or transparent overlay."""

    def __init__(
        self,
        desktop: DesktopController,
        screen: ScreenStreamer,
        safety: SafetyMonitor,
        settings_getter: Callable[[], OpenDiveSettings],
        broadcast: Callable[[dict], Awaitable[None]],
        on_after_action: Callable[[], Awaitable[None]],
    ) -> None:
        self.desktop = desktop
        self.screen = screen
        self.safety = safety
        self._get_settings = settings_getter
        self.broadcast = broadcast
        self.on_after_action = on_after_action

    async def execute(self, name: str, args: dict) -> dict:
        settings = self._get_settings()
        self.desktop.action_speed = settings.action_speed

        # Respect Guide-only mode strictly
        if settings.mode == "guide" and name in ACT_TOOLS:
            return {
                "ok": False,
                "error": "Guide-only mode is active. Use draw_pointer, draw_shape, or show_note instead of clicking or typing.",
            }

        # Check safety / human review before risky actions
        risky, reason = is_risky_action(name, args, settings)
        if risky:
            approved = await self.safety.request_confirmation(
                reason=reason,
                tool_name=name,
                args=args,
                countdown_seconds=settings.risky_countdown_seconds,
                broadcast=self.broadcast,
            )
            if not approved:
                await self.broadcast(
                    {
                        "type": "status_note",
                        "text": "تم إلغاء الإجراء الحساس." if settings.language == "ar" else "Risky action cancelled.",
                    }
                )
                return {"ok": False, "error": "Action was cancelled by the user or confirmation timed out."}

        bounds = self.screen.last_monitor_bounds

        try:
            if name in ACT_TOOLS:
                self.safety.set_agent_active(True)
                await self.broadcast({"type": "action_log", "tool": name, "args": args})

            if name == "click":
                res = await self.desktop.click(
                    float(args["x"]),
                    float(args["y"]),
                    bounds,
                    button=str(args.get("button", "left")),
                    clicks=int(args.get("clicks", 1)),
                    label=str(args.get("label", "")),
                )
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "move_cursor":
                tx, ty = await self.desktop.move_to(
                    float(args["x"]),
                    float(args["y"]),
                    bounds,
                    label=str(args.get("label", "")),
                )
                return {"ok": True, "result": f"Moved to ({tx}, {ty})"}

            if name == "drag":
                res = await self.desktop.drag(
                    float(args["x1"]),
                    float(args["y1"]),
                    float(args["x2"]),
                    float(args["y2"]),
                    bounds,
                )
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "scroll":
                nx = float(args["x"]) if "x" in args and args["x"] is not None else None
                ny = float(args["y"]) if "y" in args and args["y"] is not None else None
                res = await self.desktop.scroll(nx, ny, int(args["delta_y"]), bounds)
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "type_text":
                res = await self.desktop.type_text(
                    str(args["text"]), press_enter=bool(args.get("press_enter", False))
                )
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "press_keys":
                keys = args.get("keys", [])
                res = await self.desktop.press_keys([str(k) for k in keys])
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "run_powershell":
                cmd = str(args.get("command", "")).strip()
                if not cmd:
                    return {"ok": False, "error": "Empty command"}
                proc = await asyncio.to_thread(
                    subprocess.run,
                    ["powershell", "-NoProfile", "-Command", cmd],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                await self.on_after_action()
                return {
                    "ok": proc.returncode == 0,
                    "stdout": proc.stdout[:2000],
                    "stderr": proc.stderr[:1000],
                    "returncode": proc.returncode,
                }

            # --- Overlay Annotation Tools ---
            if name == "draw_pointer":
                ann_id = str(uuid.uuid4())[:8]
                await self.broadcast(
                    {
                        "type": "overlay_add",
                        "item": {
                            "id": ann_id,
                            "kind": "pointer",
                            "x": float(args["x"]) / 10.0,
                            "y": float(args["y"]) / 10.0,
                            "label": str(args.get("label", "")),
                            "color": str(args.get("color", "#38bdf8")),
                        },
                    }
                )
                return {"ok": True, "annotation_id": ann_id}

            if name == "draw_shape":
                ann_id = str(uuid.uuid4())[:8]
                x = float(args["x"]) / 10.0
                y = float(args["y"]) / 10.0
                x2 = float(args.get("x2", args["x"] + 90)) / 10.0
                y2 = float(args.get("y2", args["y"] + 60)) / 10.0
                await self.broadcast(
                    {
                        "type": "overlay_add",
                        "item": {
                            "id": ann_id,
                            "kind": str(args.get("shape", "circle")),
                            "x": x,
                            "y": y,
                            "x2": x2,
                            "y2": y2,
                            "label": str(args.get("label", "")),
                            "color": str(args.get("color", "#38bdf8")),
                        },
                    }
                )
                return {"ok": True, "annotation_id": ann_id}

            if name == "show_note":
                ann_id = str(uuid.uuid4())[:8]
                await self.broadcast(
                    {
                        "type": "overlay_add",
                        "item": {
                            "id": ann_id,
                            "kind": "note",
                            "x": float(args.get("x", 500)) / 10.0,
                            "y": float(args.get("y", 150)) / 10.0,
                            "text": str(args.get("text", "")),
                            "text_color": str(args.get("text_color", "#f8fafc")),
                            "bg_color": str(args.get("bg_color", "#0f172a")),
                        },
                    }
                )
                return {"ok": True, "annotation_id": ann_id}

            if name == "clear_overlay":
                await self.broadcast({"type": "overlay_clear"})
                return {"ok": True, "result": "Overlay cleared"}

            return {"ok": False, "error": f"Unknown tool: {name}"}

        except Exception as exc:
            return {"ok": False, "error": str(exc)}
