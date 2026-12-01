"""Control lock manager: watch-only mode and low-level physical PC mouse/keyboard lock."""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import threading
from typing import Any

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0
WM_QUIT = 0x0012
LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


def is_admin() -> bool:
    """Return True if the current Windows process has Administrator privileges."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


@dataclass
class ControlLockManager:
    """Tracks remote watch-only lock and physical PC mouse/keyboard hook lock."""

    remote_locked: bool = False
    pc_input_locked: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _hook_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _hook_thread_id: int = field(default=0, init=False, repr=False)
    _cb_refs: list[Any] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        atexit.register(self.release_all)

    def get_state(self) -> dict[str, Any]:
        return {
            "remote_locked": self.remote_locked,
            "pc_input_locked": self.pc_input_locked,
            "is_admin": is_admin(),
        }

    def set_remote_locked(self, locked: bool) -> dict[str, Any]:
        self.remote_locked = bool(locked)
        return self.get_state()

    def _start_hooks(self) -> None:
        ready = threading.Event()
        err_box: list[str] = []

        def _hook_worker() -> None:
            self._hook_thread_id = int(kernel32.GetCurrentThreadId())

            def _kb_proc(code: int, wparam: int, lparam: int) -> int:
                if code == HC_ACTION and lparam:
                    info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if not (info.flags & LLKHF_INJECTED):
                        return 1
                return user32.CallNextHookEx(None, code, wparam, lparam)

            def _mouse_proc(code: int, wparam: int, lparam: int) -> int:
                if code == HC_ACTION and lparam:
                    info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    if not (info.flags & LLMHF_INJECTED):
                        return 1
                return user32.CallNextHookEx(None, code, wparam, lparam)

            kb_cb = HOOKPROC(_kb_proc)
            ms_cb = HOOKPROC(_mouse_proc)
            self._cb_refs = [kb_cb, ms_cb]

            hk_kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_cb, None, 0)
            hk_ms = user32.SetWindowsHookExW(WH_MOUSE_LL, ms_cb, None, 0)
            if not hk_kb or not hk_ms:
                if hk_kb:
                    user32.UnhookWindowsHookEx(hk_kb)
                if hk_ms:
                    user32.UnhookWindowsHookEx(hk_ms)
                err_box.append("Düşük seviyeli fare/klavye kilidi başlatılamadı.")
                ready.set()
                return

            # Ensure message queue exists before signaling ready
            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            ready.set()

            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                user32.UnhookWindowsHookEx(hk_kb)
                user32.UnhookWindowsHookEx(hk_ms)
                self._cb_refs = []
                self._hook_thread_id = 0

        t = threading.Thread(target=_hook_worker, daemon=True)
        self._hook_thread = t
        t.start()
        ready.wait(timeout=2.0)
        if err_box:
            self._hook_thread = None
            raise RuntimeError(err_box[0])

    def _stop_hooks(self) -> None:
        tid = self._hook_thread_id
        t = self._hook_thread
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        if t and t.is_alive():
            t.join(timeout=2.0)
        self._hook_thread = None
        self._hook_thread_id = 0

    def set_pc_input_locked(self, locked: bool) -> dict[str, Any]:
        with self._lock:
            target = bool(locked)
            if target == self.pc_input_locked:
                return self.get_state()

            if not target:
                self._stop_hooks()
                self.pc_input_locked = False
                return self.get_state()

            self._start_hooks()
            self.pc_input_locked = True
            return self.get_state()

    def release_all(self) -> None:
        if self.pc_input_locked:
            try:
                self._stop_hooks()
            except Exception:
                pass
            self.pc_input_locked = False
