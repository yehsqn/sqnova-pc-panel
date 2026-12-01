"""Windows audio volume, media keys, and power control module."""

from __future__ import annotations

import base64
import ctypes
import json
import re
import subprocess
import time
from contextlib import contextmanager
from typing import Any, Iterator

import comtypes
from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

from modules.screen_input import move_mouse_relative, press_key_combo

_GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_POWER_PLAN_RE = re.compile(r"([0-9a-fA-F-]{36})\s+\((.+?)\)(\s*\*)?")

_NOW_PLAYING_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


@contextmanager
def _com_context() -> Iterator[None]:
    comtypes.CoInitialize()
    try:
        yield
    finally:
        comtypes.CoUninitialize()


def _get_volume_interface():
    devices = AudioUtilities.GetSpeakers()
    # pycaw >= 2024/2025 exposes EndpointVolume directly on AudioDevice; older versions use Activate
    if hasattr(devices, "EndpointVolume"):
        return devices.EndpointVolume
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return ctypes.cast(interface, ctypes.POINTER(IAudioEndpointVolume))


def get_audio_state() -> dict[str, Any]:
    """Return master volume level (0-100) and mute status."""
    try:
        with _com_context():
            vol = _get_volume_interface()
            level = round(vol.GetMasterVolumeLevelScalar() * 100)
            muted = bool(vol.GetMute())
            return {"volume": max(0, min(100, int(level))), "muted": muted, "available": True}
    except Exception:
        return {"volume": 0, "muted": False, "available": False}


def set_audio_volume(level: int) -> dict[str, Any]:
    """Set master volume level (0-100)."""
    clamped = max(0, min(100, int(level)))
    with _com_context():
        vol = _get_volume_interface()
        vol.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        muted = bool(vol.GetMute())
        return {"volume": clamped, "muted": muted}


def toggle_mute(mute: bool | None = None) -> dict[str, Any]:
    """Toggle or explicitly set master mute."""
    with _com_context():
        vol = _get_volume_interface()
        target = (not bool(vol.GetMute())) if mute is None else bool(mute)
        vol.SetMute(1 if target else 0, None)
        level = round(vol.GetMasterVolumeLevelScalar() * 100)
        return {"volume": max(0, min(100, int(level))), "muted": target}


def send_media_action(action: str) -> dict[str, str]:
    """Trigger global Windows media playback keys."""
    mapping = {
        "play_pause": "media_play_pause",
        "next": "media_next",
        "prev": "media_prev",
        "stop": "media_stop",
        "vol_up": "volume_up",
        "vol_down": "volume_down",
        "vol_mute": "volume_mute",
    }
    key = mapping.get(action)
    if not key:
        raise ValueError(f"Desteklenmeyen medya komutu: {action}")
    press_key_combo(key)
    return {"action": action, "status": "ok"}


def run_power_action(action: str, delay_seconds: int = 0) -> dict[str, Any]:
    """Execute Windows power management action safely."""
    delay = max(0, min(int(delay_seconds), 86400))

    if action == "lock":
        ctypes.windll.user32.LockWorkStation()
        return {"action": action, "message": "Bilgisayar kilitlendi."}

    if action == "monitor_off":
        HWND_BROADCAST = 0xFFFF
        WM_SYSCOMMAND = 0x0112
        SC_MONITORPOWER = 0xF170
        ctypes.windll.user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)
        return {"action": action, "message": "Monitör kapatma sinyali gönderildi."}

    if action == "monitor_on":
        HWND_BROADCAST = 0xFFFF
        WM_SYSCOMMAND = 0x0112
        SC_MONITORPOWER = 0xF170
        ctypes.windll.user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, -1)
        move_mouse_relative(1, 0)
        move_mouse_relative(-1, 0)
        return {"action": action, "message": "Monitör uyandırma sinyali gönderildi."}

    if action == "sleep":
        ctypes.windll.powrprof.SetSuspendState(False, True, False)
        return {"action": action, "message": "Uyku moduna geçiliyor."}

    if action == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", str(delay)], check=True)
        msg = "Kapatma başlatıldı." if delay == 0 else f"Bilgisayar {delay} saniye içinde kapatılacak."
        return {"action": action, "delay": delay, "message": msg}

    if action == "restart":
        subprocess.run(["shutdown", "/r", "/t", str(delay)], check=True)
        msg = "Yeniden başlatılıyor." if delay == 0 else f"Bilgisayar {delay} saniye içinde yeniden başlatılacak."
        return {"action": action, "delay": delay, "message": msg}

    if action == "cancel_shutdown":
        subprocess.run(["shutdown", "/a"], check=False)
        return {"action": action, "message": "Planlı kapatma/yeniden başlatma iptal edildi."}

    raise ValueError(f"Bilinmeyen güç komutu: {action}")


def get_brightness() -> dict[str, Any]:
    """Read current internal display brightness via WMI (laptops only)."""
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1 -ExpandProperty CurrentBrightness)",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = proc.stdout.strip()
        if proc.returncode == 0 and out.isdigit():
            return {"supported": True, "brightness": max(0, min(100, int(out)))}
    except Exception:
        pass
    return {"supported": False, "brightness": 100}


def set_brightness(level: int) -> dict[str, Any]:
    """Set internal display brightness (0-100) via WMI."""
    clamped = max(0, min(100, int(level)))
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {clamped})",
        ],
        capture_output=True,
        text=True,
        timeout=3,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError("Bu ekranda parlaklık ayarı desteklenmiyor.")
    return {"supported": True, "brightness": clamped}


def _display_app_name(raw_id: str) -> str:
    if raw_id == "system":
        return "Sistem Sesleri"
    base = raw_id[:-4] if raw_id.lower().endswith(".exe") else raw_id
    return base[:1].upper() + base[1:] if base else raw_id


def list_audio_sessions() -> list[dict[str, Any]]:
    """Return per-application Windows audio sessions with volume (0-100) and mute state."""
    grouped: dict[str, dict[str, Any]] = {}
    try:
        with _com_context():
            sessions = AudioUtilities.GetAllSessions()
            for sess in sessions:
                try:
                    simple_vol = sess.SimpleAudioVolume
                    if simple_vol is None:
                        continue
                    proc = sess.Process
                    raw_name = proc.name() if proc else "system"
                    app_id = raw_name.lower()
                    vol = max(0, min(100, round(float(simple_vol.GetMasterVolume()) * 100)))
                    muted = bool(simple_vol.GetMute())
                    active = int(getattr(sess, "State", 0) or 0) == 1
                    pid = proc.pid if proc else 0

                    entry = grouped.get(app_id)
                    if entry is None:
                        grouped[app_id] = {
                            "id": app_id,
                            "name": raw_name,
                            "display_name": _display_app_name(raw_name),
                            "pids": [pid] if pid else [],
                            "volumes": [vol],
                            "muted": muted,
                            "active": active,
                        }
                    else:
                        if pid and pid not in entry["pids"]:
                            entry["pids"].append(pid)
                        entry["volumes"].append(vol)
                        entry["muted"] = entry["muted"] and muted
                        entry["active"] = entry["active"] or active
                except Exception:
                    continue
    except Exception:
        return []

    result: list[dict[str, Any]] = []
    for entry in grouped.values():
        vols = entry.pop("volumes")
        entry["volume"] = round(sum(vols) / len(vols)) if vols else 100
        result.append(entry)

    result.sort(key=lambda item: (0 if item["active"] else 1, 0 if item["id"] != "system" else 1, item["display_name"].lower()))
    return result


def set_app_session_volume(app_id: str, volume: int | None = None, muted: bool | None = None) -> dict[str, Any]:
    """Adjust volume (0-100) and/or mute state for all Windows audio sessions matching app_id."""
    target = (app_id or "").strip().lower()
    if not target:
        raise ValueError("Uygulama kimliği boş olamaz.")

    matched = 0
    final_vol = 0 if volume is None else max(0, min(100, int(volume)))
    final_muted = bool(muted) if muted is not None else False

    with _com_context():
        for sess in AudioUtilities.GetAllSessions():
            try:
                simple_vol = sess.SimpleAudioVolume
                if simple_vol is None:
                    continue
                proc = sess.Process
                sid = (proc.name() if proc else "system").lower()
                if sid != target:
                    continue
                matched += 1
                if volume is not None:
                    simple_vol.SetMasterVolume(final_vol / 100.0, None)
                else:
                    final_vol = max(0, min(100, round(float(simple_vol.GetMasterVolume()) * 100)))
                if muted is not None:
                    simple_vol.SetMute(1 if muted else 0, None)
                    final_muted = bool(muted)
                else:
                    final_muted = bool(simple_vol.GetMute())
            except Exception:
                continue

    if matched == 0:
        raise KeyError(f"Aktif ses oturumu bulunamadı: {app_id}")

    return {"id": target, "volume": final_vol, "muted": final_muted, "sessions_updated": matched}


def _get_mic_volume_interface():
    mic = AudioUtilities.GetMicrophone()
    if mic is None:
        return None
    if hasattr(mic, "EndpointVolume"):
        return mic.EndpointVolume
    interface = mic.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return ctypes.cast(interface, ctypes.POINTER(IAudioEndpointVolume))


def get_mic_audio_state() -> dict[str, Any]:
    """Return default Windows capture microphone volume (0-100) and mute state."""
    try:
        with _com_context():
            vol = _get_mic_volume_interface()
            if vol is None:
                return {"available": False, "volume": 0, "muted": False}
            level = max(0, min(100, round(float(vol.GetMasterVolumeLevelScalar()) * 100)))
            muted = bool(vol.GetMute())
            return {"available": True, "volume": level, "muted": muted}
    except Exception:
        return {"available": False, "volume": 0, "muted": False}


def set_mic_audio_state(volume: int | None = None, muted: bool | None = None) -> dict[str, Any]:
    """Set default Windows capture microphone volume (0-100) and/or mute state."""
    try:
        with _com_context():
            vol = _get_mic_volume_interface()
            if vol is None:
                return {"available": False, "volume": 0, "muted": False}
            if volume is not None:
                clamped = max(0, min(100, int(volume)))
                vol.SetMasterVolumeLevelScalar(clamped / 100.0, None)
            if muted is not None:
                vol.SetMute(1 if muted else 0, None)
            level = max(0, min(100, round(float(vol.GetMasterVolumeLevelScalar()) * 100)))
            is_muted = bool(vol.GetMute())
            return {"available": True, "volume": level, "muted": is_muted}
    except Exception:
        return {"available": False, "volume": 0, "muted": False}


def panic_mute(muted: bool = True) -> dict[str, Any]:
    """Mute or unmute both Windows master speakers and default microphone at once."""
    master = toggle_mute(bool(muted))
    mic = set_mic_audio_state(muted=bool(muted))
    return {"muted": bool(muted), "master": master, "mic": mic}


def get_now_playing() -> dict[str, Any]:
    """Query currently playing Windows SMTC media metadata with short caching."""
    now = time.monotonic()
    cached = _NOW_PLAYING_CACHE.get("data")
    if cached is not None and (now - float(_NOW_PLAYING_CACHE.get("ts", 0.0))) < 3.0:
        return dict(cached)

    fallback = {"available": False, "title": "", "artist": "", "album": "", "app": "", "status": "Stopped"}
    ps_script = "\n".join(
        [
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime",
            "$m = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]",
            "function A($t, $r) { $x = $m.MakeGenericMethod($r).Invoke($null, @($t)); $x.Wait(1500) | Out-Null; $x.Result }",
            "[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null",
            "$mgr = A ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])",
            "$s = $mgr.GetCurrentSession()",
            "if ($s) {",
            "  $p = A ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])",
            "  $pb = $s.GetPlaybackInfo()",
            "  @{title=$p.Title; artist=$p.Artist; album=$p.AlbumTitle; app=$s.SourceAppUserModelId; status=$pb.PlaybackStatus.ToString()} | ConvertTo-Json -Compress",
            "} else { '{}' }",
        ]
    )
    try:
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=2.5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw = (proc.stdout or "").strip()
        if proc.returncode == 0 and raw.startswith("{"):
            parsed = json.loads(raw)
            title = str(parsed.get("title") or "").strip()
            artist = str(parsed.get("artist") or "").strip()
            result = {
                "available": bool(title or artist),
                "title": title,
                "artist": artist,
                "album": str(parsed.get("album") or "").strip(),
                "app": str(parsed.get("app") or "").strip(),
                "status": str(parsed.get("status") or "Stopped"),
            }
            _NOW_PLAYING_CACHE["ts"] = now
            _NOW_PLAYING_CACHE["data"] = result
            return dict(result)
    except Exception:
        pass

    _NOW_PLAYING_CACHE["ts"] = now
    _NOW_PLAYING_CACHE["data"] = fallback
    return dict(fallback)


def list_power_plans() -> list[dict[str, Any]]:
    """Return Windows power schemes via powercfg /list."""
    try:
        proc = subprocess.run(
            ["powercfg", "/list"],
            capture_output=True,
            timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw_out = proc.stdout
        if isinstance(raw_out, (bytes, bytearray)):
            try:
                text_out = bytes(raw_out).decode("utf-8")
            except UnicodeDecodeError:
                text_out = bytes(raw_out).decode("cp857", errors="replace")
        else:
            text_out = str(raw_out or "")
        plans: list[dict[str, Any]] = []
        for line in text_out.splitlines():
            match = _POWER_PLAN_RE.search(line)
            if not match:
                continue
            plans.append(
                {
                    "guid": match.group(1).lower(),
                    "name": match.group(2).strip(),
                    "active": bool(match.group(3) and "*" in match.group(3)),
                }
            )
        return plans
    except Exception:
        return []


def set_power_plan(guid: str) -> dict[str, Any]:
    """Switch active Windows power scheme by validated GUID."""
    cleaned = (guid or "").strip().lower()
    if not _GUID_RE.fullmatch(cleaned):
        raise ValueError("Geçersiz güç planı GUID kimliği.")
    proc = subprocess.run(
        ["powercfg", "/setactive", cleaned],
        capture_output=True,
        text=True,
        timeout=3,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Güç planı değiştirilemedi.")
    return {"active_guid": cleaned, "plans": list_power_plans()}
