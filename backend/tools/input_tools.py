"""Ghost Autonomous Mouse & Keyboard Control Tools for Linux (kratos).

Uses Linux /dev/uinput (EV_ABS absolute tablet + buttons + wheel) for 1:1
pixel-accurate pointer control across GNOME Wayland & XWayland, `ydotool` 0.1.8
for keyboard input, and `xdotool` as XWayland fallback.
Enforces safety guardrails and a (0, 0) top-left corner fail-safe.
"""
import atexit
import fcntl
import os
import re
import shutil
import struct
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

# Linux <linux/uinput.h> & <linux/input-event-codes.h> constants (x86_64)
_UI_DEV_CREATE = 0x5501
_UI_DEV_DESTROY = 0x5502
_UI_DEV_SETUP = 0x405C5503
_UI_ABS_SETUP = 0x401C5504
_UI_SET_EVBIT = 0x40045564
_UI_SET_KEYBIT = 0x40045565
_UI_SET_RELBIT = 0x40045566
_UI_SET_ABSBIT = 0x40045567
_UI_SET_PROPBIT = 0x4004556E

_EV_SYN = 0x00
_EV_KEY = 0x01
_EV_REL = 0x02
_EV_ABS = 0x03
_SYN_REPORT = 0x00

_ABS_X = 0x00
_ABS_Y = 0x01
_REL_HWHEEL = 0x06
_REL_WHEEL = 0x08

_BTN_LEFT = 0x110
_BTN_RIGHT = 0x111
_BTN_MIDDLE = 0x112
_INPUT_PROP_DIRECT = 0x01

_UINPUT_BTN_MAP: Dict[str, int] = {
    "left": _BTN_LEFT,
    "right": _BTN_RIGHT,
    "middle": _BTN_MIDDLE,
}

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

_BUTTON_MAP: Dict[str, int] = {"left": 1, "middle": 2, "right": 3}
_SCROLL_BUTTON_MAP: Dict[str, int] = {"up": 4, "down": 5, "left": 6, "right": 7}

_ALLOWED_GUI_APPS: Dict[str, List[str]] = {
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


class _UInputMouse:
    """Persistent virtual EV_ABS pointer over /dev/uinput for 1:1 pixel accuracy on Wayland."""

    def __init__(self, width: int, height: int) -> None:
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, _UI_SET_EVBIT, _EV_KEY)
            fcntl.ioctl(self.fd, _UI_SET_KEYBIT, _BTN_LEFT)
            fcntl.ioctl(self.fd, _UI_SET_KEYBIT, _BTN_RIGHT)
            fcntl.ioctl(self.fd, _UI_SET_KEYBIT, _BTN_MIDDLE)

            fcntl.ioctl(self.fd, _UI_SET_EVBIT, _EV_ABS)
            fcntl.ioctl(self.fd, _UI_SET_ABSBIT, _ABS_X)
            fcntl.ioctl(self.fd, _UI_SET_ABSBIT, _ABS_Y)

            fcntl.ioctl(self.fd, _UI_SET_EVBIT, _EV_REL)
            fcntl.ioctl(self.fd, _UI_SET_RELBIT, _REL_WHEEL)
            fcntl.ioctl(self.fd, _UI_SET_RELBIT, _REL_HWHEEL)

            fcntl.ioctl(self.fd, _UI_SET_PROPBIT, _INPUT_PROP_DIRECT)

            # struct uinput_abs_setup { u16 code; u16 pad; input_absinfo(6 x i32); }
            abs_x = struct.pack("=HHiiiiii", _ABS_X, 0, 0, 0, self.width - 1, 0, 0, 1)
            abs_y = struct.pack("=HHiiiiii", _ABS_Y, 0, 0, 0, self.height - 1, 0, 0, 1)
            fcntl.ioctl(self.fd, _UI_ABS_SETUP, abs_x)
            fcntl.ioctl(self.fd, _UI_ABS_SETUP, abs_y)

            # struct uinput_setup { input_id(4 x u16); char name[80]; u32 ff_effects_max; }
            setup = struct.pack("=HHHH80sI", 0x03, 0x1D6B, 0x0101, 1, b"Ghost Virtual Pointer", 0)
            fcntl.ioctl(self.fd, _UI_DEV_SETUP, setup)
            fcntl.ioctl(self.fd, _UI_DEV_CREATE)
            time.sleep(0.08)
        except Exception:
            os.close(self.fd)
            raise

    def _emit(self, ev_type: int, code: int, value: int) -> None:
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000)
        os.write(self.fd, struct.pack("=llHHi", sec, usec, ev_type, code, int(value)))

    def _syn(self) -> None:
        self._emit(_EV_SYN, _SYN_REPORT, 0)

    def move_abs(self, x: int, y: int) -> None:
        self._emit(_EV_ABS, _ABS_X, x)
        self._emit(_EV_ABS, _ABS_Y, y)
        self._syn()

    def button_down(self, btn_name: str) -> None:
        self._emit(_EV_KEY, _UINPUT_BTN_MAP[btn_name], 1)
        self._syn()

    def button_up(self, btn_name: str) -> None:
        self._emit(_EV_KEY, _UINPUT_BTN_MAP[btn_name], 0)
        self._syn()

    def click(self, btn_name: str, repeat: int = 1) -> None:
        for i in range(repeat):
            self.button_down(btn_name)
            time.sleep(0.025)
            self.button_up(btn_name)
            if i + 1 < repeat:
                time.sleep(0.06)

    def scroll(self, direction: str, ticks: int) -> None:
        if direction in ("up", "down"):
            code = _REL_WHEEL
            step = 1 if direction == "up" else -1
        else:
            code = _REL_HWHEEL
            step = 1 if direction == "right" else -1
        for _ in range(ticks):
            self._emit(_EV_REL, code, step)
            self._syn()
            time.sleep(0.02)

    def close(self) -> None:
        if getattr(self, "fd", None) is not None:
            try:
                fcntl.ioctl(self.fd, _UI_DEV_DESTROY)
            except Exception:
                pass
            try:
                os.close(self.fd)
            except Exception:
                pass
            self.fd = None


_UINPUT_INSTANCE: Optional[_UInputMouse] = None


def _get_uinput_mouse() -> Optional[_UInputMouse]:
    global _UINPUT_INSTANCE
    if _UINPUT_INSTANCE is not None:
        return _UINPUT_INSTANCE
    if not os.access("/dev/uinput", os.W_OK):
        return None
    try:
        w, h = vision_tools.get_screen_resolution()
        _UINPUT_INSTANCE = _UInputMouse(w, h)
        return _UINPUT_INSTANCE
    except Exception:
        return None


@atexit.register
def _cleanup_uinput() -> None:
    global _UINPUT_INSTANCE
    if _UINPUT_INSTANCE is not None:
        _UINPUT_INSTANCE.close()
        _UINPUT_INSTANCE = None


def _x11_env() -> dict:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    return env


def _detect_mouse_backend() -> Optional[str]:
    if os.access("/dev/uinput", os.W_OK):
        return "uinput_abs"
    if shutil.which("xdotool"):
        return "xdotool"
    return None


def _detect_keyboard_backend() -> Optional[str]:
    if shutil.which("ydotool") and os.access("/dev/uinput", os.W_OK):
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
        "message": "No GUI input backend available. Ensure /dev/uinput is writable or xdotool is installed.",
    }


def _move_pointer(backend: str, x: int, y: int) -> Tuple[bool, str]:
    if backend == "uinput_abs":
        dev = _get_uinput_mouse()
        if dev is None:
            return False, "Could not open /dev/uinput device."
        try:
            dev.move_abs(x, y)
            return True, ""
        except Exception as exc:
            return False, str(exc)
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
    backend = _detect_mouse_backend()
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
    """Move the mouse cursor to exact absolute screen coordinates (x, y) on kratos.

    Args:
        x: Horizontal pixel coordinate (0 is left edge).
        y: Vertical pixel coordinate (0 is top edge).

    Returns:
        Result dict with final clamped coordinates and backend used.
    """
    fs = _check_failsafe()
    if fs:
        return fs

    backend = _detect_mouse_backend()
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

    backend = _detect_mouse_backend()
    if not backend:
        return _backend_unavailable_error()

    btn_name = (button or "left").strip().lower()
    if btn_name not in _BUTTON_MAP:
        return {"status": "error", "message": f"Unsupported mouse button '{button}'. Use left, right, or middle."}
    repeat = max(1, min(3, int(clicks)))

    moved_to = None
    if x is not None and y is not None:
        cx, cy, _, _ = _clamp_coords(x, y)
        ok, err = _move_pointer(backend, cx, cy)
        if not ok:
            return {"status": "error", "message": f"mouse_click move failed ({backend}): {err}"}
        moved_to = (cx, cy)
        time.sleep(0.03)

    if backend == "uinput_abs":
        dev = _get_uinput_mouse()
        if dev is None:
            return {"status": "error", "message": "Could not open /dev/uinput device."}
        try:
            dev.click(btn_name, repeat=repeat)
        except Exception as exc:
            return {"status": "error", "message": f"mouse_click failed (uinput_abs): {exc}"}
    else:
        ok, err = _run_cmd(["xdotool", "click", "--repeat", str(repeat), str(_BUTTON_MAP[btn_name])])
        if not ok:
            return {"status": "error", "message": f"mouse_click failed (xdotool): {err}"}

    vision_tools.invalidate_screen_cache()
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

    backend = _detect_mouse_backend()
    if not backend:
        return _backend_unavailable_error()

    btn_name = (button or "left").strip().lower()
    if btn_name not in _BUTTON_MAP:
        return {"status": "error", "message": f"Unsupported mouse button '{button}'."}

    sx, sy, _, _ = _clamp_coords(start_x, start_y)
    ex, ey, _, _ = _clamp_coords(end_x, end_y)

    if backend == "uinput_abs":
        dev = _get_uinput_mouse()
        if dev is None:
            return {"status": "error", "message": "Could not open /dev/uinput device."}
        try:
            dev.move_abs(sx, sy)
            time.sleep(0.03)
            dev.button_down(btn_name)
            time.sleep(0.04)
            dev.move_abs(ex, ey)
            time.sleep(0.04)
            dev.button_up(btn_name)
        except Exception as exc:
            return {"status": "error", "message": f"mouse_drag failed (uinput_abs): {exc}"}
    else:
        btn_code = _BUTTON_MAP[btn_name]
        ok, err = _run_cmd([
            "xdotool", "mousemove", "--sync", str(sx), str(sy),
            "mousedown", str(btn_code),
            "mousemove", "--sync", str(ex), str(ey),
            "mouseup", str(btn_code),
        ])
        if not ok:
            return {"status": "error", "message": f"mouse_drag failed (xdotool): {err}"}

    vision_tools.invalidate_screen_cache()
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

    backend = _detect_mouse_backend()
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

    if backend == "uinput_abs":
        dev = _get_uinput_mouse()
        if dev is None:
            return {"status": "error", "message": "Could not open /dev/uinput device."}
        try:
            dev.scroll(dir_name, ticks)
        except Exception as exc:
            return {"status": "error", "message": f"mouse_scroll failed (uinput_abs): {exc}"}
    else:
        btn = _SCROLL_BUTTON_MAP[dir_name]
        ok, err = _run_cmd(["xdotool", "click", "--repeat", str(ticks), str(btn)])
        if not ok:
            return {"status": "error", "message": f"mouse_scroll failed (xdotool): {err}"}

    vision_tools.invalidate_screen_cache()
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

    backend = _detect_keyboard_backend()
    if not backend:
        return _backend_unavailable_error()

    delay = max(0, min(100, int(interval_ms)))
    if backend == "ydotool":
        cmd = ["ydotool", "type", "--delay", "20", "--key-delay", str(delay), "--", text]
    else:
        cmd = ["xdotool", "type", "--clearmodifiers", "--delay", str(delay), "--", text]

    ok, err = _run_cmd(cmd, timeout=max(8.0, len(text) * 0.15))
    if not ok:
        return {"status": "error", "message": f"keyboard_type failed ({backend}): {err}"}

    vision_tools.invalidate_screen_cache()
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

    backend = _detect_keyboard_backend()
    if not backend:
        return _backend_unavailable_error()

    if backend == "ydotool":
        combo = "+".join(k.strip().lower() for k in keys if k and k.strip())
        cmd = ["ydotool", "key", "--delay", "20", combo]
    else:
        mapped = [_map_xdotool_key(k) for k in keys if k and k.strip()]
        combo = "+".join(mapped)
        cmd = ["xdotool", "key", "--clearmodifiers", combo]

    ok, err = _run_cmd(cmd)
    if not ok:
        return {"status": "error", "message": f"keyboard_hotkey failed ({backend}): {err}"}

    vision_tools.invalidate_screen_cache()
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
    vision_tools.invalidate_screen_cache()
    return {"status": "ok", "waited_seconds": clamped}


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
        vision_tools.invalidate_screen_cache()
        return {"status": "ok", "launched": raw, "pid": proc.pid}
    except Exception as exc:
        return {"status": "error", "message": f"Failed to launch '{raw}': {exc}"}
