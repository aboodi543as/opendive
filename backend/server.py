"""Local WebSocket bridge (127.0.0.1:8765) connecting aboodi UI/Overlay to Python backend."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Set

import websockets
from websockets.asyncio.server import ServerConnection

from audio_engine import AudioEngine, list_audio_devices
from config import OpenDiveSettings, UsageTracker, load_settings, update_settings
from desktop_control import DesktopController
from gemini_live import GeminiLiveSessionManager
from safety import SafetyMonitor
from screen_stream import ScreenStreamer
from tools import ToolExecutor
from wake_word import WakeWordListener


class OpenDiveServer:
    """Coordinates backend subsystems and broadcasts events to connected Electron windows."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.settings: OpenDiveSettings = load_settings()
        self.clients: Set[ServerConnection] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

        self.usage = UsageTracker()
        self.screen = ScreenStreamer(
            monitor_index=self.settings.selected_monitor,
            max_width=self.settings.max_frame_width,
            jpeg_quality=self.settings.jpeg_quality,
            diff_threshold=self.settings.frame_diff_threshold,
        )

        self.audio = AudioEngine(
            mic_device=self.settings.mic_device,
            speaker_device=self.settings.speaker_device,
            echo_guard=self.settings.echo_guard,
            on_level=self._on_audio_level_threadsafe,
        )

        self.safety = SafetyMonitor(
            settings_getter=lambda: self.settings,
            on_user_interrupt=self._on_user_interrupt_threadsafe,
            on_double_esc=self._on_double_esc_threadsafe,
        )

        self.desktop = DesktopController(
            action_speed=self.settings.action_speed,
            on_cursor_event=self.broadcast,
            on_synthetic_input=self.safety.mark_synthetic,
        )

        self.tools = ToolExecutor(
            desktop=self.desktop,
            screen=self.screen,
            safety=self.safety,
            settings_getter=lambda: self.settings,
            broadcast=self.broadcast,
            on_after_action=self._on_after_action,
        )

        self.session = GeminiLiveSessionManager(
            settings_getter=lambda: self.settings,
            audio=self.audio,
            screen=self.screen,
            tool_executor=self.tools,
            usage=self.usage,
            broadcast=self._broadcast_with_wake_sync,
        )

        self.wake = WakeWordListener(
            settings_getter=lambda: self.settings,
            on_wake=self._on_wake_triggered,
        )

    async def _broadcast_with_wake_sync(self, payload: dict) -> None:
        if payload.get("type") == "session_state":
            state = payload.get("state")
            if state in ("connecting", "live"):
                self.wake.set_suspended(True)
            elif state in ("idle", "error"):
                # Small delay before resuming wake word listener so mic releases cleanly
                asyncio.create_task(self._resume_wake_after_delay(0.8))
        await self.broadcast(payload)

    async def _resume_wake_after_delay(self, delay_s: float) -> None:
        await asyncio.sleep(delay_s)
        if not self.session.is_running and self.settings.wake_word_enabled:
            self.wake.set_suspended(False)

    async def _on_wake_triggered(self, trailing_command: str) -> None:
        """Called when user says 'يا روزي' / 'Hey Rosy'."""
        self.wake.set_suspended(True)
        await self.broadcast(
            {
                "type": "wake_triggered",
                "command": trailing_command,
                "assistant": self.settings.assistant_name,
            }
        )
        await self.session.start(initial_text=trailing_command or None)

    async def _on_after_action(self) -> None:
        await self.session.trigger_fresh_frame()

    def _on_audio_level_threadsafe(self, mic_lvl: float, spk_lvl: float) -> None:
        if self.loop is None or not self.clients:
            return
        asyncio.run_coroutine_threadsafe(
            self.broadcast(
                {
                    "type": "audio_level",
                    "mic": round(mic_lvl, 3),
                    "speaker": round(spk_lvl, 3),
                    "muted": self.audio.muted,
                }
            ),
            self.loop,
        )

    def _on_user_interrupt_threadsafe(self, source: str) -> None:
        if self.loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._handle_user_interrupt(source), self.loop)

    async def _handle_user_interrupt(self, source: str) -> None:
        await self.session.pause(f"user_{source}")
        msg = (
            "تم الإيقاف المؤقت — أنت تتحكم الآن."
            if self.settings.language == "ar"
            else "Paused — you have control."
        )
        await self.broadcast({"type": "status_note", "text": msg})

    def _on_double_esc_threadsafe(self) -> None:
        if self.loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._handle_double_esc(), self.loop)

    async def _handle_double_esc(self) -> None:
        await self.session.stop("double_esc")
        await self.broadcast({"type": "overlay_clear"})
        msg = (
            "تم إيقاف المهمة (Esc×2)."
            if self.settings.language == "ar"
            else "Task stopped (Esc×2)."
        )
        await self.broadcast({"type": "status_note", "text": msg})

    async def broadcast(self, payload: dict) -> None:
        if not self.clients:
            return
        raw = json.dumps(payload, ensure_ascii=False)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    async def send_initial_state(self, ws: ServerConnection) -> None:
        monitors = self.screen.list_monitors()
        active_bounds = self.screen.last_monitor_bounds
        for m in monitors:
            if m["index"] == self.settings.selected_monitor:
                active_bounds = m
                break
        await ws.send(
            json.dumps(
                {
                    "type": "init",
                    "settings": self.settings.safe_public_dict(),
                    "session_state": self.session.state,
                    "muted": self.audio.muted,
                    "usage": self.usage.status(self.settings),
                    "monitors": monitors,
                    "active_bounds": active_bounds,
                    "audio_devices": list_audio_devices(),
                },
                ensure_ascii=False,
            )
        )

    async def run_overlay_demo(self) -> None:
        """Let users verify pointers, rectangles, freehand drawing, notes, and Rosy's cursor."""
        is_ar = self.settings.language == "ar"
        bounds = self.screen.last_monitor_bounds
        await self.broadcast({"type": "monitor_bounds", "bounds": bounds})
        await self.broadcast({"type": "overlay_clear"})
        await self.broadcast(
            {
                "type": "overlay_add",
                "bounds": bounds,
                "item": {
                    "id": "demo-ptr-1",
                    "kind": "pointer",
                    "x": 50,
                    "y": 44,
                    "label": "هنا تشير روزي للعناصر" if is_ar else "Rosy points here",
                    "color": "#38bdf8",
                },
            }
        )
        await self.broadcast(
            {
                "type": "overlay_add",
                "bounds": bounds,
                "item": {
                    "id": "demo-rect-1",
                    "kind": "rect",
                    "x": 38,
                    "y": 33,
                    "x2": 62,
                    "y2": 54,
                    "label": "منطقة مظللة" if is_ar else "Highlighted area",
                    "color": "#22d3ee",
                },
            }
        )
        await self.broadcast(
            {
                "type": "overlay_add",
                "bounds": bounds,
                "item": {
                    "id": "demo-freehand-1",
                    "kind": "freehand",
                    "points": [[36, 58], [43, 60], [50, 57], [58, 60], [64, 58]],
                    "color": "#f43f5e",
                    "width": 4.5,
                    "label": "رسم حر" if is_ar else "Freehand draw",
                },
            }
        )
        await self.broadcast(
            {
                "type": "overlay_add",
                "bounds": bounds,
                "item": {
                    "id": "demo-note-1",
                    "kind": "note",
                    "x": 50,
                    "y": 22,
                    "text": (
                        "أهلاً! أنا روزي في برنامج aboodi — مرّر الماوس واضغط × لإغلاق أي رسمة"
                        if is_ar
                        else "Hi! I'm Rosy inside aboodi — hover and click × on any mark to dismiss"
                    ),
                    "text_color": "#f8fafc",
                    "bg_color": "#0f172a",
                },
            }
        )
        for px, py, state in ((28, 60, "moving"), (50, 44, "clicking"), (66, 36, "moving")):
            await self.broadcast(
                {
                    "type": "agent_cursor",
                    "x": px,
                    "y": py,
                    "state": state,
                    "label": "روزي",
                    "visible": True,
                    "bounds": bounds,
                }
            )
            await asyncio.sleep(0.65)
        await asyncio.sleep(0.8)
        await self.broadcast({"type": "agent_cursor", "visible": False})

    async def handle_command(self, ws: ServerConnection, msg: dict) -> None:
        cmd = msg.get("cmd")

        if cmd == "get_state":
            await self.send_initial_state(ws)

        elif cmd == "start":
            self.wake.set_suspended(True)
            await self.session.start()

        elif cmd == "stop":
            await self.session.stop("user_stop")

        elif cmd == "pause":
            await self.session.pause("user_pause")

        elif cmd == "resume":
            await self.session.resume()

        elif cmd == "send_text":
            self.wake.set_suspended(True)
            await self.session.send_text(str(msg.get("text", "")))

        elif cmd == "set_muted":
            muted = bool(msg.get("muted", False))
            self.audio.set_muted(muted)
            await self.broadcast({"type": "mute_state", "muted": muted})

        elif cmd == "set_mode":
            mode = msg.get("mode", "auto")
            if mode in ("auto", "guide", "act"):
                self.settings = update_settings(self.settings, {"mode": mode})
                await self.broadcast(
                    {"type": "settings_updated", "settings": self.settings.safe_public_dict()}
                )

        elif cmd == "update_settings":
            patch = msg.get("patch", {})
            if isinstance(patch, dict):
                self.settings = update_settings(self.settings, patch)
                self.desktop.action_speed = self.settings.action_speed
                self.screen.monitor_index = self.settings.selected_monitor
                self.screen.max_width = self.settings.max_frame_width
                self.screen.jpeg_quality = self.settings.jpeg_quality
                self.audio.echo_guard = self.settings.echo_guard
                # Sync selected monitor bounds immediately to overlay
                for m in self.screen.list_monitors():
                    if m["index"] == self.settings.selected_monitor:
                        await self.broadcast({"type": "monitor_bounds", "bounds": m})
                        break
                # Toggle wake-word listener cleanly
                if not self.session.is_running:
                    self.wake.set_suspended(not self.settings.wake_word_enabled)
                await self.broadcast(
                    {"type": "settings_updated", "settings": self.settings.safe_public_dict()}
                )

        elif cmd == "clear_api_key":
            merged = self.settings.model_dump()
            merged["gemini_api_key"] = ""
            from config import save_settings

            self.settings = OpenDiveSettings(**merged)
            save_settings(self.settings)
            await self.broadcast(
                {"type": "settings_updated", "settings": self.settings.safe_public_dict()}
            )

        elif cmd == "confirm_response":
            cid = str(msg.get("id", ""))
            approved = bool(msg.get("approved", False))
            self.safety.resolve_confirmation(cid, approved)

        elif cmd == "clear_overlay":
            await self.broadcast({"type": "overlay_clear"})

        elif cmd == "overlay_remove":
            await self.broadcast({"type": "overlay_remove", "id": str(msg.get("id", ""))})

        elif cmd == "reset_usage":
            self.usage.reset_week()
            await self.broadcast({"type": "usage_status", **self.usage.status(self.settings)})

        elif cmd == "demo_overlay":
            asyncio.create_task(self.run_overlay_demo())

        elif cmd == "test_api_key":
            key = str(msg.get("api_key", "")).strip() or self.settings.gemini_api_key
            await self._test_api_key(ws, key)

        elif cmd == "ping":
            await ws.send(json.dumps({"type": "pong"}))

    async def _test_api_key(self, ws: ServerConnection, key: str) -> None:
        if not key or key == "your_gemini_api_key_here":
            await ws.send(
                json.dumps({"type": "api_key_test", "ok": False, "error": "Missing API key"})
            )
            return
        try:
            from google import genai

            client = genai.Client(api_key=key)
            await asyncio.to_thread(lambda: list(client.models.list()))
            await ws.send(json.dumps({"type": "api_key_test", "ok": True}))
        except Exception as exc:
            await ws.send(
                json.dumps({"type": "api_key_test", "ok": False, "error": str(exc)})
            )

    async def _handler(self, ws: ServerConnection) -> None:
        self.clients.add(ws)
        try:
            await self.send_initial_state(ws)
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    await self.handle_command(ws, msg)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.discard(ws)

    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.safety.start()
        self.wake.start(self.loop)
        try:
            print(f"[aboodi] Backend listening on ws://{self.host}:{self.port}", flush=True)
        except Exception:
            pass
        try:
            async with websockets.serve(self._handler, self.host, self.port):
                await asyncio.Future()
        finally:
            self.wake.stop()
            await self.session.stop("shutdown")
            self.safety.stop()
            self.screen.close()
            self.audio.stop()


def create_server() -> OpenDiveServer:
    port = int(os.environ.get("ABOODI_PORT", os.environ.get("OPENDIVE_PORT", "8765")))
    return OpenDiveServer(host="127.0.0.1", port=port)
