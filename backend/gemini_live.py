"""Real-time Gemini Live API client (audio + live screen video + tool calling).

Supports gemini-live-1 (default), gemini-4-live, gemini-3.8-live, and legacy live models.
Uses BidiGenerateContent WebSockets via the official google-genai SDK.
"""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from audio_engine import AudioEngine, MIC_SAMPLE_RATE
from config import OpenDiveSettings, UsageTracker
from screen_stream import ScreenStreamer
from tools import ToolExecutor, build_tool_declarations

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover
    genai = None
    types = None


def build_system_instruction(settings: OpenDiveSettings) -> str:
    """Build dynamic Skydive-style system instructions."""
    lang_note = (
        "Respond concisely in natural Arabic (Saudi/neutral modern Arabic) unless the user speaks English."
        if settings.language == "ar"
        else "Respond concisely in clear English unless the user speaks another language."
    )

    if settings.mode == "guide":
        mode_note = (
            "MODE: GUIDE ONLY. Do NOT click, drag, scroll, type, or run commands. "
            "Teach the user by calling draw_pointer, draw_shape, or show_note on their screen overlay."
        )
    elif settings.mode == "act":
        mode_note = (
            "MODE: ACT. Perform requested tasks directly on the user's Windows desktop using mouse/keyboard tools, "
            "while briefly narrating what you are doing."
        )
    else:
        mode_note = (
            "MODE: AUTO. If the user asks 'where/how/show me', guide them with draw_pointer/draw_shape/show_note. "
            "If the user asks you to do something ('open/click/type/change/create'), act directly using desktop tools."
        )

    custom = settings.custom_instructions.strip()
    custom_block = f"\nUSER CUSTOM INSTRUCTIONS:\n{custom}\n" if custom else ""

    return (
        "You are OpenDive, a lightning-fast real-time Windows desktop assistant inspired by OpenAI Skydive. "
        "You continuously watch a live video stream of the user's desktop and hear/read their instructions.\n"
        f"{lang_note}\n"
        f"{mode_note}\n"
        "COORDINATE SYSTEM: All screen coordinates are normalized 0..1000 (x: 0 left to 1000 right, y: 0 top to 1000 bottom).\n"
        "GUIDELINES:\n"
        "- Be fast, concise, and collaborative. You can start the first obvious step while describing what you're doing.\n"
        "- Use show_note for short visual answers, steps, or color-coded labels on screen when text is faster than speech.\n"
        "- Clear old annotations with clear_overlay when moving to a new topic or when asked.\n"
        "- Never attempt to bypass safety prompts; if an action is cancelled by the user, acknowledge and wait.\n"
        "- After clicking or typing, wait briefly for the next screen frame to verify the result before clicking blindly again.\n"
        f"{custom_block}"
    )


class GeminiLiveSessionManager:
    """Manages one live streaming session (mic + screen <-> Gemini Live <-> tools + overlay)."""

    def __init__(
        self,
        settings_getter: Callable[[], OpenDiveSettings],
        audio: AudioEngine,
        screen: ScreenStreamer,
        tool_executor: ToolExecutor,
        usage: UsageTracker,
        broadcast: Callable[[dict], Awaitable[None]],
    ) -> None:
        self._get_settings = settings_getter
        self.audio = audio
        self.screen = screen
        self.tools = tool_executor
        self.usage = usage
        self.broadcast = broadcast

        self._session = None
        self._session_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._paused: bool = False
        self._force_frame_event = asyncio.Event()
        self._pending_texts: asyncio.Queue[str] = asyncio.Queue()

        self.state: str = "idle"  # idle | connecting | live | paused | error
        self.session_started_at: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._session_task is not None and not self._session_task.done()

    async def set_state(self, state: str, detail: str = "") -> None:
        self.state = state
        await self.broadcast({"type": "session_state", "state": state, "detail": detail})

    async def start(self) -> None:
        if self.is_running:
            return
        if genai is None or types is None:
            await self.set_state(
                "error",
                "google-genai SDK is not installed. Run: pip install google-genai",
            )
            return

        settings = self._get_settings()
        if not settings.gemini_api_key or settings.gemini_api_key == "your_gemini_api_key_here":
            await self.set_state(
                "error",
                "يرجى إضافة مفتاح Gemini API في الإعدادات." if settings.language == "ar" else "Please add your Gemini API key in Settings.",
            )
            return

        self._stop_event.clear()
        self._paused = False
        self._session_task = asyncio.create_task(self._run_loop())

    async def stop(self, reason: str = "stopped") -> None:
        self._stop_event.set()
        self._paused = False
        self.audio.stop()
        if self._session_task and not self._session_task.done():
            self._session_task.cancel()
            try:
                await asyncio.wait_for(self._session_task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        self._session_task = None
        self._session = None
        await self.tools.desktop.hide_cursor()
        self.tools.safety.set_agent_active(False)
        await self.set_state("idle", reason)

    async def pause(self, reason: str = "user_input") -> None:
        if not self.is_running:
            return
        self._paused = True
        self.audio.clear_output()
        self.tools.safety.set_agent_active(False)
        await self.set_state("paused", reason)

    async def resume(self) -> None:
        if not self.is_running:
            await self.start()
            return
        self._paused = False
        self._force_frame_event.set()
        await self.set_state("live", "resumed")

    async def send_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        if not self.is_running:
            await self._pending_texts.put(cleaned)
            await self.start()
            return
        if self._paused:
            await self.resume()
        await self._pending_texts.put(cleaned)
        self._force_frame_event.set()

    async def trigger_fresh_frame(self) -> None:
        self._force_frame_event.set()

    def _build_live_config(self, settings: OpenDiveSettings) -> tuple[dict, bool]:
        """Return (config_dict, is_blocking_mode) respecting Gemini Live API rules."""
        model_lower = settings.model.lower()
        supports_thinking = "live-1" in model_lower or "4-live" in model_lower
        is_legacy_sync_only = "3.1-flash-live" in model_lower

        # Map Skydive Model Speed to Gemini Live thinking_level & tool behavior
        if is_legacy_sync_only:
            behavior = "BLOCKING"
            thinking_level = None
            is_blocking = True
        elif settings.model_speed == "fastest":
            behavior = "BLOCKING"
            thinking_level = "MINIMAL" if supports_thinking else None
            is_blocking = True
        elif settings.model_speed == "deep":
            # LOW/MEDIUM requires NON_BLOCKING and no scheduling parameter
            behavior = "NON_BLOCKING"
            thinking_level = "LOW" if supports_thinking else None
            is_blocking = False
        else:
            behavior = "NON_BLOCKING"
            thinking_level = None
            is_blocking = False

        config: dict = {
            "response_modalities": ["AUDIO"],
            "system_instruction": build_system_instruction(settings),
            "tools": build_tool_declarations(behavior=behavior),
            "speech_config": {
                "voice_config": {
                    "prebuilt_voice_config": {"voice_name": settings.voice_name}
                }
            },
            "input_audio_transcription": {},
            "output_audio_transcription": {},
        }

        if thinking_level is not None:
            config["thinking_config"] = {"thinking_level": thinking_level}

        return config, is_blocking

    async def _run_loop(self) -> None:
        settings = self._get_settings()
        await self.set_state("connecting", settings.model)

        try:
            client = genai.Client(
                api_key=settings.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )
            config, is_blocking = self._build_live_config(settings)
            use_scheduling = (not is_blocking) and settings.model_speed != "deep"

            # Apply audio settings
            self.audio.mic_device = settings.mic_device
            self.audio.speaker_device = settings.speaker_device
            self.audio.echo_guard = settings.echo_guard
            loop = asyncio.get_running_loop()
            try:
                mic_queue = self.audio.start(loop)
            except Exception as audio_err:
                mic_queue = None
                await self.broadcast(
                    {
                        "type": "status_note",
                        "text": f"تم التشغيل بوضع النص (لا يوجد ميكروفون متاح): {audio_err}"
                        if settings.language == "ar"
                        else f"Text mode active (audio unavailable): {audio_err}",
                    }
                )

            # Configure screen streamer
            self.screen.monitor_index = settings.selected_monitor
            self.screen.max_width = settings.max_frame_width
            self.screen.jpeg_quality = settings.jpeg_quality
            self.screen.diff_threshold = settings.frame_diff_threshold
            self.screen.reset_diff()

            async with client.aio.live.connect(
                model=settings.model, config=config
            ) as session:
                self._session = session
                self.session_started_at = time.monotonic()
                await self.set_state("live", settings.model)

                # Send an initial frame immediately so Gemini sees the screen right away
                self._force_frame_event.set()

                tasks = [
                    asyncio.create_task(self._screen_loop(session)),
                    asyncio.create_task(self._text_loop(session)),
                    asyncio.create_task(self._usage_loop()),
                    asyncio.create_task(
                        self._receive_loop(session, use_scheduling=use_scheduling)
                    ),
                ]
                if mic_queue is not None:
                    tasks.append(asyncio.create_task(self._audio_loop(session, mic_queue)))

                try:
                    done, pending = await asyncio.wait(
                        tasks, return_when=asyncio.FIRST_COMPLETED
                    )
                    for t in pending:
                        t.cancel()
                    for t in done:
                        exc = t.exception()
                        if exc and not isinstance(exc, asyncio.CancelledError):
                            raise exc
                finally:
                    for t in tasks:
                        if not t.done():
                            t.cancel()

        except asyncio.CancelledError:
            pass
        except Exception as exc:
            await self.set_state("error", str(exc))
        finally:
            self.audio.stop()
            self._session = None
            await self.tools.desktop.hide_cursor()
            self.tools.safety.set_agent_active(False)
            if self.state not in ("error",):
                await self.set_state("idle", "closed")

    async def _audio_loop(self, session, mic_queue: asyncio.Queue[bytes]) -> None:
        while not self._stop_event.is_set():
            chunk = await mic_queue.get()
            if self._paused or self.audio.muted:
                continue
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={MIC_SAMPLE_RATE}")
            )

    async def _screen_loop(self, session) -> None:
        while not self._stop_event.is_set():
            settings = self._get_settings()
            interval = 1.0 / max(0.25, min(1.0, settings.capture_fps))
            forced = self._force_frame_event.is_set()
            if forced:
                self._force_frame_event.clear()

            if not self._paused:
                try:
                    jpeg, _bounds = await asyncio.to_thread(
                        self.screen.capture_frame, force=forced
                    )
                    if jpeg:
                        await session.send_realtime_input(
                            video=types.Blob(data=jpeg, mime_type="image/jpeg")
                        )
                except Exception:
                    # Don't kill session if a single grab misses (e.g. UAC secure desktop)
                    pass

            try:
                await asyncio.wait_for(self._force_frame_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def _text_loop(self, session) -> None:
        while not self._stop_event.is_set():
            text = await self._pending_texts.get()
            await self.broadcast({"type": "transcript", "role": "user", "text": text})
            # Grab fresh frame right before sending text request
            try:
                jpeg, _ = await asyncio.to_thread(self.screen.capture_frame, force=True)
                if jpeg:
                    await session.send_realtime_input(
                        video=types.Blob(data=jpeg, mime_type="image/jpeg")
                    )
            except Exception:
                pass
            await session.send_realtime_input(text=text)

    async def _usage_loop(self) -> None:
        last_tick = time.monotonic()
        while not self._stop_event.is_set():
            await asyncio.sleep(5.0)
            now = time.monotonic()
            delta = now - last_tick
            last_tick = now
            if self._paused:
                continue
            settings = self._get_settings()
            notice = self.usage.add_seconds(delta, settings)
            await self.broadcast({"type": "usage_status", **self.usage.status(settings)})
            if notice:
                await self.broadcast(notice)
                if notice.get("pause"):
                    await self.pause("usage_limit_50")

    async def _receive_loop(self, session, use_scheduling: bool) -> None:
        async for response in session.receive():
            if self._stop_event.is_set():
                break

            server_content = getattr(response, "server_content", None)
            if server_content is not None:
                # Handle user barge-in interruption
                if getattr(server_content, "interrupted", False):
                    self.audio.clear_output()
                    await self.broadcast({"type": "agent_interrupted"})

                in_tx = getattr(server_content, "input_transcription", None)
                if in_tx and getattr(in_tx, "text", None):
                    await self.broadcast(
                        {"type": "transcript", "role": "user", "text": in_tx.text}
                    )

                out_tx = getattr(server_content, "output_transcription", None)
                if out_tx and getattr(out_tx, "text", None):
                    await self.broadcast(
                        {"type": "transcript", "role": "model", "text": out_tx.text}
                    )

                model_turn = getattr(server_content, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    for part in model_turn.parts:
                        if getattr(part, "text", None):
                            await self.broadcast(
                                {"type": "transcript", "role": "model", "text": part.text}
                            )

                if getattr(server_content, "turn_complete", False):
                    self.tools.safety.set_agent_active(False)
                    await self.broadcast({"type": "turn_complete"})

            # Stream raw 24kHz PCM audio output
            audio_data = getattr(response, "data", None)
            if audio_data and not self._paused:
                self.audio.enqueue_output(audio_data)

            # Execute tool calls (desktop actions + on-screen overlay annotations)
            tool_call = getattr(response, "tool_call", None)
            if tool_call and getattr(tool_call, "function_calls", None):
                responses_out = []
                for fc in tool_call.function_calls:
                    args = dict(fc.args) if fc.args else {}
                    if self._paused:
                        result = {"ok": False, "error": "Session paused by user."}
                    else:
                        result = await self.tools.execute(fc.name, args)

                    fr_kwargs: dict = {
                        "id": fc.id,
                        "name": fc.name,
                        "response": result,
                    }
                    if use_scheduling:
                        fr_kwargs["scheduling"] = "WHEN_IDLE"
                    responses_out.append(types.FunctionResponse(**fr_kwargs))

                await session.send_tool_response(function_responses=responses_out)
