"""Windows desktop window enumeration and focus/minimize/close control."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any

user32 = ctypes.windll.user32

SW_RESTORE = 9
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010


def list_open_windows() -> list[dict[str, Any]]:
    """Return visible top-level desktop windows with non-empty titles."""
    windows: list[dict[str, Any]] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Settings", "Windows Input Experience"):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "minimized": bool(user32.IsIconic(hwnd)),
            }
        )
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    return windows


def control_window(hwnd: int, action: str) -> dict[str, Any]:
    """Focus, minimize, maximize, or close a desktop window by HWND."""
    if not user32.IsWindow(hwnd):
        raise ValueError("Pencere artık açık değil.")

    if action == "focus":
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return {"hwnd": hwnd, "action": action, "ok": True}

    if action == "minimize":
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return {"hwnd": hwnd, "action": action, "ok": True}

    if action == "maximize":
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        user32.SetForegroundWindow(hwnd)
        return {"hwnd": hwnd, "action": action, "ok": True}

    if action == "close":
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return {"hwnd": hwnd, "action": action, "ok": True}

    raise ValueError(f"Geçersiz pencere işlemi: {action}")
