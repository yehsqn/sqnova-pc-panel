"""Windows desktop window enumeration and focus/minimize/close control."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import subprocess
from typing import Any

import psutil

from modules.screen_input import click_mouse, move_mouse_normalized, press_key_combo

user32 = ctypes.windll.user32
dwmapi = getattr(ctypes.windll, "dwmapi", None)
kernel32 = ctypes.windll.kernel32

SW_RESTORE = 9
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

_FRIENDLY_PROC_NAMES = {
    "chrome": "Google Chrome",
    "brave": "Brave",
    "msedge": "Microsoft Edge",
    "firefox": "Firefox",
    "explorer": "Dosya Gezgini",
    "spotify": "Spotify",
    "discord": "Discord",
    "steam": "Steam",
    "code": "VS Code",
    "notepad": "Not Defteri",
    "taskmgr": "Görev Yöneticisi",
    "aimp3": "AIMP Müzik Çalar",
    "aimp": "AIMP Müzik Çalar",
    "vlc": "VLC Player",
    "obs64": "OBS Studio",
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "powershell": "PowerShell",
    "windowsterminal": "Terminal",
    "wt": "Terminal",
}


def _is_window_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    cloaked = ctypes.c_int(0)
    res = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(DWMWA_CLOAKED),
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return res == 0 and cloaked.value != 0


def get_window_bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return visible (left, top, right, bottom) screen coordinates of an open window."""
    if not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    if dwmapi is not None:
        res = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res == 0 and (rect.right - rect.left) > 32 and (rect.bottom - rect.top) > 32:
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    if user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        if (rect.right - rect.left) > 32 and (rect.bottom - rect.top) > 32:
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    return None


def _force_foreground(hwnd: int) -> None:
    """Reliably bring target window to foreground on Windows even from a background service."""
    try:
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(wintypes.HWND(hwnd))
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        user32.SetForegroundWindow(wintypes.HWND(hwnd))


def list_open_windows() -> list[dict[str, Any]]:
    """Return visible top-level desktop windows with process metadata."""
    windows: list[dict[str, Any]] = []
    fg_hwnd = int(user32.GetForegroundWindow() or 0)
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or _is_window_cloaked(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience", "Microsoft Text Input Application"):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_int = int(pid.value)
        exe_name = ""
        stem = ""
        try:
            exe_name = psutil.Process(pid_int).name()
            stem = exe_name.rsplit(".", 1)[0].lower()
        except Exception:
            pass
        app_name = _FRIENDLY_PROC_NAMES.get(stem) or (stem.capitalize() if stem else title[:24])
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": pid_int,
                "title": title,
                "app_name": app_name,
                "exe": exe_name,
                "minimized": bool(user32.IsIconic(hwnd)),
                "maximized": bool(user32.IsZoomed(hwnd)),
                "foreground": int(hwnd) == fg_hwnd,
            }
        )
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    windows.sort(key=lambda w: (0 if w["foreground"] else (2 if w["minimized"] else 1)))
    return windows


def control_window(hwnd: int, action: str) -> dict[str, Any]:
    """Focus, minimize, maximize, restore, or close a desktop window by HWND."""
    if not user32.IsWindow(hwnd):
        raise ValueError("Pencere artık açık değil.")

    if action in ("focus", "restore"):
        if user32.IsIconic(hwnd) or action == "restore":
            user32.ShowWindow(hwnd, SW_RESTORE)
        _force_foreground(hwnd)
        return {"hwnd": hwnd, "action": action, "ok": True}

    if action == "minimize":
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return {"hwnd": hwnd, "action": action, "ok": True}

    if action == "maximize":
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        _force_foreground(hwnd)
        return {"hwnd": hwnd, "action": action, "ok": True}

    if action == "close":
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return {"hwnd": hwnd, "action": action, "ok": True}

    raise ValueError(f"Geçersiz pencere işlemi: {action}")


_ALLOW_KEYWORDS = (
    "allow once",
    "always allow",
    "allow",
    "approve",
    "accept",
    "proceed",
    "confirm",
    "continue",
    "run",
    "yes",
    "bir kez izin ver",
    "her zaman izin ver",
    "izin ver",
    "onayla",
    "kabul et",
    "devam et",
    "devam",
    "calistir",
    "çalıştır",
    "evet",
    "tamam",
)

_DENY_KEYWORDS = (
    "deny",
    "reject",
    "decline",
    "cancel",
    "don't allow",
    "izin verme",
    "reddet",
    "iptal et",
    "iptal",
    "vazgec",
    "vazgeç",
    "hayir",
    "hayır",
    "no",
)


def click_dialog_action(intent: str = "allow") -> dict[str, Any]:
    """Invoke/click Allow/Approve or Deny/Cancel button on foreground window via UIA, or press Enter/Esc."""
    is_allow = intent != "deny"
    keywords = _ALLOW_KEYWORDS if is_allow else _DENY_KEYWORDS
    kw_json = json.dumps(list(keywords), ensure_ascii=False)

    ps_script = "\n".join(
        [
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
            "Add-Type -AssemblyName UIAutomationClient",
            "Add-Type -AssemblyName UIAutomationTypes",
            "Add-Type 'using System; using System.Runtime.InteropServices; public class WinFg { [DllImport(\"user32.dll\")] public static extern IntPtr GetForegroundWindow(); }'",
            "$hwnd = [WinFg]::GetForegroundWindow()",
            "if ($hwnd -eq [IntPtr]::Zero) { '{\"found\":false}'; exit 0 }",
            "$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)",
            "if (-not $root) { '{\"found\":false}'; exit 0 }",
            "$cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)",
            "$buttons = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)",
            f"$keys = '{kw_json}' | ConvertFrom-Json",
            "$best = $null; $bestScore = 999; $bestName = ''",
            "foreach ($b in $buttons) {",
            "  try {",
            "    if (-not $b.Current.IsEnabled) { continue }",
            "    $name = ($b.Current.Name + '').Trim()",
            "    if (-not $name) { continue }",
            "    $low = $name.ToLowerInvariant()",
            "    for ($i = 0; $i -lt $keys.Count; $i++) {",
            "      if ($low -eq $keys[$i] -or $low.Contains($keys[$i])) {",
            "        if ($i -lt $bestScore) { $bestScore = $i; $best = $b; $bestName = $name }",
            "        break",
            "      }",
            "    }",
            "  } catch {}",
            "}",
            "if ($best) {",
            "  try {",
            "    $pat = $best.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)",
            "    $pat.Invoke()",
            "    @{found=$true; method='uia_invoke'; label=$bestName} | ConvertTo-Json -Compress",
            "    exit 0",
            "  } catch {",
            "    $r = $best.Current.BoundingRectangle",
            "    if ($r.Width -gt 0 -and $r.Height -gt 0) {",
            "      @{found=$true; method='uia_rect'; label=$bestName; x=[int]($r.Left + $r.Width / 2); y=[int]($r.Top + $r.Height / 2)} | ConvertTo-Json -Compress",
            "      exit 0",
            "    }",
            "  }",
            "}",
            "'{\"found\":false}'",
        ]
    )
    try:
        enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=3.0,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw = (proc.stdout or "").strip()
        if proc.returncode == 0 and raw.startswith("{"):
            data = json.loads(raw)
            if data.get("found"):
                if data.get("method") == "uia_rect" and "x" in data and "y" in data:
                    user32.SetCursorPos(int(data["x"]), int(data["y"]))
                    click_mouse("left", False)
                return {"ok": True, "method": data.get("method", "uia_invoke"), "label": data.get("label", "")}
    except Exception:
        pass

    fallback_key = "enter" if is_allow else "esc"
    press_key_combo(fallback_key)
    return {"ok": True, "method": f"key_{fallback_key}", "label": fallback_key.upper()}
