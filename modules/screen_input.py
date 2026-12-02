"""Screen capture and native Windows SendInput mouse/keyboard controller."""

from __future__ import annotations

import ctypes
import hashlib
from ctypes import wintypes
import io
import threading
import time
from typing import Any

import mss
import numpy as np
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


_MON_CACHE: dict[str, Any] = {"ts": 0.0, "mons": []}


def _cached_monitors() -> list[dict[str, int]]:
    now = time.monotonic()
    if now - _MON_CACHE["ts"] < 4.0 and _MON_CACHE["mons"]:
        return _MON_CACHE["mons"]
    try:
        mons = [dict(m) for m in _get_mss().monitors]
        _MON_CACHE["mons"] = mons
        _MON_CACHE["ts"] = now
        return mons
    except Exception:
        return _MON_CACHE["mons"]


class _DxgiGrabber:
    """GPU Desktop Duplication capture via dxcam (~2 ms/frame vs ~20-60 ms for GDI/mss).

    Optional: if dxcam is missing, the output can't be matched, or DXGI fails
    (secure desktop / UAC prompt, display change, RDP), grab() returns None and
    the caller falls back to mss. After a failure DXGI is retried after a pause.
    """

    RETRY_AFTER = 5.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cams: dict[tuple[int, int], Any] = {}  # (left, top) of output -> camera
        self._disabled_until = 0.0
        self._unavailable = False

    def _camera_for(self, mon: dict[str, Any]) -> Any:
        key = (int(mon["left"]), int(mon["top"]))
        cam = self._cams.get(key)
        if cam is not None:
            return cam
        import dxcam  # optional dependency

        for dev_idx, outputs in enumerate(self._outputs_by_device(dxcam)):
            for out_idx in range(outputs):
                cam = dxcam.create(
                    device_idx=dev_idx, output_idx=out_idx, output_color="BGRA", processor_backend="numpy"
                )
                rect = cam._output.desc.DesktopCoordinates
                self._cams[(int(rect.left), int(rect.top))] = cam
        cam = self._cams.get(key)
        if cam is None:
            raise LookupError("DXGI output not found for monitor")
        return cam

    @staticmethod
    def _outputs_by_device(dxcam: Any) -> list[int]:
        info = dxcam.output_info()
        counts: dict[int, int] = {}
        for line in info.splitlines():
            if line.startswith("Device[") and "Output[" in line:
                dev = int(line.split("Device[", 1)[1].split("]", 1)[0])
                counts[dev] = counts.get(dev, 0) + 1
        return [counts[d] for d in sorted(counts)] or [1]

    def grab(self, mon: dict[str, Any], region: tuple[int, int, int, int]) -> Any:
        if self._unavailable or time.monotonic() < self._disabled_until:
            return None
        with self._lock:
            try:
                cam = self._camera_for(mon)
                # Always grab the whole output (dxcam's cached-frame path ignores
                # regions) and crop the zoom window here; slicing is nearly free.
                frame = cam.grab(new_frame_only=False)
                if frame is None:
                    return None
                l, t, r, b = region
                return np.ascontiguousarray(frame[t:b, l:r])
            except ImportError:
                self._unavailable = True
            except Exception:
                for cam in self._cams.values():
                    try:
                        cam.release()
                    except Exception:
                        pass
                self._cams.clear()
                self._disabled_until = time.monotonic() + self.RETRY_AFTER
        return None


_DXGI = _DxgiGrabber()


class RawGrab:
    """One captured (not yet encoded) frame plus the geometry needed to encode it."""

    __slots__ = ("bgra", "img", "width", "height", "mon", "left", "top", "crop_w", "crop_h", "roi", "ts")

    def __init__(self, **kw: Any) -> None:
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def _resolve_window_crop(
    mons: list[dict[str, Any]], window_hwnd: int
) -> tuple[int, dict[str, Any], int, int, int, int, dict[str, Any]] | None:
    """Map an HWND's visible desktop rectangle onto its containing monitor for seamless Single-App streaming."""
    if window_hwnd <= 0 or not user32.IsWindow(wintypes.HWND(window_hwnd)) or user32.IsIconic(wintypes.HWND(window_hwnd)):
        return None
    rect = wintypes.RECT()
    dwmapi = getattr(ctypes.windll, "dwmapi", None)
    got = False
    if dwmapi is not None:
        if dwmapi.DwmGetWindowAttribute(wintypes.HWND(window_hwnd), wintypes.DWORD(9), ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
            got = (rect.right - rect.left) > 32 and (rect.bottom - rect.top) > 32
    if not got:
        if not user32.GetWindowRect(wintypes.HWND(window_hwnd), ctypes.byref(rect)):
            return None
    wl, wt_y, wr, wb = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    if wr - wl <= 32 or wb - wt_y <= 32:
        return None

    best_idx = 1 if len(mons) > 1 else 0
    best_area = -1
    for i in range(1, len(mons)):
        m = mons[i]
        ix1 = max(wl, m["left"])
        iy1 = max(wt_y, m["top"])
        ix2 = min(wr, m["left"] + m["width"])
        iy2 = min(wb, m["top"] + m["height"])
        area = max(0, ix2 - ix1) * max(0, iy2 - iy1)
        if area > best_area:
            best_area = area
            best_idx = i

    mon = mons[best_idx]
    mw = max(1, int(mon["width"]))
    mh = max(1, int(mon["height"]))
    cl = max(0, min(mw - 64, wl - mon["left"]))
    ct = max(0, min(mh - 64, wt_y - mon["top"]))
    cr = max(cl + 64, min(mw, wr - mon["left"]))
    cb = max(ct + 64, min(mh, wb - mon["top"]))
    cw = cr - cl
    ch = cb - ct
    roi = {
        "left": round(cl / mw, 4),
        "top": round(ct / mh, 4),
        "w": round(cw / mw, 4),
        "h": round(ch / mh, 4),
        "zoom": round(mw / max(1, cw), 2),
        "cx": round((cl + cw / 2.0) / mw, 4),
        "cy": round((ct + ch / 2.0) / mh, 4),
        "monitor": best_idx,
        "hwnd": int(window_hwnd),
    }
    return best_idx, mon, cl, ct, cw, ch, roi


def grab_screen_raw(
    monitor_index: int = 1,
    zoom: float = 1.0,
    cx: float = 0.5,
    cy: float = 0.5,
    follow_cursor: bool = False,
    window_hwnd: int = 0,
) -> RawGrab:
    """Capture pixels only (the slow GDI part). Encoding happens separately so the
    stream can grab frame N+1 while frame N is still being encoded and sent."""
    ts = time.monotonic()
    sct = _get_mss()
    win_crop = _resolve_window_crop(sct.monitors, int(window_hwnd)) if window_hwnd > 0 else None

    if win_crop is not None:
        idx, mon, left, top, crop_w, crop_h, roi = win_crop
        grab_rect = {"left": mon["left"] + left, "top": mon["top"] + top, "width": crop_w, "height": crop_h}
    else:
        idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
        if idx >= len(sct.monitors):
            idx = 0
        mon = sct.monitors[idx]

        if follow_cursor and zoom > 1.02:
            cx, cy = get_cursor_normalized(idx)

        left, top, right, bottom, roi = compute_zoom_roi(mon["width"], mon["height"], zoom=zoom, cx=cx, cy=cy)
        crop_w = max(1, right - left)
        crop_h = max(1, bottom - top)
        grab_rect = (
            {"left": mon["left"] + left, "top": mon["top"] + top, "width": crop_w, "height": crop_h}
            if roi["zoom"] > 1.02
            else mon
        )
    geo = {"mon": mon, "left": left, "top": top, "crop_w": crop_w, "crop_h": crop_h, "roi": roi, "ts": ts}

    if idx >= 1:
        arr = _DXGI.grab(mon, (left, top, left + crop_w, top + crop_h))
        if arr is not None:
            return RawGrab(bgra=arr, img=None, width=arr.shape[1], height=arr.shape[0], **geo)

    try:
        raw = sct.grab(grab_rect)
        return RawGrab(bgra=raw.bgra, img=None, width=raw.width, height=raw.height, **geo)
    except ScreenShotError:
        _get_mss(reset=True)
        try:
            bbox = (
                grab_rect["left"],
                grab_rect["top"],
                grab_rect["left"] + grab_rect["width"],
                grab_rect["top"] + grab_rect["height"],
            )
            img = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
            return RawGrab(bgra=None, img=img, width=img.width, height=img.height, **geo)
        except Exception as exc:
            raise ScreenCaptureError(
                "Ekran görüntüsü alınamıyor (bilgisayar kilitli veya masaüstü oturumu kapalı olabilir)."
            ) from exc


def _downscale(grab: RawGrab, quality: int, max_width: int) -> Image.Image:
    """Turn raw BGRA into an RGB image no wider than max_width, as cheaply as the quality allows.

    Integer-factor shrinking happens on the raw buffer (numpy stride for low
    quality, PIL box-reduce for sharper text), so only a small image is left
    for the final bilinear resize. This is ~3x faster than resizing full-res.
    """
    target_w = max_width if max_width > 0 else grab.width
    if grab.img is not None:
        img = grab.img
    else:
        step = grab.width // target_w if target_w < grab.width else 1
        if step >= 2 and quality < 50:
            arr = np.frombuffer(grab.bgra, dtype=np.uint8).reshape(grab.height, grab.width, 4)
            img = Image.fromarray(np.ascontiguousarray(arr[::step, ::step, 2::-1]))
        else:
            img = Image.frombuffer("RGB", (grab.width, grab.height), grab.bgra, "raw", "BGRX", 0, 1)
            if step >= 2:
                img = img.reduce(step)
    if img.width > target_w:
        size = (target_w, max(1, int(img.height * target_w / img.width)))
        resample = Image.Resampling.NEAREST if quality <= 30 else Image.Resampling.BILINEAR
        img = img.resize(size, resample)
    return img


def encode_screen_grab(
    grab: RawGrab,
    quality: int = 60,
    max_width: int = 1280,
    draw_cursor: bool = True,
    prev_signature: bytes | None = None,
) -> tuple[bytes | None, bytes]:
    """Encode a RawGrab as JPEG. Returns (None, signature) when the picture is
    identical to prev_signature, so unchanged screens cost no bandwidth."""
    img = _downscale(grab, quality, max_width)

    sample = np.asarray(img)[::8, ::8, 1]
    sig_parts = [sample.tobytes(), f"{img.width}x{img.height}q{quality}".encode()]
    if draw_cursor:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            sig_parts.append(f"{pt.x},{pt.y}".encode())
    signature = hashlib.blake2b(b"|".join(sig_parts), digest_size=16).digest()
    if prev_signature is not None and signature == prev_signature:
        return None, signature

    if draw_cursor:
        if img is grab.img:
            img = img.copy()
        _draw_cursor_on_image(img, grab.mon, grab.left, grab.top, grab.crop_w, grab.crop_h)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(20, min(quality, 95)), optimize=False, subsampling=2)
    return buf.getvalue(), signature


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
    grab = grab_screen_raw(monitor_index, zoom, cx, cy, follow_cursor)
    data, _ = encode_screen_grab(grab, quality, max_width, draw_cursor)
    assert data is not None
    return data, grab.roi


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
    """Return (nx, ny, monitor_width, monitor_height) using cached bounds for sub-ms cursor sync."""
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return 0.5, 0.5, 1920, 1080
    mons = _cached_monitors()
    if not mons:
        return 0.5, 0.5, 1920, 1080
    idx = monitor_index if 0 <= monitor_index < len(mons) else 1
    if idx >= len(mons):
        idx = 0
    mon = mons[idx]
    mw = max(1, int(mon["width"]))
    mh = max(1, int(mon["height"]))
    nx = max(0.0, min(1.0, float((pt.x - mon["left"]) / max(1, mw - 1))))
    ny = max(0.0, min(1.0, float((pt.y - mon["top"]) / max(1, mh - 1))))
    return nx, ny, mw, mh


def sample_screen_ambient_hex(monitor_index: int = 1) -> str:
    """Sample dominant vibrant screen color as #RRGGBB for hardware Ambilight RGB sync."""
    try:
        sct = _get_mss()
        idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
        if idx >= len(sct.monitors):
            idx = 0
        raw = sct.grab(sct.monitors[idx])
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").resize(
            (24, 14), Image.Resampling.NEAREST
        )
        r_sum = g_sum = b_sum = w_sum = 0.0
        for r, g, b in img.getdata():
            mx = max(r, g, b)
            mn = min(r, g, b)
            sat = (mx - mn) / 255.0
            lum = mx / 255.0
            weight = 0.25 + sat * 2.4 + lum * 0.35
            r_sum += r * weight
            g_sum += g * weight
            b_sum += b * weight
            w_sum += weight
        if w_sum <= 0:
            return "#00f5a0"
        rr = max(0, min(255, int(round(r_sum / w_sum))))
        gg = max(0, min(255, int(round(g_sum / w_sum))))
        bb = max(0, min(255, int(round(b_sum / w_sum))))
        # Boost dull grey averages slightly so keyboard/mouse LEDs look vivid
        peak = max(rr, gg, bb, 1)
        if peak < 140:
            boost = min(2.0, 175.0 / peak)
            rr = min(255, int(rr * boost))
            gg = min(255, int(gg * boost))
            bb = min(255, int(bb * boost))
        return f"#{rr:02x}{gg:02x}{bb:02x}"
    except Exception:
        return "#00f5a0"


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
