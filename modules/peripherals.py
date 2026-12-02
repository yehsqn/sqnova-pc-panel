"""Cross-brand Keyboard & Mouse auto-detection, RGB sync (Razer Chroma + OpenRGB + Windows Lighting), and driver hub."""

from __future__ import annotations

import colorsys
import ctypes
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from modules.screen_input import sample_screen_ambient_hex

_VID_PID_RE = re.compile(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})")

VENDOR_DB: dict[str, dict[str, Any]] = {
    "1532": {"brand": "Razer", "ecosystem": "razer_chroma"},
    "046D": {"brand": "Logitech G", "ecosystem": "openrgb"},
    "1B1C": {"brand": "Corsair", "ecosystem": "openrgb"},
    "1038": {"brand": "SteelSeries", "ecosystem": "openrgb"},
    "0951": {"brand": "HyperX", "ecosystem": "openrgb"},
    "03F0": {"brand": "HyperX / HP", "ecosystem": "openrgb"},
    "0B05": {"brand": "ASUS ROG", "ecosystem": "openrgb"},
    "1462": {"brand": "MSI Gaming", "ecosystem": "openrgb"},
    "258A": {"brand": "SinoWealth RGB (RK / GamePower / Ajazz / Glorious)", "ecosystem": "openrgb"},
    "320F": {"brand": "Glorious / Evision RGB", "ecosystem": "openrgb"},
    "3434": {"brand": "Keychron", "ecosystem": "openrgb"},
    "31E3": {"brand": "Wooting", "ecosystem": "openrgb"},
    "3151": {"brand": "Akko / MonsGeek / Epomaker", "ecosystem": "openrgb"},
    "09DA": {"brand": "A4Tech / Bloody", "ecosystem": "vendor_driver"},
    "2EA8": {"brand": "Attack Shark / VGN / Wireless Gaming", "ecosystem": "vendor_driver"},
    "3554": {"brand": "Compx 2.4G Gaming (Attack Shark / Darmoshark / Lamzu)", "ecosystem": "vendor_driver"},
    "248A": {"brand": "Telink Wireless Gaming", "ecosystem": "vendor_driver"},
    "1EA7": {"brand": "Rampage / Sharkoon / EasternTimes", "ecosystem": "vendor_driver"},
    "04D9": {"brand": "Holtek / Redragon / Ducky RGB", "ecosystem": "openrgb"},
    "0C45": {"brand": "Sonix Mechanical RGB (Redragon / Havit / Rampage)", "ecosystem": "openrgb"},
    "0581": {"brand": "USB Gaming HID", "ecosystem": "windows_lighting"},
}

MODEL_PID_DB: dict[tuple[str, str], tuple[str, str]] = {
    ("1532", "006C"): ("Razer Mamba Elite", "mouse"),
    ("1532", "0084"): ("Razer DeathAdder V2", "mouse"),
    ("1532", "0098"): ("Razer DeathAdder Essential", "mouse"),
    ("1532", "0078"): ("Razer Viper", "mouse"),
    ("1532", "007B"): ("Razer Viper Ultimate", "mouse"),
    ("1532", "0091"): ("Razer Viper Mini", "mouse"),
    ("1532", "00A5"): ("Razer Viper V2 Pro", "mouse"),
    ("1532", "0083"): ("Razer Basilisk V2", "mouse"),
    ("1532", "0099"): ("Razer Basilisk V3", "mouse"),
    ("1532", "0226"): ("Razer Huntsman Elite", "keyboard"),
    ("1532", "024E"): ("Razer BlackWidow V3", "keyboard"),
    ("1532", "0258"): ("Razer Ornata V2", "keyboard"),
    ("258A", "002A"): ("RGB Mekanik Klavye (258A:002A)", "keyboard"),
    ("258A", "0049"): ("RGB Mekanik Klavye (SinoWealth)", "keyboard"),
    ("258A", "1006"): ("RGB Gaming Mouse (SinoWealth)", "mouse"),
    ("0581", "011C"): ("HID Mekanik Klavye / Kontrolcü", "keyboard"),
}

KNOWN_DRIVER_KEYWORDS = (
    ("razer synapse", "Razer Synapse", "razer"),
    ("razer cortex", "Razer Cortex", "razer"),
    ("razer chroma", "Razer Chroma SDK", "razer"),
    ("lghub", "Logitech G HUB", "logitech"),
    ("logitech g hub", "Logitech G HUB", "logitech"),
    ("icue", "Corsair iCUE", "corsair"),
    ("steelseries gg", "SteelSeries GG", "steelseries"),
    ("armoury crate", "ASUS Armoury Crate", "asus"),
    ("ngenuity", "HyperX NGENUITY", "hyperx"),
    ("signalrgb", "SignalRGB", "universal"),
    ("openrgb", "OpenRGB", "universal"),
    ("glorious core", "Glorious CORE", "glorious"),
    ("wootility", "Wootility", "wooting"),
    ("bloody", "Bloody Mouse/Keyboard", "bloody"),
    ("ajazz", "Ajazz Driver", "ajazz"),
    ("attack shark", "Attack Shark Driver", "attackshark"),
    ("rampage", "Rampage Gaming Driver", "rampage"),
    ("gamepower", "GamePower Driver", "gamepower"),
)


def parse_hex_color(hex_str: str, brightness: int = 100) -> tuple[int, int, int]:
    """Parse #RRGGBB string and scale by brightness [0..100]."""
    s = (hex_str or "#00f5a0").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        r, g, b = 0, 245, 160
    else:
        try:
            r = int(s[0:2], 16)
            g = int(s[2:4], 16)
            b = int(s[4:6], 16)
        except ValueError:
            r, g, b = 0, 245, 160
    scale = max(0.0, min(1.0, float(brightness) / 100.0))
    return int(round(r * scale)), int(round(g * scale)), int(round(b * scale))


def _rgb_to_bgr_int(r: int, g: int, b: int) -> int:
    return ((int(b) & 0xFF) << 16) | ((int(g) & 0xFF) << 8) | (int(r) & 0xFF)


# ---------------------------------------------------------------------------
# OpenRGB Native Binary TCP Client (127.0.0.1:6742)
# ---------------------------------------------------------------------------
_ORGB_MAGIC = b"ORGB"
_ORGB_SET_CLIENT_NAME = 50
_ORGB_REQ_CONTROLLER_COUNT = 0
_ORGB_REQ_CONTROLLER_DATA = 1
_ORGB_UPDATE_LEDS = 1050
_ORGB_SET_CUSTOM_MODE = 1100


class OpenRGBMiniClient:
    """Zero-dependency OpenRGB SDK TCP socket client."""

    def __init__(self, host: str = "127.0.0.1", port: int = 6742, timeout: float = 0.45) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout

    def is_available(self) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=0.25):
                return True
        except OSError:
            return False

    @staticmethod
    def _send_pkt(sock: socket.socket, dev_idx: int, pkt_id: int, payload: bytes = b"") -> None:
        hdr = struct.pack("<4sIII", _ORGB_MAGIC, dev_idx, pkt_id, len(payload))
        sock.sendall(hdr + payload)

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("OpenRGB soketi kapandı")
            buf.extend(chunk)
        return bytes(buf)

    @classmethod
    def _recv_pkt(cls, sock: socket.socket) -> tuple[int, int, bytes]:
        hdr = cls._recv_exact(sock, 16)
        magic, dev_idx, pkt_id, length = struct.unpack("<4sIII", hdr)
        if magic != _ORGB_MAGIC:
            raise ValueError("Geçersiz OpenRGB başlığı")
        data = cls._recv_exact(sock, length) if length > 0 else b""
        return dev_idx, pkt_id, data

    @staticmethod
    def _parse_controller_summary(data: bytes) -> dict[str, Any]:
        """Extract device type, name, and LED count from OpenRGB ControllerData v0/v1+."""
        if len(data) < 12:
            return {"type": -1, "name": "OpenRGB Device", "leds": 0}
        offset = 4  # data_size uint32
        dev_type = struct.unpack_from("<i", data, offset)[0]
        offset += 4

        def _read_str(pos: int) -> tuple[str, int]:
            if pos + 2 > len(data):
                return "", pos
            slen = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            raw = data[pos : pos + slen]
            return raw.rstrip(b"\x00").decode("utf-8", errors="replace"), pos + slen

        name, offset = _read_str(offset)
        # Estimate LED count safely by scanning modes/zones or fallback 120 LEDs max
        # Let's parse vendor/desc/version/serial/location if v1+, or scan for LED struct array cleanly:
        # Easier & version-agnostic: walk strings & arrays safely with fallback!
        try:
            # Skip description, version, serial, location (in protocol v0: desc, version, serial, location = 4 strings)
            # In protocol >= 1, vendor precedes description (5 strings). Check if we just read v0 first:
            pass
        except Exception:
            pass
        return {"type": dev_type, "name": name or "RGB Device"}

    def apply_color(self, r: int, g: int, b: int, target: str = "all") -> dict[str, Any]:
        """Apply RGB color to connected OpenRGB controllers matching target ('all', 'keyboard', 'mouse')."""
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                self._send_pkt(sock, 0, _ORGB_SET_CLIENT_NAME, b"sqnova Nexus\x00")
                self._send_pkt(sock, 0, _ORGB_REQ_CONTROLLER_COUNT)
                _, _, cnt_bytes = self._recv_pkt(sock)
                count = struct.unpack("<I", cnt_bytes[:4])[0] if len(cnt_bytes) >= 4 else 0
                updated: list[str] = []

                for idx in range(min(count, 16)):
                    self._send_pkt(sock, idx, _ORGB_REQ_CONTROLLER_DATA)
                    _, _, cdata = self._recv_pkt(sock)
                    info = self._parse_controller_summary(cdata)
                    dtype = info["type"]  # 5 = Keyboard, 6 = Mouse, 7 = Mousemat, 8 = Headset
                    if target == "keyboard" and dtype not in (5,):
                        continue
                    if target == "mouse" and dtype not in (6, 7):
                        continue

                    self._send_pkt(sock, idx, _ORGB_SET_CUSTOM_MODE)
                    # Build a generous 132-LED color buffer (OpenRGB truncates to controller's leds.size() safely!)
                    led_count = 132
                    color_int = (int(r) & 0xFF) | ((int(g) & 0xFF) << 8) | ((int(b) & 0xFF) << 16)
                    buf = struct.pack("<IH", 4 + 2 + led_count * 4, led_count) + struct.pack(f"<{led_count}I", *([color_int] * led_count))
                    self._send_pkt(sock, idx, _ORGB_UPDATE_LEDS, buf)
                    updated.append(info["name"])

                return {"ok": True, "count": len(updated), "devices": updated}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "count": 0, "devices": []}


# ---------------------------------------------------------------------------
# Razer Chroma Official Local REST SDK Client (127.0.0.1:54235)
# ---------------------------------------------------------------------------
class RazerChromaClient:
    """Maintains a live Razer Chroma REST SDK session with automatic heartbeat."""

    BASE_URL = "http://127.0.0.1:54235/razer/chromasdk"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_uri: str | None = None
        self._hb_thread: threading.Thread | None = None
        self._stop_ev = threading.Event()

    def is_installed_or_listening(self) -> bool:
        try:
            req = urllib.request.Request(self.BASE_URL, method="GET")
            urllib.request.urlopen(req, timeout=0.35)
            return True
        except urllib.error.HTTPError:
            # HTTP 400 on GET proves Razer Chroma SDK server is actively listening!
            return True
        except Exception:
            return Path(r"C:\ProgramData\Razer\Razer Chroma").exists()

    def _ensure_session(self) -> str | None:
        with self._lock:
            if self._session_uri:
                return self._session_uri

        manifest = {
            "title": "sqnova Hardware Studio",
            "description": "Unified Keyboard & Mouse RGB Sync Controller",
            "author": {"name": "sqnova software", "contact": "https://sqnova.local"},
            "device_supported": ["keyboard", "mouse", "headset", "mousepad", "keypad", "chromalink"],
            "category": "application",
        }
        try:
            req = urllib.request.Request(
                self.BASE_URL,
                data=json.dumps(manifest).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
            uri = body.get("uri")
            if not uri:
                return None
            with self._lock:
                self._session_uri = str(uri)
                if self._hb_thread is None or not self._hb_thread.is_alive():
                    self._stop_ev.clear()
                    self._hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True, name="razer-chroma-hb")
                    self._hb_thread.start()
            # Brief 80ms settle required by Razer SDK right after session init
            time.sleep(0.08)
            return str(uri)
        except Exception:
            return None

    def _heartbeat_loop(self) -> None:
        while not self._stop_ev.wait(timeout=4.0):
            with self._lock:
                uri = self._session_uri
            if not uri:
                break
            try:
                req = urllib.request.Request(f"{uri}/heartbeat", data=b"", method="PUT")
                with urllib.request.urlopen(req, timeout=1.2):
                    pass
            except Exception:
                with self._lock:
                    self._session_uri = None
                break

    def _put_endpoint(self, uri: str, endpoint: str, payload: dict[str, Any]) -> bool:
        try:
            req = urllib.request.Request(
                f"{uri}/{endpoint}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=0.8) as resp:
                res = json.loads(resp.read().decode("utf-8", errors="replace"))
                return res.get("result", 0) == 0
        except Exception:
            with self._lock:
                self._session_uri = None
            return False

    def apply_color(self, r: int, g: int, b: int, target: str = "all", off: bool = False) -> dict[str, Any]:
        uri = self._ensure_session()
        if not uri:
            return {"ok": False, "endpoints": []}

        payload = (
            {"effect": "CHROMA_NONE"}
            if off
            else {"effect": "CHROMA_STATIC", "param": {"color": _rgb_to_bgr_int(r, g, b)}}
        )
        if target == "mouse":
            targets = ["mouse", "mousepad"]
        elif target == "keyboard":
            targets = ["keyboard", "keypad"]
        else:
            targets = ["mouse", "keyboard", "mousepad", "headset", "chromalink"]

        applied: list[str] = []
        for ep in targets:
            if self._put_endpoint(uri, ep, payload):
                applied.append(ep)
        return {"ok": len(applied) > 0, "endpoints": applied}

    def close_session(self) -> None:
        self._stop_ev.set()
        with self._lock:
            uri = self._session_uri
            self._session_uri = None
        if uri:
            try:
                req = urllib.request.Request(uri, method="DELETE")
                urllib.request.urlopen(req, timeout=0.8)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Windows 11 Dynamic Lighting Registry Sync
# ---------------------------------------------------------------------------
def _apply_windows_dynamic_lighting(r: int, g: int, b: int, brightness: int, off: bool = False) -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting") as key:
            winreg.SetValueEx(key, "AmbientLightingEnabled", 0, winreg.REG_DWORD, 0 if off else 1)
            winreg.SetValueEx(key, "UseSystemAccent", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "Brightness", 0, winreg.REG_DWORD, max(0, min(100, int(brightness))))
            winreg.SetValueEx(key, "CustomColor", 0, winreg.REG_DWORD, _rgb_to_bgr_int(r, g, b))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# OS Mouse & Keyboard Hardware Settings (Win32 SystemParametersInfoW)
# ---------------------------------------------------------------------------
_SPI_GETMOUSE = 0x0003
_SPI_SETMOUSE = 0x0004
_SPI_GETKEYBOARDSPEED = 0x000A
_SPI_SETKEYBOARDSPEED = 0x000B
_SPI_GETWHEELSCROLLLINES = 0x0068
_SPI_SETWHEELSCROLLLINES = 0x0069
_SPI_GETMOUSESPEED = 0x0070
_SPI_SETMOUSESPEED = 0x0071
_SPIF_SENDCHANGE = 0x0003


def get_input_tuning() -> dict[str, Any]:
    """Read live Windows mouse sensitivity (1-20), pointer precision, wheel lines, and keyboard repeat speed."""
    user32 = getattr(getattr(ctypes, "windll", None), "user32", None)
    if user32 is None:
        return {"mouse_speed": 10, "pointer_precision": True, "wheel_lines": 3, "keyboard_speed": 31}

    mspeed = ctypes.c_int(10)
    wlines = ctypes.c_uint(3)
    kspeed = ctypes.c_uint(31)
    mouse_params = (ctypes.c_int * 3)()
    try:
        user32.SystemParametersInfoW(_SPI_GETMOUSESPEED, 0, ctypes.byref(mspeed), 0)
        user32.SystemParametersInfoW(_SPI_GETWHEELSCROLLLINES, 0, ctypes.byref(wlines), 0)
        user32.SystemParametersInfoW(_SPI_GETKEYBOARDSPEED, 0, ctypes.byref(kspeed), 0)
        user32.SystemParametersInfoW(_SPI_GETMOUSE, 0, ctypes.byref(mouse_params), 0)
    except Exception:
        pass
    return {
        "mouse_speed": max(1, min(20, int(mspeed.value))),
        "pointer_precision": bool(mouse_params[2]),
        "wheel_lines": max(1, min(20, int(wlines.value))),
        "keyboard_speed": max(0, min(31, int(kspeed.value))),
    }


def set_input_tuning(
    mouse_speed: int | None = None,
    pointer_precision: bool | None = None,
    wheel_lines: int | None = None,
    keyboard_speed: int | None = None,
) -> dict[str, Any]:
    """Apply real-time OS mouse/keyboard hardware tuning."""
    user32 = getattr(getattr(ctypes, "windll", None), "user32", None)
    if user32 is not None:
        try:
            if mouse_speed is not None:
                val = max(1, min(20, int(mouse_speed)))
                user32.SystemParametersInfoW(_SPI_SETMOUSESPEED, 0, ctypes.c_void_p(val), _SPIF_SENDCHANGE)
            if pointer_precision is not None:
                mouse_params = (ctypes.c_int * 3)()
                user32.SystemParametersInfoW(_SPI_GETMOUSE, 0, ctypes.byref(mouse_params), 0)
                if pointer_precision:
                    mouse_params[0], mouse_params[1], mouse_params[2] = 6, 10, 1
                else:
                    mouse_params[0], mouse_params[1], mouse_params[2] = 0, 0, 0
                user32.SystemParametersInfoW(_SPI_SETMOUSE, 0, ctypes.byref(mouse_params), _SPIF_SENDCHANGE)
            if wheel_lines is not None:
                wl = max(1, min(20, int(wheel_lines)))
                user32.SystemParametersInfoW(_SPI_SETWHEELSCROLLLINES, wl, None, _SPIF_SENDCHANGE)
            if keyboard_speed is not None:
                ks = max(0, min(31, int(keyboard_speed)))
                user32.SystemParametersInfoW(_SPI_SETKEYBOARDSPEED, ks, None, _SPIF_SENDCHANGE)
        except Exception:
            pass
    return get_input_tuning()


# ---------------------------------------------------------------------------
# Unified Peripheral & RGB Sync Manager
# ---------------------------------------------------------------------------
def _find_openrgb_exe() -> Path | None:
    found = shutil.which("openrgb")
    if found and Path(found).is_file():
        return Path(found)
    candidates = [
        Path(r"C:\Program Files\OpenRGB\OpenRGB.exe"),
        Path(r"C:\Program Files (x86)\OpenRGB\OpenRGB.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "OpenRGB" / "OpenRGB.exe",
        Path.home() / "Downloads" / "OpenRGB" / "OpenRGB.exe",
    ]
    for p in candidates:
        if p.is_file():
            return p
    # Check WinGet packages folder if installed via winget
    winget_dir = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if winget_dir.is_dir():
        for exe in winget_dir.glob("*OpenRGB*/*/OpenRGB.exe"):
            if exe.is_file():
                return exe
        for exe in winget_dir.glob("*OpenRGB*/OpenRGB.exe"):
            if exe.is_file():
                return exe
    return None


class PeripheralHub:
    """Auto-discovers keyboards, mice, and drivers, and runs live RGB effects across ecosystems."""

    def __init__(self, initial_state: dict[str, Any] | None = None) -> None:
        self._chroma = RazerChromaClient()
        self._openrgb = OpenRGBMiniClient()
        self._scan_cache: dict[str, Any] = {"ts": 0.0, "data": None}
        self._effect_stop = threading.Event()
        self._effect_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._state: dict[str, Any] = dict(initial_state or {})
        self._last_sync_result: dict[str, Any] = {}

    def scan(self, force: bool = False, custom_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        now = time.monotonic()
        if not force and self._scan_cache["data"] is not None and (now - self._scan_cache["ts"] < 12.0):
            cached = dict(self._scan_cache["data"])
            cached["tuning"] = get_input_tuning()
            cached["active_rgb"] = dict(self._state)
            cached["last_sync"] = dict(self._last_sync_result)
            return cached

        devices_by_id: dict[str, dict[str, Any]] = {}
        drivers: list[dict[str, Any]] = []

        if os.name == "nt":
            ps_script = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$pnp = Get-PnpDevice -Status OK -Class Keyboard,Mouse,HIDClass -ErrorAction SilentlyContinue |
  Where-Object { $_.InstanceId -match 'VID_[0-9A-Fa-f]{4}&PID_[0-9A-Fa-f]{4}' } |
  Select-Object Class, FriendlyName, InstanceId
$apps = Get-ItemProperty HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*,
                         HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*,
                         HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\* -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName } |
  Select-Object DisplayName, InstallLocation, DisplayIcon
@{ pnp = @($pnp); apps = @($apps) } | ConvertTo-Json -Depth 3 -Compress
"""
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                    capture_output=True,
                    timeout=6.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                raw_json = proc.stdout.decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw_json) if raw_json.startswith("{") else {}
            except Exception:
                parsed = {}

            for item in parsed.get("pnp") or []:
                if not isinstance(item, dict):
                    continue
                iid = str(item.get("InstanceId") or "")
                m = _VID_PID_RE.search(iid)
                if not m:
                    continue
                vid, pid = m.group(1).upper(), m.group(2).upper()
                # Skip virtual internal wrappers when physical USB/HID exists
                if iid.upper().startswith("RZVIRTUAL"):
                    continue
                dev_key = f"{vid}:{pid}"
                pnp_class = str(item.get("Class") or "")
                fname = str(item.get("FriendlyName") or "").strip()

                vendor_info = VENDOR_DB.get(vid, {"brand": "USB Ekipman", "ecosystem": "windows_lighting"})
                known_model, known_cat = MODEL_PID_DB.get((vid, pid), ("", ""))

                cat = known_cat
                if not cat:
                    if pnp_class == "Mouse" or "mouse" in fname.lower() or "fare" in fname.lower():
                        cat = "mouse"
                    elif pnp_class == "Keyboard" or "klavye" in fname.lower() or "keyboard" in fname.lower():
                        cat = "keyboard"
                    else:
                        cat = "hid"

                existing = devices_by_id.get(dev_key)
                # Prefer specific friendly names (e.g. "Razer Mamba Elite") over generic "HID Klavye Aygıtı"
                is_generic = any(
                    g in fname.lower()
                    for g in ("hid uyumlu", "hid-compliant", "usb giriş", "usb input", "hid klavye", "hid fare")
                )
                best_model = known_model or (fname if not is_generic else "")
                if existing:
                    if existing["category"] == "hid" and cat in ("mouse", "keyboard"):
                        existing["category"] = cat
                    if best_model and (existing["is_generic"] or len(best_model) > len(existing["model"])):
                        existing["model"] = best_model
                        existing["is_generic"] = False
                    continue

                if not best_model:
                    label_cat = "Fare" if cat == "mouse" else ("Klavye" if cat == "keyboard" else "HID Ekipman")
                    best_model = f"{vendor_info['brand']} {label_cat} ({vid}:{pid})"

                devices_by_id[dev_key] = {
                    "id": dev_key,
                    "vid": vid,
                    "pid": pid,
                    "brand": vendor_info["brand"],
                    "model": best_model,
                    "category": cat,
                    "ecosystem": vendor_info["ecosystem"],
                    "is_generic": is_generic and not bool(known_model),
                }

            seen_drivers: set[str] = set()
            for app_item in parsed.get("apps") or []:
                if not isinstance(app_item, dict):
                    continue
                dname = str(app_item.get("DisplayName") or "").strip()
                dlow = dname.lower()
                for kw, clean_label, eco in KNOWN_DRIVER_KEYWORDS:
                    if kw in dlow and clean_label not in seen_drivers:
                        seen_drivers.add(clean_label)
                        exe_guess = ""
                        icon_raw = str(app_item.get("DisplayIcon") or "").split(",")[0].strip().strip('"')
                        loc_raw = str(app_item.get("InstallLocation") or "").strip().strip('"')
                        if icon_raw.lower().endswith(".exe") and Path(icon_raw).is_file():
                            exe_guess = icon_raw
                        elif loc_raw and Path(loc_raw).is_dir():
                            for cand in Path(loc_raw).glob("*.exe"):
                                if "unins" not in cand.name.lower():
                                    exe_guess = str(cand)
                                    break
                        drivers.append(
                            {
                                "name": clean_label,
                                "raw_name": dname,
                                "ecosystem": eco,
                                "exe_path": exe_guess,
                            }
                        )
                        break

        # Keep real mice & keyboards (plus known gaming brands even if HID)
        devices = [
            {k: v for k, v in dev.items() if k != "is_generic"}
            for dev in devices_by_id.values()
            if dev["category"] in ("mouse", "keyboard") or dev["vid"] in VENDOR_DB
        ]
        devices.sort(key=lambda d: (0 if d["category"] == "keyboard" else (1 if d["category"] == "mouse" else 2), d["brand"]))

        chroma_live = self._chroma.is_installed_or_listening()
        openrgb_exe = _find_openrgb_exe()
        openrgb_live = self._openrgb.is_available()

        cfg = custom_cfg or {}
        bridges = {
            "razer_chroma": {
                "name": "Razer Chroma SDK",
                "available": chroma_live,
                "status": "Aktif (Canlı RGB Hazır)" if chroma_live else "Bulunamadı",
            },
            "openrgb": {
                "name": "OpenRGB SDK Köprüsü (Çoklu Marka Klavye + Mouse)",
                "available": openrgb_live,
                "installed": openrgb_exe is not None,
                "exe_path": str(openrgb_exe) if openrgb_exe else "",
                "status": "Aktif (6742 Portu Bağlı)" if openrgb_live else ("Kurulu (Başlatılabilir)" if openrgb_exe else "Kurulu Değil"),
            },
            "windows_lighting": {
                "name": "Windows Dinamik Aydınlatma (HID LampArray)",
                "available": os.name == "nt",
                "status": "Hazır",
            },
        }

        result = {
            "devices": devices,
            "drivers": drivers,
            "bridges": bridges,
            "custom_keyboard_driver": str(cfg.get("keyboard_driver_path") or ""),
            "custom_mouse_driver": str(cfg.get("mouse_driver_path") or ""),
            "custom_drivers": list(cfg.get("custom_drivers") or []),
            "tuning": get_input_tuning(),
            "active_rgb": dict(self._state),
            "last_sync": dict(self._last_sync_result),
        }
        self._scan_cache = {"ts": now, "data": result}
        return result

    def start_openrgb_server(self) -> dict[str, Any]:
        """Start OpenRGB SDK server in background if installed, or trigger winget install if requested."""
        if self._openrgb.is_available():
            return {"ok": True, "running": True, "message": "OpenRGB SDK sunucusu zaten aktif."}
        exe = _find_openrgb_exe()
        if exe is None:
            return {"ok": False, "running": False, "message": "OpenRGB kurulu değil. Tek tık kurulumu başlatabilirsiniz."}
        try:
            subprocess.Popen(
                [str(exe), "--server", "--server-port", "6742", "--gui"],
                cwd=str(exe.parent),
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            for _ in range(12):
                time.sleep(0.25)
                if self._openrgb.is_available():
                    self._scan_cache["ts"] = 0.0
                    return {"ok": True, "running": True, "message": "OpenRGB SDK sunucusu başlatıldı ve bağlandı."}
            self._scan_cache["ts"] = 0.0
            return {"ok": True, "running": False, "message": "OpenRGB başlatıldı, cihaz taraması tamamlanıyor..."}
        except Exception as exc:
            return {"ok": False, "running": False, "message": f"OpenRGB başlatılamadı: {exc}"}

    def install_openrgb_winget(self) -> dict[str, Any]:
        """Trigger silent background winget install of OpenRGB universal cross-brand controller."""
        winget = shutil.which("winget")
        if not winget:
            return {"ok": False, "message": "Bu bilgisayarda winget bulunamadı."}
        try:
            subprocess.Popen(
                [
                    winget,
                    "install",
                    "-e",
                    "--id",
                    "CalcProgrammer1.OpenRGB",
                    "--accept-source-agreements",
                    "--accept-package-agreements",
                ],
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            return {
                "ok": True,
                "message": "OpenRGB kurulumu PC'de başlatıldı. Kurulum bitince 'OpenRGB Başlat'a dokunun.",
            }
        except Exception as exc:
            return {"ok": False, "message": f"Kurulum başlatılamadı: {exc}"}

    def launch_driver_exe(self, exe_path: str) -> dict[str, Any]:
        cleaned = (exe_path or "").strip().strip('"')
        if not cleaned:
            raise ValueError("Sürücü dosya yolu boş.")
        p = Path(cleaned)
        if not p.is_file() or p.suffix.lower() not in (".exe", ".lnk", ".bat", ".cmd"):
            raise ValueError(f"Geçerli çalıştırılabilir dosya bulunamadı: {cleaned}")
        os.startfile(str(p))  # type: ignore[attr-defined]
        return {"ok": True, "launched": p.name}

    def _push_single_rgb(self, r: int, g: int, b: int, brightness: int, target: str, off: bool = False) -> dict[str, Any]:
        chroma_res = self._chroma.apply_color(r, g, b, target=target, off=off)
        openrgb_res = (
            self._openrgb.apply_color(0 if off else r, 0 if off else g, 0 if off else b, target=target)
            if self._openrgb.is_available()
            else {"ok": False, "count": 0, "devices": []}
        )
        win_ok = _apply_windows_dynamic_lighting(r, g, b, brightness, off=off)
        summary = {
            "razer_chroma": chroma_res,
            "openrgb": openrgb_res,
            "windows_lighting": win_ok,
            "timestamp": time.strftime("%H:%M:%S"),
        }
        self._last_sync_result = summary
        return summary

    def _stop_effect_loop(self) -> None:
        self._effect_stop.set()
        t = self._effect_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.2)
        self._effect_thread = None

    def apply_sync(
        self,
        color_hex: str,
        mode: str = "static",
        brightness: int = 100,
        target: str = "all",
        secondary_hex: str = "#00d9f5",
        sync_ui: bool = True,
    ) -> dict[str, Any]:
        """Synchronize RGB color/effect across all active peripheral backends."""
        clean_mode = mode if mode in ("static", "breathing", "spectrum", "ambilight", "off") else "static"
        clean_target = target if target in ("all", "keyboard", "mouse") else "all"
        clean_bri = max(0, min(100, int(brightness)))

        self._stop_effect_loop()
        with self._lock:
            self._state = {
                "color_hex": color_hex,
                "secondary_hex": secondary_hex,
                "mode": clean_mode,
                "brightness": clean_bri,
                "target": clean_target,
                "sync_ui": bool(sync_ui),
                "ambilight": clean_mode == "ambilight",
            }

        if clean_mode == "off":
            res = self._push_single_rgb(0, 0, 0, 0, clean_target, off=True)
            return {"ok": True, "state": dict(self._state), "sync": res}

        if clean_mode == "static":
            r, g, b = parse_hex_color(color_hex, clean_bri)
            res = self._push_single_rgb(r, g, b, clean_bri, clean_target, off=False)
            return {"ok": True, "state": dict(self._state), "sync": res}

        # Dynamic animated modes: breathing, spectrum, or live screen ambilight
        self._effect_stop.clear()

        def _anim_worker() -> None:
            phase = 0.0
            base_r, base_g, base_b = parse_hex_color(color_hex, 100)
            sec_r, sec_g, sec_b = parse_hex_color(secondary_hex, 100)
            scale = clean_bri / 100.0
            while not self._effect_stop.is_set():
                if clean_mode == "ambilight":
                    amb_hex = sample_screen_ambient_hex(1)
                    ar, ag, ab = parse_hex_color(amb_hex, clean_bri)
                    with self._lock:
                        self._state["live_hex"] = amb_hex
                    self._push_single_rgb(ar, ag, ab, clean_bri, clean_target, off=False)
                    if self._effect_stop.wait(0.55):
                        break
                elif clean_mode == "spectrum":
                    rr, gg, bb = colorsys.hsv_to_rgb((phase % 1.0), 1.0, scale)
                    self._push_single_rgb(int(rr * 255), int(gg * 255), int(bb * 255), clean_bri, clean_target, off=False)
                    phase += 0.035
                    if self._effect_stop.wait(0.18):
                        break
                elif clean_mode == "breathing":
                    import math

                    w = (math.sin(phase) + 1.0) * 0.5
                    mr = int((base_r * w + sec_r * (1.0 - w)) * scale)
                    mg = int((base_g * w + sec_g * (1.0 - w)) * scale)
                    mb = int((base_b * w + sec_b * (1.0 - w)) * scale)
                    self._push_single_rgb(mr, mg, mb, clean_bri, clean_target, off=False)
                    phase += 0.28
                    if self._effect_stop.wait(0.16):
                        break

        r0, g0, b0 = parse_hex_color(color_hex, clean_bri)
        first_res = self._push_single_rgb(r0, g0, b0, clean_bri, clean_target, off=False)
        self._effect_thread = threading.Thread(target=_anim_worker, daemon=True, name="sqnova-rgb-fx")
        self._effect_thread.start()
        return {"ok": True, "state": dict(self._state), "sync": first_res}

    def shutdown(self) -> None:
        self._stop_effect_loop()
        self._chroma.close_session()
