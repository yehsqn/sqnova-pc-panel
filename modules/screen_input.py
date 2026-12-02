"""Screen capture and native Windows SendInput mouse/keyboard controller."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import threading
import time
from typing import Any

import mss
from mss.exception import ScreenShotError
from PIL import Image, ImageDraw, ImageGrab

_THREAD_LOCAL = threading.local()


class ScreenCaptureError(RuntimeError):
    """Raised when the Windows desktop cannot be captured (e.g. locked screen)."""

# Ensure DPI awareness so monitor geometry and mouse coordinates align cleanly.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

user32 = ctypes.windll.user32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("_union", _INPUT_UNION)]


VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "delete": 0x2E,
    "win": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
}


def _send_inputs(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _get_mss(reset: bool = False) -> mss.mss:
    """Return a thread-local persistent mss instance for low-latency frame capture."""
    sct = getattr(_THREAD_LOCAL, "sct", None)
    if reset and sct is not None:
        try:
            sct.close()
        except Exception:
            pass
        sct = None
    if sct is None:
        sct = mss.MSS()
        _THREAD_LOCAL.sct = sct
    return sct


def list_monitors() -> list[dict[str, Any]]:
    """Return available displays with index and dimensions."""
    try:
        sct = _get_mss()
        mons = sct.monitors
    except Exception:
        sct = _get_mss(reset=True)
        mons = sct.monitors
    monitors = []
    for idx, mon in enumerate(mons):
        label = "Tüm Ekranlar" if idx == 0 else f"Ekran {idx}"
        monitors.append(
            {
                "index": idx,
                "label": label,
                "width": mon["width"],
                "height": mon["height"],
                "left": mon["left"],
                "top": mon["top"],
            }
        )
    return monitors


def get_cursor_normalized(monitor_index: int = 1) -> tuple[float, float]:
    """Return physical mouse cursor position normalized to [0..1] on the target monitor."""
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return 0.5, 0.5
    try:
        sct = _get_mss()
        mons = sct.monitors
    except Exception:
        sct = _get_mss(reset=True)
        mons = sct.monitors
    idx = monitor_index if 0 <= monitor_index < len(mons) else 1
    if idx >= len(mons):
        idx = 0
    mon = mons[idx]
    nx = (pt.x - mon["left"]) / max(1, mon["width"] - 1)
    ny = (pt.y - mon["top"]) / max(1, mon["height"] - 1)
    return max(0.0, min(1.0, float(nx))), max(0.0, min(1.0, float(ny)))


def compute_zoom_roi(
    width: int,
    height: int,
    zoom: float = 1.0,
    cx: float = 0.5,
    cy: float = 0.5,
) -> tuple[int, int, int, int, dict[str, float]]:
    """Compute pixel crop box (left, top, right, bottom) and normalized ROI dict for HD zoom."""
    z = max(1.0, min(4.0, float(zoom)))
    if z <= 1.02 or width <= 1 or height <= 1:
        return 0, 0, width, height, {
            "left": 0.0,
            "top": 0.0,
            "w": 1.0,
            "h": 1.0,
            "zoom": 1.0,
            "cx": 0.5,
            "cy": 0.5,
        }

    crop_w = max(64, int(round(width / z)))
    crop_h = max(64, int(round(height / z)))
    center_x = max(0.0, min(1.0, float(cx))) * width
    center_y = max(0.0, min(1.0, float(cy))) * height

    left = int(round(center_x - crop_w / 2.0))
    top = int(round(center_y - crop_h / 2.0))
    left = max(0, min(width - crop_w, left))
    top = max(0, min(height - crop_h, top))
    right = left + crop_w
    bottom = top + crop_h

    roi = {
        "left": round(left / width, 4),
        "top": round(top / height, 4),
        "w": round(crop_w / width, 4),
        "h": round(crop_h / height, 4),
        "zoom": round(z, 2),
        "cx": round((left + crop_w / 2.0) / width, 4),
        "cy": round((top + crop_h / 2.0) / height, 4),
    }
    return left, top, right, bottom, roi


def _draw_cursor_on_image(img: Image.Image, mon: dict[str, Any], left: int, top: int, crop_w: int, crop_h: int) -> None:
    """Overlay a crisp visible Windows cursor arrow mapped cleanly into the cropped image."""
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return
    rel_x = pt.x - mon["left"] - left
    rel_y = pt.y - mon["top"] - top
    if rel_x < -4 or rel_y < -4 or rel_x > crop_w + 4 or rel_y > crop_h + 4:
        return
    sx = int(round(rel_x * img.width / max(1, crop_w)))
    sy = int(round(rel_y * img.height / max(1, crop_h)))
    scale = max(1.0, img.width / 720.0)
    poly = [
        (sx, sy),
        (sx, sy + int(17 * scale)),
        (sx + int(4.5 * scale), sy + int(13 * scale)),
        (sx + int(8.5 * scale), sy + int(20 * scale)),
        (sx + int(11 * scale), sy + int(18.5 * scale)),
        (sx + int(7 * scale), sy + int(11.5 * scale)),
        (sx + int(12.5 * scale), sy + int(11.5 * scale)),
    ]
    draw = ImageDraw.Draw(img)
    draw.polygon(poly, fill=(255, 255, 255), outline=(15, 23, 42))


def capture_screen_frame(
    monitor_index: int = 1,
    quality: int = 60,
    max_width: int = 1280,
    zoom: float = 1.0,
    cx: float = 0.5,
    cy: float = 0.5,
    follow_cursor: bool = False,
    draw_cursor: bool = True,
) -> tuple[bytes, dict[str, float]]:
    """Capture monitor, apply native HD ROI crop if zoomed, resize, overlay cursor, and encode JPEG."""
    img: Image.Image | None = None
    sct = _get_mss()
    idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
    if idx >= len(sct.monitors):
        idx = 0
    mon = sct.monitors[idx]
    try:
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    except ScreenShotError:
        _get_mss(reset=True)
        try:
            bbox = (
                mon["left"],
                mon["top"],
                mon["left"] + mon["width"],
                mon["top"] + mon["height"],
            )
            img = ImageGrab.grab(bbox=bbox, all_screens=True)
        except Exception as exc:
            raise ScreenCaptureError(
                "Ekran görüntüsü alınamıyor (bilgisayar kilitli veya masaüstü oturumu kapalı olabilir)."
            ) from exc

    if follow_cursor and zoom > 1.02:
        cx, cy = get_cursor_normalized(idx)

    left, top, right, bottom, roi = compute_zoom_roi(img.width, img.height, zoom=zoom, cx=cx, cy=cy)
    crop_w = max(1, right - left)
    crop_h = max(1, bottom - top)
    if roi["zoom"] > 1.02:
        img = img.crop((left, top, right, bottom))

    if max_width > 0 and img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.BILINEAR, reducing_gap=2.0)

    if draw_cursor:
        _draw_cursor_on_image(img, mon, left, top, crop_w, crop_h)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(20, min(quality, 95)), optimize=False, subsampling="4:2:0")
    return buf.getvalue(), roi


def capture_screen_jpeg(
    monitor_index: int = 1,
    quality: int = 60,
    max_width: int = 1280,
    zoom: float = 1.0,
    cx: float = 0.5,
    cy: float = 0.5,
    follow_cursor: bool = False,
    draw_cursor: bool = True,
) -> bytes:
    """Capture the requested monitor (optional HD ROI zoom) and encode as a compact JPEG."""
    data, _ = capture_screen_frame(
        monitor_index=monitor_index,
        quality=quality,
        max_width=max_width,
        zoom=zoom,
        cx=cx,
        cy=cy,
        follow_cursor=follow_cursor,
        draw_cursor=draw_cursor,
    )
    return data


def get_cursor_state(monitor_index: int = 1) -> tuple[float, float, int, int]:
    """Return (nx, ny, monitor_width, monitor_height) for instant client-side cursor sync."""
    nx, ny = get_cursor_normalized(monitor_index)
    try:
        mons = _get_mss().monitors
        idx = monitor_index if 0 <= monitor_index < len(mons) else 1
        if idx >= len(mons):
            idx = 0
        return nx, ny, int(mons[idx]["width"]), int(mons[idx]["height"])
    except Exception:
        return nx, ny, 1920, 1080


class _CursorPoint(ctypes.Structure):
    """Win32 POINT structure for instant non-accelerated cursor updates."""

    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_MOUSE_BTN_MAP = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def move_mouse_relative(dx: int, dy: int) -> None:
    """Move cursor 1:1 relative to current position without Windows pointer-precision dampening."""
    idx = int(dx)
    idy = int(dy)
    if idx == 0 and idy == 0:
        return

    user32_mod = getattr(getattr(ctypes, "windll", None), "user32", None)
    if user32_mod is not None:
        try:
            pt = _CursorPoint()
            if user32_mod.GetCursorPos(ctypes.byref(pt)):
                nx = int(pt.x) + idx
                ny = int(pt.y) + idy
                vx = int(user32_mod.GetSystemMetrics(76))   # SM_XVIRTUALSCREEN
                vy = int(user32_mod.GetSystemMetrics(77))   # SM_YVIRTUALSCREEN
                vw = int(user32_mod.GetSystemMetrics(78))   # SM_CXVIRTUALSCREEN
                vh = int(user32_mod.GetSystemMetrics(79))   # SM_CYVIRTUALSCREEN
                if vw > 0 and vh > 0:
                    nx = max(vx, min(vx + vw - 1, nx))
                    ny = max(vy, min(vy + vh - 1, ny))
                if user32_mod.SetCursorPos(nx, ny):
                    return
        except Exception:
            pass

    inp = INPUT(
        type=INPUT_MOUSE,
        _union=_INPUT_UNION(mi=MOUSEINPUT(dx=idx, dy=idy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0)),
    )
    _send_inputs([inp])


def move_mouse_normalized(nx: float, ny: float, monitor_index: int = 1) -> None:
    """Move cursor to normalized [0..1] position on a specific monitor."""
    nx = max(0.0, min(1.0, float(nx)))
    ny = max(0.0, min(1.0, float(ny)))

    try:
        sct = _get_mss()
        mons = sct.monitors
    except Exception:
        sct = _get_mss(reset=True)
        mons = sct.monitors
    idx = monitor_index if 0 <= monitor_index < len(mons) else 1
    if idx >= len(mons):
        idx = 0
    mon = mons[idx]

    vx = mon["left"] + nx * max(1, mon["width"] - 1)
    vy = mon["top"] + ny * max(1, mon["height"] - 1)

    v_left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    v_top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    v_width = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    v_height = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

    abs_x = int((vx - v_left) * 65535 / max(1, v_width - 1))
    abs_y = int((vy - v_top) * 65535 / max(1, v_height - 1))

    inp = INPUT(
        type=INPUT_MOUSE,
        _union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs([inp])


def mouse_button(button: str = "left", down: bool = True) -> None:
    """Press or release a mouse button (enables smooth drag-and-drop and hold-to-drag)."""
    down_flag, up_flag = _MOUSE_BTN_MAP.get(button, _MOUSE_BTN_MAP["left"])
    flag = down_flag if down else up_flag
    _send_inputs([INPUT(type=INPUT_MOUSE, _union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, flag, 0, 0)))])


def click_mouse(button: str = "left", double: bool = False) -> None:
    """Perform a left, right, or middle mouse click."""
    down_flag, up_flag = _MOUSE_BTN_MAP.get(button, _MOUSE_BTN_MAP["left"])
    clicks = 2 if double else 1
    for i in range(clicks):
        _send_inputs(
            [
                INPUT(type=INPUT_MOUSE, _union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, down_flag, 0, 0))),
                INPUT(type=INPUT_MOUSE, _union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, up_flag, 0, 0))),
            ]
        )
        if i == 0 and double:
            time.sleep(0.04)


def scroll_mouse(delta: int) -> None:
    """Scroll vertically; positive scrolls up, negative scrolls down."""
    inp = INPUT(
        type=INPUT_MOUSE,
        _union=_INPUT_UNION(mi=MOUSEINPUT(0, 0, wintypes.DWORD(int(delta)), MOUSEEVENTF_WHEEL, 0, 0)),
    )
    _send_inputs([inp])


def type_unicode_text(text: str) -> None:
    """Type arbitrary Unicode text (including Turkish characters) via SendInput."""
    inputs: list[INPUT] = []
    for ch in text:
        if ch == "\n":
            inputs.extend(_vk_press_inputs(VK_MAP["enter"]))
            continue
        code = ord(ch)
        inputs.append(
            INPUT(type=INPUT_KEYBOARD, _union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0)))
        )
        inputs.append(
            INPUT(
                type=INPUT_KEYBOARD,
                _union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)),
            )
        )
    _send_inputs(inputs)


def _vk_press_inputs(vk: int) -> list[INPUT]:
    return [
        INPUT(type=INPUT_KEYBOARD, _union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, 0, 0, 0))),
        INPUT(type=INPUT_KEYBOARD, _union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0))),
    ]


def press_key_combo(combo: str) -> None:
    """Press a single key or '+' separated shortcut like 'ctrl+c', 'alt+tab', 'win+d'."""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("Geçersiz tuş kombinasyonu.")

    vks: list[int] = []
    for part in parts:
        if part in VK_MAP:
            vks.append(VK_MAP[part])
        elif len(part) == 1 and part.isalnum():
            vks.append(ord(part.upper()))
        else:
            raise ValueError(f"Bilinmeyen tuş: {part}")

    downs = [INPUT(type=INPUT_KEYBOARD, _union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, 0, 0, 0))) for vk in vks]
    ups = [
        INPUT(type=INPUT_KEYBOARD, _union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0)))
        for vk in reversed(vks)
    ]
    _send_inputs(downs + ups)
