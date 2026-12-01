"""On-screen Windows alerts (modal popup, toast notification), beep, and TTS speech."""

from __future__ import annotations

import base64
import ctypes
import subprocess
import threading
from typing import Any

MB_OK = 0x00000000
MB_ICONERROR = 0x00000010
MB_ICONQUESTION = 0x00000020
MB_ICONWARNING = 0x00000030
MB_ICONINFORMATION = 0x00000040
MB_SYSTEMMODAL = 0x00001000
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000

ICON_MAP = {
    "info": MB_ICONINFORMATION,
    "warning": MB_ICONWARNING,
    "error": MB_ICONERROR,
    "question": MB_ICONQUESTION,
}


def _ps_encoded(script: str) -> list[str]:
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-EncodedCommand",
        encoded,
    ]


def _play_beep_async() -> None:
    def _beep() -> None:
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


def _speak_async(text: str) -> None:
    safe_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        f"$msg = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{safe_b64}')); "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Speak($msg);"
    )
    subprocess.Popen(
        _ps_encoded(ps_script),
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
    )


def _show_toast_async(title: str, message: str, level: str) -> None:
    title_b64 = base64.b64encode(title.encode("utf-8")).decode("ascii")
    msg_b64 = base64.b64encode(message.encode("utf-8")).decode("ascii")
    tip_icon = {"warning": "Warning", "error": "Error"}.get(level, "Info")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        f"$t = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{title_b64}')); "
        f"$m = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{msg_b64}')); "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        f"$n.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::{tip_icon}; "
        "$n.BalloonTipTitle = $t; "
        "$n.BalloonTipText = $m; "
        "$n.Visible = $true; "
        "$n.ShowBalloonTip(8000); "
        "Start-Sleep -Seconds 9; "
        "$n.Dispose();"
    )
    subprocess.Popen(
        _ps_encoded(ps_script),
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
    )


def _show_popup_async(title: str, message: str, level: str) -> None:
    flags = MB_OK | ICON_MAP.get(level, MB_ICONINFORMATION) | MB_SYSTEMMODAL | MB_SETFOREGROUND | MB_TOPMOST

    def _popup() -> None:
        ctypes.windll.user32.MessageBoxW(0, message, title, flags)

    threading.Thread(target=_popup, daemon=True).start()


def send_screen_alert(
    message: str,
    title: str = "Telefon Mesajı",
    mode: str = "popup",
    level: str = "info",
    beep: bool = True,
    speak: bool = False,
) -> dict[str, Any]:
    """Display an alert on the PC screen without blocking the server response."""
    clean_msg = message.strip()
    if not clean_msg:
        raise ValueError("Uyarı mesajı boş olamaz.")

    clean_title = title.strip() or "Telefon Mesajı"
    if mode not in ("popup", "toast", "both"):
        raise ValueError("Geçersiz uyarı modu (popup, toast veya both olmalı).")
    if level not in ICON_MAP:
        level = "info"

    if beep:
        _play_beep_async()
    if mode in ("popup", "both"):
        _show_popup_async(clean_title, clean_msg, level)
    if mode in ("toast", "both"):
        _show_toast_async(clean_title, clean_msg, level)
    if speak:
        _speak_async(clean_msg)

    return {
        "sent": True,
        "title": clean_title,
        "message": clean_msg,
        "mode": mode,
        "level": level,
        "speak": speak,
    }
