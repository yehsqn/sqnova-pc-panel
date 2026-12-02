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
    def _parse_controller_summary(data: bytes) -> dict[str, Any]:
        """Extract device type, name and LED count from OpenRGB ControllerData (protocol v0).

        This client never negotiates a protocol version, so the server always
        answers in the v0 layout. The LED count matters: OpenRGB silently drops
        an UPDATE_LEDS packet whose colour count exceeds the controller's LEDs.
        """
        if len(data) < 12:
            return {"type": -1, "name": "OpenRGB Device", "leds": 0}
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
        try:
            _str()  # description
            _str()  # version
            _str()  # serial
            location = _str()  # e.g. "HID: \?\hid#vid_1532&pid_006c&mi_00#..."
            num_modes = _u16()
            pos += 4  # active_mode
            for _ in range(num_modes):
                _str()  # mode name
                pos += 4 * 9  # value, flags, speed min/max, colors min/max, speed, direction, color_mode
                n_colors = _u16()  # (read first: `pos += _u16()` would use the stale pos)
                pos += 4 * n_colors
            num_zones = _u16()
            for _ in range(num_zones):
                _str()  # zone name
                pos += 4 * 4  # type, leds_min, leds_max, leds_count
                matrix_len = _u16()  # byte length incl. height/width
                pos += matrix_len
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
        return {"type": dev_type, "name": name or "RGB Device", "leds": leds, "vid_pid": vid_pid}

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

                    led_count = int(info.get("leds") or 0)
                    if led_count <= 0:
                        continue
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


# ---------------------------------------------------------------------------
# Windows 11 Dynamic Lighting Registry Sync
# ---------------------------------------------------------------------------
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

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting") as key:
            winreg.SetValueEx(key, "UseSystemAccentColor", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "EffectType", 0, winreg.REG_DWORD, 0)  # solid colour
            winreg.SetValueEx(key, "Brightness", 0, winreg.REG_DWORD, 0 if off else max(0, min(100, int(brightness))))
            winreg.SetValueEx(key, "Color", 0, winreg.REG_DWORD, 0xFF000000 | _rgb_to_bgr_int(r, g, b))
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
    """Controls Razer (VID_1532) and SinoWealth (VID_258A) RGB devices directly via Win32 hid.dll without drivers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def supported_vid_pids(self) -> dict[str, str]:
        """Return { 'VID:PID': 'razer_hid' | 'sinowealth_hid' } for currently attached controllable HID interfaces."""
        if os.name != "nt":
            return {}
        found: dict[str, str] = {}
        for item in self._enum_hid_interfaces():
            vid, pid, fl = item["vid"], item["pid"], item["feat_len"]
            key = f"{vid}:{pid}"
            if vid == "1532" and fl == 91:
                found[key] = "razer_hid"
            elif vid == "258A" and fl == 42:
                found[key] = "sinowealth_hid"
        return found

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
        if not hdev or hdev in (-1, 0xFFFFFFFFFFFFFFFF):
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
                if "vid_1532" not in plow and "vid_258a" not in plow:
                    continue
                h = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
                if not h or h in (-1, 0xFFFFFFFFFFFFFFFF):
                    continue
                try:
                    attr = _ATTR(Size=ctypes.sizeof(_ATTR))
                    if not hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                        continue
                    ppd = ctypes.c_void_p()
                    feat_len = 0
                    up = 0
                    if hid.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
                        caps = _CAPS()
                        hid.HidP_GetCaps(ppd, ctypes.byref(caps))
                        feat_len = int(caps.FeatureReportByteLength)
                        up = int(caps.UsagePage)
                        hid.HidD_FreePreparsedData(ppd)
                    if feat_len > 0:
                        items.append(
                            {
                                "vid": f"{attr.VendorID:04X}",
                                "pid": f"{attr.ProductID:04X}",
                                "path": path,
                                "feat_len": feat_len,
                                "usage_page": up,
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
    ) -> dict[str, Any]:
        if os.name != "nt":
            return {"ok": False, "devices": []}

        from ctypes import wintypes as wt

        hid = ctypes.windll.hid
        kernel32 = ctypes.windll.kernel32
        hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.ULONG]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

        with self._lock:
            interfaces = self._enum_hid_interfaces()
            updated: list[str] = []

            # 1) Razer Direct USB HID (91-byte Feature Report)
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
                if not h or h in (-1, 0xFFFFFFFFFFFFFFFF):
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
                    for tx in (0x1F, 0xFF, 0x3F):
                        st = self._razer_send_packet(h, tx, 0x0F, 0x02, ext_args)
                        if st == 0x02:
                            applied_this = True
                            break
                    if not applied_this:
                        st2 = self._razer_send_packet(h, 0xFF, 0x03, 0x01, cls_args)
                        if st2 == 0x02:
                            applied_this = True
                    if applied_this and model_name not in updated:
                        updated.append(model_name)
                finally:
                    kernel32.CloseHandle(h)

            # 2) SinoWealth Direct USB HID (VID_258A: Report 0x0A 42B + 0x0B 127B + 0x0C 1921B)
            sw_items = [it for it in interfaces if it["vid"] == "258A"]
            if sw_items and target in ("all", "keyboard"):
                by_len = {it["feat_len"]: it["path"] for it in sw_items}
                if 42 in by_len:
                    bri_step = 0 if (off or brightness <= 0 or (r == 0 and g == 0 and b == 0)) else max(1, min(4, int(round(brightness / 25.0))))
                    slot = 7 if mode == "spectrum" else _rgb_to_sinowealth_slot(r, g, b)
                    hw_mode = 0x06 if mode == "spectrum" else 0x01

                    # Update 0x0B 42-slot RGB palette if present
                    if 127 in by_len and not off:
                        hb = kernel32.CreateFileW(by_len[127], 0, 3, None, 3, 0, None)
                        if hb and hb not in (-1, 0xFFFFFFFFFFFFFFFF):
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
                        if hc and hc not in (-1, 0xFFFFFFFFFFFFFFFF):
                            try:
                                pkt_c = (ctypes.c_ubyte * 1921)()
                                pkt_c[0] = 0x0C
                                for i in range(1, 1921, 3):
                                    pkt_c[i], pkt_c[i + 1], pkt_c[i + 2] = r & 0xFF, g & 0xFF, b & 0xFF
                                hid.HidD_SetFeature(hc, pkt_c, 1921)
                            finally:
                                kernel32.CloseHandle(hc)

                    ha = kernel32.CreateFileW(by_len[42], 0, 3, None, 3, 0, None)
                    if ha and ha not in (-1, 0xFFFFFFFFFFFFFFFF):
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
                        finally:
                            kernel32.CloseHandle(ha)

            return {"ok": len(updated) > 0, "count": len(updated), "devices": updated}


class PeripheralHub:
    """Auto-discovers keyboards, mice, and drivers, and runs live RGB effects across ecosystems."""

    def __init__(self, initial_state: dict[str, Any] | None = None) -> None:
        self._chroma = RazerChromaClient()
        self._openrgb = OpenRGBMiniClient()
        self._steelseries = SteelSeriesGameSenseClient()
        self._logitech = LogitechLedClient()
        self._direct_hid = DirectUsbHidRgbClient()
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

        chroma_live = self._chroma.is_listening()
        chroma_installed = chroma_live or self._chroma.is_installed_or_listening()
        openrgb_exe = _find_openrgb_exe()
        openrgb_live = self._openrgb.is_available()

        steelseries_live = self._steelseries.is_installed() and self._steelseries.is_available()
        logitech_installed = self._logitech.is_installed()
        orgb_controllers = self._openrgb.list_controllers() if openrgb_live else []
        orgb_ids = {c["vid_pid"] for c in orgb_controllers if c.get("vid_pid")}
        direct_hid_ids = self._direct_hid.supported_vid_pids()
        for dev in devices:
            if dev["id"] in direct_hid_ids:
                dev["control"], dev["control_note"] = "direct_hid", "RGB kontrolü: Doğrudan USB HID (Sürücüsüz Aktif)"
            elif dev["id"] in orgb_ids:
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
            type_label = _ORGB_TYPE_LABELS.get(int(ctrl.get("type", -1)), "RGB Ekipman")
            devices.append(
                {
                    "id": ctrl.get("vid_pid") or f"openrgb-{idx}",
                    "vid": (ctrl.get("vid_pid") or ":").split(":")[0],
                    "pid": (ctrl.get("vid_pid") or ":").split(":")[1],
                    "brand": type_label,
                    "model": ctrl.get("name") or type_label,
                    "category": "hid",
                    "ecosystem": "openrgb",
                    "control": "openrgb",
                    "control_note": f"RGB kontrolü: OpenRGB ({type_label})",
                }
            )
        if openrgb_live and not self._openrgb_elevated:
            msi_present = any(d["vid"] in _MSI_VIDS for d in devices) or _has_msi_gpu()
            if msi_present:
                self._scan_note = (
                    "MSI ekran kartı / RAM RGB'si için OpenRGB'yi 'Yönetici Olarak Başlat' ile açın; "
                    "MSI Center (Mystic Light) açıksa kapatın."
                )

        cfg = custom_cfg or {}
        bridges = {
            "direct_hid": {
                "name": "Doğrudan USB HID Sürücüsüz Köprü (Razer + SinoWealth)",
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
        }

        result = {
            "devices": devices,
            "drivers": drivers,
            "bridges": bridges,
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
        chroma_res = self._chroma.apply_color(r, g, b, target=target, off=off)
        direct_res = self._direct_hid.apply_color(
            r, g, b, brightness=brightness, target=target, off=off, mode=mode, persist=write_registry
        )
        if self._openrgb.is_available():
            openrgb_res = self._openrgb.apply_color(0 if off else r, 0 if off else g, 0 if off else b, target=target)
            if openrgb_res.get("ok") and not openrgb_res.get("count") and not direct_res.get("ok"):
                openrgb_res["error"] = "OpenRGB açık ama bu hedefe uyan RGB cihaz bulamadı."
        else:
            openrgb_res = {
                "ok": False,
                "count": 0,
                "devices": [],
                "error": "" if direct_res.get("ok") else ("OpenRGB çalışmıyor" + ("" if _find_openrgb_exe() else " (kurulu değil)") + "."),
            }
        if direct_res.get("ok") and not chroma_res.get("ok"):
            chroma_res.pop("error", None)

        out = (0, 0, 0) if off else (r, g, b)
        steel_res = self._steelseries.apply_color(*out, target=target)
        logi_res = self._logitech.apply_color(*out, target=target)
        # Registry writes are only for one-shot colours, not 6x/second animation frames.
        win_ok = _apply_windows_dynamic_lighting(r, g, b, brightness, off=off) if write_registry else False

        results = (chroma_res, openrgb_res, steel_res, logi_res)
        hints = [str(res["error"]) for res in results if res.get("error")]
        changed = (
            bool(direct_res.get("ok"))
            or bool(chroma_res.get("ok"))
            or int(openrgb_res.get("count") or 0) > 0
            or bool(steel_res.get("ok"))
            or bool(logi_res.get("ok"))
        )
        summary = {
            "direct_hid": direct_res,
            "razer_chroma": chroma_res,
            "openrgb": openrgb_res,
            "steelseries": steel_res,
            "logitech": logi_res,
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

    def shutdown(self) -> None:
        self._stop_effect_loop()
        self._chroma.close_session()
        self._steelseries.close()
        self._logitech.close()
