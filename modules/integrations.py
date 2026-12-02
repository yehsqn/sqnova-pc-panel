"""Integrations for PhoneBox Deck: Weather, OBS Studio WS v5, Webhooks, Docker, and Home Assistant."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
import subprocess
import time
from urllib.parse import urlparse
import uuid
from typing import Any

import httpx
import websockets

_WEATHER_CACHE: dict[str, dict[str, Any]] = {}
_MARKETS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_NEWS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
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


def _compute_moon_phase() -> dict[str, Any]:
    """Compute lunar illumination percentage and Turkish phase name."""
    ref = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - ref).total_seconds() / 86400.0
    cycle = 29.53058867
    phase = (days % cycle) / cycle
    illum = round((1.0 - math.cos(2.0 * math.pi * phase)) * 50.0)
    if phase < 0.06 or phase >= 0.94:
        name = "Yeni Ay"
    elif phase < 0.22:
        name = "Hilal (Büyüyen)"
    elif phase < 0.28:
        name = "İlk Dördün"
    elif phase < 0.47:
        name = "Şişkin Ay"
    elif phase < 0.53:
        name = "Dolunay"
    elif phase < 0.72:
        name = "Şişkin Ay (Küçülen)"
    elif phase < 0.78:
        name = "Son Dördün"
    else:
        name = "Küçülen Hilal"
    return {"phase_name": name, "illum_pct": illum, "phase": round(phase, 3)}


def _aqi_label_tr(score: int) -> str:
    if score <= 20:
        return "Çok İyi"
    if score <= 40:
        return "İyi"
    if score <= 60:
        return "Orta"
    if score <= 80:
        return "Kötü"
    return "Sağlıksız"


AUTO_CITY_VALUES = {"", "otomatik", "auto"}
_LOCATION_CACHE: dict[str, Any] = {}
_GEO_UA = {"User-Agent": "sqnova-pc-panel/1.0 (weather widget)"}


def is_auto_city(city: str | None) -> bool:
    return (city or "").strip().lower() in AUTO_CITY_VALUES


async def reverse_geocode(lat: float, lon: float) -> str:
    """City/district name for coordinates (OpenStreetMap Nominatim, Turkish names)."""
    try:
        async with httpx.AsyncClient(timeout=5.0, headers=_GEO_UA) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "format": "jsonv2", "zoom": 10, "accept-language": "tr"},
            )
            r.raise_for_status()
            addr = (r.json() or {}).get("address") or {}
            # "İlçe, İl" reads best for weather in Turkey; "city" is often just a neighbourhood there.
            province = addr.get("province") or addr.get("state") or addr.get("city")
            district = addr.get("district") or addr.get("town") or addr.get("county") or addr.get("city_district")
            if district and province and district != province:
                return f"{district}, {province}"
            if province or district:
                return str(province or district)
    except Exception:
        pass
    return "Konumum"


def _windows_location() -> dict[str, Any] | None:
    """Ask Windows Location (Wi-Fi/GPS positioning) for coordinates; None if disabled or denied."""
    if not hasattr(subprocess, "CREATE_NO_WINDOW"):
        return None
    script = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
        "[void][Windows.Devices.Geolocation.Geolocator,Windows.Devices.Geolocation,ContentType=WindowsRuntime];"
        "$m=([System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 "
        "-and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0];"
        "$g=New-Object Windows.Devices.Geolocation.Geolocator;"
        "$t=$m.MakeGenericMethod([Windows.Devices.Geolocation.Geoposition]).Invoke($null,@($g.GetGeopositionAsync()));"
        "if($t.Wait(6000)){$c=$t.Result.Coordinate.Point.Position;\"$($c.Latitude);$($c.Longitude)\"}"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=9, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.strip()
        lat_s, lon_s = out.splitlines()[-1].split(";")
        lat, lon = float(lat_s.replace(",", ".")), float(lon_s.replace(",", "."))
        if lat == 0 and lon == 0:
            return None
        return {"lat": lat, "lon": lon}
    except Exception:
        return None


async def detect_pc_location() -> dict[str, Any] | None:
    """PC location for 'automatic' weather: Windows Location first, then IP geolocation. Cached 6 h."""
    cached = _LOCATION_CACHE.get("pc")
    if cached and time.monotonic() - cached["ts"] < 6 * 3600:
        return dict(cached["data"])
    data: dict[str, Any] | None = None
    win = await asyncio.to_thread(_windows_location)
    if win:
        data = {**win, "name": await reverse_geocode(win["lat"], win["lon"]), "source": "pc"}
    else:
        try:
            async with httpx.AsyncClient(timeout=5.0, headers=_GEO_UA) as client:
                r = await client.get("https://ipwho.is/", params={"fields": "success,city,latitude,longitude"})
                j = r.json() or {}
            if j.get("success") and j.get("latitude") is not None:
                data = {"lat": float(j["latitude"]), "lon": float(j["longitude"]),
                        "name": str(j.get("city") or "Konumum"), "source": "ip"}
        except Exception:
            data = None
    if data:
        _LOCATION_CACHE["pc"] = {"ts": time.monotonic(), "data": data}
    return data


async def get_weather(city: str = "Istanbul", coords: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fetch current, hourly, 5-day forecast, sunrise/sunset, and AQI via Open-Meteo.

    With coords ({lat, lon, name}) the city lookup is skipped.
    """
    cleaned = (city or "Istanbul").strip()[:60] or "Istanbul"
    cache_key = f"@{coords['lat']:.2f},{coords['lon']:.2f}" if coords else cleaned.lower()
    now = time.monotonic()
    cached = _WEATHER_CACHE.get(cache_key)
    if cached and (now - float(cached.get("ts", 0.0))) < 900.0:
        return dict(cached["data"])

    try:
        async with httpx.AsyncClient(timeout=5.5) as client:
            if coords:
                lat = float(coords["lat"])
                lon = float(coords["lon"])
                resolved_name = str(coords.get("name") or "Konumum")
            else:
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

            wx_task = client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                    "hourly": "temperature_2m,weather_code",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,uv_index_max",
                    "forecast_days": 5,
                    "timezone": "auto",
                },
            )
            aqi_task = client.get(
                "https://air-quality-api.open-meteo.com/v1/air-quality",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "european_aqi,pm2_5,pm10,ozone,nitrogen_dioxide",
                },
            )
            wx, aqi_resp = await asyncio.gather(wx_task, aqi_task, return_exceptions=True)
            if isinstance(wx, Exception):
                raise wx
            wx.raise_for_status()
            wx_json = wx.json() or {}
            cur = wx_json.get("current") or {}
            code = int(cur.get("weather_code", 0) or 0)
            desc, icon = _WMO_CODES_TR.get(code, ("Değişken", "🌡️"))

            # Build next 8 hourly slots from current local time
            hourly_out: list[dict[str, Any]] = []
            hr = wx_json.get("hourly") or {}
            hr_times = hr.get("time") or []
            hr_temps = hr.get("temperature_2m") or []
            hr_codes = hr.get("weather_code") or []
            cur_time = str(cur.get("time") or "")
            start_idx = 0
            if cur_time and hr_times:
                for i, t_str in enumerate(hr_times):
                    if t_str >= cur_time[:13]:
                        start_idx = i
                        break
            for i in range(start_idx, min(len(hr_times), start_idx + 8)):
                c = int(hr_codes[i] if i < len(hr_codes) else 0)
                _, ico = _WMO_CODES_TR.get(c, ("", "🌡️"))
                hourly_out.append(
                    {
                        "hour": str(hr_times[i])[11:16],
                        "temp": round(float(hr_temps[i] if i < len(hr_temps) else 0.0)),
                        "icon": ico,
                    }
                )

            daily_out: list[dict[str, Any]] = []
            dy = wx_json.get("daily") or {}
            dy_times = dy.get("time") or []
            dy_codes = dy.get("weather_code") or []
            dy_max = dy.get("temperature_2m_max") or []
            dy_min = dy.get("temperature_2m_min") or []
            for i in range(min(5, len(dy_times))):
                c = int(dy_codes[i] if i < len(dy_codes) else 0)
                _, ico = _WMO_CODES_TR.get(c, ("", "🌡️"))
                daily_out.append(
                    {
                        "date": str(dy_times[i]),
                        "max": round(float(dy_max[i] if i < len(dy_max) else 0.0)),
                        "min": round(float(dy_min[i] if i < len(dy_min) else 0.0)),
                        "icon": ico,
                    }
                )

            sunrise = str((dy.get("sunrise") or [""])[0])[11:16]
            sunset = str((dy.get("sunset") or [""])[0])[11:16]
            uv_max = round(float((dy.get("uv_index_max") or [0.0])[0] or 0.0), 1)

            aqi_out: dict[str, Any] = {"available": False}
            if not isinstance(aqi_resp, Exception) and aqi_resp.status_code == 200:
                aq_cur = (aqi_resp.json() or {}).get("current") or {}
                score = int(round(float(aq_cur.get("european_aqi", 0) or 0)))
                aqi_out = {
                    "available": score > 0 or aq_cur.get("pm2_5") is not None,
                    "score": score,
                    "label": _aqi_label_tr(score),
                    "pm2_5": round(float(aq_cur.get("pm2_5", 0.0) or 0.0), 1),
                    "pm10": round(float(aq_cur.get("pm10", 0.0) or 0.0), 1),
                    "o3": round(float(aq_cur.get("ozone", 0.0) or 0.0), 1),
                    "no2": round(float(aq_cur.get("nitrogen_dioxide", 0.0) or 0.0), 1),
                }

            result = {
                "available": True,
                "city": resolved_name,
                "temp_c": round(float(cur.get("temperature_2m", 0.0)), 1),
                "feels_c": round(float(cur.get("apparent_temperature", 0.0)), 1),
                "humidity": int(cur.get("relative_humidity_2m", 0) or 0),
                "wind_kmh": round(float(cur.get("wind_speed_10m", 0.0)), 1),
                "condition": desc,
                "icon": icon,
                "hourly": hourly_out,
                "daily": daily_out,
                "sunrise": sunrise,
                "sunset": sunset,
                "uv_max": uv_max,
                "aqi": aqi_out,
                "moon": _compute_moon_phase(),
            }
            _WEATHER_CACHE[cache_key] = {"ts": now, "data": result}
            return dict(result)
    except Exception as exc:
        return {"available": False, "city": cleaned, "error": f"Hava durumu alınamadı: {exc}"}


async def get_markets_crypto() -> dict[str, Any]:
    """Fetch USD/EUR/GBP -> TRY forex sparklines & BTC/ETH/SOL prices (5-min cache)."""
    now = time.monotonic()
    cached = _MARKETS_CACHE.get("data")
    if cached is not None and (now - float(_MARKETS_CACHE.get("ts", 0.0))) < 300.0:
        return dict(cached)

    forex_items: list[dict[str, Any]] = []
    crypto_items: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=4.5) as client:
        # 1. Forex 10-day series from Frankfurter (ECB)
        try:
            end_dt = datetime.now(timezone.utc).date()
            start_dt = end_dt - timedelta(days=12)
            fx_resp = await client.get(f"https://api.frankfurter.app/{start_dt.isoformat()}..{end_dt.isoformat()}?from=EUR&to=TRY,USD,GBP")
            if fx_resp.status_code == 200:
                rates_map = (fx_resp.json() or {}).get("rates") or {}
                dates = sorted(rates_map.keys())
                if dates:
                    usd_try_hist = [round(rates_map[d]["TRY"] / max(0.0001, rates_map[d]["USD"]), 2) for d in dates if "TRY" in rates_map[d] and "USD" in rates_map[d]]
                    eur_try_hist = [round(rates_map[d]["TRY"], 2) for d in dates if "TRY" in rates_map[d]]
                    gbp_try_hist = [round(rates_map[d]["TRY"] / max(0.0001, rates_map[d]["GBP"]), 2) for d in dates if "TRY" in rates_map[d] and "GBP" in rates_map[d]]
                    for sym, hist in (("USD/TRY", usd_try_hist), ("EUR/TRY", eur_try_hist), ("GBP/TRY", gbp_try_hist)):
                        if hist:
                            cur = hist[-1]
                            prev = hist[-2] if len(hist) > 1 else cur
                            chg = round(((cur - prev) / max(0.0001, prev)) * 100.0, 2)
                            forex_items.append({"symbol": sym, "price": cur, "change_pct": chg, "spark": hist})
        except Exception:
            pass

        # 2. Crypto via CoinGecko, falling back to Binance public 24h ticker
        try:
            cg = await client.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "bitcoin,ethereum,solana", "vs_currencies": "usd", "include_24hr_change": "true"},
            )
            if cg.status_code == 200:
                d = cg.json() or {}
                for cid, sym in (("bitcoin", "BTC"), ("ethereum", "ETH"), ("solana", "SOL")):
                    if cid in d:
                        crypto_items.append(
                            {
                                "symbol": sym,
                                "price": round(float(d[cid].get("usd", 0.0)), 2),
                                "change_pct": round(float(d[cid].get("usd_24h_change", 0.0) or 0.0), 2),
                            }
                        )
        except Exception:
            pass

        if not crypto_items:
            try:
                bn = await client.get(
                    "https://api.binance.com/api/v3/ticker/24hr",
                    params={"symbols": '["BTCUSDT","ETHUSDT","SOLUSDT"]'},
                )
                if bn.status_code == 200:
                    for item in bn.json() or []:
                        sym = str(item.get("symbol") or "").replace("USDT", "")
                        crypto_items.append(
                            {
                                "symbol": sym,
                                "price": round(float(item.get("lastPrice", 0.0)), 2),
                                "change_pct": round(float(item.get("priceChangePercent", 0.0)), 2),
                            }
                        )
            except Exception:
                pass

    result = {"available": bool(forex_items or crypto_items), "forex": forex_items, "crypto": crypto_items}
    _MARKETS_CACHE["ts"] = now
    _MARKETS_CACHE["data"] = result
    return dict(result)


async def get_hacker_news(limit: int = 5) -> dict[str, Any]:
    """Fetch top Hacker News stories (10-min cache)."""
    now = time.monotonic()
    cached = _NEWS_CACHE.get("data")
    if cached is not None and (now - float(_NEWS_CACHE.get("ts", 0.0))) < 600.0:
        return dict(cached)

    stories: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            ids_resp = await client.get("https://hacker-news.firebaseio.com/v0/topstories.json")
            ids_resp.raise_for_status()
            top_ids = (ids_resp.json() or [])[: max(1, min(limit, 8))]
            item_resps = await asyncio.gather(
                *(client.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json") for sid in top_ids),
                return_exceptions=True,
            )
            for resp in item_resps:
                if isinstance(resp, Exception) or resp.status_code != 200:
                    continue
                obj = resp.json() or {}
                url = str(obj.get("url") or f"https://news.ycombinator.com/item?id={obj.get('id', '')}")
                dom = urlparse(url).netloc.replace("www.", "")
                stories.append(
                    {
                        "title": str(obj.get("title") or "")[:110],
                        "url": url,
                        "score": int(obj.get("score", 0) or 0),
                        "comments": int(obj.get("descendants", 0) or 0),
                        "domain": dom or "news.ycombinator.com",
                    }
                )
    except Exception:
        pass

    result = {"available": bool(stories), "stories": stories}
    _NEWS_CACHE["ts"] = now
    _NEWS_CACHE["data"] = result
    return dict(result)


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
