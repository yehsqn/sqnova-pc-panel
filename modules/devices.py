"""Paired-device registry: per-device sessions, PC-side approval of new devices, and revocation."""

from __future__ import annotations

import ctypes
import os
import re
import secrets
import threading
import time
from typing import Any, Callable

PENDING_TTL_SECONDS = 90
MAX_PENDING = 3

_MB_YESNO = 0x04
_MB_ICONQUESTION = 0x20
_MB_SYSTEMMODAL = 0x1000
_MB_SETFOREGROUND = 0x10000
_MB_TOPMOST = 0x40000
_IDYES = 6


def describe_user_agent(ua: str) -> str:
    """Short human label for a browser user agent, e.g. 'iPhone · Safari'."""
    ua = ua or ""
    if "iPhone" in ua:
        device = "iPhone"
    elif "iPad" in ua:
        device = "iPad"
    elif "Android" in ua:
        m = re.search(r"Android [\d.]+; ([^;)]+?)(?: Build|\))", ua)
        device = m.group(1).strip() if m and m.group(1).strip() not in ("K", "wv") else "Android"
    elif "Windows" in ua:
        device = "Windows PC"
    elif "Macintosh" in ua:
        device = "Mac"
    elif "Linux" in ua:
        device = "Linux"
    else:
        device = "Cihaz"
    if "Edg/" in ua:
        browser = "Edge"
    elif "OPR/" in ua:
        browser = "Opera"
    elif "SamsungBrowser" in ua:
        browser = "Samsung Internet"
    elif "CriOS" in ua or "Chrome/" in ua:
        browser = "Chrome"
    elif "FxiOS" in ua or "Firefox/" in ua:
        browser = "Firefox"
    elif "Safari/" in ua:
        browser = "Safari"
    else:
        browser = ""
    return f"{device} · {browser}" if browser else device


def close_pc_prompt(title: str) -> None:
    """Dismiss an open approval box (decided elsewhere) by pressing its 'No' button.

    The worker then sees False, but decide() ignores it because the request
    is no longer pending.
    """
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0111, 7, 0)  # WM_COMMAND, IDNO
    except Exception:
        pass


def ask_on_pc(title: str, message: str, timeout_s: int = PENDING_TTL_SECONDS) -> bool | None:
    """Show a topmost Yes/No box on the PC. True = allow, False = deny, None = no answer / no desktop."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        fn = user32.MessageBoxTimeoutW  # undocumented but present since Windows XP
        fn.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_ushort, ctypes.c_uint]
        fn.restype = ctypes.c_int
        flags = _MB_YESNO | _MB_ICONQUESTION | _MB_SYSTEMMODAL | _MB_SETFOREGROUND | _MB_TOPMOST
        res = fn(None, message, title, flags, 0, int(timeout_s * 1000))
    except Exception:
        return None
    if res == _IDYES:
        return True
    if res == 7:  # IDNO
        return False
    return None  # 32000 = timed out


class DeviceStore:
    """Approved devices live in config.devices (persisted); pending requests stay in memory.

    A session token carries a device id ("did"). It is valid only while that
    device is still in the registry, so deleting a device logs it out
    everywhere. Tokens issued before this feature have no did; they keep
    working until "legacy sessions" are revoked once.
    """

    def __init__(self, config: Any, save: Callable[[], None], prompt: Callable[..., bool | None] = ask_on_pc) -> None:
        self._cfg = config
        self._save = save
        self._prompt = prompt
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._last_seen: dict[str, float] = {}
        self._prompt_lock = threading.Lock()  # one PC dialog at a time
        self.on_revoke: Callable[[str | None], None] = lambda did: None
        self._close_prompt: Callable[[str], None] = close_pc_prompt

    # ---- registry -------------------------------------------------------
    @property
    def _devices(self) -> dict[str, dict[str, Any]]:
        if not isinstance(self._cfg.devices, dict):
            self._cfg.devices = {}
        return self._cfg.devices

    def is_valid(self, did: str | None) -> bool:
        if did is None:
            return bool(self._cfg.legacy_sessions_allowed)
        return did in self._devices

    def touch(self, did: str | None) -> None:
        if did:
            self._last_seen[did] = time.time()

    def add(self, name: str, user_agent: str, ip: str, via: str) -> str:
        did = secrets.token_hex(8)
        with self._lock:
            self._devices[did] = {
                "name": (name or describe_user_agent(user_agent))[:60],
                "user_agent": (user_agent or "")[:300],
                "ip": ip,
                "created": int(time.time()),
                "via": via,
            }
        self._save()
        self.touch(did)
        return did

    def list(self) -> list[dict[str, Any]]:
        out = []
        for did, d in self._devices.items():
            seen = self._last_seen.get(did) or d.get("last_seen") or d.get("created")
            out.append({"id": did, **{k: v for k, v in d.items() if k != "user_agent"}, "last_seen": int(seen or 0)})
        out.sort(key=lambda x: x["last_seen"], reverse=True)
        return out

    def rename(self, did: str, name: str) -> bool:
        clean = (name or "").strip()[:60]
        with self._lock:
            if did not in self._devices or not clean:
                return False
            self._devices[did]["name"] = clean
        self._save()
        return True

    def revoke(self, did: str) -> bool:
        with self._lock:
            if did not in self._devices:
                return False
            self._devices.pop(did, None)
            self._last_seen.pop(did, None)
        self._save()
        self.on_revoke(did)
        return True

    def revoke_legacy(self) -> None:
        self._cfg.legacy_sessions_allowed = False
        self._save()
        self.on_revoke(None)

    def revoke_all_except(self, keep: str | None) -> int:
        with self._lock:
            victims = [d for d in self._devices if d != keep]
        for did in victims:
            self.revoke(did)
        if self._cfg.legacy_sessions_allowed:
            self.revoke_legacy()
        return len(victims)

    def persist_last_seen(self) -> None:
        with self._lock:
            for did, ts in self._last_seen.items():
                if did in self._devices:
                    self._devices[did]["last_seen"] = int(ts)

    # ---- pending approval -----------------------------------------------
    def _expire(self) -> None:
        now = time.time()
        for req in self._pending.values():
            if req["status"] == "pending" and now - req["created"] > PENDING_TTL_SECONDS:
                req["status"] = "expired"
        for rid in [r for r, req in self._pending.items() if now - req["created"] > PENDING_TTL_SECONDS + 300]:
            self._pending.pop(rid, None)

    def create_pending(self, name: str, user_agent: str, ip: str) -> dict[str, Any]:
        with self._lock:
            self._expire()
            active = [r for r in self._pending.values() if r["status"] == "pending"]
            if len(active) >= MAX_PENDING:
                raise RuntimeError("Çok fazla bekleyen cihaz isteği var. Biraz sonra tekrar deneyin.")
            rid = secrets.token_urlsafe(24)
            req = {
                "id": rid,
                "name": (name or describe_user_agent(user_agent))[:60],
                "user_agent": (user_agent or "")[:300],
                "ip": ip,
                "created": time.time(),
                "status": "pending",
                "did": None,
                "title": f"sqnova PC Panel — Yeni cihaz ({rid[:6]})",
            }
            self._pending[rid] = req
        threading.Thread(target=self._prompt_worker, args=(rid,), daemon=True, name="device-approval").start()
        return req

    def _prompt_worker(self, rid: str) -> None:
        with self._prompt_lock:
            req = self._pending.get(rid)
            if not req or req["status"] != "pending":
                return
            remaining = max(5, int(PENDING_TTL_SECONDS - (time.time() - req["created"])))
            answer = self._prompt(
                req["title"],
                f"Yeni bir cihaz bu bilgisayarı kontrol etmek istiyor.\n\n"
                f"Cihaz: {req['name']}\nIP adresi: {req['ip']}\n\n"
                f"PIN doğru girildi. Bu cihaza izin veriyor musunuz?\n"
                f"({remaining} saniye içinde yanıt verilmezse reddedilir.)",
                remaining,
            )
        if answer is True:
            self.decide(rid, True)
        elif answer is False:
            self.decide(rid, False)

    def decide(self, rid: str, approve: bool, via: str = "pc") -> dict[str, Any] | None:
        with self._lock:
            self._expire()
            req = self._pending.get(rid)
            if not req or req["status"] != "pending":
                return req
            if not approve:
                req["status"] = "denied"
        if via != "pc":
            self._close_prompt(req["title"])
        if not approve:
            return req
        did = self.add(req["name"], req["user_agent"], req["ip"], via=f"pin+{via}")
        with self._lock:
            req["did"] = did
            req["status"] = "approved"
        return req

    def get_pending(self, rid: str) -> dict[str, Any] | None:
        with self._lock:
            self._expire()
            return self._pending.get(rid)

    def claim(self, rid: str) -> str | None:
        """Hand the approved device id to the waiting client exactly once."""
        with self._lock:
            req = self._pending.get(rid)
            if not req or req["status"] != "approved" or not req.get("did"):
                return None
            req["status"] = "claimed"
            return req["did"]

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            self._expire()
            return [
                {"id": r["id"], "name": r["name"], "ip": r["ip"], "created": int(r["created"]),
                 "expires_in": max(0, int(PENDING_TTL_SECONDS - (time.time() - r["created"])))}
                for r in self._pending.values()
                if r["status"] == "pending"
            ]
