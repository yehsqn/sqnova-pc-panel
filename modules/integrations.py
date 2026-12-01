"""Integrations for PhoneBox Deck: Weather, OBS Studio WS v5, Webhooks, Docker, and Home Assistant."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import re
import subprocess
import time
import uuid
from typing import Any

import httpx
import websockets

_WEATHER_CACHE: dict[str, dict[str, Any]] = {}
_CONTAINER_ID_RE = re.compile(r"^[a-zA-Z0-9_.-]{2,64}$")
_HA_ENTITY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")

_WMO_CODES_TR: dict[int, tuple[str, str]] = {
    0: ("Açık", "☀️"),
    1: ("Az Bulutlu", "🌤️"),
    2: ("Parçalı Bulutlu", "⛅"),
    3: ("Kapalı", "☁️"),
    45: ("Sisli", "🌫️"),
    48: ("Kırağılı Sis", "🌫️"),
    51: ("Hafif Çisenti", "🌦️"),
    53: ("Çisenti", "🌦️"),
    55: ("Yoğun Çisenti", "🌧️"),
    61: ("Hafif Yağmur", "🌧️"),
    63: ("Yağmurlu", "🌧️"),
    65: ("Şiddetli Yağmur", "⛈️"),
    71: ("Hafif Kar", "🌨️"),
    73: ("Karlı", "❄️"),
    75: ("Yoğun Kar", "❄️"),
    80: ("Sağanak", "🌦️"),
    81: ("Kuvvetli Sağanak", "🌧️"),
    82: ("Şiddetli Sağanak", "⛈️"),
    95: ("Gök Gürültülü", "⛈️"),
    96: ("Dolu & Fırtına", "⛈️"),
    99: ("Şiddetli Fırtına", "⛈️"),
}


async def get_weather(city: str = "Istanbul") -> dict[str, Any]:
    """Fetch current weather for a city using Open-Meteo with a 15-minute cache."""
    cleaned = (city or "Istanbul").strip()[:60] or "Istanbul"
    cache_key = cleaned.lower()
    now = time.monotonic()
    cached = _WEATHER_CACHE.get(cache_key)
    if cached and (now - float(cached.get("ts", 0.0))) < 900.0:
        return dict(cached["data"])

    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            geo = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": cleaned, "count": 1, "language": "tr", "format": "json"},
            )
            geo.raise_for_status()
            results = (geo.json() or {}).get("results") or []
            if not results:
                return {"available": False, "city": cleaned, "error": "Şehir bulunamadı."}

            loc = results[0]
            lat = loc["latitude"]
            lon = loc["longitude"]
            resolved_name = str(loc.get("name") or cleaned)

            wx = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                    "timezone": "auto",
                },
            )
            wx.raise_for_status()
            cur = (wx.json() or {}).get("current") or {}
            code = int(cur.get("weather_code", 0) or 0)
            desc, icon = _WMO_CODES_TR.get(code, ("Değişken", "🌡️"))
            result = {
                "available": True,
                "city": resolved_name,
                "temp_c": round(float(cur.get("temperature_2m", 0.0)), 1),
                "feels_c": round(float(cur.get("apparent_temperature", 0.0)), 1),
                "humidity": int(cur.get("relative_humidity_2m", 0) or 0),
                "wind_kmh": round(float(cur.get("wind_speed_10m", 0.0)), 1),
                "condition": desc,
                "icon": icon,
            }
            _WEATHER_CACHE[cache_key] = {"ts": now, "data": result}
            return dict(result)
    except Exception as exc:
        return {"available": False, "city": cleaned, "error": f"Hava durumu alınamadı: {exc}"}


class WebhookStore:
    """In-memory ring buffer for incoming webhook notifications and KPI values."""

    def __init__(self, maxlen: int = 30) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def add_event(
        self,
        *,
        title: str = "Webhook",
        message: str = "",
        level: str = "info",
        source: str = "external",
        value: str = "",
    ) -> dict[str, Any]:
        clean_level = level if level in ("info", "success", "warning", "error") else "info"
        item = {
            "id": uuid.uuid4().hex[:10],
            "title": (title or "Webhook").strip()[:80],
            "message": (message or "").strip()[:400],
            "level": clean_level,
            "source": (source or "external").strip()[:40],
            "value": (value or "").strip()[:40],
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self._events.appendleft(item)
        return dict(item)

    def list_events(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._events]

    def latest(self) -> dict[str, Any] | None:
        return dict(self._events[0]) if self._events else None

    def clear(self) -> None:
        self._events.clear()


def _obs_auth_string(password: str, salt: str, challenge: str) -> str:
    secret_hash = hashlib.sha256((password + salt).encode("utf-8")).digest()
    secret_b64 = base64.b64encode(secret_hash).decode("ascii")
    auth_hash = hashlib.sha256((secret_b64 + challenge).encode("utf-8")).digest()
    return base64.b64encode(auth_hash).decode("ascii")


async def _obs_session(obs_cfg: dict[str, Any]):
    host = str(obs_cfg.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    port = int(obs_cfg.get("port") or 4455)
    password = str(obs_cfg.get("password") or "")
    uri = f"ws://{host}:{port}"

    ws = await asyncio.wait_for(websockets.connect(uri, open_timeout=2.0), timeout=2.5)
    hello_raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
    hello = json.loads(hello_raw)
    if hello.get("op") != 0:
        await ws.close()
        raise RuntimeError("Geçersiz OBS WebSocket yanıtı.")

    hello_data = hello.get("d") or {}
    ident_d: dict[str, Any] = {"rpcVersion": int(hello_data.get("rpcVersion") or 1)}
    auth_info = hello_data.get("authentication")
    if isinstance(auth_info, dict):
        if not password:
            await ws.close()
            raise PermissionError("OBS WebSocket şifresi gerekiyor.")
        ident_d["authentication"] = _obs_auth_string(
            password,
            str(auth_info.get("salt") or ""),
            str(auth_info.get("challenge") or ""),
        )

    await ws.send(json.dumps({"op": 1, "d": ident_d}))
    identified_raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
    identified = json.loads(identified_raw)
    if identified.get("op") != 2:
        await ws.close()
        raise PermissionError("OBS kimlik doğrulaması başarısız.")
    return ws


async def _obs_request(ws, req_type: str, req_data: dict[str, Any] | None = None) -> dict[str, Any]:
    req_id = uuid.uuid4().hex[:10]
    payload: dict[str, Any] = {"op": 6, "d": {"requestType": req_type, "requestId": req_id}}
    if req_data:
        payload["d"]["requestData"] = req_data
    await ws.send(json.dumps(payload))

    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=2.5)
        msg = json.loads(raw)
        if msg.get("op") == 7 and (msg.get("d") or {}).get("requestId") == req_id:
            d = msg.get("d") or {}
            status_obj = d.get("requestStatus") or {}
            if not status_obj.get("result", False):
                raise RuntimeError(status_obj.get("comment") or f"OBS hatası: {req_type}")
            return d.get("responseData") or {}


async def obs_get_status(obs_cfg: dict[str, Any]) -> dict[str, Any]:
    """Query OBS Studio scenes, streaming state, and recording state via WebSocket v5."""
    if not obs_cfg.get("enabled", False):
        return {"connected": False, "enabled": False, "error": "OBS bağlantısı Bağlantılar menüsünden etkinleştirilmedi."}
    try:
        ws = await _obs_session(obs_cfg)
        try:
            scenes_res = await _obs_request(ws, "GetSceneList")
            stream_res = await _obs_request(ws, "GetStreamStatus")
            record_res = await _obs_request(ws, "GetRecordStatus")
        finally:
            await ws.close()

        scenes = [s.get("sceneName", "") for s in (scenes_res.get("scenes") or []) if s.get("sceneName")]
        scenes.reverse()
        return {
            "connected": True,
            "enabled": True,
            "current_scene": scenes_res.get("currentProgramSceneName") or "",
            "scenes": scenes,
            "streaming": bool(stream_res.get("outputActive", False)),
            "recording": bool(record_res.get("outputActive", False)),
            "record_paused": bool(record_res.get("outputPaused", False)),
        }
    except Exception as exc:
        return {"connected": False, "enabled": True, "error": f"OBS bağlı değil: {exc}"}


async def obs_run_action(obs_cfg: dict[str, Any], action: str, scene: str = "") -> dict[str, Any]:
    """Trigger an OBS Studio WebSocket v5 command and return updated status."""
    ws = await _obs_session(obs_cfg)
    try:
        if action == "set_scene":
            if not scene.strip():
                raise ValueError("Sahne adı boş olamaz.")
            await _obs_request(ws, "SetCurrentProgramScene", {"sceneName": scene.strip()})
        elif action == "toggle_stream":
            await _obs_request(ws, "ToggleStream")
        elif action == "toggle_record":
            await _obs_request(ws, "ToggleRecord")
        elif action == "toggle_record_pause":
            await _obs_request(ws, "ToggleRecordPause")
        elif action == "save_replay":
            await _obs_request(ws, "SaveReplayBuffer")
        elif action == "toggle_virtual_cam":
            await _obs_request(ws, "ToggleVirtualCam")
        else:
            raise ValueError(f"Desteklenmeyen OBS komutu: {action}")
    finally:
        await ws.close()
    return await obs_get_status(obs_cfg)


def list_docker_containers(enabled: bool = True) -> dict[str, Any]:
    """List local Docker containers safely without raising when Docker is absent."""
    if not enabled:
        return {"available": False, "containers": [], "error": "Docker izleme devre dışı."}
    try:
        proc = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            err = (proc.stderr or "").strip() or "Docker daemon çalışmıyor."
            return {"available": False, "containers": [], "error": err[:160]}

        containers: list[dict[str, str]] = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                containers.append(
                    {
                        "id": str(obj.get("ID") or "")[:16],
                        "name": str(obj.get("Names") or obj.get("ID") or ""),
                        "image": str(obj.get("Image") or ""),
                        "state": str(obj.get("State") or "").lower(),
                        "status": str(obj.get("Status") or ""),
                    }
                )
            except json.JSONDecodeError:
                continue
        return {"available": True, "containers": containers[:30]}
    except FileNotFoundError:
        return {"available": False, "containers": [], "error": "Docker CLI bulunamadı."}
    except Exception as exc:
        return {"available": False, "containers": [], "error": f"Docker hatası: {exc}"}


def control_docker_container(container_id: str, action: str) -> dict[str, Any]:
    """Run start, stop, or restart on a validated Docker container ID/name."""
    cid = (container_id or "").strip()
    if not _CONTAINER_ID_RE.fullmatch(cid):
        raise ValueError("Geçersiz konteyner adı veya kimliği.")
    if action not in ("start", "stop", "restart"):
        raise ValueError("Yalnızca start, stop veya restart desteklenir.")

    proc = subprocess.run(
        ["docker", action, cid],
        capture_output=True,
        text=True,
        timeout=12,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip() or f"Docker {action} başarısız.")
    return {"id": cid, "action": action, "ok": True}


async def ha_get_states(ha_cfg: dict[str, Any]) -> dict[str, Any]:
    """Fetch Home Assistant entity states via REST API."""
    if not ha_cfg.get("enabled", False):
        return {"connected": False, "entities": [], "error": "Home Assistant henüz etkinleştirilmedi."}
    base_url = str(ha_cfg.get("url") or "").strip().rstrip("/")
    token = str(ha_cfg.get("token") or "").strip()
    if not base_url.startswith(("http://", "https://")) or not token:
        return {"connected": False, "entities": [], "error": "Home Assistant URL ve Token gerekli."}

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    configured = [str(e).strip() for e in (ha_cfg.get("entities") or []) if _HA_ENTITY_RE.fullmatch(str(e).strip())]
    toggleable_domains = ("light.", "switch.", "fan.", "climate.", "cover.", "scene.", "script.", "sensor.")

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(f"{base_url}/api/states", headers=headers)
            resp.raise_for_status()
            all_items = resp.json() or []
            filtered: list[dict[str, Any]] = []
            for item in all_items:
                eid = str(item.get("entity_id") or "")
                if configured:
                    if eid not in configured:
                        continue
                elif not eid.startswith(toggleable_domains):
                    continue
                attrs = item.get("attributes") or {}
                filtered.append(
                    {
                        "entity_id": eid,
                        "name": str(attrs.get("friendly_name") or eid),
                        "state": str(item.get("state") or "unknown"),
                        "domain": eid.split(".", 1)[0],
                    }
                )
                if not configured and len(filtered) >= 12:
                    break
            return {"connected": True, "entities": filtered}
    except Exception as exc:
        return {"connected": False, "entities": [], "error": f"Home Assistant hatası: {exc}"}


async def ha_toggle_entity(ha_cfg: dict[str, Any], entity_id: str) -> dict[str, Any]:
    """Toggle a Home Assistant entity (switch, light, script, etc.)."""
    eid = (entity_id or "").strip()
    if not _HA_ENTITY_RE.fullmatch(eid):
        raise ValueError("Geçersiz Home Assistant entity_id.")
    base_url = str(ha_cfg.get("url") or "").strip().rstrip("/")
    token = str(ha_cfg.get("token") or "").strip()
    if not base_url.startswith(("http://", "https://")) or not token:
        raise ValueError("Home Assistant URL ve Token yapılandırılmamış.")

    domain = eid.split(".", 1)[0]
    service = "turn_on" if domain in ("scene", "script") else "toggle"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=4.0) as client:
        resp = await client.post(
            f"{base_url}/api/services/{domain}/{service}",
            headers=headers,
            json={"entity_id": eid},
        )
        resp.raise_for_status()
    return await ha_get_states(ha_cfg)
