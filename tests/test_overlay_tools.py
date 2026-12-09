"""Unit tests for Ghost Minimal On-Screen Overlay Tools."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from tools import overlay_tools


class TestOverlayTools(unittest.TestCase):
    @patch("tools.vision_tools._signal_ui_window", return_value=True)
    def test_highlight_on_screen_with_coords(self, mock_signal):
        res = overlay_tools.highlight_on_screen(
            x=640,
            y=320,
            shape="ring",
            label="Click play button right here now",
            duration_ms=2000,
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["label"], "Click play button right")  # clamped <= 4 words
        mock_signal.assert_called_once_with(
            "overlay/draw",
            payload={
                "x": 640,
                "y": 320,
                "shape": "ring",
                "label": "Click play button right",
                "duration_ms": 2000,
                "width": 120,
                "height": 38,
            },
        )

    @patch("tools.vision_tools._signal_ui_window", return_value=True)
    @patch("tools.vision_tools.locate_on_screen", return_value={"status": "ok", "found": True, "x": 150, "y": 90})
    def test_highlight_on_screen_resolves_target(self, mock_loc, mock_signal):
        res = overlay_tools.highlight_on_screen(target_description="Refresh Button", shape="box", label="Refresh")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["x"], 150)
        self.assertEqual(res["y"], 90)
        mock_loc.assert_called_once_with("Refresh Button")
        mock_signal.assert_called_once()

    @patch("tools.vision_tools._signal_ui_window", return_value=False)
    def test_highlight_on_screen_cli_fallback(self, _mock_signal):
        res = overlay_tools.highlight_on_screen(x=100, y=100)
        self.assertEqual(res["status"], "skipped")

    @patch("tools.vision_tools._signal_ui_window", return_value=True)
    def test_clear_screen_overlay(self, mock_signal):
        res = overlay_tools.clear_screen_overlay()
        self.assertEqual(res["status"], "ok")
        mock_signal.assert_called_once_with("overlay/clear", payload={})


if __name__ == "__main__":
    unittest.main()
