"""Gemini Live function declarations and tool router for aboodi / Rosy (روزي).

Includes reliable Windows app launching/focusing, pixel-accurate Win32 desktop control,
and rich Skydive-style on-screen overlay drawing tools (pointer, circle, rect, arrow, freehand, note).
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from typing import Awaitable, Callable

from config import OpenDiveSettings
from desktop_control import (
    DesktopController,
    focus_window_by_title,
    list_open_windows,
    open_app_or_url,
)
from safety import SafetyMonitor, is_risky_action
from screen_stream import ScreenStreamer


def build_tool_declarations(behavior: str = "BLOCKING") -> list[dict]:
    """Return Gemini Live function declarations with requested sync/async behavior."""
    decls = [
        # --- App & window control tools (fast, rock-solid!) ---
        {
            "name": "open_app",
            "description": "Open a Windows app or URL immediately (e.g. 'chrome', 'notepad', 'calc', 'explorer', 'settings', 'spotify', 'discord', 'code', or 'https://youtube.com'). Prefer this over clicking Start menu.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING", "description": "App name, Arabic/English alias, or URL to open."},
                },
                "required": ["name"],
            },
        },
        {
            "name": "list_windows",
            "description": "List titles of currently open visible Windows app windows.",
            "behavior": behavior,
            "parameters": {"type": "OBJECT", "properties": {}},
        },
        {
            "name": "focus_window",
            "description": "Bring an open Windows app window to the foreground by partial title.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Part of the window title to focus."},
                },
                "required": ["title"],
            },
        },
        {
            "name": "wait",
            "description": "Wait briefly for an app or webpage to finish loading before taking the next step.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "seconds": {"type": "NUMBER", "description": "Seconds to wait (0.3 to 5.0)."},
                },
                "required": ["seconds"],
            },
        },
        # --- Desktop input tools ---
        {
            "name": "click",
            "description": "Move the cursor and click on a screen element using normalized 0..1000 coordinates (0,0 top-left to 1000,1000 bottom-right).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "NUMBER", "description": "Horizontal position 0..1000 (left to right)."},
                    "y": {"type": "NUMBER", "description": "Vertical position 0..1000 (top to bottom)."},
                    "button": {"type": "STRING", "enum": ["left", "right", "middle"]},
                    "clicks": {"type": "INTEGER", "description": "1 for single click, 2 for double click."},
                    "label": {"type": "STRING", "description": "Short label of what is being clicked."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "move_cursor",
            "description": "Move the cursor smoothly to normalized coordinates without clicking (hover/point).",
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
            "description": "Scroll vertically at optional (x, y). Positive delta_y scrolls UP, negative scrolls DOWN (e.g. -360 or 360).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "delta_y": {"type": "INTEGER"},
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
            "description": "Press a key or hotkey combination, e.g. ['ctrl', 'l'] or ['ctrl', 'c'] or ['enter'] or ['win'].",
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
        # --- On-screen Skydive overlay drawing & guidance tools ---
        {
            "name": "draw_pointer",
            "description": "Place a glowing animated pointer beacon on top of the screen to point at any button or element (0..1000 coordinates).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "label": {"type": "STRING"},
                    "color": {"type": "STRING", "description": "Hex color like #38bdf8 or #fbbf24."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "draw_shape",
            "description": "Draw a circle, highlight rectangle, or arrow on top of the screen (0..1000 coordinates).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "shape": {"type": "STRING", "enum": ["circle", "rect", "arrow"]},
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "x2": {"type": "NUMBER"},
                    "y2": {"type": "NUMBER"},
                    "label": {"type": "STRING"},
                    "color": {"type": "STRING"},
                },
                "required": ["shape", "x", "y"],
            },
        },
        {
            "name": "draw_freehand",
            "description": "Draw a smooth freehand stroke/line/underline/sketch on top of the screen from an ordered list of normalized points (0..1000).",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "points": {
                        "type": "ARRAY",
                        "description": "List of [x, y] pairs in 0..1000 coordinates.",
                        "items": {
                            "type": "ARRAY",
                            "items": {"type": "NUMBER"},
                        },
                    },
                    "color": {"type": "STRING"},
                    "width": {"type": "NUMBER"},
                    "label": {"type": "STRING"},
                },
                "required": ["points"],
            },
        },
        {
            "name": "show_note",
            "description": "Display a crisp floating text note card on the screen overlay. Supports customizable text & background colors.",
            "behavior": behavior,
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING"},
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "text_color": {"type": "STRING"},
                    "bg_color": {"type": "STRING"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "clear_overlay",
            "description": "Clear all pointers, shapes, drawings, and notes from the screen overlay.",
            "behavior": behavior,
            "parameters": {"type": "OBJECT", "properties": {}},
        },
    ]
    return [{"function_declarations": decls}]


ACT_TOOLS = {
    "open_app",
    "focus_window",
    "click",
    "move_cursor",
    "drag",
    "scroll",
    "type_text",
    "press_keys",
    "run_powershell",
}


class ToolExecutor:
    """Routes Gemini Live tool calls to native Windows desktop control or transparent overlay."""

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

        if settings.mode == "guide" and name in ACT_TOOLS:
            return {
                "ok": False,
                "error": "Guide-only mode is active. Use draw_pointer, draw_shape, draw_freehand, or show_note instead of clicking or typing.",
            }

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
                        "text": (
                            "تم إلغاء الإجراء الحساس."
                            if settings.language == "ar"
                            else "Risky action cancelled."
                        ),
                    }
                )
                return {
                    "ok": False,
                    "error": "Action was cancelled by the user or confirmation timed out.",
                }

        bounds = self.screen.last_monitor_bounds

        try:
            if name in ACT_TOOLS:
                self.safety.set_agent_active(True)
                await self.broadcast({"type": "action_log", "tool": name, "args": args})

            if name == "open_app":
                res = await asyncio.to_thread(open_app_or_url, str(args.get("name", "")))
                await asyncio.sleep(1.0)
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "list_windows":
                wins = await asyncio.to_thread(list_open_windows)
                return {"ok": True, "windows": wins}

            if name == "focus_window":
                res = await asyncio.to_thread(focus_window_by_title, str(args.get("title", "")))
                await asyncio.sleep(0.35)
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "wait":
                secs = max(0.2, min(5.0, float(args.get("seconds", 1.0))))
                await asyncio.sleep(secs)
                await self.on_after_action()
                return {"ok": True, "result": f"Waited {secs:.1f}s"}

            if name == "click":
                res = await self.desktop.click(
                    float(args["x"]),
                    float(args["y"]),
                    bounds,
                    button=str(args.get("button", "left")),
                    clicks=int(args.get("clicks", 1)),
                    label=str(args.get("label", "روزي")),
                )
                await self.on_after_action()
                return {"ok": True, "result": res}

            if name == "move_cursor":
                tx, ty = await self.desktop.move_to(
                    float(args["x"]),
                    float(args["y"]),
                    bounds,
                    label=str(args.get("label", "روزي")),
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

            # --- Overlay Annotation Tools (always include monitor bounds!) ---
            if name == "draw_pointer":
                ann_id = str(uuid.uuid4())[:8]
                await self.broadcast(
                    {
                        "type": "overlay_add",
                        "bounds": bounds,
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
                        "bounds": bounds,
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

            if name == "draw_freehand":
                ann_id = str(uuid.uuid4())[:8]
                raw_pts = args.get("points", [])
                pts = []
                for p in raw_pts:
                    if isinstance(p, (list, tuple)) and len(p) >= 2:
                        pts.append([float(p[0]) / 10.0, float(p[1]) / 10.0])
                await self.broadcast(
                    {
                        "type": "overlay_add",
                        "bounds": bounds,
                        "item": {
                            "id": ann_id,
                            "kind": "freehand",
                            "points": pts,
                            "color": str(args.get("color", "#f43f5e")),
                            "width": float(args.get("width", 4.0)),
                            "label": str(args.get("label", "")),
                        },
                    }
                )
                return {"ok": True, "annotation_id": ann_id}

            if name == "show_note":
                ann_id = str(uuid.uuid4())[:8]
                await self.broadcast(
                    {
                        "type": "overlay_add",
                        "bounds": bounds,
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
