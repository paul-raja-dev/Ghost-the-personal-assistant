"""Unit tests for Ghost Mouse & Keyboard Control, Vision Coordinate Grounding, and GUI Safety."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from core import safety
from tools import input_tools, vision_tools, schemas


class TestInputSafety(unittest.TestCase):
    def test_blocked_hotkeys(self):
        self.assertEqual(safety.classify_hotkey(["ctrl", "alt", "del"])["tier"], "blocked")
        self.assertEqual(safety.classify_hotkey(["Control_L", "Alt_L", "Delete"])["tier"], "blocked")
        self.assertEqual(safety.classify_hotkey(["super", "l"])["tier"], "blocked")
        self.assertEqual(safety.classify_hotkey(["ctrl", "alt", "f3"])["tier"], "blocked")

    def test_safe_hotkeys(self):
        self.assertEqual(safety.classify_hotkey(["ctrl", "c"])["tier"], "safe")
        self.assertEqual(safety.classify_hotkey(["alt", "Tab"])["tier"], "safe")
        self.assertEqual(safety.classify_hotkey(["Return"])["tier"], "safe")

    def test_input_text_safety(self):
        self.assertEqual(safety.classify_input_text("sudo rm -rf /")["tier"], "blocked")
        self.assertEqual(safety.classify_input_text("hello world from ghost")["tier"], "safe")


class TestVisionLocate(unittest.TestCase):
    @patch("tools.vision_tools._refine_coords_with_zoom", return_value=(960, 300))
    @patch("tools.vision_tools.get_screen_resolution", return_value=(1920, 1200))
    @patch("tools.vision_tools._capture_screen_bytes", return_value=(b"fakepng", None))
    @patch(
        "tools.vision_tools._run_vision_prompt",
        return_value=('```json\n{"found": true, "x_norm": 500, "y_norm": 250, "confidence": "high", "element": "Search Bar"}\n```', None),
    )
    def test_locate_on_screen_maps_normalized_coords(self, _vis, _cap, _res, _ref):
        res = vision_tools.locate_on_screen("Search Bar")
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["found"])
        self.assertEqual(res["x"], 960)
        self.assertEqual(res["y"], 300)
        self.assertEqual(res["screen_width"], 1920)
        self.assertEqual(res["screen_height"], 1200)

    @patch("tools.vision_tools.get_screen_resolution", return_value=(1920, 1200))
    @patch("tools.vision_tools._capture_screen_bytes", return_value=(b"fakepng", None))
    @patch(
        "tools.vision_tools._run_vision_prompt",
        return_value=('{"found": false, "reason": "Dialog is closed"}', None),
    )
    def test_locate_on_screen_not_found(self, _vis, _cap, _res):
        res = vision_tools.locate_on_screen("Close Button")
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["found"])


class TestInputTools(unittest.TestCase):
    @patch("tools.input_tools._query_cursor_xy", return_value=(0, 0))
    def test_corner_failsafe_aborts(self, _pos):
        res = input_tools.mouse_move(500, 500)
        self.assertEqual(res["status"], "aborted")
        self.assertIn("fail-safe", res["message"].lower())

    @patch("tools.input_tools._query_cursor_xy", return_value=(400, 400))
    @patch("tools.input_tools._detect_mouse_backend", return_value="uinput_abs")
    @patch("tools.vision_tools.get_screen_resolution", return_value=(1920, 1200))
    @patch("tools.input_tools._get_uinput_mouse")
    def test_mouse_move_clamps_bounds_uinput(self, mock_get_dev, _res, _be, _pos):
        mock_dev = mock_get_dev.return_value
        res = input_tools.mouse_move(2500, -50)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["backend"], "uinput_abs")
        self.assertEqual(res["x"], 1919)
        self.assertEqual(res["y"], 0)
        mock_dev.move_abs.assert_called_once_with(1919, 0)

    @patch("tools.input_tools._query_cursor_xy", return_value=(400, 400))
    @patch("tools.input_tools._detect_mouse_backend", return_value="xdotool")
    @patch("tools.vision_tools.get_screen_resolution", return_value=(1920, 1200))
    @patch("tools.input_tools._run_cmd", return_value=(True, ""))
    def test_mouse_click_xdotool(self, mock_cmd, _res, _be, _pos):
        res = input_tools.mouse_click(100, 200, button="left", clicks=2)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["clicks"], 2)
        self.assertEqual(mock_cmd.call_count, 2)

    @patch("tools.input_tools._query_cursor_xy", return_value=(400, 400))
    @patch("tools.input_tools._detect_keyboard_backend", return_value="ydotool")
    @patch("tools.input_tools._run_cmd", return_value=(True, ""))
    def test_keyboard_type_blocks_dangerous_text(self, mock_cmd, _be, _pos):
        res = input_tools.keyboard_type("sudo rm -rf /")
        self.assertEqual(res["status"], "blocked")
        mock_cmd.assert_not_called()

    @patch("tools.input_tools._query_cursor_xy", return_value=(400, 400))
    @patch("tools.input_tools._detect_keyboard_backend", return_value="ydotool")
    @patch("tools.input_tools._run_cmd", return_value=(True, ""))
    def test_keyboard_hotkey_ydotool(self, mock_cmd, _be, _pos):
        res = input_tools.keyboard_hotkey(["ctrl", "c"])
        self.assertEqual(res["status"], "ok")
        mock_cmd.assert_called_once_with(["ydotool", "key", "--delay", "20", "ctrl+c"])

    def test_all_new_tools_registered_in_schemas(self):
        names = {t["function"]["name"] for t in schemas.get_openai_tools()}
        expected = {
            "locate_on_screen",
            "locate_all_on_screen",
            "highlight_on_screen",
            "clear_screen_overlay",
            "get_cursor_position",
            "mouse_move",
            "mouse_click",
            "mouse_drag",
            "mouse_scroll",
            "keyboard_type",
            "keyboard_hotkey",
            "wait_seconds",
            "open_app_or_url",
        }
        self.assertTrue(expected.issubset(names))

    @patch("tools.input_tools.subprocess.Popen")
    def test_open_app_or_url_launches_https(self, mock_popen):
        mock_popen.return_value.pid = 4242
        res = input_tools.open_app_or_url("https://www.youtube.com/results?search_query=lofi")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["pid"], 4242)
        mock_popen.assert_called_once()

    def test_open_app_or_url_rejects_unknown_app(self):
        res = input_tools.open_app_or_url("rm_everything_app")
        self.assertEqual(res["status"], "error")

    @patch("tools.vision_tools.get_screen_resolution", return_value=(1920, 1200))
    @patch("tools.vision_tools._capture_screen_bytes", return_value=(b"fakepng", None))
    @patch(
        "tools.vision_tools._run_vision_prompt",
        return_value=(
            '{"targets": [{"element": "Name", "found": true, "x_norm": 500, "y_norm": 250, "confidence": "high"}, {"element": "Missing", "found": false}]}',
            None,
        ),
    )
    def test_locate_all_on_screen_batch(self, _vis, _cap, _res):
        res = vision_tools.locate_all_on_screen("Name, Missing")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["targets"]), 2)
        self.assertEqual(res["targets"][0]["x"], 960)
        self.assertEqual(res["targets"][0]["y"], 300)
        self.assertFalse(res["targets"][1]["found"])


if __name__ == "__main__":
    unittest.main()
