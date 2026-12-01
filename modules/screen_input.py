"""Screen capture and native Windows SendInput mouse/keyboard controller."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import time
from typing import Any

import mss
from mss.exception import ScreenShotError
from PIL import Image, ImageGrab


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


def list_monitors() -> list[dict[str, Any]]:
    """Return available displays with index and dimensions."""
    with mss.MSS() as sct:
        monitors = []
        for idx, mon in enumerate(sct.monitors):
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


def capture_screen_jpeg(
    monitor_index: int = 1,
    quality: int = 60,
    max_width: int = 1280,
) -> bytes:
    """Capture the requested monitor and encode as a compact JPEG."""
    img: Image.Image | None = None
    with mss.MSS() as sct:
        idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
        if idx >= len(sct.monitors):
            idx = 0
        mon = sct.monitors[idx]
        try:
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except ScreenShotError:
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

    if max_width > 0 and img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(20, min(quality, 95)), optimize=False)
    return buf.getvalue()


def move_mouse_relative(dx: int, dy: int) -> None:
    """Move cursor relative to current position (ideal for phone touchpad)."""
    inp = INPUT(
        type=INPUT_MOUSE,
        _union=_INPUT_UNION(mi=MOUSEINPUT(dx=int(dx), dy=int(dy), mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0)),
    )
    _send_inputs([inp])


def move_mouse_normalized(nx: float, ny: float, monitor_index: int = 1) -> None:
    """Move cursor to normalized [0..1] position on a specific monitor."""
    nx = max(0.0, min(1.0, float(nx)))
    ny = max(0.0, min(1.0, float(ny)))

    with mss.MSS() as sct:
        idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
        if idx >= len(sct.monitors):
            idx = 0
        mon = sct.monitors[idx]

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


def click_mouse(button: str = "left", double: bool = False) -> None:
    """Perform a left, right, or middle mouse click."""
    btn_map = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }
    down_flag, up_flag = btn_map.get(button, btn_map["left"])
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
