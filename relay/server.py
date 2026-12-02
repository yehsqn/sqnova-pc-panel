"""Always-on Render cloud relay server bridging remote requests to the user's PC."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import secrets
from typing import Any

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

_HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}

_OFFLINE_HTML = """<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <meta http-equiv="refresh" content="5" />
  <title>sqnova PC Kontrol — Çevrimdışı</title>
  <style>
    *{box-sizing:border-box;}
    body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:radial-gradient(ellipse 80% 50% at 50% 0%,rgba(56,189,248,.14),transparent 65%),#060a14;color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding:20px;}
    .card{max-width:400px;width:100%;background:rgba(15,23,42,.82);border:1px solid rgba(148,163,184,.18);border-radius:20px;padding:28px 22px;text-align:center;box-shadow:0 24px 60px rgba(0,0,0,.45);}
    .pill{display:inline-flex;align-items:center;gap:8px;padding:6px 14px;border-radius:999px;background:rgba(244,63,94,.16);border:1px solid rgba(244,63,94,.4);color:#fecdd3;font-size:.82rem;font-weight:600;margin-bottom:14px;}
    .dot{width:8px;height:8px;border-radius:50%;background:#f43f5e;}
    h1{margin:0 0 8px;font-size:1.25rem;}
    p{margin:0 0 18px;color:#94a3b8;font-size:.9rem;line-height:1.45;}
    button{appearance:none;border:none;border-radius:12px;padding:11px 18px;background:linear-gradient(135deg,#38bdf8,#6366f1);color:#fff;font-weight:600;font-size:.9rem;cursor:pointer;width:100%;}
    .brand{margin-top:16px;font-size:.78rem;color:#94a3b8;}
  </style>
</head>
<body>
  <div class="card">
    <div class="pill"><span class="dot"></span><span>Bilgisayar Şu An Çevrimdışı</span></div>
    <h1>PC Bağlantısı Bekleniyor</h1>
    <p>Render kalıcı sunucusu açık, ancak evdeki bilgisayarınız kapalı veya uyku modunda. PC açıldığında otomatik bağlanacaktır (5 sn'de bir yenilenir).</p>
    <button onclick="location.reload()">Şimdi Yenile</button>
    <div class="brand">Bu bir <strong style="color:#f8fafc;">sqnova software</strong> ürünüdür.</div>
  </div>
</body>
</html>"""


def _is_blocked_local_path(path: str) -> bool:
    norm = "/" + path.lstrip("/")
    return norm == "/qr" or norm.startswith("/api/local/") or norm == "/api/local"


# Client-IP headers a visitor could forge. They are never passed on to the PC;
# the relay sets x-forwarded-for itself from a value it can trust.
_CLIENT_IP_HEADERS = {
    "x-forwarded-for",
    "x-forwarded-proto",
    "x-forwarded-host",
    "x-real-ip",
    "forwarded",
    "cf-connecting-ip",
    "true-client-ip",
}


def _client_ip_from_headers(headers: Any, direct: str) -> str:
    """Return the visitor IP as seen by Render's edge proxy.

    Render appends the real peer address to the END of X-Forwarded-For, while
    anything the visitor sent is kept at the front. Only the rightmost entry
    is trustworthy, so taking the first one would let a client pick its own
    IP and dodge the PC's per-IP PIN rate limit.
    """
    xff = (headers.get("x-forwarded-for") or "").strip()
    if xff:
        return xff.rsplit(",", 1)[-1].strip() or direct
    return direct


def create_relay_app(relay_secret: str | None = None) -> FastAPI:
    """Build the FastAPI relay server app for Render deployment."""
    secret = (relay_secret if relay_secret is not None else os.environ.get("RELAY_SECRET", "")).strip()
    app = FastAPI(title="sqnova PC Relay", version="1.0.0")

    state_lock = asyncio.Lock()
    relay_state: dict[str, Any] = {
        "agent_ws": None,
        "http_futures": {},
        "client_ws": {},
    }

    async def _send_to_agent(payload: dict[str, Any]) -> bool:
        ws: WebSocket | None = relay_state["agent_ws"]
        if ws is None:
            return False
        try:
            async with state_lock:
                await ws.send_text(json.dumps(payload))
            return True
        except Exception:
            return False

    @app.api_route("/relay/ping", methods=["GET", "HEAD"])
    async def relay_ping() -> dict[str, Any]:
        return {"ok": True, "pc_online": relay_state["agent_ws"] is not None}

    @app.websocket("/relay/agent")
    async def relay_agent(websocket: WebSocket) -> None:
        candidate = (websocket.query_params.get("secret") or "").strip()
        if not secret or not hmac.compare_digest(candidate, secret):
            await websocket.close(code=4403)
            return

        await websocket.accept()
        old_ws: WebSocket | None = relay_state["agent_ws"]
        relay_state["agent_ws"] = websocket
        if old_ws is not None and old_ws is not websocket:
            try:
                await old_ws.close(code=4000)
            except Exception:
                pass

        try:
            while True:
                event = await websocket.receive()
                if event["type"] == "websocket.disconnect":
                    break
                raw_bytes = event.get("bytes")
                if raw_bytes is not None:
                    if len(raw_bytes) >= 25 and raw_bytes[0] == 1:
                        sid = raw_bytes[1:25].rstrip(b"\x00").decode("ascii", errors="ignore")
                        cws = relay_state["client_ws"].get(sid)
                        if cws is not None:
                            try:
                                await cws.send_bytes(raw_bytes[25:])
                            except Exception:
                                pass
                    continue
                raw = event.get("text")
                if raw is None:
                    continue
                msg = json.loads(raw)
                mtype = msg.get("t")
                if mtype == "ping":
                    await _send_to_agent({"t": "pong"})
                elif mtype == "http_res":
                    req_id = msg.get("id")
                    fut = relay_state["http_futures"].pop(req_id, None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                elif mtype == "ws_text":
                    sid = msg.get("id")
                    cws = relay_state["client_ws"].get(sid)
                    if cws is not None:
                        try:
                            await cws.send_text(msg.get("data", ""))
                        except Exception:
                            pass
                elif mtype == "ws_bin":
                    sid = msg.get("id")
                    cws = relay_state["client_ws"].get(sid)
                    if cws is not None:
                        try:
                            data = base64.b64decode(msg.get("data_b64", ""))
                            await cws.send_bytes(data)
                        except Exception:
                            pass
                elif mtype == "ws_close":
                    sid = msg.get("id")
                    cws = relay_state["client_ws"].pop(sid, None)
                    if cws is not None:
                        try:
                            await cws.close(code=int(msg.get("code", 1000)))
                        except Exception:
                            pass
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            if relay_state["agent_ws"] is websocket:
                relay_state["agent_ws"] = None
                for fut in list(relay_state["http_futures"].values()):
                    if not fut.done():
                        fut.set_exception(ConnectionError("PC bağlantısı koptu"))
                relay_state["http_futures"].clear()
                for cws in list(relay_state["client_ws"].values()):
                    try:
                        await cws.close(code=1013)
                    except Exception:
                        pass
                relay_state["client_ws"].clear()

    @app.websocket("/{path:path}")
    async def proxy_ws(websocket: WebSocket, path: str) -> None:
        if _is_blocked_local_path(path):
            await websocket.close(code=4403)
            return
        if relay_state["agent_ws"] is None:
            await websocket.close(code=1013)
            return

        await websocket.accept()
        sid = secrets.token_hex(12)
        relay_state["client_ws"][sid] = websocket

        full_path = "/" + path.lstrip("/")
        if websocket.url.query:
            full_path = f"{full_path}?{websocket.url.query}"

        fwd_headers = [
            [k, v]
            for k, v in websocket.headers.items()
            if k.lower() in ("cookie", "authorization", "user-agent")
        ]
        direct_ip = websocket.client.host if websocket.client else "unknown"
        fwd_headers.append(["x-forwarded-for", _client_ip_from_headers(websocket.headers, direct_ip)])
        fwd_headers.append(["x-forwarded-proto", "https"])

        opened = await _send_to_agent({"t": "ws_open", "id": sid, "path": full_path, "headers": fwd_headers})
        if not opened:
            relay_state["client_ws"].pop(sid, None)
            await websocket.close(code=1013)
            return

        try:
            while True:
                event = await websocket.receive()
                if event["type"] == "websocket.disconnect":
                    break
                if event.get("text") is not None:
                    await _send_to_agent({"t": "ws_text", "id": sid, "data": event["text"]})
                elif event.get("bytes") is not None:
                    b64 = base64.b64encode(event["bytes"]).decode("ascii")
                    await _send_to_agent({"t": "ws_bin", "id": sid, "data_b64": b64})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            relay_state["client_ws"].pop(sid, None)
            await _send_to_agent({"t": "ws_close", "id": sid, "code": 1000})

    @app.api_route("/", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    async def proxy_http(request: Request, path: str = "") -> Response:
        if _is_blocked_local_path(path):
            return JSONResponse({"detail": "Bu uç noktaya yalnızca PC üzerinden yerel erişilebilir."}, status_code=403)

        if relay_state["agent_ws"] is None:
            if path.startswith("api/"):
                return JSONResponse({"detail": "Bilgisayar şu an çevrimdışı."}, status_code=503)
            return HTMLResponse(_OFFLINE_HTML, status_code=503)

        req_id = secrets.token_hex(12)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        relay_state["http_futures"][req_id] = fut

        body = await request.body()
        full_path = "/" + path.lstrip("/")
        if request.url.query:
            full_path = f"{full_path}?{request.url.query}"

        headers_list = [
            [k, v]
            for k, v in request.headers.items()
            if k.lower() not in _HOP_BY_HOP_HEADERS and k.lower() not in _CLIENT_IP_HEADERS
        ]
        direct_ip = request.client.host if request.client else "unknown"
        headers_list.append(["x-forwarded-for", _client_ip_from_headers(request.headers, direct_ip)])
        headers_list.append(["x-forwarded-proto", "https"])

        sent = await _send_to_agent(
            {
                "t": "http_req",
                "id": req_id,
                "method": request.method,
                "path": full_path,
                "headers": headers_list,
                "body_b64": base64.b64encode(body).decode("ascii"),
            }
        )
        if not sent:
            relay_state["http_futures"].pop(req_id, None)
            return JSONResponse({"detail": "Bilgisayar bağlantısı hazır değil."}, status_code=503)

        try:
            res_msg = await asyncio.wait_for(fut, timeout=30.0)
        except asyncio.TimeoutError:
            relay_state["http_futures"].pop(req_id, None)
            return JSONResponse({"detail": "Bilgisayar zamanında yanıt vermedi."}, status_code=504)
        except Exception:
            relay_state["http_futures"].pop(req_id, None)
            return JSONResponse({"detail": "Bilgisayar bağlantısı kesildi."}, status_code=502)

        resp_body = base64.b64decode(res_msg.get("body_b64", ""))
        resp = Response(content=resp_body, status_code=int(res_msg.get("status", 200)))
        for k, v in res_msg.get("headers", []):
            kl = k.lower()
            if kl in _HOP_BY_HOP_HEADERS or kl == "content-length":
                continue
            resp.headers.append(k, v)
        return resp

    return app


app = create_relay_app()
