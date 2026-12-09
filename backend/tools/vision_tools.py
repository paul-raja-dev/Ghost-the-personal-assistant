"""Ghost Vision & Screen Awareness Tools for Linux (kratos).
Enables Ghost to autonomously capture and inspect the user's screen via gnome-screenshot,
locate UI targets with pixel coordinates, and analyze local image files using Vision.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Dict, Any, Optional, Tuple

# Ensure backend root is in sys.path
backend_root = Path(__file__).resolve().parent.parent
if str(backend_root) not in sys.path:
    sys.path.insert(0, str(backend_root))

import config
from openai import OpenAI


def get_screen_resolution() -> Tuple[int, int]:
    """Return primary screen (width, height) in pixels on kratos, defaulting to 1920x1200."""
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    try:
        proc = subprocess.run(
            ["xrandr", "--current"],
            capture_output=True,
            text=True,
            timeout=3,
            env=env,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if "*" in line:
                    m = re.search(r"\b(\d{3,5})x(\d{3,5})\b", line)
                    if m:
                        return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return 1920, 1200


def _signal_ui_window(action: str, payload: Optional[dict] = None) -> bool:
    """Notify the Electron UI bridge (hide/show/gui/overlay) around screen capture & GUI tasks."""
    ui_url = os.environ.get("GHOST_UI_URL", "").strip().rstrip("/")
    if not ui_url:
        return False
    try:
        endpoint = f"{ui_url}/{action.lstrip('/')}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        else:
            req = urllib.request.Request(endpoint)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            resp.read()
        return True
    except Exception:
        # Never block screen capture or tool execution if UI bridge is unavailable
        return False


_LAST_CAPTURE: Dict[str, Any] = {"bytes": None, "ts": 0.0, "dirty": True}


def invalidate_screen_cache() -> None:
    """Mark cached screen capture dirty after any GUI/input state change."""
    _LAST_CAPTURE["dirty"] = True


def _capture_screen_bytes(force_fresh: bool = False) -> Tuple[Optional[bytes], Optional[str]]:
    """Capture a live screenshot via gnome-screenshot and immediately purge the temp file.

    Reuses a recent (< 3.0s) clean capture when no input actions have occurred,
    avoiding redundant screen flashes during multi-tool observations.
    """
    now = time.monotonic()
    if (
        not force_fresh
        and not _LAST_CAPTURE["dirty"]
        and _LAST_CAPTURE["bytes"] is not None
        and (now - float(_LAST_CAPTURE["ts"])) < 3.0
    ):
        return _LAST_CAPTURE["bytes"], None

    temp_path = Path("/tmp/ghost_screen.png")
    _signal_ui_window("hide")
    try:
        proc = subprocess.run(
            ["gnome-screenshot", "-f", str(temp_path)],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if proc.returncode != 0 or not temp_path.exists():
            err = proc.stderr.strip() or "Screenshot file not generated"
            return None, f"Screen capture failed (code {proc.returncode}): {err}"
        img_bytes = temp_path.read_bytes()
        if not img_bytes:
            return None, "Captured screen image was empty."
        _LAST_CAPTURE["bytes"] = img_bytes
        _LAST_CAPTURE["ts"] = time.monotonic()
        _LAST_CAPTURE["dirty"] = False
        return img_bytes, None
    except subprocess.TimeoutExpired:
        return None, "Screen capture timed out after 8 seconds."
    except FileNotFoundError:
        return None, "gnome-screenshot command not found on kratos."
    except Exception as exc:
        return None, f"Failed to capture screen: {exc}"
    finally:
        _signal_ui_window("show")
        if temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass


def _run_vision_prompt(instruction: str, img_bytes: bytes, mime: str = "image/png") -> Tuple[Optional[str], Optional[str]]:
    """Send an image + instruction through configured Vision providers with Gemini fallback."""
    b64_image = base64.b64encode(img_bytes).decode("utf-8")
    vision_messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": instruction},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64_image}"}},
            ],
        }
    ]

    providers_to_try = []
    if config.LLM_API_KEY:
        providers_to_try.append({
            "client": OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY, timeout=25.0),
            "model": config.LLM_MODEL,
        })
    if config.GEMINI_API_KEY and (config.LLM_BASE_URL != config.GEMINI_BASE_URL or config.LLM_MODEL != config.GEMINI_MODEL):
        providers_to_try.append({
            "client": OpenAI(base_url=config.GEMINI_BASE_URL, api_key=config.GEMINI_API_KEY, timeout=25.0),
            "model": config.GEMINI_MODEL or "gemini-3.5-flash-lite",
        })

    if not providers_to_try:
        return None, "Missing API key (LLM_API_KEY or GEMINI_API_KEY) in configuration."

    last_exc = None
    for p in providers_to_try:
        try:
            resp = p["client"].chat.completions.create(
                model=p["model"],
                messages=vision_messages,
                temperature=0,
            )
            return (resp.choices[0].message.content or "").strip(), None
        except Exception as exc:
            last_exc = exc
            continue

    return None, f"Vision analysis failed: {last_exc}"


def capture_and_inspect_screen(focus_instruction: str = "") -> dict:
    """Capture a live screenshot of the user's desktop on kratos and analyze it using Gemini Vision.

    Use this tool whenever the user asks to look at their screen, check what is open, diagnose
    an error dialog, inspect visual UI, or review what they are currently working on.

    Args:
        focus_instruction: Optional specific instruction on what to look for (e.g. 'check terminal error',
                          'read the code in VSCode', 'what is in the browser').

    Returns:
        Structured visual observations detailing active windows, visible code/errors, and UI layout.
    """
    img_bytes, cap_err = _capture_screen_bytes()
    if cap_err or not img_bytes:
        return {"status": "error", "message": cap_err or "Screen capture failed."}

    vision_instruction = (
        "You are Ghost's Vision System on the user's Linux machine 'kratos'.\n"
        "Analyze this live screen capture accurately. Provide a technical, structured summary with clean bullet points and ZERO EMOJIS:\n"
        "- Active Applications & Windows: List main apps open (e.g. VS Code, terminal, browser, system dialogs) and their window titles.\n"
        "- Visible Text, Code & Errors: Transcribe any critical error traces, terminal logs, code snippets, or UI messages visible on screen.\n"
        f"- Specific Focus: {focus_instruction or 'Identify what the user is working on and diagnose any visible issues or anomalies.'}\n"
        "Be precise and direct."
    )

    analysis, vis_err = _run_vision_prompt(vision_instruction, img_bytes)
    if vis_err:
        return {"status": "error", "message": vis_err}

    return {
        "status": "ok",
        "focus": focus_instruction or "general screen inspection",
        "visual_observations": analysis or "",
    }


def locate_on_screen(target_description: str) -> dict:
    """Locate a UI element on the live screen of kratos and return its exact pixel coordinates.

    ALWAYS call this before clicking an on-screen button, link, icon, or input box unless you
    already have exact coordinates from the current screen state.

    Args:
        target_description: Clear description of the UI element to find (e.g. 'Firefox address bar',
                            'the Send button', 'the Close X icon on the dialog').

    Returns:
        Dict with pixel coordinates (x, y), screen dimensions, and confidence, or found=False.
    """
    if not target_description or not target_description.strip():
        return {"status": "error", "message": "target_description cannot be empty."}

    img_bytes, cap_err = _capture_screen_bytes()
    if cap_err or not img_bytes:
        return {"status": "error", "message": cap_err or "Screen capture failed."}

    width, height = get_screen_resolution()
    prompt = (
        "You are a precision UI coordinate grounding system.\n"
        f"Locate the center of this target UI element on the screenshot: {target_description.strip()}\n"
        "Use a normalized 0 to 1000 coordinate system where (0, 0) is top-left and (1000, 1000) is bottom-right.\n"
        "Return ONLY valid JSON with no markdown fences:\n"
        '{"found": true, "x_norm": 500, "y_norm": 300, "confidence": "high", "element": "short label"}\n'
        'If the element is not visible, return: {"found": false, "reason": "brief explanation"}'
    )

    raw_resp, vis_err = _run_vision_prompt(prompt, img_bytes)
    if vis_err or not raw_resp:
        return {"status": "error", "message": vis_err or "Empty response from Vision."}

    cleaned = raw_resp.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
    except Exception:
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not m:
            return {"status": "error", "message": f"Could not parse coordinates from Vision output: {cleaned[:160]}"}
        try:
            parsed = json.loads(m.group(0))
        except Exception as exc:
            return {"status": "error", "message": f"Invalid coordinate JSON: {exc}"}

    if not parsed.get("found"):
        return {
            "status": "ok",
            "found": False,
            "target": target_description.strip(),
            "reason": parsed.get("reason", "Target element not visible on screen."),
        }

    try:
        x_norm = max(0, min(1000, int(round(float(parsed["x_norm"])))))
        y_norm = max(0, min(1000, int(round(float(parsed["y_norm"])))))
    except (KeyError, TypeError, ValueError) as exc:
        return {"status": "error", "message": f"Missing or invalid x_norm/y_norm in Vision output: {exc}"}

    x_px = max(0, min(width - 1, round(x_norm * width / 1000)))
    y_px = max(0, min(height - 1, round(y_norm * height / 1000)))

    # Stage 2: 360x360 zoom-crop refinement for pixel-accurate hits on small UI buttons/X icons
    refined_x, refined_y = _refine_coords_with_zoom(
        img_bytes, target_description.strip(), x_px, y_px, width, height
    )

    return {
        "status": "ok",
        "found": True,
        "x": refined_x,
        "y": refined_y,
        "x_norm": x_norm,
        "y_norm": y_norm,
        "screen_width": width,
        "screen_height": height,
        "confidence": parsed.get("confidence", "medium"),
        "element": parsed.get("element", target_description.strip()),
    }


def _refine_coords_with_zoom(
    img_bytes: bytes,
    target_description: str,
    coarse_x: int,
    coarse_y: int,
    screen_w: int,
    screen_h: int,
    crop_size: int = 360,
) -> Tuple[int, int]:
    """Crop a 360x360 region around (coarse_x, coarse_y) via ffmpeg and refine exact center."""
    if not shutil.which("ffmpeg") or not img_bytes:
        return coarse_x, coarse_y

    cw = min(crop_size, screen_w)
    ch = min(crop_size, screen_h)
    x0 = max(0, min(screen_w - cw, coarse_x - cw // 2))
    y0 = max(0, min(screen_h - ch, coarse_y - ch // 2))

    src_path = Path("/tmp/ghost_zoom_src.png")
    crop_path = Path("/tmp/ghost_zoom_crop.png")
    try:
        src_path.write_bytes(img_bytes)
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(src_path),
                "-vf", f"crop={cw}:{ch}:{x0}:{y0}",
                str(crop_path),
            ],
            capture_output=True,
            timeout=4,
        )
        if proc.returncode != 0 or not crop_path.exists():
            return coarse_x, coarse_y
        crop_bytes = crop_path.read_bytes()
        if not crop_bytes:
            return coarse_x, coarse_y

        zoom_prompt = (
            "You are looking at a zoomed-in crop of a UI region.\n"
            f"Pinpoint the exact center of: {target_description}\n"
            "Use normalized 0 to 1000 coordinates within THIS cropped image.\n"
            'Return ONLY valid JSON: {"found": true, "x_norm": 500, "y_norm": 500} or {"found": false}'
        )
        raw_zoom, z_err = _run_vision_prompt(zoom_prompt, crop_bytes)
        if z_err or not raw_zoom:
            return coarse_x, coarse_y

        cleaned = raw_zoom.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned).strip()
        parsed = json.loads(cleaned)
        if not parsed.get("found"):
            return coarse_x, coarse_y

        zx = max(0, min(1000, float(parsed["x_norm"])))
        zy = max(0, min(1000, float(parsed["y_norm"])))
        rx = max(0, min(screen_w - 1, round(x0 + zx * cw / 1000)))
        ry = max(0, min(screen_h - 1, round(y0 + zy * ch / 1000)))
        return rx, ry
    except Exception:
        return coarse_x, coarse_y
    finally:
        for p in (src_path, crop_path):
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass


def locate_all_on_screen(targets_description: str) -> dict:
    """Locate multiple UI elements on the live screen in a single screenshot pass.

    Ideal for filling forms or identifying several buttons/inputs at once without
    taking separate screenshots for each field.

    Args:
        targets_description: Comma-separated or natural description of the UI elements
                             to locate (e.g. 'Name input, Email input, Submit button').

    Returns:
        Dict with a 'targets' list of {element, found, x, y, confidence} and screen bounds.
    """
    if not targets_description or not targets_description.strip():
        return {"status": "error", "message": "targets_description cannot be empty."}

    img_bytes, cap_err = _capture_screen_bytes()
    if cap_err or not img_bytes:
        return {"status": "error", "message": cap_err or "Screen capture failed."}

    width, height = get_screen_resolution()
    prompt = (
        "You are a precision UI coordinate grounding system.\n"
        f"Locate the centers of ALL these target UI elements on the screenshot: {targets_description.strip()}\n"
        "Use a normalized 0 to 1000 coordinate system where (0, 0) is top-left and (1000, 1000) is bottom-right.\n"
        "Return ONLY valid JSON with no markdown fences:\n"
        '{"targets": [{"element": "Name input", "found": true, "x_norm": 420, "y_norm": 310, "confidence": "high"}]}\n'
        "If an element is not visible, include it with found: false."
    )

    raw_resp, vis_err = _run_vision_prompt(prompt, img_bytes)
    if vis_err or not raw_resp:
        return {"status": "error", "message": vis_err or "Empty response from Vision."}

    cleaned = raw_resp.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
    except Exception:
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not m:
            return {"status": "error", "message": f"Could not parse batch coordinates: {cleaned[:160]}"}
        try:
            parsed = json.loads(m.group(0))
        except Exception as exc:
            return {"status": "error", "message": f"Invalid batch coordinate JSON: {exc}"}

    raw_targets = parsed.get("targets", [])
    if not isinstance(raw_targets, list):
        return {"status": "error", "message": "Vision output 'targets' must be a list."}

    resolved = []
    for item in raw_targets:
        if not isinstance(item, dict):
            continue
        label = str(item.get("element", "target")).strip()
        if not item.get("found"):
            resolved.append({"element": label, "found": False})
            continue
        try:
            xn = max(0, min(1000, int(round(float(item["x_norm"])))))
            yn = max(0, min(1000, int(round(float(item["y_norm"])))))
            resolved.append({
                "element": label,
                "found": True,
                "x": max(0, min(width - 1, round(xn * width / 1000))),
                "y": max(0, min(height - 1, round(yn * height / 1000))),
                "confidence": item.get("confidence", "medium"),
            })
        except (KeyError, TypeError, ValueError):
            resolved.append({"element": label, "found": False})

    return {
        "status": "ok",
        "screen_width": width,
        "screen_height": height,
        "targets": resolved,
    }


def inspect_image_file(image_path: str, instruction: str = "") -> dict:
    """Inspect and analyze any local image file on kratos using Vision.

    Args:
        image_path: Path to the image file (supports '~' expansion, e.g. '~/Desktop/screenshot.png').
        instruction: Optional query or instruction regarding the image.

    Returns:
        Structured visual analysis, OCR transcription, and answers to the query.
    """
    if not config.LLM_API_KEY and not config.GEMINI_API_KEY:
        return {
            "status": "error",
            "message": "Missing API key in configuration.",
        }

    clean_path = image_path.strip().strip("'\"")
    path_obj = Path(clean_path).expanduser().resolve()

    if not path_obj.exists() or not path_obj.is_file():
        return {
            "status": "error",
            "message": f"Image file not found: {clean_path}",
        }

    ext = path_obj.suffix.lower()
    mime_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
    }
    mime = mime_types.get(ext)
    if not mime:
        return {
            "status": "error",
            "message": f"Unsupported image extension '{ext}'. Supported formats: png, jpg, jpeg, webp, gif, bmp.",
        }

    try:
        img_bytes = path_obj.read_bytes()
        if not img_bytes:
            return {"status": "error", "message": "Image file is empty (0 bytes)."}

        b64_image = base64.b64encode(img_bytes).decode("utf-8")
        vision_instruction = (
            "You are Ghost's Vision System on Linux machine 'kratos'.\n"
            f"Analyze this image file ('{path_obj.name}') in detail. Zero emojis.\n"
            f"Instruction: {instruction or 'Describe the image, extract any visible text/code, and summarize key elements.'}\n"
        )
        vision_messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": vision_instruction},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64_image}"}},
                ],
            }
        ]

        providers_to_try = []
        if config.LLM_API_KEY:
            providers_to_try.append({
                "client": OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY, timeout=25.0),
                "model": config.LLM_MODEL,
            })
        if config.GEMINI_API_KEY and (config.LLM_BASE_URL != config.GEMINI_BASE_URL or config.LLM_MODEL != config.GEMINI_MODEL):
            providers_to_try.append({
                "client": OpenAI(base_url=config.GEMINI_BASE_URL, api_key=config.GEMINI_API_KEY, timeout=25.0),
                "model": config.GEMINI_MODEL or "gemini-3.5-flash-lite",
            })

        last_exc = None
        for p in providers_to_try:
            try:
                resp = p["client"].chat.completions.create(
                    model=p["model"],
                    messages=vision_messages,
                    temperature=0,
                )
                return {
                    "status": "ok",
                    "file_name": path_obj.name,
                    "file_path": str(path_obj),
                    "analysis": (resp.choices[0].message.content or "").strip(),
                }
            except Exception as exc:
                last_exc = exc
                continue

        return {
            "status": "error",
            "message": f"Failed to analyze image file: {last_exc}",
        }
    except Exception as exc:
        return {
            "status": "error",
            "message": f"Failed to read image file: {exc}",
        }
