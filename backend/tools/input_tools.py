"""Ghost Autonomous Mouse & Keyboard Control Tools for Linux (kratos).

Supports Wayland-universal input via `ydotool` (/dev/uinput) when configured,
with automatic fallback to `xdotool` on XWayland (DISPLAY=:0).
Enforces safety guardrails and a (0, 0) top-left corner fail-safe.
"""
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

backend_root = Path(__file__).resolve().parent.parent
if str(backend_root) not in sys.path:
    sys.path.insert(0, str(backend_root))

from core import safety
from tools import vision_tools

_XDOTOOL_KEY_MAP: Dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "super": "super",
    "win": "super",
    "meta": "super",
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Page_Up",
    "page_up": "Page_Up",
    "pagedown": "Page_Down",
    "page_down": "Page_Down",
    "insert": "Insert",
}

_BUTTON_MAP: Dict[str, int] = {
    "left": 1,
    "middle": 2,
    "right": 3,
}

_SCROLL_BUTTON_MAP: Dict[str, int] = {
    "up": 4,
    "down": 5,
    "left": 6,
    "right": 7,
}


def _x11_env() -> dict:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    return env


def _detect_backend() -> Optional[str]:
    """Select the active input backend: ydotool (Wayland+X11) or xdotool (XWayland)."""
    if shutil.which("ydotool"):
        uinput_ok = os.access("/dev/uinput", os.W_OK)
        socket_path = os.environ.get("YDOTOOL_SOCKET", "/tmp/.ydotool_socket")
        if uinput_ok or os.path.exists(socket_path):
            return "ydotool"
    if shutil.which("xdotool"):
        return "xdotool"
    return None


def _run_cmd(args: List[str], timeout: float = 8.0) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_x11_env(),
        )
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return True, (proc.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return False, f"Command timed out: {' '.join(args[:2])}"
    except Exception as exc:
        return False, str(exc)


def _clamp_coords(x: int, y: int) -> Tuple[int, int, int, int]:
    w, h = vision_tools.get_screen_resolution()
    cx = max(0, min(w - 1, int(x)))
    cy = max(0, min(h - 1, int(y)))
    return cx, cy, w, h


def _query_cursor_xy() -> Optional[Tuple[int, int]]:
    if not shutil.which("xdotool"):
        return None
    ok, out = _run_cmd(["xdotool", "getmouselocation", "--shell"], timeout=2.0)
    if not ok:
        return None
    mx = re.search(r"X=(\d+)", out)
    my = re.search(r"Y=(\d+)", out)
    if mx and my:
        return int(mx.group(1)), int(my.group(1))
    return None


def _check_failsafe() -> Optional[dict]:
    """Abort if the user moved the cursor to the (0, 0) top-left emergency corner."""
    pos = _query_cursor_xy()
    if pos is not None and pos == (0, 0):
        return {
            "status": "aborted",
            "message": "Fail-safe triggered: cursor is at (0, 0) top-left corner.",
        }
    return None


def _backend_unavailable_error() -> dict:
    return {
        "status": "error",
        "message": (
            "No GUI input backend available. Install ydotool (Wayland + X11) or xdotool (X11/XWayland)."
        ),
    }


def _move_pointer(backend: str, x: int, y: int) -> Tuple[bool, str]:
    if backend == "ydotool":
        return _run_cmd(["ydotool", "mousemove", "--absolute", "-x", str(x), "-y", str(y)])
    return _run_cmd(["xdotool", "mousemove", "--sync", str(x), str(y)])


def _map_xdotool_key(key: str) -> str:
    k = key.strip()
    low = k.lower()
    if low in _XDOTOOL_KEY_MAP:
        return _XDOTOOL_KEY_MAP[low]
    if re.fullmatch(r"f([1-9]|1[0-2])", low):
        return low.upper()
    return k


def get_cursor_position() -> dict:
    """Get the current mouse cursor coordinates (x, y), screen resolution, and active input backend.

    Returns:
        Dict containing current x, y, screen_width, screen_height, and backend.
    """
    backend = _detect_backend()
    w, h = vision_tools.get_screen_resolution()
    pos = _query_cursor_xy()
    if pos is None:
        return {
            "status": "ok" if backend else "error",
            "backend": backend or "none",
            "screen_width": w,
            "screen_height": h,
            "x": None,
            "y": None,
            "message": "Cursor position query unavailable on current session." if backend else "No input backend found.",
        }
    return {
        "status": "ok",
        "backend": backend or "none",
        "x": pos[0],
        "y": pos[1],
        "screen_width": w,
        "screen_height": h,
    }


def mouse_move(x: int, y: int) -> dict:
    """Move the mouse cursor to absolute screen coordinates (x, y) on kratos.

    Args:
        x: Horizontal pixel coordinate (0 is left edge).
        y: Vertical pixel coordinate (0 is top edge).

    Returns:
        Result dict with final clamped coordinates and backend used.
    """
    fs = _check_failsafe()
    if fs:
        return fs

    backend = _detect_backend()
    if not backend:
        return _backend_unavailable_error()

    cx, cy, w, h = _clamp_coords(x, y)
    ok, err = _move_pointer(backend, cx, cy)
    if not ok:
        return {"status": "error", "message": f"mouse_move failed ({backend}): {err}"}

    return {
        "status": "ok",
        "backend": backend,
        "x": cx,
        "y": cy,
        "screen_width": w,
        "screen_height": h,
    }


def mouse_click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    button: str = "left",
    clicks: int = 1,
) -> dict:
    """Click the mouse at (x, y) or at the current cursor position.

    Args:
        x: Optional horizontal pixel coordinate to move to before clicking.
        y: Optional vertical pixel coordinate to move to before clicking.
        button: Mouse button ('left', 'right', or 'middle'). Defaults to 'left'.
        clicks: Number of clicks (1 for single click, 2 for double click). Defaults to 1.

    Returns:
        Result dict confirming the click action.
    """
    fs = _check_failsafe()
    if fs:
        return fs

    backend = _detect_backend()
    if not backend:
        return _backend_unavailable_error()

    btn_name = (button or "left").strip().lower()
    if btn_name not in _BUTTON_MAP:
        return {"status": "error", "message": f"Unsupported mouse button '{button}'. Use left, right, or middle."}
    btn_code = _BUTTON_MAP[btn_name]
    repeat = max(1, min(3, int(clicks)))

    moved_to = None
    if x is not None and y is not None:
        cx, cy, _, _ = _clamp_coords(x, y)
        ok, err = _move_pointer(backend, cx, cy)
        if not ok:
            return {"status": "error", "message": f"mouse_click move failed ({backend}): {err}"}
        moved_to = (cx, cy)

    if backend == "ydotool":
        ydo_btn = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}[btn_name]
        cmd = ["ydotool", "click", "--repeat", str(repeat), ydo_btn]
    else:
        cmd = ["xdotool", "click", "--repeat", str(repeat), str(btn_code)]

    ok, err = _run_cmd(cmd)
    if not ok:
        return {"status": "error", "message": f"mouse_click failed ({backend}): {err}"}

    return {
        "status": "ok",
        "backend": backend,
        "button": btn_name,
        "clicks": repeat,
        "x": moved_to[0] if moved_to else None,
        "y": moved_to[1] if moved_to else None,
    }


def mouse_drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    button: str = "left",
) -> dict:
    """Drag the mouse from (start_x, start_y) to (end_x, end_y).

    Args:
        start_x: Starting X pixel coordinate.
        start_y: Starting Y pixel coordinate.
        end_x: Ending X pixel coordinate.
        end_y: Ending Y pixel coordinate.
        button: Mouse button to hold during drag ('left', 'right', 'middle').

    Returns:
        Result dict confirming the drag operation.
    """
    fs = _check_failsafe()
    if fs:
        return fs

    backend = _detect_backend()
    if not backend:
        return _backend_unavailable_error()

    btn_name = (button or "left").strip().lower()
    if btn_name not in _BUTTON_MAP:
        return {"status": "error", "message": f"Unsupported mouse button '{button}'."}
    btn_code = _BUTTON_MAP[btn_name]

    sx, sy, _, _ = _clamp_coords(start_x, start_y)
    ex, ey, _, _ = _clamp_coords(end_x, end_y)

    if backend == "ydotool":
        down_code = {"left": "0x40", "right": "0x41", "middle": "0x42"}[btn_name]
        up_code = {"left": "0x80", "right": "0x81", "middle": "0x82"}[btn_name]
        steps = [
            (["ydotool", "mousemove", "--absolute", "-x", str(sx), "-y", str(sy)]),
            (["ydotool", "click", down_code]),
            (["ydotool", "mousemove", "--absolute", "-x", str(ex), "-y", str(ey)]),
            (["ydotool", "click", up_code]),
        ]
        for cmd in steps:
            ok, err = _run_cmd(cmd)
            if not ok:
                return {"status": "error", "message": f"mouse_drag failed (ydotool): {err}"}
    else:
        ok, err = _run_cmd([
            "xdotool", "mousemove", "--sync", str(sx), str(sy),
            "mousedown", str(btn_code),
            "mousemove", "--sync", str(ex), str(ey),
            "mouseup", str(btn_code),
        ])
        if not ok:
            return {"status": "error", "message": f"mouse_drag failed (xdotool): {err}"}

    return {
        "status": "ok",
        "backend": backend,
        "from": [sx, sy],
        "to": [ex, ey],
        "button": btn_name,
    }


def mouse_scroll(
    clicks: int = 3,
    direction: str = "down",
    x: Optional[int] = None,
    y: Optional[int] = None,
) -> dict:
    """Scroll the mouse wheel in a given direction.

    Args:
        clicks: Number of scroll wheel ticks (1 to 25). Defaults to 3.
        direction: Scroll direction ('up', 'down', 'left', 'right'). Defaults to 'down'.
        x: Optional X coordinate to move to before scrolling.
        y: Optional Y coordinate to move to before scrolling.

    Returns:
        Result dict confirming the scroll action.
    """
    fs = _check_failsafe()
    if fs:
        return fs

    backend = _detect_backend()
    if not backend:
        return _backend_unavailable_error()

    dir_name = (direction or "down").strip().lower()
    if dir_name not in _SCROLL_BUTTON_MAP:
        return {"status": "error", "message": f"Unsupported scroll direction '{direction}'. Use up, down, left, or right."}

    ticks = max(1, min(25, abs(int(clicks))))

    if x is not None and y is not None:
        cx, cy, _, _ = _clamp_coords(x, y)
        ok, err = _move_pointer(backend, cx, cy)
        if not ok:
            return {"status": "error", "message": f"mouse_scroll move failed ({backend}): {err}"}

    if backend == "ydotool":
        if dir_name in ("up", "down"):
            val = ticks if dir_name == "up" else -ticks
            cmd = ["ydotool", "mousemove", "-w", "--", "0", str(val)]
        else:
            val = -ticks if dir_name == "left" else ticks
            cmd = ["ydotool", "mousemove", "-w", "--", str(val), "0"]
    else:
        btn = _SCROLL_BUTTON_MAP[dir_name]
        cmd = ["xdotool", "click", "--repeat", str(ticks), str(btn)]

    ok, err = _run_cmd(cmd)
    if not ok:
        return {"status": "error", "message": f"mouse_scroll failed ({backend}): {err}"}

    return {
        "status": "ok",
        "backend": backend,
        "direction": dir_name,
        "clicks": ticks,
    }


def keyboard_type(text: str, interval_ms: int = 12) -> dict:
    """Type text at the current keyboard focus after safety verification.

    Args:
        text: The literal text string to type.
        interval_ms: Delay between keystrokes in milliseconds (0 to 100). Defaults to 12.

    Returns:
        Result dict confirming text was typed, or blocked if unsafe.
    """
    if not text:
        return {"status": "error", "message": "text cannot be empty."}

    fs = _check_failsafe()
    if fs:
        return fs

    check = safety.classify_input_text(text)
    if check["tier"] == "blocked":
        return {"status": "blocked", "message": check["reason"]}

    backend = _detect_backend()
    if not backend:
        return _backend_unavailable_error()

    delay = max(0, min(100, int(interval_ms)))
    if backend == "ydotool":
        cmd = ["ydotool", "type", "--key-delay", str(delay), "--", text]
    else:
        cmd = ["xdotool", "type", "--clearmodifiers", "--delay", str(delay), "--", text]

    ok, err = _run_cmd(cmd, timeout=max(8.0, len(text) * 0.15))
    if not ok:
        return {"status": "error", "message": f"keyboard_type failed ({backend}): {err}"}

    return {
        "status": "ok",
        "backend": backend,
        "characters_typed": len(text),
    }


def keyboard_hotkey(keys: List[str]) -> dict:
    """Press a keyboard shortcut or single key (e.g. ['ctrl', 'c'], ['alt', 'Tab'], ['Return']).

    Args:
        keys: List of key names to press together (e.g. ['ctrl', 'shift', 't'] or ['Enter']).

    Returns:
        Result dict confirming the key combination was pressed, or blocked if restricted.
    """
    if not keys:
        return {"status": "error", "message": "keys list cannot be empty."}

    fs = _check_failsafe()
    if fs:
        return fs

    check = safety.classify_hotkey(keys)
    if check["tier"] == "blocked":
        return {"status": "blocked", "message": check["reason"]}

    backend = _detect_backend()
    if not backend:
        return _backend_unavailable_error()

    if backend == "ydotool":
        combo = "+".join(k.strip().lower() for k in keys if k and k.strip())
        cmd = ["ydotool", "key", combo]
    else:
        mapped = [_map_xdotool_key(k) for k in keys if k and k.strip()]
        combo = "+".join(mapped)
        cmd = ["xdotool", "key", "--clearmodifiers", combo]

    ok, err = _run_cmd(cmd)
    if not ok:
        return {"status": "error", "message": f"keyboard_hotkey failed ({backend}): {err}"}

    return {
        "status": "ok",
        "backend": backend,
        "keys": keys,
    }


def wait_seconds(seconds: float = 1.0) -> dict:
    """Pause briefly between GUI actions to allow apps, menus, or pages to load.

    Args:
        seconds: Duration to wait in seconds (0.1 to 10.0). Defaults to 1.0.

    Returns:
        Result dict confirming the elapsed wait.
    """
    clamped = max(0.1, min(10.0, float(seconds)))
    time.sleep(clamped)
    return {"status": "ok", "waited_seconds": clamped}


_ALLOWED_GUI_APPS = {
    "firefox": ["firefox"],
    "google-chrome": ["google-chrome"],
    "chromium": ["chromium"],
    "nautilus": ["nautilus"],
    "files": ["nautilus"],
    "code": ["code"],
    "vscode": ["code"],
    "gnome-terminal": ["gnome-terminal"],
    "terminal": ["gnome-terminal"],
    "gedit": ["gedit"],
    "spotify": ["spotify"],
}


def open_app_or_url(target: str) -> dict:
    """Open a website URL in the default browser or launch a desktop application cleanly.

    Non-blocking: returns immediately so Ghost can wait briefly and then interact with
    the launched window using Vision and input tools.

    Args:
        target: A full URL (starting with http:// or https://) or a known app name
                (e.g. 'firefox', 'vscode', 'terminal', 'files').

    Returns:
        Result dict confirming launch, or error if target is invalid/unsupported.
    """
    raw = (target or "").strip()
    if not raw:
        return {"status": "error", "message": "target cannot be empty."}

    env = _x11_env()
    if raw.startswith(("http://", "https://")):
        cmd = ["xdg-open", raw]
    else:
        app_cmd = _ALLOWED_GUI_APPS.get(raw.lower())
        if not app_cmd:
            return {
                "status": "error",
                "message": f"Unsupported app '{raw}'. Pass an https:// URL or one of: {', '.join(sorted(_ALLOWED_GUI_APPS))}.",
            }
        if not shutil.which(app_cmd[0]):
            return {"status": "error", "message": f"Application '{app_cmd[0]}' is not installed on kratos."}
        cmd = app_cmd

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
        return {"status": "ok", "launched": raw, "pid": proc.pid}
    except Exception as exc:
        return {"status": "error", "message": f"Failed to launch '{raw}': {exc}"}
