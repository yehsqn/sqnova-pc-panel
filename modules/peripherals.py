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
    "0DB0": {"brand": "MSI", "ecosystem": "direct_hid"},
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
    ("1532", "00A3"): ("Razer Cobra", "mouse"),
    ("1532", "00AA"): ("Razer Basilisk V3 Pro", "mouse"),
    ("1532", "00AB"): ("Razer Basilisk V3 Pro (Kablosuz)", "mouse"),
    ("1532", "00AF"): ("Razer Cobra Pro (Kablolu)", "mouse"),
    ("1532", "00B0"): ("Razer Cobra Pro (Kablosuz)", "mouse"),
    ("1532", "00B6"): ("Razer DeathAdder V3 Pro", "mouse"),
    ("1532", "00B7"): ("Razer DeathAdder V3 Pro (Kablosuz)", "mouse"),
    ("1532", "0226"): ("Razer Huntsman Elite", "keyboard"),
    ("1532", "024E"): ("Razer BlackWidow V3", "keyboard"),
    ("1532", "0258"): ("Razer Ornata V2", "keyboard"),
    ("0C45", "8003"): ("GamePower Sense TKL", "keyboard"),
    ("0DB0", "0076"): ("MSI Mystic Light (Anakart & Kasa Fanları)", "motherboard"),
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
    ("msi center", "MSI Center (Mystic Light)", "msi"),
    ("mystic light", "MSI Mystic Light", "msi"),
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
_ORGB_RESIZE_ZONE = 1000
_ORGB_UPDATE_LEDS = 1050
_ORGB_SET_CUSTOM_MODE = 1100
_ORGB_UPDATE_MODE = 1101


class OpenRGBMiniClient:
    """Zero-dependency OpenRGB SDK TCP socket client."""

    def __init__(self, host: str = "127.0.0.1", port: int = 6742, timeout: float = 2.0) -> None:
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
    def _parse_controller_details(data: bytes) -> dict[str, Any]:
        """Extract device type, name, LED count, VID:PID, modes, and zones from OpenRGB ControllerData (protocol v0).

        This client never negotiates a protocol version, so the server always
        answers in the v0 layout. The LED count matters: OpenRGB silently drops
        an UPDATE_LEDS packet whose colour count exceeds the controller's LEDs.
        """
        if len(data) < 12:
            return {
                "type": -1,
                "name": "OpenRGB Device",
                "leds": 0,
                "vid_pid": "",
                "active_mode": -1,
                "is_direct_active": False,
                "modes": [],
                "zones": [],
            }
        pos = 4  # data_size uint32
        dev_type = struct.unpack_from("<i", data, pos)[0]
        pos += 4

        def _u16() -> int:
            nonlocal pos
            val = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            return val

        def _str() -> str:
            nonlocal pos
            slen = _u16()
            raw = data[pos : pos + slen]
            pos += slen
            return raw.rstrip(b"\x00").decode("utf-8", errors="replace")

        name = _str()
        leds = 0
        location = ""
        active_mode = -1
        is_direct_active = False
        modes: list[dict[str, Any]] = []
        zones: list[dict[str, Any]] = []
        try:
            _str()  # description
            _str()  # version
            _str()  # serial
            location = _str()  # e.g. "HID: \?\hid#vid_1532&pid_006c&mi_00#..."
            num_modes = _u16()
            active_mode = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            for mi in range(num_modes):
                mode_start = pos
                mname = _str()  # mode name
                # value, flags, speed min/max, colors min/max, speed, direction, color_mode
                vals = struct.unpack_from("<9I", data, pos)
                pos += 4 * 9
                n_colors = _u16()  # (read first: `pos += _u16()` would use the stale pos)
                pos += 4 * n_colors
                modes.append(
                    {
                        "idx": mi,
                        "name": mname.strip().lower(),
                        "color_mode": int(vals[8]),
                        "raw": data[mode_start:pos],
                    }
                )
            if 0 <= active_mode < len(modes):
                am = modes[active_mode]
                is_direct_active = (am["color_mode"] == 1) or (am["name"] in ("direct", "custom"))
            num_zones = _u16()
            for zi in range(num_zones):
                zname = _str()  # zone name
                ztype, zmin, zmax, zcount = struct.unpack_from("<4I", data, pos)
                pos += 4 * 4
                matrix_len = _u16()  # byte length incl. height/width
                pos += matrix_len
                zones.append(
                    {
                        "idx": zi,
                        "name": zname,
                        "type": int(ztype),
                        "min": int(zmin),
                        "max": int(zmax),
                        "count": int(zcount),
                    }
                )
            leds = _u16()
            if pos > len(data):
                raise ValueError("truncated")
        except Exception:
            # Fallback: the colour array is the last field, preceded by its u16 count.
            leds = 0
            for n in range(min(4096, len(data) // 4), 0, -1):
                start = len(data) - 4 * n - 2
                if start >= 0 and struct.unpack_from("<H", data, start)[0] == n:
                    leds = n
                    break
        m = _VID_PID_RE.search(location.upper())
        vid_pid = f"{m.group(1)}:{m.group(2)}" if m else ""
        return {
            "type": dev_type,
            "name": name or "RGB Device",
            "leds": leds,
            "vid_pid": vid_pid,
            "active_mode": active_mode,
            "is_direct_active": is_direct_active,
            "modes": modes,
            "zones": zones,
        }

    @classmethod
    def _parse_controller_summary(cls, data: bytes) -> dict[str, Any]:
        """Extract device type, name, LED count and VID:PID from OpenRGB ControllerData."""
        details = cls._parse_controller_details(data)
        return {
            "type": details["type"],
            "name": details["name"],
            "leds": details["leds"],
            "vid_pid": details["vid_pid"],
        }

    def list_controllers(self) -> list[dict[str, Any]]:
        """Return a summary of every controller OpenRGB currently detects (empty if not running)."""
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                self._send_pkt(sock, 0, _ORGB_SET_CLIENT_NAME, b"sqnova Nexus\x00")
                self._send_pkt(sock, 0, _ORGB_REQ_CONTROLLER_COUNT)
                _, _, cnt_bytes = self._recv_pkt(sock)
                count = struct.unpack("<I", cnt_bytes[:4])[0] if len(cnt_bytes) >= 4 else 0
                out = []
                for idx in range(min(count, 32)):
                    self._send_pkt(sock, idx, _ORGB_REQ_CONTROLLER_DATA)
                    _, _, cdata = self._recv_pkt(sock)
                    out.append(self._parse_controller_summary(cdata))
                return out
        except Exception:
            return []

    def apply_color(
        self,
        r: int,
        g: int,
        b: int,
        target: str = "all",
        skip_vid_pids: set[str] | None = None,
        skip_vids: set[str] | None = None,
        prefer_persistent_mode: bool = False,
    ) -> dict[str, Any]:
        """Apply RGB color to connected OpenRGB controllers matching target ('all', 'keyboard', 'mouse')."""
        skip_vp = {v.upper() for v in (skip_vid_pids or ())}
        skip_v = {v.upper() for v in (skip_vids or ())}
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
                    info = self._parse_controller_details(cdata)
                    vid_pid = str(info.get("vid_pid") or "").upper()
                    if vid_pid:
                        if vid_pid in skip_vp:
                            continue
                        if vid_pid.split(":")[0] in skip_v:
                            continue
                    dtype = info["type"]  # 5 = Keyboard, 6 = Mouse, 7 = Mousemat, 8 = Headset
                    if target == "keyboard" and dtype not in (5, 18):
                        continue
                    if target == "mouse" and dtype not in (6, 7):
                        continue
                    if target == "case" and dtype not in (0, 1, 2, 3, 4, 15):
                        continue

                    led_count = int(info.get("leds") or 0)
                    if led_count <= 0:
                        resizable = [
                            z
                            for z in (info.get("zones") or [])
                            if int(z.get("count") or 0) == 0 and int(z.get("max") or 0) > 0
                        ]
                        if resizable:
                            for z in resizable:
                                new_sz = min(60, int(z["max"]))
                                self._send_pkt(sock, idx, _ORGB_RESIZE_ZONE, struct.pack("<ii", int(z["idx"]), new_sz))
                            self._send_pkt(sock, idx, _ORGB_REQ_CONTROLLER_DATA)
                            _, _, cdata = self._recv_pkt(sock)
                            info = self._parse_controller_details(cdata)
                            led_count = int(info.get("leds") or 0)
                    if led_count <= 0:
                        continue

                    custom_mode = next(
                        (
                            m
                            for m in (info.get("modes") or [])
                            if m.get("name") == "custom" and int(m.get("color_mode") or 0) == 1
                        ),
                        None,
                    )
                    if prefer_persistent_mode and custom_mode is not None:
                        if info.get("active_mode") != custom_mode["idx"]:
                            mode_raw = custom_mode["raw"]
                            payload = struct.pack("<Ii", len(mode_raw) + 8, int(custom_mode["idx"])) + mode_raw
                            self._send_pkt(sock, idx, _ORGB_UPDATE_MODE, payload)
                    elif not info.get("is_direct_active"):
                        self._send_pkt(sock, idx, _ORGB_SET_CUSTOM_MODE)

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

    # The SDK runs on HTTP.sys bound to the host name "localhost": requests to
    # 127.0.0.1 are rejected with "400 Invalid Hostname", so no session opens.
    BASE_URL = "http://localhost:54235/razer/chromasdk"

    # RZRESULT 126 (ERROR_MOD_NOT_FOUND): Synapse has no device module loaded,
    # either because Synapse isn't running or because it doesn't manage the device.
    RZ_MODULE_NOT_FOUND = 126

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_uri: str | None = None
        self._hb_thread: threading.Thread | None = None
        self._stop_ev = threading.Event()
        self._synapse_launch_ts = 0.0
        self._retry_after = 0.0  # back-off after a failed session so effect loops stay smooth
        self._running_cache = (0.0, False)

    def is_listening(self) -> bool:
        try:
            with urllib.request.urlopen(self.BASE_URL, timeout=0.6) as resp:
                return b"version" in resp.read()
        except Exception:
            return False

    def is_installed_or_listening(self) -> bool:
        return self.is_listening() or Path(r"C:\ProgramData\Razer\Razer Chroma").exists()

    @staticmethod
    def find_synapse_exe() -> Path | None:
        for p in (
            Path(r"C:\Program Files\Razer\RazerAppEngine\RazerAppEngine.exe"),  # Synapse 4
            Path(r"C:\Program Files (x86)\Razer\Synapse3\WPFUI\Framework\Razer Synapse 3 Host\Razer Synapse 3.exe"),
        ):
            if p.is_file():
                return p
        return None

    def synapse_running(self) -> bool:
        ts, val = self._running_cache
        if time.monotonic() - ts < 10.0:
            return val
        val = self._synapse_running_now()
        self._running_cache = (time.monotonic(), val)
        return val

    @staticmethod
    def _synapse_running_now() -> bool:
        if os.name != "nt":
            return False
        try:
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                timeout=4.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.decode("utf-8", errors="replace").lower()
        except Exception:
            return False
        return "razerappengine.exe" in out or "razer synapse 3.exe" in out

    def _launch_synapse_once(self) -> bool:
        """Start Synapse at most once every 2 minutes. Returns True if a launch was triggered."""
        now = time.monotonic()
        if now - self._synapse_launch_ts < 120 or self.synapse_running():
            return False
        exe = self.find_synapse_exe()
        if exe is None:
            return False
        self._synapse_launch_ts = now
        try:
            subprocess.Popen([str(exe)], cwd=str(exe.parent))
            return True
        except Exception:
            return False

    def _ensure_session(self) -> str | None:
        with self._lock:
            if self._session_uri:
                return self._session_uri
        if time.monotonic() < self._retry_after:
            return None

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
                self._retry_after = time.monotonic() + 5.0
                return None
            with self._lock:
                self._session_uri = str(uri)
                if self._hb_thread is None or not self._hb_thread.is_alive():
                    self._stop_ev.clear()
                    self._hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True, name="razer-chroma-hb")
                    self._hb_thread.start()
            # The SDK ignores effects sent right after init; give it time to settle.
            time.sleep(0.6)
            return str(uri)
        except Exception:
            self._retry_after = time.monotonic() + 5.0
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

    def _put_endpoint(self, uri: str, endpoint: str, payload: dict[str, Any]) -> int:
        """PUT an effect; returns the RZRESULT code (0 = success, -1 = transport failure)."""
        try:
            req = urllib.request.Request(
                f"{uri}/{endpoint}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=0.8) as resp:
                res = json.loads(resp.read().decode("utf-8", errors="replace"))
                return int(res.get("result", 0))
        except Exception:
            with self._lock:
                self._session_uri = None
            return -1

    def apply_color(self, r: int, g: int, b: int, target: str = "all", off: bool = False) -> dict[str, Any]:
        uri = self._ensure_session()
        if not uri:
            return {
                "ok": False,
                "endpoints": [],
                "error": "Razer Chroma SDK'ya bağlanılamadı (Razer Chroma / Synapse kurulu ve açık olmalı).",
            }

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
        codes: dict[str, int] = {}
        for ep in targets:
            code = self._put_endpoint(uri, ep, payload)
            codes[ep] = code
            if code == 0:
                applied.append(ep)
        result: dict[str, Any] = {"ok": len(applied) > 0, "endpoints": applied, "codes": codes}
        if not applied and codes and all(c == self.RZ_MODULE_NOT_FOUND for c in codes.values()):
            if self._launch_synapse_once():
                result["error"] = "Razer Synapse kapalıydı, şimdi başlatıldı. Açılınca rengi tekrar uygulayın."
            elif self.synapse_running():
                result["error"] = (
                    "Razer Synapse açık ama cihazı yönetmiyor (Synapse'te cihaz görünmüyor). "
                    "Bu cihaz için OpenRGB kullanın."
                )
            else:
                result["error"] = "Razer Synapse kurulu değil veya başlatılamadı."
        elif not applied:
            result["error"] = f"Razer Chroma rengi uygulamadı (kodlar: {codes})."
        return result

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
# SteelSeries GG / Engine — GameSense local HTTP API (no SDK, no admin)
# ---------------------------------------------------------------------------
class SteelSeriesGameSenseClient:
    """Drives SteelSeries keyboards/mice through the GameSense server that SteelSeries GG runs.

    GG writes its random local port to coreProps.json. We register a tiny "game",
    bind one colour event per device type (colour comes from the event frame),
    then send that event with the RGB we want. GG reverts to its own lighting
    ~15 s after the last event, so a heartbeat keeps a static colour alive.
    """

    GAME = "SQNOVA_PANEL"
    EVENT = "RGB_SYNC"
    FRAME_KEY = "sq-color"

    def __init__(self, core_props: Path | None = None) -> None:
        program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        self._core_props = core_props or program_data / "SteelSeries" / "SteelSeries Engine 3" / "coreProps.json"
        self._bound_target: str | None = None
        self._value = 0
        self._lock = threading.Lock()
        self._hb_thread: threading.Thread | None = None
        self._hb_stop = threading.Event()

    def address(self) -> str | None:
        try:
            data = json.loads(self._core_props.read_text(encoding="utf-8"))
        except Exception:
            return None
        addr = str(data.get("address") or "").strip()
        return addr or None

    def is_installed(self) -> bool:
        return self._core_props.is_file()

    def _post(self, endpoint: str, payload: dict[str, Any], timeout: float = 1.2) -> bool:
        addr = self.address()
        if not addr:
            return False
        req = urllib.request.Request(
            f"http://{addr}/{endpoint}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False

    def is_available(self) -> bool:
        # Registering metadata is idempotent and doubles as a liveness probe.
        return self._post(
            "game_metadata",
            {"game": self.GAME, "game_display_name": "sqnova PC Panel", "developer": "sqnova software"},
            timeout=0.6,
        )

    def _handlers(self, target: str) -> list[dict[str, Any]]:
        def h(device: str, zone: str) -> dict[str, Any]:
            return {"device-type": device, "zone": zone, "mode": "context-color", "context-frame-key": self.FRAME_KEY}

        kb = [h("rgb-per-key-zones", "all")]
        mouse = [h("mouse", "wheel"), h("mouse", "logo")]
        if target == "keyboard":
            return kb
        if target == "mouse":
            return mouse
        return kb + mouse

    def _bind(self, target: str) -> bool:
        if self._bound_target == target:
            return True
        if not self.is_available():
            return False
        ok = self._post(
            "bind_game_event",
            {"game": self.GAME, "event": self.EVENT, "min_value": 0, "max_value": 100,
             "value_optional": True, "handlers": self._handlers(target)},
        )
        if ok:
            self._bound_target = target
        return ok

    def _send(self, r: int, g: int, b: int) -> bool:
        with self._lock:
            # GameSense can skip an event whose value repeats; cycle it so every send applies.
            self._value = self._value % 100 + 1
            value = self._value
        return self._post(
            "game_event",
            {"game": self.GAME, "event": self.EVENT,
             "data": {"value": value, "frame": {self.FRAME_KEY: {"red": int(r), "green": int(g), "blue": int(b)}}}},
            timeout=0.8,
        )

    def _ensure_heartbeat(self) -> None:
        if self._hb_thread is not None and self._hb_thread.is_alive():
            return
        self._hb_stop.clear()

        def loop() -> None:
            while not self._hb_stop.wait(8.0):
                if not self._post("game_heartbeat", {"game": self.GAME}, timeout=0.8):
                    self._bound_target = None
                    break

        self._hb_thread = threading.Thread(target=loop, daemon=True, name="steelseries-hb")
        self._hb_thread.start()

    def apply_color(self, r: int, g: int, b: int, target: str = "all") -> dict[str, Any]:
        if not self.is_installed():
            return {"ok": False, "skipped": True}
        if not self._bind(target):
            return {"ok": False, "error": "SteelSeries GG kurulu ama yanıt vermiyor (GG açık olmalı)."}
        if not self._send(r, g, b):
            self._bound_target = None
            return {"ok": False, "error": "SteelSeries GG rengi kabul etmedi."}
        self._ensure_heartbeat()
        return {"ok": True}

    def close(self) -> None:
        self._hb_stop.set()
        if self._bound_target is not None:
            self._post("stop_game", {"game": self.GAME}, timeout=0.5)
            self._bound_target = None


# ---------------------------------------------------------------------------
# Logitech G HUB — legacy LED SDK DLL that G HUB installs and registers itself
# ---------------------------------------------------------------------------
_LOGI_LED_CLSID = "{a6519e67-7632-4375-afdf-caa889744403}"
_LOGI_DEVICETYPE_ALL = 7  # monochrome | RGB | per-key RGB


def _find_logitech_led_dll() -> Path | None:
    """Locate the LED SDK DLL shipped with G HUB (we never bundle Logitech binaries)."""
    if os.name == "nt":
        try:
            import winreg

            for sub in (rf"SOFTWARE\Classes\CLSID\{_LOGI_LED_CLSID}\ServerBinary",
                        rf"SOFTWARE\Classes\WOW6432Node\CLSID\{_LOGI_LED_CLSID}\ServerBinary"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as key:
                        raw = str(winreg.QueryValueEx(key, "")[0]).strip().strip('"')
                    cand = Path(os.path.expandvars(raw))
                    if cand.is_file() and ("64" in cand.name or struct.calcsize("P") == 4):
                        return cand
                except OSError:
                    continue
        except ImportError:
            pass
    for cand in (Path(r"C:\Program Files\LGHUB\sdk_legacy_led_x64.dll"),
                 Path(r"C:\Program Files\LGHUB\sdks\sdk_legacy_led_x64.dll")):
        if cand.is_file():
            return cand
    return None


class LogitechLedClient:
    """Sets one colour on every Logitech G device through G HUB's LED SDK.

    The SDK has no keyboard/mouse split for whole-device colour, so the target
    filter is ignored here. Colours are given to the SDK as 0-100 percentages.
    """

    def __init__(self, dll_finder=_find_logitech_led_dll) -> None:
        self._dll_finder = dll_finder
        self._dll: Any = None
        self._ready = False
        self._retry_after = 0.0
        self._lock = threading.Lock()

    def is_installed(self) -> bool:
        return self._dll_finder() is not None

    def _init(self) -> bool:
        if self._ready:
            return True
        if time.monotonic() < self._retry_after:
            return False
        path = self._dll_finder()
        if path is None:
            return False
        try:
            if self._dll is None:
                self._dll = ctypes.CDLL(str(path))
                self._dll.LogiLedInit.restype = ctypes.c_bool
                self._dll.LogiLedSetTargetDevice.restype = ctypes.c_bool
                self._dll.LogiLedSetLighting.restype = ctypes.c_bool
            if self._dll.LogiLedInit():
                self._dll.LogiLedSetTargetDevice(_LOGI_DEVICETYPE_ALL)
                self._ready = True
                time.sleep(0.15)  # the SDK drops the first command sent immediately after init
                return True
        except Exception:
            pass
        self._retry_after = time.monotonic() + 5.0
        return False

    def apply_color(self, r: int, g: int, b: int, target: str = "all") -> dict[str, Any]:
        if not self.is_installed():
            return {"ok": False, "skipped": True}
        with self._lock:
            if not self._init():
                return {"ok": False, "error": "Logitech G HUB kurulu ama LED SDK başlatılamadı (G HUB açık olmalı)."}
            pct = [max(0, min(100, int(round(v * 100 / 255)))) for v in (r, g, b)]
            try:
                ok = bool(self._dll.LogiLedSetLighting(*pct))
            except Exception:
                ok = False
            if not ok:
                self._ready = False
                return {"ok": False, "error": "Logitech G HUB rengi kabul etmedi."}
            return {"ok": True}

    def close(self) -> None:
        with self._lock:
            if self._ready and self._dll is not None:
                try:
                    self._dll.LogiLedShutdown()
                except Exception:
                    pass
            self._ready = False


_MSI_LIGHTKEEPER_GUID = "95324862-6f3f-47ab-a988-a97cae784164"
_MSI_LEDKEEPER_CANDIDATES = (
    Path(r"C:\Program Files (x86)\MSI\MSI Center\Mystic Light\LEDKeeper2.exe"),
    Path(r"C:\Program Files\MSI\MSI Center\Mystic Light\LEDKeeper2.exe"),
)


class MsiLightKeeperClient:
    """Drives MSI Mystic Light (RTX GPU + motherboard) via LightKeeperService (localhost:1462 + UDP 14621)."""

    def __init__(self, host: str = "localhost", http_port: int = 1462, udp_port: int = 14621) -> None:
        self.host = host
        self.http_port = http_port
        self.udp_port = udp_port
        self._lock = threading.Lock()
        self._registered = False
        self._retry_after = 0.0
        self._last_sent_rgb: tuple[int, int, int] | None = None
        self._ledkeeper_ts = 0.0
        self._ledkeeper_up = False

    def set_ledkeeper_running(self, running: bool) -> None:
        self._ledkeeper_up = bool(running)
        self._ledkeeper_ts = time.monotonic()

    def is_available(self) -> bool:
        try:
            with socket.create_connection((self.host, self.http_port), timeout=0.15):
                return True
        except OSError:
            return False

    @staticmethod
    def find_ledkeeper_exe() -> Path | None:
        for cand in _MSI_LEDKEEPER_CANDIDATES:
            if cand.is_file():
                return cand
        return None

    @staticmethod
    def is_ledkeeper_running() -> bool:
        if os.name != "nt":
            return False
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq LEDKeeper2.exe", "/NH"],
                capture_output=True,
                timeout=2.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return b"ledkeeper2.exe" in (proc.stdout or b"").lower()
        except Exception:
            return False

    def _ensure_registered(self) -> bool:
        now = time.monotonic()
        if self._registered:
            return True
        if now < self._retry_after:
            return False
        if not self.is_available():
            self._retry_after = now + 5.0
            return False
        try:
            payload = json.dumps({"guid": _MSI_LIGHTKEEPER_GUID}).encode("utf-8")
            req = urllib.request.Request(
                f"http://{self.host}:{self.http_port}/sdk/user",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=0.8) as resp:
                if 200 <= resp.status < 300:
                    self._registered = True
                    return True
        except Exception:
            pass
        self._retry_after = now + 5.0
        return False

    def apply_color(self, r: int, g: int, b: int, target: str = "all", off: bool = False) -> dict[str, Any]:
        if target not in ("all", "case"):
            return {"ok": False, "skipped": True}
        with self._lock:
            now = time.monotonic()
            if now - self._ledkeeper_ts > 4.0:
                self._ledkeeper_up = self.is_ledkeeper_running()
                self._ledkeeper_ts = now
            if not self._ledkeeper_up:
                return {"ok": False, "skipped": True}
            if not self._ensure_registered():
                return {"ok": False, "skipped": True}
            rgb = (0, 0, 0) if off else (int(r) & 0xFF, int(g) & 0xFF, int(b) & 0xFF)
            pkt = bytes([0x14, 0x62, 0x02, 0x4C, 0x4C, rgb[0], rgb[1], rgb[2], 0x00])
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    udp.sendto(pkt, ("127.0.0.1", self.udp_port))
                self._last_sent_rgb = rgb
                return {"ok": True}
            except OSError:
                self._registered = False
                return {"ok": False, "error": "MSI LightKeeper UDP paketini kabul etmedi."}

    def close(self) -> None:
        self._registered = False
        self._last_sent_rgb = None


class MsiNvGpuI2cClient:
    """Direct driverless I2C RGB controller for MSI NVIDIA GPUs (NV5000 / ITE IT8232) via nvapi64.dll."""

    _ID_INITIALIZE = 0x0150E828
    _ID_ENUM_PHYSICAL_GPUS = 0xE5AC921F
    _ID_GPU_GET_FULL_NAME = 0xCEEE8E9F
    _ID_GPU_GET_PCI_IDENTIFIERS = 0x2DDFB66E
    _ID_I2C_READ_EX = 0x4D7B0709
    _ID_I2C_WRITE_EX = 0x283AC65A

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._probe_ts = 0.0
        self._cached_gpu: dict[str, Any] | None = None
        self._api: dict[str, Any] | None = None

    def _load_api(self) -> dict[str, Any] | None:
        if self._api is not None:
            return self._api
        if os.name != "nt":
            return None
        try:
            nv = ctypes.WinDLL(r"C:\Windows\System32\nvapi64.dll")
            qi = nv.nvapi_QueryInterface
            qi.argtypes = [ctypes.c_uint32]
            qi.restype = ctypes.c_void_p

            def _bind(fid: int, restype: Any, argtypes: list[Any]) -> Any:
                addr = qi(fid)
                if not addr:
                    return None
                return ctypes.CFUNCTYPE(restype, *argtypes)(addr)

            class _NV_I2C_INFO_V3(ctypes.Structure):
                _fields_ = [
                    ("version", ctypes.c_uint32),
                    ("displayMask", ctypes.c_uint32),
                    ("bIsDDCPort", ctypes.c_uint8),
                    ("i2cDevAddress", ctypes.c_uint8),
                    ("pbI2cRegAddress", ctypes.POINTER(ctypes.c_uint8)),
                    ("regAddrSize", ctypes.c_uint32),
                    ("pbData", ctypes.POINTER(ctypes.c_uint8)),
                    ("cbSize", ctypes.c_uint32),
                    ("i2cSpeed", ctypes.c_uint32),
                    ("i2cSpeedKhz", ctypes.c_uint32),
                    ("portId", ctypes.c_uint8),
                    ("bIsPortIdSet", ctypes.c_uint32),
                ]

            nv_init = _bind(self._ID_INITIALIZE, ctypes.c_int, [])
            nv_enum = _bind(self._ID_ENUM_PHYSICAL_GPUS, ctypes.c_int, [ctypes.c_void_p * 64, ctypes.POINTER(ctypes.c_uint32)])
            nv_name = _bind(self._ID_GPU_GET_FULL_NAME, ctypes.c_int, [ctypes.c_void_p, ctypes.c_char * 64])
            nv_pci = _bind(
                self._ID_GPU_GET_PCI_IDENTIFIERS,
                ctypes.c_int,
                [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)],
            )
            nv_i2cr = _bind(self._ID_I2C_READ_EX, ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)])
            nv_i2cw = _bind(self._ID_I2C_WRITE_EX, ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)])
            if not all((nv_init, nv_enum, nv_name, nv_pci, nv_i2cr, nv_i2cw)) or nv_init() != 0:
                return None

            self._api = {
                "info_cls": _NV_I2C_INFO_V3,
                "ver_v3": ctypes.sizeof(_NV_I2C_INFO_V3) | (3 << 16),
                "enum": nv_enum,
                "name": nv_name,
                "pci": nv_pci,
                "i2cr": nv_i2cr,
                "i2cw": nv_i2cw,
            }
            return self._api
        except Exception:
            return None

    def _i2c_op(self, fn_key: str, handle: Any, reg: int, buf: Any, size: int) -> bool:
        api = self._load_api()
        if not api or not handle:
            return False
        info_cls = api["info_cls"]
        reg_b = (ctypes.c_uint8 * 1)(reg & 0xFF)
        info = info_cls(
            version=api["ver_v3"],
            displayMask=0,
            bIsDDCPort=0,
            i2cDevAddress=0xD0,
            pbI2cRegAddress=reg_b,
            regAddrSize=1,
            pbData=buf,
            cbSize=size,
            i2cSpeed=0xFFFF,
            i2cSpeedKhz=0,
            portId=1,
            bIsPortIdSet=1,
        )
        unk = ctypes.c_uint32(0)
        return api[fn_key](handle, ctypes.byref(info), ctypes.byref(unk)) == 0

    def _i2c_read(self, handle: Any, reg: int, length: int = 1) -> bytes | None:
        data_b = (ctypes.c_uint8 * length)()
        if not self._i2c_op("i2cr", handle, reg, data_b, length):
            return None
        return bytes(data_b)

    def _i2c_write(self, handle: Any, reg: int, payload: bytes) -> bool:
        data_b = (ctypes.c_uint8 * len(payload)).from_buffer_copy(payload)
        return self._i2c_op("i2cw", handle, reg, data_b, len(payload))

    def detect_gpu(self, force: bool = False) -> dict[str, Any] | None:
        if os.name != "nt":
            return None
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._probe_ts) < 20.0:
                return self._cached_gpu
            self._probe_ts = now
            api = self._load_api()
            if not api:
                self._cached_gpu = None
                return None
            gpus = (ctypes.c_void_p * 64)()
            cnt = ctypes.c_uint32(0)
            if api["enum"](gpus, ctypes.byref(cnt)) != 0 or cnt.value <= 0:
                self._cached_gpu = None
                return None
            for i in range(cnt.value):
                h = gpus[i]
                dev_id = ctypes.c_uint32()
                sub_id = ctypes.c_uint32()
                rev_id = ctypes.c_uint32()
                ext_id = ctypes.c_uint32()
                if api["pci"](h, ctypes.byref(dev_id), ctypes.byref(sub_id), ctypes.byref(rev_id), ctypes.byref(ext_id)) != 0:
                    continue
                if (int(sub_id.value) & 0xFFFF) != 0x1462:
                    continue
                if self._i2c_read(h, 0x00, 1) is None:
                    continue
                nm = (ctypes.c_char * 64)()
                api["name"](h, nm)
                self._cached_gpu = {
                    "name": nm.value.decode("utf-8", errors="replace").strip() or "MSI GeForce GPU",
                    "vid": f"{int(dev_id.value) & 0xFFFF:04X}",
                    "pid": f"{(int(dev_id.value) >> 16) & 0xFFFF:04X}",
                    "handle": h,
                }
                return self._cached_gpu
            self._cached_gpu = None
            return None

    def apply_color(
        self,
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        target: str = "all",
        off: bool = False,
        mode: str = "static",
    ) -> dict[str, Any]:
        if target not in ("all", "case") or os.name != "nt":
            return {"ok": False, "skipped": True}
        gpu = self.detect_gpu()
        if not gpu:
            return {"ok": False, "skipped": True}
        h = gpu["handle"]
        with self._lock:
            if not self._i2c_write(h, 0x06, b"\x01"):
                return {"ok": False, "error": "MSI GPU RGB I2C yazma başarısız."}
            time.sleep(0.005)
            is_off = off or brightness <= 0 or (mode != "spectrum" and r == 0 and g == 0 and b == 0)
            if is_off:
                ok = self._i2c_write(h, 0x22, b"\x01")
            else:
                ok1 = self._i2c_write(h, 0x27, bytes([int(b) & 0xFF, int(g) & 0xFF, int(r) & 0xFF]))
                time.sleep(0.005)
                ok2 = self._i2c_write(h, 0x36, b"\x64")
                time.sleep(0.005)
                ok3 = self._i2c_write(h, 0x22, b"\x13")
                ok = ok1 and ok2 and ok3
            return {"ok": bool(ok), "devices": [gpu["name"]] if ok else []}


# ---------------------------------------------------------------------------
# Windows 11 Dynamic Lighting & Razer Chroma Connect Registry Helpers
# ---------------------------------------------------------------------------
def _is_razer_chroma_apps_enabled() -> bool:
    """False when Razer Synapse Chroma Connect (Apps) is explicitly disabled (Enable=0) in registry."""
    if os.name != "nt":
        return True
    try:
        import winreg

        for reg_path in (
            r"SOFTWARE\WOW6432Node\Razer Chroma SDK\Apps",
            r"SOFTWARE\Razer Chroma SDK\Apps",
        ):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as k:
                    val, _ = winreg.QueryValueEx(k, "Enable")
                    return int(val) != 0
            except OSError:
                continue
    except Exception:
        return True
    return True
def _is_windows_lighting_blocking_razer() -> bool:
    """True when Windows 11 Dynamic Lighting has higher priority than Razer on a VID_1532 device."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting") as root:
            master_on, _ = winreg.QueryValueEx(root, "AmbientLightingEnabled")
            if int(master_on) != 1:
                return False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting\Devices") as devs_key:
            num_sub = winreg.QueryInfoKey(devs_key)[0]
            for i in range(num_sub):
                sub_name = winreg.EnumKey(devs_key, i)
                if "VID_1532" not in sub_name.upper():
                    continue
                try:
                    with winreg.OpenKey(devs_key, sub_name) as dev_key:
                        dev_on, _ = winreg.QueryValueEx(dev_key, "AmbientLightingEnabled")
                        if int(dev_on) != 1:
                            continue
                        with winreg.OpenKey(dev_key, "Providers") as prov_key:
                            first_prov, _ = winreg.QueryValueEx(prov_key, "1")
                            if str(first_prov).strip().lower() == "windowslighting":
                                return True
                except OSError:
                    continue
    except Exception:
        return False
    return False


def _apply_windows_dynamic_lighting(r: int, g: int, b: int, brightness: int, off: bool = False) -> bool:
    """Store the colour in Windows Dynamic Lighting settings (Settings > Personalization > Dynamic Lighting).

    Only HID LampArray devices follow these values, and only while Dynamic
    Lighting is switched on, so this is a best-effort extra: it never counts as
    "a device changed colour". The on/off switch is left alone on purpose,
    because enabling it hands LampArray devices to Windows and can override
    vendor/OpenRGB control.
    """
    if os.name != "nt":
        return False
    try:
        import winreg

        bri_val = 0 if off else max(0, min(100, int(brightness)))
        color_val = 0xFF000000 | _rgb_to_bgr_int(r, g, b)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting") as key:
            winreg.SetValueEx(key, "UseSystemAccentColor", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "EffectType", 0, winreg.REG_DWORD, 0)  # solid colour
            winreg.SetValueEx(key, "Brightness", 0, winreg.REG_DWORD, bri_val)
            winreg.SetValueEx(key, "Color", 0, winreg.REG_DWORD, color_val)
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting\Devices") as devs_key:
                num_sub = winreg.QueryInfoKey(devs_key)[0]
                for i in range(num_sub):
                    sub_name = winreg.EnumKey(devs_key, i)
                    try:
                        with winreg.OpenKey(devs_key, sub_name, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as dkey:
                            dev_on, _ = winreg.QueryValueEx(dkey, "AmbientLightingEnabled")
                            if int(dev_on) == 1:
                                winreg.SetValueEx(dkey, "UseSystemAccentColor", 0, winreg.REG_DWORD, 0)
                                winreg.SetValueEx(dkey, "EffectType", 0, winreg.REG_DWORD, 0)
                                winreg.SetValueEx(dkey, "Brightness", 0, winreg.REG_DWORD, bri_val)
                                winreg.SetValueEx(dkey, "Color", 0, winreg.REG_DWORD, color_val)
                    except OSError:
                        continue
        except OSError:
            pass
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
OPENRGB_WINGET_ID = "OpenRGB.OpenRGB"


def _openrgb_from_uninstall_registry() -> Path | None:
    if os.name != "nt":
        return None
    try:
        import winreg
    except ImportError:
        return None
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, path in roots:
        try:
            root = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as sub:
                        name = str(winreg.QueryValueEx(sub, "DisplayName")[0])
                        if "openrgb" not in name.lower() or "plugin" in name.lower():
                            continue
                        for value_name in ("InstallLocation", "DisplayIcon"):
                            try:
                                raw = str(winreg.QueryValueEx(sub, value_name)[0]).split(",")[0].strip().strip('"')
                            except OSError:
                                continue
                            if not raw:
                                continue
                            cand = Path(raw)
                            if cand.is_dir():
                                cand = cand / "OpenRGB.exe"
                            if cand.is_file() and cand.suffix.lower() == ".exe":
                                return cand
                except OSError:
                    continue
    return None


def _find_winget() -> str | None:
    found = shutil.which("winget")
    if found:
        return found
    # App Execution Alias; may be missing from PATH when the panel runs from the tray/autostart.
    alias = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "winget.exe"
    return str(alias) if alias.exists() else None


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
    # Ask Windows where it was installed (MSI writes InstallLocation / DisplayIcon).
    reg_hit = _openrgb_from_uninstall_registry()
    if reg_hit is not None:
        return reg_hit
    # Check WinGet packages folder if installed via winget (portable/zip variants)
    winget_dir = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if winget_dir.is_dir():
        for exe in winget_dir.glob("*OpenRGB*/*/OpenRGB.exe"):
            if exe.is_file():
                return exe
        for exe in winget_dir.glob("*OpenRGB*/OpenRGB.exe"):
            if exe.is_file():
                return exe
    return None


_MSI_VIDS = {"1462", "0DB0"}

_ORGB_TYPE_LABELS = {
    0: "Anakart",
    1: "RAM",
    2: "Ekran Kartı",
    3: "Soğutucu",
    4: "LED Şerit",
    5: "Klavye",
    6: "Mouse",
    7: "Mousepad",
    8: "Kulaklık",
    9: "Kulaklık Standı",
    10: "Gamepad",
    11: "Işık",
    12: "Hoparlör",
    13: "Sanal",
    14: "Depolama",
    15: "Kasa",
    16: "Mikrofon",
    17: "Aksesuar",
    18: "Tuş Takımı",
    19: "Monitör",
}

_ORGB_TYPE_CATEGORIES = {
    0: "motherboard",
    1: "ram",
    2: "gpu",
    3: "cooler",
    4: "led_strip",
    5: "keyboard",
    6: "mouse",
    7: "mousepad",
    8: "headset",
    15: "case",
}

_PCI_SUBSYS_RE = re.compile(r"VEN_([0-9A-Fa-f]{4})&DEV_([0-9A-Fa-f]{4})&SUBSYS_([0-9A-Fa-f]{8})")


def _has_msi_gpu() -> bool:
    """True when a PCI device (MSI graphics card or MSI motherboard chipset) reports subsystem vendor 1462."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\PCI") as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                name = winreg.EnumKey(root, i).upper()  # VEN_10DE&DEV_128B&SUBSYS_8C931462&REV_A1
                if "SUBSYS_" in name and name.split("SUBSYS_")[1][4:8] == "1462":
                    return True
    except Exception:
        return False
    return False


# ---------------------------------------------------------------------------
# Direct Driverless USB HID RGB Engine (Razer 91B + SinoWealth 258A 0x0A/0x0B)
# ---------------------------------------------------------------------------
def _rgb_to_sinowealth_slot(r: int, g: int, b: int) -> int:
    """Map 24-bit RGB to SinoWealth hardware color index (0=Red,1=Green,2=Yellow,3=Blue,4=Cyan,5=Purple,6=White)."""
    mx = max(r, g, b)
    mn = min(r, g, b)
    if mx < 25:
        return 6
    sat = (mx - mn) / float(mx)
    if sat < 0.22:
        return 6  # White
    h, _, _ = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    deg = h * 360.0
    if deg < 22 or deg >= 335:
        return 0  # Red
    if deg < 72:
        return 2  # Yellow / Orange / Gold
    if deg < 162:
        return 1  # Green / Emerald
    if deg < 208:
        return 4  # Cyan / Ice Blue
    if deg < 268:
        return 3  # Royal Blue
    return 5      # Purple / Pink / Magenta


class DirectUsbHidRgbClient:
    """Controls Razer (VID_1532), GamePower Sense TKL (05AC:024F / 0C45:8003), and SinoWealth (VID_258A) RGB devices via Win32 hid.dll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._gp_last_send_ts = 0.0
        self._gp_last_spectrum: tuple[int, int] | None = None
        self._msi_gen2_templates: dict[int, bytes] = {}

    def supported_vid_pids(self) -> dict[str, str]:
        """Return { 'VID:PID': driver_kind } for currently attached controllable HID interfaces."""
        if os.name != "nt":
            return {}
        found: dict[str, str] = {}
        for item in self._enum_hid_interfaces():
            vid, pid, fl = item["vid"], item["pid"], item["feat_len"]
            up, out_len = item.get("usage_page", 0), item.get("out_len", 0)
            key = f"{vid}:{pid}"
            if vid == "1532" and fl == 91:
                found[key] = "razer_hid"
            elif vid == "258A" and fl == 42:
                found[key] = "sinowealth_hid"
            elif vid == "05AC" and pid == "024F" and up == 0xFF60 and out_len == 33:
                found[key] = "gamepower_24g_hid"
            elif vid == "0C45" and pid == "8003" and fl == 65:
                found[key] = "gamepower_usb_hid"
            elif vid == "0DB0" and pid == "0076" and fl >= 290:
                found[key] = "msi_800_hid"
        return found

    @staticmethod
    def _msi_800_mode_params(
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        off: bool = False,
        mode: str = "static",
    ) -> tuple[int, tuple[int, int, int], int]:
        """Compute (lighting_mode, rgb, option2_byte) shared by MSI 800-series Gen1 & Gen2 HID reports."""
        is_off = off or brightness <= 0 or (mode != "spectrum" and r == 0 and g == 0 and b == 0)
        if is_off:
            lighting_mode = 0  # Off
            color_sel = 1
            bri_level = 0
            rgb = (0, 0, 0)
        elif mode == "spectrum":
            lighting_mode = 1  # Wave
            color_sel = 0      # Rainbow
            bri_level = max(1, min(5, int(round(brightness / 20.0))))
            rgb = (0, 0, 0)
        else:
            lighting_mode = 2  # Steady
            color_sel = 1      # User
            # RGB values are already scaled by brightness in parse_hex_color; keep HW brightness full (5) for static/fx.
            bri_level = 5
            rgb = (int(r) & 0xFF, int(g) & 0xFF, int(b) & 0xFF)

        speed = 1  # Medium
        opt2 = (1 << 7) | ((color_sel & 0x03) << 5) | ((bri_level & 0x07) << 2) | (speed & 0x03)
        return lighting_mode, rgb, opt2

    @classmethod
    def _build_msi_800_packet(
        cls,
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        off: bool = False,
        mode: str = "static",
        store: bool = False,
    ) -> bytes:
        """Build the 290-byte 0x50 Feature Report for MSI 800-series Mystic Light boards (VID_0DB0&PID_0076)."""
        lighting_mode, rgb, opt2 = cls._msi_800_mode_params(
            r, g, b, brightness=brightness, off=off, mode=mode
        )
        color_quad = bytes([rgb[0], rgb[1], rgb[2]] * 4)
        buf = bytearray(290)
        buf[0] = 0x50
        for area_idx in range(18):
            off_pos = 1 + area_idx * 16
            buf[off_pos] = lighting_mode
            buf[off_pos + 1 : off_pos + 13] = color_quad
            buf[off_pos + 13] = 0  # ColorCount_1
            buf[off_pos + 14] = opt2
            buf[off_pos + 15] = 100  # Cycle_Num
        buf[289] = 1 if store else 0
        return bytes(buf)

    @classmethod
    def _build_msi_800_gen2_packet(
        cls,
        current_buf: bytes,
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        off: bool = False,
        mode: str = "static",
        store: bool = False,
    ) -> bytes | None:
        """Build a 302-byte Gen2 ARGB Feature Report (0x90..0x93) preserving detected Fixed_ID & LED_Num."""
        if len(current_buf) < 302:
            return None
        lighting_mode, rgb, opt2 = cls._msi_800_mode_params(
            r, g, b, brightness=brightness, off=off, mode=mode
        )
        buf = bytearray(current_buf[:302])
        color_quad = bytes([rgb[0], rgb[1], rgb[2]] * 4)
        active = 0
        for s in range(6):
            off_pos = 1 + s * 20
            if bytes(buf[off_pos : off_pos + 4]) == b"\xff\xff\xff\xff":
                continue
            active += 1
            buf[off_pos + 4] = lighting_mode
            buf[off_pos + 5 : off_pos + 17] = color_quad
            buf[off_pos + 17] = 0  # ColorCount_1
            buf[off_pos + 18] = opt2
        if active == 0:
            return None
        buf[301] = 1 if store else 0
        return bytes(buf)

    def _msi_800_send(
        self,
        path: str,
        r: int,
        g: int,
        b: int,
        brightness: int,
        off: bool,
        mode: str,
        persist: bool,
    ) -> bool:
        from ctypes import wintypes as wt

        pkt = self._build_msi_800_packet(
            r, g, b, brightness=brightness, off=off, mode=mode, store=persist
        )
        hid = ctypes.windll.hid
        kernel32 = ctypes.windll.kernel32
        hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
        hid.HidD_GetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

        h = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
        if not h or h in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            return False
        try:
            raw_buf = (ctypes.c_ubyte * 290).from_buffer_copy(pkt)
            any_ok = bool(hid.HidD_SetFeature(h, raw_buf, 290))
            for port in range(4):
                if persist or port not in self._msi_gen2_templates:
                    raw_g2 = (ctypes.c_ubyte * 302)(*([0x90 + port] + [0xFF] * 301))
                    if hid.HidD_GetFeature(h, raw_g2, 302):
                        self._msi_gen2_templates[port] = bytes(raw_g2)
                tmpl = self._msi_gen2_templates.get(port)
                if not tmpl:
                    continue
                g2_pkt = self._build_msi_800_gen2_packet(
                    tmpl, r, g, b, brightness=brightness, off=off, mode=mode, store=persist
                )
                if g2_pkt is not None:
                    g2_buf = (ctypes.c_ubyte * 302).from_buffer_copy(g2_pkt)
                    if hid.HidD_SetFeature(h, g2_buf, 302):
                        any_ok = True
            return any_ok
        finally:
            kernel32.CloseHandle(h)

    @staticmethod
    def _build_gamepower_24g_packet(
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        off: bool = False,
        mode: str = "static",
    ) -> bytes:
        """Build the 33-byte Output Report for GamePower Sense TKL 2.4G (VID_05AC&PID_024F&MI_03)."""
        hw_mode = (
            0
            if (off or brightness <= 0 or (mode != "spectrum" and r == 0 and g == 0 and b == 0))
            else (8 if mode == "spectrum" else 1)
        )
        buf = bytearray(33)
        buf[0] = 0x00  # Report ID
        buf[1] = 0x05
        buf[2] = 0x10
        buf[3] = 0x00
        buf[4] = hw_mode
        if hw_mode != 0:
            buf[5] = int(r) & 0xFF
            buf[6] = int(g) & 0xFF
            buf[7] = int(b) & 0xFF
            buf[12] = 1 if hw_mode == 8 else 0
            # Static/breathing/ambilight colors are already scaled by brightness; keep HW brightness at 5 to avoid double-dimming.
            buf[13] = max(1, min(5, int(round(brightness / 20.0)))) if hw_mode == 8 else 5
            buf[14] = 3  # speed (1..5)
            buf[15] = 0  # direction
        buf[18] = 0xAA
        buf[19] = 0x55
        buf[32] = sum(buf[0:32]) & 0xFF
        return bytes(buf)

    @staticmethod
    def _build_gamepower_usb_packets(
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        off: bool = False,
        mode: str = "static",
    ) -> list[bytes]:
        """Build the 5x65-byte Feature Report sequence for GamePower Sense TKL USB (VID_0C45&PID_8003&MI_00)."""
        hw_mode = (
            0
            if (off or brightness <= 0 or (mode != "spectrum" and r == 0 and g == 0 and b == 0))
            else (8 if mode == "spectrum" else 1)
        )
        p1 = bytearray(65)
        p1[1], p1[2] = 0x04, 0x18

        p2 = bytearray(65)
        p2[1], p2[2], p2[9] = 0x04, 0x13, 0x01

        p3 = bytearray(65)
        p3[1] = hw_mode
        if hw_mode != 0:
            p3[2] = int(r) & 0xFF
            p3[3] = int(g) & 0xFF
            p3[4] = int(b) & 0xFF
            p3[9] = 1 if hw_mode == 8 else 0
            p3[10] = max(1, min(5, int(round(brightness / 20.0)))) if hw_mode == 8 else 5
            p3[11] = 3
            p3[12] = 0
        p3[15] = 0xAA
        p3[16] = 0x55

        p4 = bytearray(65)
        p4[1], p4[2] = 0x04, 0x02

        p5 = bytearray(65)
        p5[1], p5[2] = 0x04, 0xF0
        return [bytes(p1), bytes(p2), bytes(p3), bytes(p4), bytes(p5)]

    def _gamepower_send_24g(
        self,
        path: str,
        r: int,
        g: int,
        b: int,
        brightness: int,
        off: bool,
        mode: str,
        persist: bool,
    ) -> bool:
        from ctypes import wintypes as wt

        pkt = self._build_gamepower_24g_packet(r, g, b, brightness=brightness, off=off, mode=mode)
        hw_mode = pkt[4]
        if not persist and hw_mode == 8 and self._gp_last_spectrum == (hw_mode, pkt[13]):
            return True

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        kernel32.WriteFile.restype = wt.BOOL

        h = kernel32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)
        if not h or h in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            return False
        try:
            elapsed = time.monotonic() - self._gp_last_send_ts
            if elapsed < 0.035:
                time.sleep(0.035 - elapsed)
            raw_buf = (ctypes.c_ubyte * 33).from_buffer_copy(pkt)
            written = wt.DWORD(0)
            ok = bool(kernel32.WriteFile(h, raw_buf, 33, ctypes.byref(written), None)) and int(written.value) == 33
            self._gp_last_send_ts = time.monotonic()
            if ok:
                self._gp_last_spectrum = (hw_mode, pkt[13]) if hw_mode == 8 else None
            return ok
        finally:
            kernel32.CloseHandle(h)

    def _gamepower_send_usb(
        self,
        path: str,
        r: int,
        g: int,
        b: int,
        brightness: int,
        off: bool,
        mode: str,
        persist: bool,
    ) -> bool:
        from ctypes import wintypes as wt

        pkts = self._build_gamepower_usb_packets(r, g, b, brightness=brightness, off=off, mode=mode)
        hw_mode = pkts[2][1]
        if not persist and hw_mode == 8 and self._gp_last_spectrum == (hw_mode, pkts[2][10]):
            return True

        hid = ctypes.windll.hid
        kernel32 = ctypes.windll.kernel32
        hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

        h = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
        if not h or h in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            return False
        try:
            for pkt in pkts:
                raw_buf = (ctypes.c_ubyte * 65).from_buffer_copy(pkt)
                if not hid.HidD_SetFeature(h, raw_buf, 65):
                    return False
                time.sleep(0.015)
            self._gp_last_spectrum = (hw_mode, pkts[2][10]) if hw_mode == 8 else None
            return True
        finally:
            kernel32.CloseHandle(h)

    @staticmethod
    def _enum_hid_interfaces() -> list[dict[str, Any]]:
        if os.name != "nt":
            return []
        from ctypes import wintypes as wt

        hid = ctypes.windll.hid
        setupapi = ctypes.windll.setupapi
        kernel32 = ctypes.windll.kernel32

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        class _IFACE(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", _GUID), ("Flags", wt.DWORD), ("Reserved", ctypes.c_void_p)]

        class _ATTR(ctypes.Structure):
            _fields_ = [("Size", wt.ULONG), ("VendorID", wt.USHORT), ("ProductID", wt.USHORT), ("VersionNumber", wt.USHORT)]

        class _CAPS(ctypes.Structure):
            _fields_ = [
                ("Usage", wt.USHORT), ("UsagePage", wt.USHORT),
                ("InputReportByteLength", wt.USHORT), ("OutputReportByteLength", wt.USHORT),
                ("FeatureReportByteLength", wt.USHORT), ("Reserved", wt.USHORT * 17),
                ("NumberLinkCollectionNodes", wt.USHORT), ("NumberInputButtonCaps", wt.USHORT),
                ("NumberInputValueCaps", wt.USHORT), ("NumberInputDataIndices", wt.USHORT),
                ("NumberOutputButtonCaps", wt.USHORT), ("NumberOutputValueCaps", wt.USHORT),
                ("NumberOutputDataIndices", wt.USHORT), ("NumberFeatureButtonCaps", wt.USHORT),
                ("NumberFeatureValueCaps", wt.USHORT), ("NumberFeatureDataIndices", wt.USHORT),
            ]

        setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
        setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID), wt.DWORD, ctypes.POINTER(_IFACE)]
        setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_IFACE), ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

        guid = _GUID()
        hid.HidD_GetHidGuid(ctypes.byref(guid))
        hdev = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x12)
        if not hdev or hdev in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            return []

        items: list[dict[str, Any]] = []
        try:
            idx = 0
            cb_hdr = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            while True:
                iface = _IFACE(cbSize=ctypes.sizeof(_IFACE))
                if not setupapi.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(guid), idx, ctypes.byref(iface)):
                    break
                idx += 1
                req = wt.DWORD(0)
                setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(iface), None, 0, ctypes.byref(req), None)
                if req.value == 0:
                    continue
                buf = ctypes.create_string_buffer(req.value)
                ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = cb_hdr
                if not setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(iface), buf, req.value, None, None):
                    continue
                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                plow = path.lower()
                if not (
                    "vid_1532" in plow
                    or "vid_258a" in plow
                    or ("vid_05ac" in plow and "pid_024f" in plow)
                    or ("vid_0c45" in plow and "pid_8003" in plow)
                    or ("vid_0db0" in plow and "pid_0076" in plow)
                ):
                    continue
                h = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
                if not h or h in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                    continue
                try:
                    attr = _ATTR(Size=ctypes.sizeof(_ATTR))
                    if not hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                        continue
                    ppd = ctypes.c_void_p()
                    feat_len = 0
                    out_len = 0
                    in_len = 0
                    up = 0
                    usage = 0
                    if hid.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
                        caps = _CAPS()
                        hid.HidP_GetCaps(ppd, ctypes.byref(caps))
                        feat_len = int(caps.FeatureReportByteLength)
                        out_len = int(caps.OutputReportByteLength)
                        in_len = int(caps.InputReportByteLength)
                        up = int(caps.UsagePage)
                        usage = int(caps.Usage)
                        hid.HidD_FreePreparsedData(ppd)
                    vid_s = f"{attr.VendorID:04X}"
                    pid_s = f"{attr.ProductID:04X}"
                    if feat_len > 0 or (vid_s == "05AC" and pid_s == "024F" and up == 0xFF60 and out_len == 33):
                        items.append(
                            {
                                "vid": vid_s,
                                "pid": pid_s,
                                "path": path,
                                "feat_len": feat_len,
                                "out_len": out_len,
                                "in_len": in_len,
                                "usage_page": up,
                                "usage": usage,
                            }
                        )
                finally:
                    kernel32.CloseHandle(h)
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(hdev)
        return items

    @staticmethod
    def _razer_send_packet(handle: Any, tx_id: int, cmd_class: int, cmd_id: int, args: list[int]) -> int:
        from ctypes import wintypes as wt

        hid = ctypes.windll.hid
        hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
        hid.HidD_GetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]

        pkt = (ctypes.c_ubyte * 91)()
        pkt[0] = 0x00
        pkt[1] = 0x00
        pkt[2] = tx_id & 0xFF
        pkt[6] = len(args) & 0xFF
        pkt[7] = cmd_class & 0xFF
        pkt[8] = cmd_id & 0xFF
        for i, val in enumerate(args[:80]):
            pkt[9 + i] = val & 0xFF
        crc = 0
        for b in pkt[3:89]:
            crc ^= b
        pkt[89] = crc
        if not hid.HidD_SetFeature(handle, pkt, 91):
            return -1
        time.sleep(0.012)
        resp = (ctypes.c_ubyte * 91)()
        if hid.HidD_GetFeature(handle, resp, 91):
            return int(resp[1])
        return 0x02

    def apply_color(
        self,
        r: int,
        g: int,
        b: int,
        brightness: int = 100,
        target: str = "all",
        off: bool = False,
        mode: str = "static",
        persist: bool = True,
        skip_vids: set[str] | None = None,
    ) -> dict[str, Any]:
        if os.name != "nt":
            return {"ok": False, "count": 0, "devices": [], "vid_pids": []}

        from ctypes import wintypes as wt

        hid = ctypes.windll.hid
        kernel32 = ctypes.windll.kernel32
        hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        skip_v = {v.upper() for v in (skip_vids or ())}

        with self._lock:
            interfaces = self._enum_hid_interfaces()
            updated: list[str] = []
            handled_vid_pids: list[str] = []

            # 1) Razer Direct USB HID (91-byte Feature Report)
            if "1532" not in skip_v:
                for item in interfaces:
                    if item["vid"] != "1532" or item["feat_len"] != 91:
                        continue
                    vid_pid = f"{item['vid']}:{item['pid']}"
                    model_name, known_cat = MODEL_PID_DB.get((item["vid"], item["pid"]), ("Razer RGB Cihazı", "mouse"))
                    if target == "keyboard" and known_cat != "keyboard":
                        continue
                    if target == "mouse" and known_cat != "mouse":
                        continue

                    h = kernel32.CreateFileW(item["path"], 0, 3, None, 3, 0, None)
                    if not h or h in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                        continue
                    try:
                        varstore = 0x01 if persist else 0x00
                        if off or brightness <= 0:
                            ext_args = [varstore, 0x00, 0x00, 0x00, 0x00, 0x00]
                            cls_args = [varstore, 0x00, 0x00]
                        else:
                            ext_args = [varstore, 0x00, 0x01, 0x00, 0x00, 0x01, r & 0xFF, g & 0xFF, b & 0xFF]
                            cls_args = [varstore, 0x00, 0x06, r & 0xFF, g & 0xFF, b & 0xFF]

                        applied_this = False
                        tx_ok = 0x1F
                        resp_tx: int | None = None
                        last_st = -1
                        for tx in (0x1F, 0xFF, 0x3F):
                            st = self._razer_send_packet(h, tx, 0x0F, 0x02, ext_args)
                            last_st = st
                            if st == 0x02:
                                applied_this = True
                                tx_ok = tx
                                break
                            if st == 0x03 and resp_tx is None:
                                resp_tx = tx
                                break
                        if applied_this and not off and brightness > 0:
                            bri_255 = max(1, min(255, int(round(brightness * 2.55))))
                            self._razer_send_packet(h, tx_ok, 0x0F, 0x04, [varstore, 0x00, bri_255])
                        elif not applied_this and resp_tx is not None:
                            bri_255 = max(1, min(255, int(round(brightness * 2.55))))
                            for zid in (0x01, 0x04, 0x0A):  # Scroll Wheel, Logo, Underglow (e.g. Cobra Pro)
                                zargs = list(ext_args)
                                zargs[1] = zid
                                if self._razer_send_packet(h, resp_tx, 0x0F, 0x02, zargs) == 0x02:
                                    applied_this = True
                                    if not off and brightness > 0:
                                        self._razer_send_packet(h, resp_tx, 0x0F, 0x04, [varstore, zid, bri_255])
                        if not applied_this and last_st != 0x04:
                            st2 = self._razer_send_packet(h, 0xFF, 0x03, 0x01, cls_args)
                            if st2 == 0x02:
                                applied_this = True
                        if applied_this:
                            if model_name not in updated:
                                updated.append(model_name)
                            if vid_pid not in handled_vid_pids:
                                handled_vid_pids.append(vid_pid)
                    finally:
                        kernel32.CloseHandle(h)

            # 2) GamePower Sense TKL Direct USB HID (2.4G 05AC:024F MI_03 WriteFile / USB 0C45:8003 SetFeature)
            if target in ("all", "keyboard"):
                gp_24g = [
                    it
                    for it in interfaces
                    if it["vid"] == "05AC"
                    and it["pid"] == "024F"
                    and it.get("usage_page") == 0xFF60
                    and it.get("out_len") == 33
                ]
                gp_usb = [it for it in interfaces if it["vid"] == "0C45" and it["pid"] == "8003" and it["feat_len"] == 65]
                if "05AC" not in skip_v:
                    for item in gp_24g:
                        if self._gamepower_send_24g(item["path"], r, g, b, brightness, off, mode, persist):
                            if "GamePower Sense TKL" not in updated:
                                updated.append("GamePower Sense TKL")
                            if "05AC:024F" not in handled_vid_pids:
                                handled_vid_pids.append("05AC:024F")
                            break
                if "0C45" not in skip_v:
                    for item in gp_usb:
                        if self._gamepower_send_usb(item["path"], r, g, b, brightness, off, mode, persist):
                            if "GamePower Sense TKL" not in updated:
                                updated.append("GamePower Sense TKL")
                            if "0C45:8003" not in handled_vid_pids:
                                handled_vid_pids.append("0C45:8003")
                            break

            # 3) SinoWealth Direct USB HID (VID_258A: Report 0x0A 42B + 0x0B 127B + 0x0C 1921B)
            sw_items = [it for it in interfaces if it["vid"] == "258A"] if "258A" not in skip_v else []
            if sw_items and target in ("all", "keyboard"):
                by_len = {it["feat_len"]: it["path"] for it in sw_items}
                if 42 in by_len:
                    bri_step = 0 if (off or brightness <= 0 or (r == 0 and g == 0 and b == 0)) else max(1, min(4, int(round(brightness / 25.0))))
                    slot = 7 if mode == "spectrum" else _rgb_to_sinowealth_slot(r, g, b)
                    hw_mode = 0x06 if mode == "spectrum" else 0x01

                    # Update 0x0B 42-slot RGB palette if present
                    if 127 in by_len and not off:
                        hb = kernel32.CreateFileW(by_len[127], 0, 3, None, 3, 0, None)
                        if hb and hb not in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                            try:
                                pkt_b = (ctypes.c_ubyte * 127)()
                                pkt_b[0] = 0x0B
                                for i in range(1, 127, 3):
                                    pkt_b[i], pkt_b[i + 1], pkt_b[i + 2] = r & 0xFF, g & 0xFF, b & 0xFF
                                hid.HidD_SetFeature(hb, pkt_b, 127)
                            finally:
                                kernel32.CloseHandle(hb)

                    # Update 0x0C per-key RGB buffer on one-shot static sync
                    if 1921 in by_len and persist and not off:
                        hc = kernel32.CreateFileW(by_len[1921], 0, 3, None, 3, 0, None)
                        if hc and hc not in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                            try:
                                pkt_c = (ctypes.c_ubyte * 1921)()
                                pkt_c[0] = 0x0C
                                for i in range(1, 1921, 3):
                                    pkt_c[i], pkt_c[i + 1], pkt_c[i + 2] = r & 0xFF, g & 0xFF, b & 0xFF
                                hid.HidD_SetFeature(hc, pkt_c, 1921)
                            finally:
                                kernel32.CloseHandle(hc)

                    ha = kernel32.CreateFileW(by_len[42], 0, 3, None, 3, 0, None)
                    if ha and ha not in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                        try:
                            pkt_a = (ctypes.c_ubyte * 42)()
                            pkt_a[0] = 0x0A
                            pkt_a[1] = hw_mode
                            pkt_a[2] = bri_step
                            pkt_a[3] = 0x03
                            pkt_a[4] = slot
                            pkt_a[5] = r & 0xFF
                            pkt_a[6] = g & 0xFF
                            pkt_a[7] = b & 0xFF
                            if hid.HidD_SetFeature(ha, pkt_a, 42):
                                pid0 = sw_items[0]["pid"]
                                kb_name = MODEL_PID_DB.get(("258A", pid0), ("SinoWealth RGB Klavye", "keyboard"))[0]
                                updated.append(kb_name)
                                vp = f"258A:{pid0}"
                                if vp not in handled_vid_pids:
                                    handled_vid_pids.append(vp)
                        finally:
                            kernel32.CloseHandle(ha)

            # 4) MSI 800-series Mystic Light Direct USB HID (0DB0:0076, 290-byte 0x50 Feature Report)
            if target in ("all", "case") and "0DB0" not in skip_v:
                msi_items = [it for it in interfaces if it["vid"] == "0DB0" and it["pid"] == "0076" and it["feat_len"] >= 290]
                for item in msi_items:
                    if self._msi_800_send(item["path"], r, g, b, brightness, off, mode, persist):
                        if "MSI Mystic Light (Anakart & Kasa Fanları)" not in updated:
                            updated.append("MSI Mystic Light (Anakart & Kasa Fanları)")
                        if "0DB0:0076" not in handled_vid_pids:
                            handled_vid_pids.append("0DB0:0076")
                        break

            return {"ok": len(updated) > 0, "count": len(updated), "devices": updated, "vid_pids": handled_vid_pids}


class PeripheralHub:
    """Auto-discovers keyboards, mice, and drivers, and runs live RGB effects across ecosystems."""

    def __init__(self, initial_state: dict[str, Any] | None = None) -> None:
        self._chroma = RazerChromaClient()
        self._openrgb = OpenRGBMiniClient()
        self._steelseries = SteelSeriesGameSenseClient()
        self._logitech = LogitechLedClient()
        self._direct_hid = DirectUsbHidRgbClient()
        self._msi_lk = MsiLightKeeperClient()
        self._msi_gpu = MsiNvGpuI2cClient()
        self._scan_cache: dict[str, Any] = {"ts": 0.0, "data": None}
        self._effect_stop = threading.Event()
        self._effect_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._state: dict[str, Any] = dict(initial_state or {})
        self._last_sync_result: dict[str, Any] = {}
        self._install: dict[str, Any] = {"state": "idle", "message": ""}
        self._openrgb_elevated = False
        self._scan_note = ""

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
        icue_running = False
        ledkeeper_running = False
        msi_ml_service_running = False
        gpu_items: list[dict[str, Any]] = []
        self._scan_note = ""

        if os.name == "nt":
            ps_script = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$pnp = Get-PnpDevice -Status OK -Class Keyboard,Mouse,HIDClass -ErrorAction SilentlyContinue |
  Where-Object { $_.InstanceId -match 'VID_[0-9A-Fa-f]{4}&PID_[0-9A-Fa-f]{4}' } |
  Select-Object Class, FriendlyName, InstanceId
$gpus = Get-PnpDevice -Status OK -Class Display -ErrorAction SilentlyContinue |
  Select-Object FriendlyName, InstanceId
$apps = Get-ItemProperty HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*,
                         HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*,
                         HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\* -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName } |
  Select-Object DisplayName, InstallLocation, DisplayIcon
$icue = @(Get-Process -Name iCUE -ErrorAction SilentlyContinue).Count -gt 0
$ledkeeper = @(Get-Process -Name LEDKeeper2 -ErrorAction SilentlyContinue).Count -gt 0
$msiml = @(Get-Process -Name Mystic_Light_Service,LightKeeperService -ErrorAction SilentlyContinue).Count -gt 0
@{ pnp = @($pnp); gpus = @($gpus); apps = @($apps); icue = $icue; ledkeeper = $ledkeeper; msiml = $msiml } | ConvertTo-Json -Depth 3 -Compress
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

            icue_running = bool(parsed.get("icue"))
            ledkeeper_running = bool(parsed.get("ledkeeper"))
            msi_ml_service_running = bool(parsed.get("msiml"))
            self._msi_lk.set_ledkeeper_running(ledkeeper_running)
            gpu_items = [g for g in (parsed.get("gpus") or []) if isinstance(g, dict)]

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
                    for g in (
                        "hid uyumlu",
                        "hid-compliant",
                        "usb giriş",
                        "usb input",
                        "hid klavye",
                        "hid fare",
                        "hid keyboard",
                        "hid mouse",
                    )
                )
                best_model = known_model or (fname if not is_generic else "")
                if existing:
                    if known_cat:
                        existing["category"] = known_cat
                    elif existing["category"] == "hid" and cat in ("mouse", "keyboard"):
                        existing["category"] = cat
                    elif not is_generic and pnp_class in ("Mouse", "Keyboard") and cat in ("mouse", "keyboard"):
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

        chroma_live = self._chroma.is_listening()
        chroma_installed = chroma_live or self._chroma.is_installed_or_listening()
        openrgb_exe = _find_openrgb_exe()
        openrgb_live = self._openrgb.is_available()

        steelseries_live = self._steelseries.is_installed() and self._steelseries.is_available()
        logitech_installed = self._logitech.is_installed()
        orgb_controllers = self._openrgb.list_controllers() if openrgb_live else []
        orgb_by_id = {c["vid_pid"]: c for c in orgb_controllers if c.get("vid_pid")}
        direct_hid_ids = self._direct_hid.supported_vid_pids()
        synapse_live = chroma_live and self._chroma.synapse_running()
        chroma_apps_enabled = _is_razer_chroma_apps_enabled()
        wdl_blocks_razer = _is_windows_lighting_blocking_razer()
        for dev in devices:
            hid_kind = direct_hid_ids.get(dev["id"])
            if hid_kind in ("gamepower_24g_hid", "gamepower_usb_hid"):
                dev["brand"] = "GamePower"
                dev["model"] = "GamePower Sense TKL"
                dev["category"] = "keyboard"
                dev["ecosystem"] = "direct_hid"
                dev["control"], dev["control_note"] = "direct_hid", "RGB kontrolü: Doğrudan USB HID (GamePower Sense TKL)"
            elif hid_kind == "msi_800_hid":
                dev["brand"] = "MSI"
                dev["model"] = "MSI Mystic Light (Anakart & Kasa Fanları)"
                dev["category"] = "motherboard"
                dev["ecosystem"] = "direct_hid"
                dev["control"], dev["control_note"] = "direct_hid", (
                    "RGB kontrolü: Doğrudan MSI USB HID (Anakart & ARGB Fanlar)"
                )
            elif dev["vid"] == "1532" and synapse_live and not wdl_blocks_razer and chroma_apps_enabled:
                dev["control"], dev["control_note"] = "razer_chroma", "RGB kontrolü: Razer Chroma SDK (Synapse)"
            elif dev["vid"] == "1532" and (wdl_blocks_razer or not chroma_apps_enabled) and dev["id"] in orgb_by_id:
                reason = (
                    "Windows Dinamik Aydınlatma Razer Chroma'yı engelliyor"
                    if wdl_blocks_razer
                    else "Razer Chroma Connect kapalı"
                )
                dev["control"], dev["control_note"] = "openrgb", f"RGB kontrolü: OpenRGB ({reason})"
            elif hid_kind:
                note = "RGB kontrolü: Doğrudan USB HID (Sürücüsüz Aktif)"
                if dev["vid"] == "1532" and wdl_blocks_razer:
                    note += " — Windows Dinamik Aydınlatma etkin; gerekirse Windows'tan kapatın"
                dev["control"], dev["control_note"] = "direct_hid", note
            elif dev["id"] in orgb_by_id:
                ctrl_leds = int(orgb_by_id[dev["id"]].get("leds") or 0)
                if ctrl_leds <= 0:
                    dev["control"], dev["control_note"] = "pending", (
                        "OpenRGB'de LED sayısı 0 — ilk renk eşitlemede otomatik boyutlandırılır veya OpenRGB'den LED sayısı girilebilir."
                    )
                else:
                    dev["control"], dev["control_note"] = "openrgb", "RGB kontrolü: OpenRGB"
            elif dev["vid"] == "1532" and chroma_live:
                dev["control"], dev["control_note"] = "razer_chroma", "RGB kontrolü: Razer Chroma"
            elif dev["vid"] == "1038" and steelseries_live:
                dev["control"], dev["control_note"] = "steelseries", "RGB kontrolü: SteelSeries GG"
            elif dev["vid"] == "046D" and logitech_installed:
                dev["control"], dev["control_note"] = "logitech", "RGB kontrolü: Logitech G HUB"
            elif dev["vid"] in _MSI_VIDS:
                dev["control"], dev["control_note"] = "pending", (
                    "MSI: OpenRGB ile kontrol edilir. Görünmüyorsa MSI Center'ı kapatıp OpenRGB'yi "
                    "'Yönetici Olarak Başlat' ile açın."
                )
            elif dev["vid"] == "1B1C":
                dev["control"], dev["control_note"] = "pending", (
                    "Corsair: OpenRGB ile kontrol edilir. OpenRGB görmüyorsa iCUE'yu kapatıp OpenRGB'yi yeniden başlatın."
                )
            elif not openrgb_live and dev["ecosystem"] == "openrgb":
                dev["control"], dev["control_note"] = "pending", "RGB kontrolü için OpenRGB'yi kurup başlatın"
            else:
                dev["control"] = "none"
                dev["control_note"] = (
                    "RGB kontrol edilemiyor: OpenRGB bu modeli desteklemiyor ve Windows Dinamik Aydınlatma "
                    "uyumlu değil. Rengi yalnızca klavyenin Fn tuşlarıyla veya üretici yazılımıyla değişir."
                    if openrgb_live
                    else "RGB kontrolü için OpenRGB'yi kurup başlatın"
                )

        # Devices OpenRGB controls that are not USB mice/keyboards (motherboard, GPU, RAM, LED strips...).
        known_ids = {d["id"] for d in devices}
        for idx, ctrl in enumerate(orgb_controllers):
            if ctrl.get("vid_pid") and ctrl["vid_pid"] in known_ids:
                continue
            ctrl_type = int(ctrl.get("type", -1))
            type_label = _ORGB_TYPE_LABELS.get(ctrl_type, "RGB Ekipman")
            ctrl_cat = _ORGB_TYPE_CATEGORIES.get(ctrl_type, "hid")
            ctrl_leds = int(ctrl.get("leds") or 0)
            if ctrl_leds <= 0:
                ctrl_status = "pending"
                ctrl_note = (
                    f"OpenRGB'de LED sayısı 0 — ilk renk eşitlemede otomatik boyutlandırılır "
                    f"veya OpenRGB'den {type_label} bölgelerine LED sayısı girilebilir"
                )
            else:
                ctrl_status = "openrgb"
                ctrl_note = f"RGB kontrolü: OpenRGB ({type_label})"
            devices.append(
                {
                    "id": ctrl.get("vid_pid") or f"openrgb-{idx}",
                    "vid": (ctrl.get("vid_pid") or ":").split(":")[0],
                    "pid": (ctrl.get("vid_pid") or ":").split(":")[1],
                    "brand": type_label,
                    "model": ctrl.get("name") or type_label,
                    "category": ctrl_cat,
                    "ecosystem": "openrgb",
                    "control": ctrl_status,
                    "control_note": ctrl_note,
                }
            )

        # Detect MSI PCIe GPUs (e.g. RTX 5060 Ti with SUBSYS_....1462) when OpenRGB does not expose them
        lightkeeper_live = self._msi_lk.is_available()
        msi_lk_exe = self._msi_lk.find_ledkeeper_exe()
        nv_gpu = self._msi_gpu.detect_gpu()
        if not any(d.get("category") == "gpu" for d in devices):
            added_gpu = False
            for g_item in gpu_items:
                giid = str(g_item.get("InstanceId") or "").upper()
                sm = _PCI_SUBSYS_RE.search(giid)
                if not sm or sm.group(3)[4:8] != "1462":
                    continue
                g_vid, g_pid = sm.group(1), sm.group(2)
                g_name = str(g_item.get("FriendlyName") or "").strip() or "MSI Ekran Kartı"
                g_low = g_name.lower()
                if "radeon(tm) graphics" in g_low or (g_vid == "1002" and "rx " not in g_low):
                    continue
                if nv_gpu is not None and g_vid == "10DE":
                    g_eco = "msi_gpu_i2c"
                    g_ctrl, g_note = "msi_gpu_i2c", "RGB kontrolü: Doğrudan MSI GPU I2C (NvAPI)"
                elif ledkeeper_running and lightkeeper_live:
                    g_eco = "msi_lightkeeper"
                    g_ctrl, g_note = "msi_lightkeeper", "RGB kontrolü: MSI Mystic Light (LightKeeper SDK)"
                else:
                    g_eco = "msi_lightkeeper"
                    g_ctrl = "pending"
                    g_note = (
                        "MSI ekran kartı RGB kontrolü için Mystic Light servisi (LEDKeeper2) başlatılmalı."
                        if msi_lk_exe is not None
                        else "MSI ekran kartı RGB kontrolü için MSI Center (Mystic Light) kurulmalı."
                    )
                devices.append(
                    {
                        "id": f"{g_vid}:{g_pid}",
                        "vid": g_vid,
                        "pid": g_pid,
                        "brand": "MSI",
                        "model": g_name,
                        "category": "gpu",
                        "ecosystem": g_eco,
                        "control": g_ctrl,
                        "control_note": g_note,
                    }
                )
                added_gpu = True
            if not added_gpu and nv_gpu is not None:
                devices.append(
                    {
                        "id": f"{nv_gpu['vid']}:{nv_gpu['pid']}",
                        "vid": nv_gpu["vid"],
                        "pid": nv_gpu["pid"],
                        "brand": "MSI",
                        "model": nv_gpu["name"],
                        "category": "gpu",
                        "ecosystem": "msi_gpu_i2c",
                        "control": "msi_gpu_i2c",
                        "control_note": "RGB kontrolü: Doğrudan MSI GPU I2C (NvAPI)",
                    }
                )

        cat_rank = {
            "keyboard": 0,
            "mouse": 1,
            "headset": 2,
            "mousepad": 3,
            "motherboard": 4,
            "ram": 5,
            "gpu": 6,
            "cooler": 7,
            "led_strip": 8,
            "case": 9,
        }
        devices.sort(key=lambda d: (cat_rank.get(d["category"], 10), d["brand"]))

        conflicts: list[dict[str, str]] = []
        notes: list[str] = []
        if wdl_blocks_razer and any(d["vid"] == "1532" for d in devices):
            conflicts.append(
                {
                    "id": "razer_wdl",
                    "severity": "warn",
                    "title": "Windows Dinamik Aydınlatma Razer'ı Engelliyor",
                    "description": "Windows 11 önceliği ele aldığı için Razer farenin rengi değişmiyor.",
                    "action": "fix_razer_wdl",
                    "button_label": "Razer Önceliğini Düzelt",
                }
            )
            notes.append(
                "Windows Dinamik Aydınlatma Razer'ı engelliyor: Ayarlar > Kişiselleştirme > Dinamik Aydınlatma "
                "bölümünden Razer'ı üste alın veya mouse için Dinamik Aydınlatma'yı kapatın."
            )
        if openrgb_live and not self._openrgb_elevated:
            msi_pending = any(
                (d["vid"] in _MSI_VIDS or d.get("category") == "gpu")
                and d.get("control") not in ("direct_hid", "msi_lightkeeper", "msi_gpu_i2c")
                for d in devices
            )
            if msi_pending:
                notes.append(
                    "MSI ekran kartı / RAM RGB'si için OpenRGB'yi 'Yönetici Olarak Başlat' ile açın; "
                    "MSI Center (Mystic Light) açıksa kapatın."
                )
        if synapse_live and not chroma_apps_enabled and any(d["vid"] == "1532" for d in devices):
            conflicts.append(
                {
                    "id": "razer_chroma_disabled",
                    "severity": "warn",
                    "title": "Razer Synapse Chroma Connect Kapalı",
                    "description": "Synapse 4 Chroma Connect (Apps) kapalı olduğu için Razer fareyi kilitliyor. Synapse'ı kapatın veya Synapse > Connect > Apps ayarını açın.",
                    "action": "close_razer_synapse",
                    "button_label": "Razer Synapse'ı Kapat",
                }
            )
            notes.append(
                "Razer Synapse 4 'Chroma Connect (Apps)' kapalı olduğu için Razer RGB komutları engelleniyor."
            )
        if icue_running and any(
            ("corsair" in str(d.get("model") or "").lower() or d.get("category") == "ram") and d.get("control") == "openrgb"
            for d in devices
        ):
            conflicts.append(
                {
                    "id": "corsair_icue",
                    "severity": "warn",
                    "title": "Corsair iCUE RAM Rengini Geri Alıyor",
                    "description": "iCUE arka planda çalıştığı için OpenRGB ile ayarlanan RAM rengini eski haline çeviriyor.",
                    "action": "close_icue",
                    "button_label": "iCUE Çakışmasını Kapat",
                }
            )
            notes.append(
                "Corsair iCUE çalışıyor; RAM RGB'sinin OpenRGB ile eşitlenmesi için iCUE'yu kapatın "
                "veya iCUE SDK çakışmasını devre dışı bırakın."
            )
        if "0DB0:0076" in direct_hid_ids and (msi_ml_service_running or ledkeeper_running):
            # MSI Center's Mystic Light service keeps re-writing the onboard zones (0x50 report)
            # many times per second, so the direct HID colour is overwritten almost instantly.
            conflicts.append(
                {
                    "id": "msi_mystic_light_override",
                    "severity": "warn",
                    "title": "MSI Center Anakart Rengini Eziyor",
                    "description": (
                        "MSI Center (Mystic Light) arka planda anakart RGB'sine sürekli kendi efektini yazıyor. "
                        "Anakart ve fanlar doğrudan USB HID ile, ekran kartı doğrudan I2C ile kontrol edildiği için "
                        "Mystic Light servislerini durdurun."
                    ),
                    "action": "stop_msi_mystic_light",
                    "button_label": "Mystic Light Servisini Durdur",
                }
            )
            notes.append(
                "MSI Center (Mystic Light) çalışıyor ve anakart RGB'sini sürekli eziyor; eşitleme için Mystic Light'ı durdurun."
            )
        elif msi_lk_exe is not None and any(
            d.get("category") == "gpu" and d.get("ecosystem") == "msi_lightkeeper" and d.get("control") == "pending"
            for d in devices
        ):
            conflicts.append(
                {
                    "id": "msi_ledkeeper",
                    "severity": "info",
                    "title": "MSI Ekran Kartı RGB Servisi Kapalı",
                    "description": "MSI ekran kartı RGB eşitlemesi için Mystic Light (LEDKeeper2) servisi başlatılmalı.",
                    "action": "start_msi_ledkeeper",
                    "button_label": "Mystic Light Servisini Aç",
                }
            )
        self._scan_note = " ".join(notes)

        cfg = custom_cfg or {}
        bridges = {
            "direct_hid": {
                "name": "Doğrudan USB HID Sürücüsüz Köprü (Razer + GamePower + SinoWealth)",
                "available": len(direct_hid_ids) > 0,
                "installed": True,
                "status": (
                    f"Aktif ({len(direct_hid_ids)} USB ekipman doğrudan bağlı)"
                    if direct_hid_ids
                    else "Uyumlu doğrudan HID cihaz bekleniyor"
                ),
            },
            "razer_chroma": {
                "name": "Razer Chroma SDK",
                "available": chroma_live,
                "installed": chroma_installed,
                "synapse_installed": self._chroma.find_synapse_exe() is not None,
                "status": (
                    "SDK hizmeti açık" if chroma_live else ("Kurulu ama hizmet kapalı" if chroma_installed else "Bulunamadı")
                ),
            },
            "openrgb": {
                "name": "OpenRGB SDK Köprüsü (Çoklu Marka Klavye + Mouse)",
                "available": openrgb_live,
                "installed": openrgb_exe is not None,
                "exe_path": str(openrgb_exe) if openrgb_exe else "",
                "status": "Aktif (6742 Portu Bağlı)" if openrgb_live else ("Kurulu (Başlatılabilir)" if openrgb_exe else "Kurulu Değil"),
            },
            "steelseries": {
                "name": "SteelSeries GG (GameSense)",
                "available": steelseries_live,
                "installed": self._steelseries.is_installed(),
                "status": "Aktif" if steelseries_live else (
                    "Kurulu ama GG kapalı" if self._steelseries.is_installed() else "Kurulu Değil"
                ),
            },
            "logitech": {
                "name": "Logitech G HUB (LED SDK)",
                "available": logitech_installed,
                "status": "Kurulu (G HUB açık olmalı)" if logitech_installed else "Kurulu Değil",
            },
            "windows_lighting": {
                "name": "Windows Dinamik Aydınlatma (yalnızca HID LampArray cihazlar)",
                "available": os.name == "nt",
                "status": "Ayar yazılır, yalnızca destekleyen cihazlar uygular",
            },
            "msi_lightkeeper": {
                "name": "MSI Mystic Light (LightKeeper SDK)",
                "available": ledkeeper_running and lightkeeper_live,
                "installed": msi_lk_exe is not None,
                "status": (
                    "Aktif (RTX GPU & Mystic Light bağlı)"
                    if (ledkeeper_running and lightkeeper_live)
                    else ("Kurulu (LEDKeeper2 kapalı)" if msi_lk_exe is not None else "Kurulu Değil")
                ),
            },
            "msi_gpu_i2c": {
                "name": "Doğrudan MSI GPU I2C (NvAPI NV5000)",
                "available": nv_gpu is not None,
                "installed": nv_gpu is not None,
                "status": f"Aktif ({nv_gpu['name']})" if nv_gpu is not None else "Uyumlu MSI NVIDIA GPU bekleniyor",
            },
        }

        result = {
            "devices": devices,
            "drivers": drivers,
            "bridges": bridges,
            "conflicts": conflicts,
            "custom_keyboard_driver": str(cfg.get("keyboard_driver_path") or ""),
            "custom_mouse_driver": str(cfg.get("mouse_driver_path") or ""),
            "custom_drivers": list(cfg.get("custom_drivers") or []),
            "tuning": get_input_tuning(),
            "note": self._scan_note,
            "active_rgb": dict(self._state),
            "last_sync": dict(self._last_sync_result),
        }
        self._scan_cache = {"ts": now, "data": result}
        return result

    def start_openrgb_server(self, admin: bool = False) -> dict[str, Any]:
        """Start OpenRGB (minimised to tray) with its SDK server so the panel can drive RGB.

        admin=True relaunches it elevated (UAC prompt on the PC). OpenRGB needs
        admin rights to reach SMBus/I2C, i.e. GPU, RAM and some motherboard RGB.
        """
        if admin:
            return self._start_openrgb_elevated()
        if self._openrgb.is_available():
            return {"ok": True, "running": True, "message": "OpenRGB SDK sunucusu zaten aktif."}
        exe = _find_openrgb_exe()
        if exe is None:
            if self._install.get("state") == "running":
                return {"ok": False, "running": False, "message": "OpenRGB kurulumu hâlâ sürüyor, biraz bekleyin."}
            return {"ok": False, "running": False, "message": "OpenRGB kurulu değil. Önce 'OpenRGB Kur' butonuna basın."}
        try:
            subprocess.Popen(
                [str(exe), "--server", "--server-port", "6742", "--gui", "--startminimized"],
                cwd=str(exe.parent),
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            # OpenRGB scans hardware before opening the SDK port; this can take several seconds.
            for _ in range(40):
                time.sleep(0.25)
                if self._openrgb.is_available():
                    self._scan_cache["ts"] = 0.0
                    return {"ok": True, "running": True, "message": "OpenRGB başlatıldı ve bağlandı."}
            self._scan_cache["ts"] = 0.0
            return {
                "ok": True,
                "running": False,
                "message": "OpenRGB açıldı, cihaz taraması sürüyor. Birkaç saniye sonra rengi uygulayın.",
            }
        except Exception as exc:
            return {"ok": False, "running": False, "message": f"OpenRGB başlatılamadı: {exc}"}

    def _start_openrgb_elevated(self) -> dict[str, Any]:
        exe = _find_openrgb_exe()
        if exe is None:
            return {"ok": False, "running": False, "message": "OpenRGB kurulu değil. Önce 'OpenRGB Kur' butonuna basın."}
        if os.name != "nt":
            return {"ok": False, "running": False, "message": "Yönetici başlatma yalnızca Windows'ta desteklenir."}
        # A non-elevated instance holds port 6742; stop it so the elevated one can bind.
        subprocess.run(
            ["taskkill", "/IM", "OpenRGB.exe", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(12):
            if not self._openrgb.is_available():
                break
            time.sleep(0.25)
        params = "--server --server-port 6742 --gui --startminimized"
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), params, str(exe.parent), 7)
        if int(rc) <= 32:
            return {
                "ok": False,
                "running": False,
                "message": "Yönetici izni verilmedi. PC'deki Windows izin penceresinde 'Evet' deyin.",
            }
        self._openrgb_elevated = True
        for _ in range(60):  # elevated scan includes SMBus/I2C and takes longer
            time.sleep(0.25)
            if self._openrgb.is_available():
                self._scan_cache["ts"] = 0.0
                return {"ok": True, "running": True, "message": "OpenRGB yönetici olarak başlatıldı (GPU/RAM RGB dahil)."}
        self._scan_cache["ts"] = 0.0
        return {
            "ok": True,
            "running": False,
            "message": "OpenRGB yönetici olarak açılıyor; donanım taraması sürüyor, birkaç saniye sonra yenileyin.",
        }

    def install_status(self) -> dict[str, Any]:
        info = dict(self._install)
        info["installed"] = _find_openrgb_exe() is not None
        info["running"] = self._openrgb.is_available()
        return info

    def install_openrgb_winget(self) -> dict[str, Any]:
        """Install OpenRGB with winget in the background and track the real outcome."""
        if _find_openrgb_exe() is not None:
            res = self.start_openrgb_server()
            self._install = {"state": "done", "message": "OpenRGB zaten kurulu. " + res["message"]}
            return {"ok": True, **self.install_status()}
        if self._install.get("state") == "running":
            return {"ok": True, **self.install_status()}
        winget = _find_winget()
        if not winget:
            self._install = {
                "state": "failed",
                "message": "Bu bilgisayarda winget yok. OpenRGB'yi https://openrgb.org adresinden kurun.",
            }
            return {"ok": False, **self.install_status()}

        cmd = [
            winget, "install", "-e", "--id", OPENRGB_WINGET_ID, "--silent",
            "--accept-source-agreements", "--accept-package-agreements", "--disable-interactivity",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            self._install = {"state": "failed", "message": f"Kurulum başlatılamadı: {exc}"}
            return {"ok": False, **self.install_status()}

        self._install = {
            "state": "running",
            "message": "OpenRGB indiriliyor ve kuruluyor. PC'de Windows izin penceresi çıkarsa 'Evet' deyin.",
        }

        def _wait() -> None:
            out, _ = proc.communicate()
            lines = [ln.strip() for ln in (out or b"").decode("utf-8", errors="replace").splitlines() if ln.strip()]
            if _find_openrgb_exe() is not None:
                started = self.start_openrgb_server()
                self._install = {"state": "done", "message": "OpenRGB kuruldu. " + started["message"]}
            else:
                detail = " ".join(lines[-2:])
                self._install = {
                    "state": "failed",
                    "exit_code": proc.returncode,
                    "message": "OpenRGB kurulamadı"
                    + (f": {detail}" if detail else f" (kod {proc.returncode}).")
                    + " Windows izin penceresi reddedildiyse tekrar deneyin.",
                }
            self._scan_cache["ts"] = 0.0

        threading.Thread(target=_wait, daemon=True, name="openrgb-install").start()
        return {"ok": True, **self.install_status()}

    def launch_driver_exe(self, exe_path: str) -> dict[str, Any]:
        cleaned = (exe_path or "").strip().strip('"')
        if not cleaned:
            raise ValueError("Sürücü dosya yolu boş.")
        p = Path(cleaned)
        if not p.is_file() or p.suffix.lower() not in (".exe", ".lnk", ".bat", ".cmd"):
            raise ValueError(f"Geçerli çalıştırılabilir dosya bulunamadı: {cleaned}")
        os.startfile(str(p))  # type: ignore[attr-defined]
        return {"ok": True, "launched": p.name}

    def _push_single_rgb(
        self,
        r: int,
        g: int,
        b: int,
        brightness: int,
        target: str,
        off: bool = False,
        write_registry: bool = True,
        mode: str = "static",
    ) -> dict[str, Any]:
        wdl_blocks_razer = _is_windows_lighting_blocking_razer()
        chroma_apps_enabled = _is_razer_chroma_apps_enabled()
        chroma_res = self._chroma.apply_color(r, g, b, target=target, off=off)
        if wdl_blocks_razer and chroma_res.get("ok"):
            chroma_res["blocked_by_windows_lighting"] = True
        if not chroma_apps_enabled and chroma_res.get("ok"):
            chroma_res["chroma_connect_disabled"] = True

        chroma_owns_razer = (
            bool(chroma_res.get("ok"))
            and not wdl_blocks_razer
            and chroma_apps_enabled
            and target in ("all", "mouse", "keyboard")
        )
        openrgb_avail = self._openrgb.is_available()

        direct_skip_vids: set[str] = set()
        if chroma_owns_razer or ((wdl_blocks_razer or not chroma_apps_enabled) and openrgb_avail):
            direct_skip_vids.add("1532")
        openrgb_skip_vids: set[str] = {"1532"} if chroma_owns_razer else set()

        direct_res = self._direct_hid.apply_color(
            r,
            g,
            b,
            brightness=brightness,
            target=target,
            off=off,
            mode=mode,
            persist=write_registry,
            skip_vids=direct_skip_vids,
        )
        handled_vid_pids = {str(vp).upper() for vp in (direct_res.get("vid_pids") or []) if vp}

        if openrgb_avail:
            openrgb_res = self._openrgb.apply_color(
                0 if off else r,
                0 if off else g,
                0 if off else b,
                target=target,
                skip_vid_pids=handled_vid_pids,
                skip_vids=openrgb_skip_vids,
                prefer_persistent_mode=(mode == "static" and not off),
            )
            if (
                openrgb_res.get("ok")
                and not openrgb_res.get("count")
                and not direct_res.get("ok")
                and not chroma_res.get("ok")
            ):
                openrgb_res["error"] = "OpenRGB açık ama bu hedefe uyan RGB cihaz bulamadı."
        else:
            openrgb_res = {
                "ok": False,
                "count": 0,
                "devices": [],
                "error": (
                    ""
                    if (direct_res.get("ok") or chroma_res.get("ok"))
                    else ("OpenRGB çalışmıyor" + ("" if _find_openrgb_exe() else " (kurulu değil)") + ".")
                ),
            }
        if direct_res.get("ok") and not chroma_res.get("ok"):
            chroma_res.pop("error", None)

        out = (0, 0, 0) if off else (r, g, b)
        steel_res = self._steelseries.apply_color(*out, target=target)
        logi_res = self._logitech.apply_color(*out, target=target)
        msi_gpu_res = self._msi_gpu.apply_color(r, g, b, brightness=brightness, target=target, off=off, mode=mode)
        if "0DB0:0076" in handled_vid_pids and msi_gpu_res.get("ok"):
            # Board + GPU are already driven directly; poking LightKeeper only makes MSI Center
            # re-assert its own lighting over our HID writes.
            msi_lk_res: dict[str, Any] = {"ok": False, "skipped": True}
        else:
            msi_lk_res = self._msi_lk.apply_color(*out, target=target, off=off)
        # Registry writes are only for one-shot colours, not 6x/second animation frames.
        win_ok = _apply_windows_dynamic_lighting(r, g, b, brightness, off=off) if write_registry else False

        results = (chroma_res, openrgb_res, steel_res, logi_res, msi_lk_res, msi_gpu_res)
        hints = [str(res["error"]) for res in results if res.get("error")]
        changed = (
            bool(direct_res.get("ok"))
            or bool(chroma_res.get("ok"))
            or int(openrgb_res.get("count") or 0) > 0
            or bool(steel_res.get("ok"))
            or bool(logi_res.get("ok"))
            or bool(msi_lk_res.get("ok"))
            or bool(msi_gpu_res.get("ok"))
        )
        summary = {
            "direct_hid": direct_res,
            "razer_chroma": chroma_res,
            "openrgb": openrgb_res,
            "steelseries": steel_res,
            "logitech": logi_res,
            "msi_lightkeeper": msi_lk_res,
            "msi_gpu_i2c": msi_gpu_res,
            "windows_lighting": win_ok,
            "changed": changed,
            "hints": hints,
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
        clean_target = target if target in ("all", "keyboard", "mouse", "case") else "all"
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
            res = self._push_single_rgb(r, g, b, clean_bri, clean_target, off=False, mode="static")
            if int((res.get("openrgb") or {}).get("count") or 0) > 0:
                self._scan_cache["ts"] = 0.0
                ka_skip_vp = {
                    str(vp).upper()
                    for vp in ((res.get("direct_hid") or {}).get("vid_pids") or [])
                    if vp
                }
                chroma_info = res.get("razer_chroma") or {}
                ka_skip_v = (
                    {"1532"}
                    if (
                        chroma_info.get("ok")
                        and not chroma_info.get("blocked_by_windows_lighting")
                        and not chroma_info.get("chroma_connect_disabled")
                        and clean_target in ("all", "mouse", "keyboard")
                    )
                    else set()
                )
                self._effect_stop.clear()

                def _keepalive_worker() -> None:
                    while not self._effect_stop.wait(1.2):
                        self._openrgb.apply_color(
                            r,
                            g,
                            b,
                            target=clean_target,
                            skip_vid_pids=ka_skip_vp,
                            skip_vids=ka_skip_v,
                            prefer_persistent_mode=False,
                        )

                self._effect_thread = threading.Thread(
                    target=_keepalive_worker, daemon=True, name="sqnova-rgb-keepalive"
                )
                self._effect_thread.start()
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
                    self._push_single_rgb(ar, ag, ab, clean_bri, clean_target, off=False, write_registry=False)
                    if self._effect_stop.wait(0.55):
                        break
                elif clean_mode == "spectrum":
                    rr, gg, bb = colorsys.hsv_to_rgb((phase % 1.0), 1.0, scale)
                    self._push_single_rgb(
                        int(rr * 255), int(gg * 255), int(bb * 255), clean_bri, clean_target, off=False, write_registry=False, mode="spectrum"
                    )
                    phase += 0.035
                    if self._effect_stop.wait(0.18):
                        break
                elif clean_mode == "breathing":
                    import math

                    w = (math.sin(phase) + 1.0) * 0.5
                    mr = int((base_r * w + sec_r * (1.0 - w)) * scale)
                    mg = int((base_g * w + sec_g * (1.0 - w)) * scale)
                    mb = int((base_b * w + sec_b * (1.0 - w)) * scale)
                    self._push_single_rgb(mr, mg, mb, clean_bri, clean_target, off=False, write_registry=False)
                    phase += 0.28
                    if self._effect_stop.wait(0.16):
                        break

        r0, g0, b0 = parse_hex_color(color_hex, clean_bri)
        first_res = self._push_single_rgb(r0, g0, b0, clean_bri, clean_target, off=False)
        self._effect_thread = threading.Thread(target=_anim_worker, daemon=True, name="sqnova-rgb-fx")
        self._effect_thread.start()
        return {"ok": True, "state": dict(self._state), "sync": first_res}

    def fix_conflict(self, action: str) -> dict[str, Any]:
        """Resolve a detected RGB driver conflict requested explicitly by the user."""
        act = (action or "").strip().lower()
        if act == "fix_razer_wdl":
            if os.name != "nt":
                return {"ok": False, "message": "Yalnızca Windows'ta desteklenir."}
            import winreg

            updated = 0
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting\Devices") as devs_key:
                    num_sub = winreg.QueryInfoKey(devs_key)[0]
                    sub_names = [winreg.EnumKey(devs_key, i) for i in range(num_sub)]
                for sub_name in sub_names:
                    if "VID_1532" not in sub_name.upper():
                        continue
                    dev_path = rf"Software\Microsoft\Lighting\Devices\{sub_name}"
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, dev_path, 0, winreg.KEY_SET_VALUE) as dk:
                            winreg.SetValueEx(dk, "AmbientLightingEnabled", 0, winreg.REG_DWORD, 0)
                        try:
                            with winreg.OpenKey(
                                winreg.HKEY_CURRENT_USER,
                                rf"{dev_path}\Providers",
                                0,
                                winreg.KEY_READ | winreg.KEY_SET_VALUE,
                            ) as pk:
                                first, _ = winreg.QueryValueEx(pk, "1")
                                if str(first).strip().lower() == "windowslighting":
                                    n_vals = winreg.QueryInfoKey(pk)[1]
                                    for vi in range(n_vals):
                                        vname, vdata, _ = winreg.EnumValue(pk, vi)
                                        if "razer" in str(vdata).lower() and vname != "1":
                                            winreg.SetValueEx(pk, "1", 0, winreg.REG_SZ, str(vdata))
                                            winreg.SetValueEx(pk, vname, 0, winreg.REG_SZ, str(first))
                                            break
                        except OSError:
                            pass
                        updated += 1
                    except OSError:
                        continue
            except OSError as exc:
                return {"ok": False, "message": f"Kayıt defteri güncellenemedi: {exc}"}
            self._scan_cache["ts"] = 0.0
            if updated == 0:
                return {"ok": False, "message": "Dinamik Aydınlatma altında Razer cihazı bulunamadı."}
            return {"ok": True, "message": f"{updated} Razer cihazı için Windows Dinamik Aydınlatma önceliği kapatıldı."}

        if act == "close_icue":
            if os.name != "nt":
                return {"ok": False, "message": "Yalnızca Windows'ta desteklenir."}
            try:
                subprocess.run(
                    ["taskkill", "/F", "/IM", "iCUE.exe"],
                    capture_output=True,
                    timeout=5.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception as exc:
                return {"ok": False, "message": f"iCUE kapatılamadı: {exc}"}
            self._scan_cache["ts"] = 0.0
            return {"ok": True, "message": "Corsair iCUE kapatıldı. RAM rengini tekrar uygulayabilirsiniz."}

        if act == "start_msi_ledkeeper":
            exe = self._msi_lk.find_ledkeeper_exe()
            if exe is None:
                return {"ok": False, "message": "LEDKeeper2.exe bulunamadı (MSI Center / Mystic Light kurulu değil)."}
            if not self._msi_lk.is_ledkeeper_running():
                try:
                    subprocess.Popen(
                        [str(exe)],
                        cwd=str(exe.parent),
                        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                    )
                    for _ in range(15):
                        time.sleep(0.2)
                        if self._msi_lk.is_ledkeeper_running():
                            break
                except Exception as exc:
                    return {"ok": False, "message": f"LEDKeeper2 başlatılamadı: {exc}"}
            running = self._msi_lk.is_ledkeeper_running()
            self._msi_lk.set_ledkeeper_running(running)
            self._scan_cache["ts"] = 0.0
            return {
                "ok": running,
                "message": "MSI Mystic Light (LEDKeeper2) başlatıldı." if running else "LEDKeeper2 başlatılamadı.",
            }

        if act == "stop_msi_mystic_light":
            if os.name != "nt":
                return {"ok": False, "message": "Yalnızca Windows'ta desteklenir."}
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            denied = False
            try:
                for svc in ("Mystic_Light_Service", "LightKeeperService"):
                    res = subprocess.run(
                        ["sc.exe", "stop", svc],
                        capture_output=True,
                        timeout=8.0,
                        creationflags=no_window,
                    )
                    # 5 = ERROR_ACCESS_DENIED (panel not elevated)
                    if res.returncode == 5:
                        denied = True
                subprocess.run(
                    ["taskkill", "/F", "/IM", "LEDKeeper2.exe"],
                    capture_output=True,
                    timeout=5.0,
                    creationflags=no_window,
                )
            except Exception as exc:
                return {"ok": False, "message": f"MSI Mystic Light durdurulamadı: {exc}"}
            self._msi_lk.set_ledkeeper_running(False)
            self._msi_lk.close()
            self._scan_cache["ts"] = 0.0
            if denied:
                return {
                    "ok": False,
                    "message": (
                        "Mystic Light servisi için yönetici izni gerekli. Paneli 'Start-Panel-Admin.bat' ile "
                        "yönetici olarak başlatıp tekrar deneyin veya MSI Center'ı kapatın."
                    ),
                }
            return {
                "ok": True,
                "message": "MSI Mystic Light durduruldu. Rengi tekrar uygulayın; anakart, fanlar ve ekran kartı eşitlenecek.",
            }

        if act == "close_razer_synapse":
            if os.name != "nt":
                return {"ok": False, "message": "Yalnızca Windows'ta desteklenir."}
            try:
                for img in ("RazerAppEngine.exe", "razerwdl.exe"):
                    subprocess.run(
                        ["taskkill", "/F", "/IM", img],
                        capture_output=True,
                        timeout=5.0,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
            except Exception as exc:
                return {"ok": False, "message": f"Razer Synapse kapatılamadı: {exc}"}
            self._scan_cache["ts"] = 0.0
            return {
                "ok": True,
                "message": "Razer Synapse kapatıldı. Mouse rengi OpenRGB / Doğrudan HID ile eşitlenecek.",
            }

        raise ValueError(f"Bilinmeyen çakışma çözümü: {act}")

    def shutdown(self) -> None:
        self._stop_effect_loop()
        self._chroma.close_session()
        self._steelseries.close()
        self._logitech.close()
        self._msi_lk.close()
