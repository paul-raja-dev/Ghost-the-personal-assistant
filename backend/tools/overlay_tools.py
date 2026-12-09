"""Minimal On-Screen Visual Overlay Tools for Ghost (kratos).

Draws subtle, click-through visual cues (ring, box, dot) and short labels
on top of the desktop when helpful, then auto-fades cleanly.
"""
import sys
from pathlib import Path
from typing import Optional

backend_root = Path(__file__).resolve().parent.parent
if str(backend_root) not in sys.path:
    sys.path.insert(0, str(backend_root))

from tools import vision_tools

_VALID_SHAPES = {"ring", "box", "dot"}


def highlight_on_screen(
    x: Optional[int] = None,
    y: Optional[int] = None,
    target_description: str = "",
    shape: str = "ring",
    label: str = "",
    duration_ms: int = 2200,
    width: int = 120,
    height: int = 38,
) -> dict:
    """Draw a minimal click-through highlight on the screen to point out a UI element.

    Use this only when visual guidance is helpful (e.g. showing the user where a button is,
    or briefly pulsing a target during a GUI action). Never dump long text into the overlay.

    Args:
        x: Optional X pixel coordinate. If omitted, target_description is located via Vision.
        y: Optional Y pixel coordinate.
        target_description: Optional UI target description to locate if (x, y) is omitted.
        shape: Visual cue shape ('ring', 'box', or 'dot'). Defaults to 'ring'.
        label: Optional very short label (<= 4 words).
        duration_ms: Auto-fade duration in milliseconds (400 to 8000). Defaults to 2200.
        width: Box width in pixels when shape='box'.
        height: Box height in pixels when shape='box'.

    Returns:
        Result dict confirming the overlay cue was sent.
    """
    cx, cy = x, y
    if cx is None or cy is None:
        if not target_description or not target_description.strip():
            return {"status": "error", "message": "Provide either (x, y) coordinates or target_description."}
        loc = vision_tools.locate_on_screen(target_description.strip())
        if loc.get("status") != "ok" or not loc.get("found"):
            return {
                "status": "error",
                "message": loc.get("reason") or loc.get("message") or "Could not locate target on screen.",
            }
        cx, cy = loc["x"], loc["y"]

    cue_shape = (shape or "ring").strip().lower()
    if cue_shape not in _VALID_SHAPES:
        cue_shape = "ring"

    short_label = " ".join((label or "").strip().split()[:4])
    clamped_ms = max(400, min(8000, int(duration_ms)))

    payload = {
        "x": int(cx),
        "y": int(cy),
        "shape": cue_shape,
        "label": short_label,
        "duration_ms": clamped_ms,
        "width": max(24, int(width)),
        "height": max(20, int(height)),
    }
    sent = vision_tools._signal_ui_window("overlay/draw", payload=payload)
    if not sent:
        return {
            "status": "skipped",
            "message": "Overlay bridge unavailable (CLI mode); coordinates resolved.",
            "x": int(cx),
            "y": int(cy),
        }

    return {
        "status": "ok",
        "x": int(cx),
        "y": int(cy),
        "shape": cue_shape,
        "label": short_label,
        "duration_ms": clamped_ms,
    }


def clear_screen_overlay() -> dict:
    """Immediately clear any active visual cues from the screen overlay.

    Returns:
        Result dict confirming the overlay was cleared.
    """
    sent = vision_tools._signal_ui_window("overlay/clear", payload={})
    return {"status": "ok" if sent else "skipped"}
