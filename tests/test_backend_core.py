"""Offline unit tests for aboodi / Rosy backend core modules."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from config import OpenDiveSettings, UsageTracker
from desktop_control import normalize_key, normalized_to_screen
from gemini_live import GeminiLiveSessionManager, build_system_instruction
from main import _SafeStream
from safety import is_risky_action
from tools import build_tool_declarations
from wake_word import parse_wake_json


class TestAboodiRosyCore(unittest.TestCase):
    def test_normalized_to_screen_scaling(self) -> None:
        bounds = {"left": 0, "top": 0, "width": 1920, "height": 1080}
        self.assertEqual(normalized_to_screen(500, 500, bounds), (960, 540))
        self.assertEqual(normalized_to_screen(0, 0, bounds), (0, 0))
        self.assertEqual(normalized_to_screen(1000, 1000, bounds), (1920, 1080))
        self.assertEqual(normalized_to_screen(-50, 1200, bounds), (0, 1080))

    def test_normalized_to_screen_secondary_monitor(self) -> None:
        bounds = {"left": 1920, "top": 0, "width": 2560, "height": 1440}
        self.assertEqual(normalized_to_screen(500, 500, bounds), (3200, 720))

    def test_key_normalization(self) -> None:
        self.assertEqual(normalize_key("Control"), "ctrl")
        self.assertEqual(normalize_key("Return"), "enter")
        self.assertEqual(normalize_key("Escape"), "esc")
        self.assertEqual(normalize_key("cmd"), "win")
        self.assertEqual(normalize_key("A"), "a")

    def test_risky_action_detection(self) -> None:
        s = OpenDiveSettings(confirm_risky_actions=True)
        risky, reason = is_risky_action("run_powershell", {"command": "Get-Process"}, s)
        self.assertTrue(risky)
        self.assertIn("PowerShell", reason)

        risky_ar, _ = is_risky_action("click", {"label": "حذف الملف نهائياً"}, s)
        self.assertTrue(risky_ar)

        risky_combo, _ = is_risky_action("press_keys", {"keys": ["shift", "delete"]}, s)
        self.assertTrue(risky_combo)

        safe, _ = is_risky_action("click", {"label": "Open Calculator"}, s)
        self.assertFalse(safe)

        s_off = OpenDiveSettings(confirm_risky_actions=False)
        self.assertFalse(is_risky_action("run_powershell", {"command": "Remove-Item x"}, s_off)[0])

    def test_tool_declarations_include_v2_tools(self) -> None:
        decls = build_tool_declarations(behavior="BLOCKING")
        fn_list = decls[0]["function_declarations"]
        names = {f["name"] for f in fn_list}
        for expected in (
            "open_app",
            "list_windows",
            "focus_window",
            "wait",
            "click",
            "move_cursor",
            "drag",
            "scroll",
            "type_text",
            "press_keys",
            "run_powershell",
            "draw_pointer",
            "draw_shape",
            "draw_freehand",
            "show_note",
            "clear_overlay",
        ):
            self.assertIn(expected, names)
        for fn in fn_list:
            self.assertEqual(fn["behavior"], "BLOCKING")

    def test_system_instruction_rosy_and_aboodi(self) -> None:
        s_guide = OpenDiveSettings(mode="guide", language="ar", custom_instructions="استخدم Chrome")
        instr = build_system_instruction(s_guide)
        self.assertIn("GUIDE ONLY", instr)
        self.assertIn("روزي", instr)
        self.assertIn("aboodi", instr)
        self.assertIn("استخدم Chrome", instr)

        s_act = OpenDiveSettings(mode="act", language="en")
        self.assertIn("MODE: ACT", build_system_instruction(s_act))

    def test_live_config_speed_mapping_and_compression(self) -> None:
        mgr = GeminiLiveSessionManager(
            settings_getter=lambda: OpenDiveSettings(),
            audio=None,
            screen=None,
            tool_executor=None,
            usage=None,
            broadcast=None,
        )
        cfg_fast, blocking_fast = mgr._build_live_config(
            OpenDiveSettings(model="gemini-live-1", model_speed="fastest")
        )
        self.assertTrue(blocking_fast)
        self.assertEqual(cfg_fast["thinking_config"]["thinking_level"], "MINIMAL")
        self.assertIn("context_window_compression", cfg_fast)

        cfg_deep, blocking_deep = mgr._build_live_config(
            OpenDiveSettings(model="gemini-live-1", model_speed="deep")
        )
        self.assertFalse(blocking_deep)
        self.assertEqual(cfg_deep["thinking_config"]["thinking_level"], "LOW")

        # Default now uses BLOCKING so Rosy finishes each step & verifies screen before next!
        cfg_def, blocking_def = mgr._build_live_config(
            OpenDiveSettings(model="gemini-4-live", model_speed="default")
        )
        self.assertTrue(blocking_def)
        self.assertNotIn("thinking_config", cfg_def)
        self.assertIn("context_window_compression", cfg_def)

    def test_parse_wake_json(self) -> None:
        self.assertEqual(
            parse_wake_json('{"wake": true, "command": "افتح كروم"}'),
            (True, "افتح كروم"),
        )
        self.assertEqual(
            parse_wake_json('```json\n{"wake": false, "command": ""}\n```'),
            (False, ""),
        )
        self.assertEqual(parse_wake_json("invalid"), (False, ""))

    def test_safe_stream_never_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "backend.log"
            stream = _SafeStream(log)
            self.assertEqual(stream.write("hello\n"), 6)
            stream.flush()
            self.assertIn("hello", log.read_text(encoding="utf-8"))

    def test_usage_tracker_notices_and_50pct_pause(self) -> None:
        import config

        with tempfile.TemporaryDirectory() as tmp:
            old_file = config.USAGE_FILE
            config.USAGE_FILE = Path(tmp) / "usage.json"
            try:
                tracker = UsageTracker()
                s = OpenDiveSettings(
                    weekly_limit_minutes=10, enable_usage_notices=True, pause_at_half_limit=True
                )
                n10 = tracker.add_seconds(65, s)
                self.assertIsNotNone(n10)
                self.assertFalse(n10["pause"])
                n50 = tracker.add_seconds(250, s)
                self.assertIsNotNone(n50)
                self.assertTrue(n50["pause"])
            finally:
                config.USAGE_FILE = old_file


if __name__ == "__main__":
    unittest.main()
