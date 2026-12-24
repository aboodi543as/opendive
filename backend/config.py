"""Persistent configuration and settings management for OpenDive."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal
from dotenv import load_dotenv
from pydantic import BaseModel, Field

APP_DIR = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "OpenDive"
CONFIG_FILE = APP_DIR / "settings.json"
USAGE_FILE = APP_DIR / "usage.json"

# Load local .env if present next to repo root
_REPO_ENV = Path(__file__).resolve().parent.parent / ".env"
if _REPO_ENV.exists():
    load_dotenv(_REPO_ENV)
else:
    load_dotenv()


ModelSpeed = Literal["default", "fastest", "deep"]
ActionSpeed = Literal["deliberate", "balanced", "fast"]
UiLanguage = Literal["ar", "en"]
AgentMode = Literal["auto", "guide", "act"]


class OpenDiveSettings(BaseModel):
    """User-configurable settings mirroring OpenAI Skydive."""

    gemini_api_key: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_API_KEY", "").strip()
    )
    model: str = Field(
        default_factory=lambda: os.environ.get("OPENDIVE_MODEL", "gemini-live-1").strip()
    )
    voice_name: str = "Aoede"
    language: UiLanguage = "ar"
    model_speed: ModelSpeed = "default"
    action_speed: ActionSpeed = "balanced"
    mode: AgentMode = "auto"
    custom_instructions: str = ""
    hotkey: str = "Control+Space"
    voice_toggle_hotkey: str = "Control+D"
    bar_position: Literal["top-center", "top-left", "top-right"] = "top-center"
    onboarding_done: bool = False
    auto_start_session: bool = True
    launch_on_boot: bool = False

    # Safety & human-in-the-loop
    pause_on_user_input: bool = True
    confirm_risky_actions: bool = True
    risky_countdown_seconds: int = Field(default=6, ge=2, le=30)
    always_confirm_keywords: list[str] = Field(
        default_factory=lambda: [
            "delete",
            "remove",
            "rm ",
            "del ",
            "format",
            "send",
            "submit",
            "purchase",
            "buy",
            "pay",
            "transfer",
            "unsubscribe",
            "shutdown",
            "restart",
            "uninstall",
            "حذف",
            "إرسال",
            "شراء",
            "دفع",
            "تحويل",
        ]
    )

    # Privacy & Screen Streaming
    capture_fps: float = Field(default=1.0, ge=0.25, le=1.0)
    frame_diff_threshold: float = Field(default=0.015, ge=0.0, le=0.5)
    jpeg_quality: int = Field(default=72, ge=30, le=95)
    max_frame_width: int = Field(default=1280, ge=640, le=1920)
    selected_monitor: int = 1  # mss monitor index (1 = primary monitor)

    # Audio settings
    mic_device: int | None = None
    speaker_device: int | None = None
    echo_guard: bool = True  # Duck mic briefly while agent speaks if no headphones

    # Usage allowance notices (matching Skydive soft warnings & 50% pause)
    weekly_limit_minutes: int = Field(default=300, ge=10, le=10080)
    enable_usage_notices: bool = True
    pause_at_half_limit: bool = True

    def safe_public_dict(self) -> dict:
        """Return settings dictionary with masked API key status for UI display."""
        data = self.model_dump()
        key = data.get("gemini_api_key", "")
        data["has_api_key"] = bool(key and key != "your_gemini_api_key_here")
        if data["has_api_key"]:
            data["gemini_api_key_masked"] = (
                f"{key[:4]}...{key[-4:]}" if len(key) > 10 else "****"
            )
        else:
            data["gemini_api_key_masked"] = ""
        # Keep gemini_api_key out of broadcast payloads
        data.pop("gemini_api_key", None)
        return data


def load_settings() -> OpenDiveSettings:
    """Load persisted settings from APPDATA or return defaults."""
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            settings = OpenDiveSettings(**raw)
            # Fall back to env var if saved key is empty
            if not settings.gemini_api_key:
                env_key = os.environ.get("GEMINI_API_KEY", "").strip()
                if env_key and env_key != "your_gemini_api_key_here":
                    settings.gemini_api_key = env_key
            return settings
        except Exception:
            pass
    return OpenDiveSettings()


def save_settings(settings: OpenDiveSettings) -> None:
    """Persist settings safely to APPDATA (never stores audio/video/screenshots)."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(
        json.dumps(settings.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def update_settings(current: OpenDiveSettings, patch: dict) -> OpenDiveSettings:
    """Merge a partial update dictionary into current settings and persist."""
    merged = current.model_dump()
    for key, value in patch.items():
        if key not in OpenDiveSettings.model_fields:
            continue
        # Don't overwrite an existing API key with an empty string unless explicitly requested
        if key == "gemini_api_key" and value == "":
            continue
        merged[key] = value
    updated = OpenDiveSettings(**merged)
    save_settings(updated)
    return updated


class UsageTracker:
    """Tracks weekly active session seconds & emits Skydive-style notices."""

    def __init__(self) -> None:
        self.used_seconds: float = 0.0
        self.week_id: str = self._current_week_id()
        self.notified_thresholds: set[int] = set()
        self.paused_at_50: bool = False
        self._load()

    @staticmethod
    def _current_week_id() -> str:
        from datetime import datetime, timezone

        iso = datetime.now(timezone.utc).isocalendar()
        return f"{iso.year}-W{iso.week:02d}"

    def _load(self) -> None:
        if USAGE_FILE.exists():
            try:
                data = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
                if data.get("week_id") == self.week_id:
                    self.used_seconds = float(data.get("used_seconds", 0.0))
                    self.notified_thresholds = set(data.get("notified_thresholds", []))
                    self.paused_at_50 = bool(data.get("paused_at_50", False))
            except Exception:
                pass

    def _save(self) -> None:
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            USAGE_FILE.write_text(
                json.dumps(
                    {
                        "week_id": self.week_id,
                        "used_seconds": round(self.used_seconds, 2),
                        "notified_thresholds": sorted(self.notified_thresholds),
                        "paused_at_50": self.paused_at_50,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def add_seconds(
        self, seconds: float, settings: OpenDiveSettings
    ) -> dict | None:
        """Record active seconds and return a notice event if crossing a threshold."""
        if self._current_week_id() != self.week_id:
            self.week_id = self._current_week_id()
            self.used_seconds = 0.0
            self.notified_thresholds.clear()
            self.paused_at_50 = False

        self.used_seconds += max(0.0, seconds)
        self._save()

        if not settings.enable_usage_notices:
            return None

        limit_seconds = settings.weekly_limit_minutes * 60.0
        pct = min(100.0, (self.used_seconds / limit_seconds) * 100.0) if limit_seconds > 0 else 0.0

        # Emit pause prompt once at 50%
        if settings.pause_at_half_limit and pct >= 50.0 and not self.paused_at_50:
            self.paused_at_50 = True
            self._save()
            return {
                "type": "usage_notice",
                "percent": round(pct, 1),
                "used_minutes": round(self.used_seconds / 60.0, 1),
                "limit_minutes": settings.weekly_limit_minutes,
                "pause": True,
            }

        for threshold in (10, 20, 30, 40, 60, 70, 80, 90, 100):
            if pct >= threshold and threshold not in self.notified_thresholds:
                self.notified_thresholds.add(threshold)
                self._save()
                return {
                    "type": "usage_notice",
                    "percent": round(pct, 1),
                    "used_minutes": round(self.used_seconds / 60.0, 1),
                    "limit_minutes": settings.weekly_limit_minutes,
                    "pause": False,
                }
        return None

    def reset_week(self) -> None:
        self.week_id = self._current_week_id()
        self.used_seconds = 0.0
        self.notified_thresholds.clear()
        self.paused_at_50 = False
        self._save()

    def status(self, settings: OpenDiveSettings) -> dict:
        limit_seconds = settings.weekly_limit_minutes * 60.0
        pct = min(100.0, (self.used_seconds / limit_seconds) * 100.0) if limit_seconds > 0 else 0.0
        return {
            "used_minutes": round(self.used_seconds / 60.0, 1),
            "limit_minutes": settings.weekly_limit_minutes,
            "percent": round(pct, 1),
        }
