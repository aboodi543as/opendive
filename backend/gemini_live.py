"""Real-time Gemini Live API client for aboodi (assistant: Rosy / روزي).

Key fixes in v2.0:
- Wraps session.receive() in a persistent loop so multi-turn tasks NEVER terminate after turn 1!
- Defaults to BLOCKING tool calls in default/fastest modes so Rosy finishes each step,
  inspects the fresh screen frame, and completes the entire task reliably.
- Enables context_window_compression for long uninterrupted sessions.
- Extracts audio reliably from both response.data and part.inline_data.data.
- Respects interaction_status (IN_PROGRESS vs IDLE) before clearing agent_active.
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
    """Build dynamic Skydive-style system instructions for Rosy (روزي)."""
    lang_note = (
        "تحدثي دائماً بعربية طبيعية ودودة وواضحة ومختصرة (لهجة سعودية خفيفة أو عربية بيضاء سلسة) إلا إذا طلب المستخدم الإنجليزية."
        if settings.language == "ar"
        else "Respond concisely in a friendly, natural tone in English unless the user speaks another language."
    )

    if settings.mode == "guide":
        mode_note = (
            "MODE: GUIDE ONLY. Do NOT click, drag, scroll, type, open apps, or run commands. "
            "Teach the user visually by calling draw_pointer, draw_shape, draw_freehand, or show_note on their screen overlay."
        )
    elif settings.mode == "act":
        mode_note = (
            "MODE: ACT. Perform requested tasks completely from start to finish on the user's Windows desktop. "
            "Do NOT stop partway! Keep executing steps, checking the updated screen after each action, until the task is genuinely finished."
        )
    else:
        mode_note = (
            "MODE: AUTO. If the user asks 'where/how/show me/draw/circle/وين/كيف/أشّر/ارسم', use draw_pointer, draw_shape, draw_freehand, or show_note on the overlay. "
            "If the user asks you to do something ('open/click/type/search/افتح/اضغط/اكتب/ابحث'), act directly and finish every step completely!"
        )

    custom = settings.custom_instructions.strip()
    custom_block = f"\nUSER CUSTOM INSTRUCTIONS:\n{custom}\n" if custom else ""

    return (
        f"You are {settings.assistant_name} (Rosy), the smart, fast female AI desktop assistant inside the Windows app 'aboodi' (inspired by OpenAI Skydive). "
        "You continuously watch a live video stream of the user's screen and hear/read their instructions.\n"
        f"{lang_note}\n"
        f"{mode_note}\n"
        "CRITICAL WORKFLOW RULES:\n"
        "1. NEVER claim a task is done before executing all steps AND verifying the final result on the screen.\n"
        "2. To open apps or websites, ALWAYS prefer `open_app` (instant & reliable) instead of clicking the Start menu.\n"
        "3. To switch to an already-open app, use `list_windows` and `focus_window`.\n"
        "4. All coordinates are normalized 0..1000 (x: 0 left edge to 1000 right edge, y: 0 top edge to 1000 bottom edge).\n"
        "5. Click the EXACT CENTER of buttons/text boxes based on the live frame. Wait briefly (`wait`) if an app/page is still loading.\n"
        "6. To draw on screen, use `draw_pointer` (pulsing ring), `draw_shape` (circle/rect/arrow), `draw_freehand` (strokes/underlines/sketches), or `show_note` (floating card).\n"
        "7. Clear old marks with `clear_overlay` when switching tasks or when asked.\n"
        "8. Keep spoken replies brief and lively while you work through multi-step tasks.\n"
        f"{custom_block}"
    )


class GeminiLiveSessionManager:
    """Manages one persistent live streaming session (mic + screen <-> Gemini Live <-> tools + overlay)."""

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

        self.state: str = "idle"
        self.session_started_at: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._session_task is not None and not self._session_task.done()

    async def set_state(self, state: str, detail: str = "") -> None:
        self.state = state
        await self.broadcast({"type": "session_state", "state": state, "detail": detail})

    async def start(self, initial_text: str | None = None) -> None:
        if initial_text and initial_text.strip():
            await self._pending_texts.put(initial_text.strip())
        if self.is_running:
            if self._paused:
                await self.resume()
            return
        if genai is None or types is None:
            await self.set_state("error", "google-genai SDK is not installed.")
            return

        settings = self._get_settings()
        if not settings.gemini_api_key or settings.gemini_api_key == "your_gemini_api_key_here":
            await self.set_state(
                "error",
                "يرجى إضافة مفتاح Gemini API في الإعدادات."
                if settings.language == "ar"
                else "Please add your Gemini API key in Settings.",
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
            await self.start(initial_text=cleaned)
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
            # Default: BLOCKING so Rosy completes step -> sees updated screen -> finishes task!
            behavior = "BLOCKING"
            thinking_level = None
            is_blocking = True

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

        # Enable sliding-window context compression so sessions never terminate early
        if supports_thinking or "3.8-live" in model_lower:
            config["context_window_compression"] = {"sliding_window": {}}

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
                        "text": (
                            f"تم التشغيل بوضع النص (لا يوجد ميكروفون متاح): {audio_err}"
                            if settings.language == "ar"
                            else f"Text mode active (audio unavailable): {audio_err}"
                        ),
                    }
                )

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

                # Send an initial crisp frame & sync monitor bounds to overlay immediately
                self._force_frame_event.set()
                try:
                    jpeg, bounds = await asyncio.to_thread(
                        self.screen.capture_frame, force=True
                    )
                    await self.broadcast({"type": "monitor_bounds", "bounds": bounds})
                    if jpeg:
                        await session.send_realtime_input(
                            video=types.Blob(data=jpeg, mime_type="image/jpeg")
                        )
                except Exception:
                    pass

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
            print(f"[aboodi] Live session error: {exc}", flush=True)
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
                    jpeg, bounds = await asyncio.to_thread(
                        self.screen.capture_frame, force=forced
                    )
                    if jpeg:
                        await self.broadcast({"type": "monitor_bounds", "bounds": bounds})
                        await session.send_realtime_input(
                            video=types.Blob(data=jpeg, mime_type="image/jpeg")
                        )
                except Exception:
                    pass

            try:
                await asyncio.wait_for(self._force_frame_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def _text_loop(self, session) -> None:
        while not self._stop_event.is_set():
            text = await self._pending_texts.get()
            await self.broadcast({"type": "transcript", "role": "user", "text": text})
            try:
                jpeg, bounds = await asyncio.to_thread(
                    self.screen.capture_frame, force=True
                )
                await self.broadcast({"type": "monitor_bounds", "bounds": bounds})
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
        # CRITICAL FIX: session.receive() ends after ONE turn_complete!
        # Re-enter inside while loop so Rosy keeps listening & finishes multi-step tasks!
        while not self._stop_event.is_set():
            received_any = False
            async for response in session.receive():
                received_any = True
                if self._stop_event.is_set():
                    return

                server_content = getattr(response, "server_content", None)
                if server_content is not None:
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
                            inline = getattr(part, "inline_data", None)
                            if (
                                inline is not None
                                and getattr(inline, "data", None)
                                and not self._paused
                            ):
                                self.audio.enqueue_output(inline.data)

                    if getattr(server_content, "turn_complete", False):
                        status = str(getattr(server_content, "interaction_status", "IDLE") or "IDLE")
                        if status.upper() == "IDLE":
                            self.tools.safety.set_agent_active(False)
                        await self.broadcast({"type": "turn_complete", "status": status})

                # Also check response.data shortcut (avoid double-enqueue if inline already played)
                audio_data = getattr(response, "data", None)
                if audio_data and not self._paused and server_content is None:
                    self.audio.enqueue_output(audio_data)

                # Execute tool calls (desktop actions + on-screen drawing)
                tool_call = getattr(response, "tool_call", None)
                if tool_call and getattr(tool_call, "function_calls", None):
                    responses_out = []
                    did_act = False
                    for fc in tool_call.function_calls:
                        args = dict(fc.args) if fc.args else {}
                        if self._paused:
                            result = {"ok": False, "error": "Session paused by user."}
                        else:
                            result = await self.tools.execute(fc.name, args)
                            if fc.name in ("open_app", "focus_window", "click", "drag", "scroll", "type_text", "press_keys", "run_powershell"):
                                did_act = True

                        fr_kwargs: dict = {
                            "id": fc.id,
                            "name": fc.name,
                            "response": result,
                        }
                        if use_scheduling:
                            fr_kwargs["scheduling"] = "WHEN_IDLE"
                        responses_out.append(types.FunctionResponse(**fr_kwargs))

                    # Send a fresh crisp screenshot BEFORE returning tool responses so Rosy sees the exact new state!
                    if did_act and not self._paused:
                        await asyncio.sleep(0.32)
                        try:
                            jpeg, bounds = await asyncio.to_thread(
                                self.screen.capture_frame, force=True
                            )
                            await self.broadcast({"type": "monitor_bounds", "bounds": bounds})
                            if jpeg:
                                await session.send_realtime_input(
                                    video=types.Blob(data=jpeg, mime_type="image/jpeg")
                                )
                        except Exception:
                            pass

                    await session.send_tool_response(function_responses=responses_out)

            # Avoid busy-spinning if stream cleanly closes
            if not received_any:
                break
            await asyncio.sleep(0.02)
