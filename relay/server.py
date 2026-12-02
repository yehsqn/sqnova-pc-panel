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
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

try:  # package import on Render (uvicorn relay.server:app) and in tests
    from relay.ids import MIN_PC_SECRET_LEN, PC_ID_RE, derive_pc_id
except ImportError:  # pragma: no cover - running the file directly
    from ids import MIN_PC_SECRET_LEN, PC_ID_RE, derive_pc_id  # type: ignore[no-redef]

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
    <p style="margin:14px 0 0;"><a href="/pcs" style="color:#38bdf8;">Diğer bilgisayarlarım</a></p>
    <div class="brand">Bu bir <strong style="color:#f8fafc;">sqnova software</strong> ürünüdür.</div>
  </div>
</body>
</html>"""


_PCS_HTML = """<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
  <meta name="theme-color" content="#09090b" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-title" content="sqnova" />
  <link rel="manifest" href="/static/manifest.json" />
  <link rel="apple-touch-icon" href="/static/icon-180.png" />
  <title>sqnova — Bilgisayarlarım</title>
  <style>
    *{box-sizing:border-box}
    body{margin:0;min-height:100vh;background:#09090b;color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
      padding:calc(24px + env(safe-area-inset-top)) 18px 32px}
    h1{font-size:1.35rem;margin:0 0 4px}
    .sub{color:#94a3b8;font-size:.9rem;margin:0 0 20px}
    .list{display:flex;flex-direction:column;gap:10px;max-width:520px}
    .pc{display:flex;align-items:center;gap:12px;padding:14px;border-radius:14px;background:#141418;border:1px solid rgba(255,255,255,.08);
      text-decoration:none;color:inherit}
    .pc:active{transform:scale(.99)}
    .dot{width:10px;height:10px;border-radius:50%;background:#475569;flex-shrink:0}
    .dot.on{background:#00f5a0;box-shadow:0 0 10px rgba(0,245,160,.6)}
    .meta{flex:1;min-width:0}
    .name{font-weight:600;overflow-wrap:anywhere}
    .st{font-size:.8rem;color:#94a3b8;margin-top:2px}
    .rm{background:none;border:1px solid rgba(255,255,255,.12);color:#94a3b8;border-radius:10px;padding:6px 10px;font-size:.8rem}
    .empty,.help{max-width:520px;color:#94a3b8;font-size:.9rem;line-height:1.5;background:#141418;border:1px dashed rgba(255,255,255,.12);
      border-radius:14px;padding:16px}
    .help{margin-top:18px;border-style:solid}
    .brand{margin-top:22px;color:#64748b;font-size:.78rem}
  </style>
</head>
<body>
  <h1>Bilgisayarlarım</h1>
  <p class="sub">Bağlanmak istediğiniz bilgisayara dokunun.</p>
  <div id="list" class="list"></div>
  <div class="help"><strong style="color:#f8fafc">Yeni bilgisayar eklemek için</strong><br>
    O bilgisayarda sqnova panelini açın ve ekrandaki QR kodu telefonunuzun kamerasıyla okutun.
    Bilgisayar bu listeye eklenir, diğerleri silinmez.</div>
  <div class="brand">Bu bir <strong>sqnova software</strong> ürünüdür.</div>
<script>
(function(){
  const KEY = "pc_panel_saved_pcs";
  const esc = (t) => String(t || "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  function load(){ try { const l = JSON.parse(localStorage.getItem(KEY) || "[]"); return Array.isArray(l) ? l : []; } catch(_) { return []; } }
  function save(l){ try { localStorage.setItem(KEY, JSON.stringify(l)); } catch(_) {} }
  const box = document.getElementById("list");
  function render(online){
    const pcs = load().filter((p) => p.pc_id && /^[0-9a-f]{20}$/.test(p.pc_id));
    if (!pcs.length){ box.innerHTML = '<div class="empty">Henüz bilgisayar eklenmemiş.</div>'; return; }
    box.innerHTML = "";
    pcs.forEach((p) => {
      const on = online && online[p.pc_id];
      const a = document.createElement("a");
      a.className = "pc"; a.href = "/pc/" + p.pc_id + "/";
      a.innerHTML = '<span class="dot' + (on ? " on" : "") + '"></span><div class="meta"><div class="name">' + esc(p.hostname || "Bilgisayar") +
        '</div><div class="st">' + (online ? (on ? "Çevrimiçi" : "Kapalı veya uykuda") : "Durum kontrol ediliyor…") +
        (p.lastConnected ? " • son bağlantı " + esc(p.lastConnected) : "") + '</div></div><button class="rm" type="button">Kaldır</button>';
      a.querySelector(".rm").addEventListener("click", (e) => {
        e.preventDefault(); e.stopPropagation();
        if (!confirm((p.hostname || "Bu bilgisayar") + " listeden kaldırılsın mı?")) return;
        save(load().filter((x) => x.pc_id !== p.pc_id));
        try { localStorage.removeItem("pc_panel_token_" + location.origin + "_" + p.pc_id); } catch(_) {}
        render(online);
      });
      box.appendChild(a);
    });
  }
  render(null);
  const ids = load().map((p) => p.pc_id).filter(Boolean).join(",");
  if (ids) fetch("/relay/status?ids=" + encodeURIComponent(ids)).then((r) => r.json()).then((j) => render(j.online || {})).catch(() => render({}));
})();
</script>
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


PC_COOKIE = "sq_pc"
LEGACY_ID = "_legacy"


class _Tenant:
    """One connected PC: its agent socket plus the requests and client sockets in flight."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.lock = asyncio.Lock()
        self.http_futures: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.client_ws: dict[str, WebSocket] = {}

    async def send(self, payload: dict[str, Any]) -> bool:
        try:
            async with self.lock:
                await self.ws.send_text(json.dumps(payload))
            return True
        except Exception:
            return False


def create_relay_app(relay_secret: str | None = None) -> FastAPI:
    """Shared relay: many PCs, each reachable at /pc/<id>; optional legacy single-PC secret."""
    secret = (relay_secret if relay_secret is not None else os.environ.get("RELAY_SECRET", "")).strip()
    app = FastAPI(title="sqnova PC Relay", version="2.0.0")
    tenants: dict[str, _Tenant] = {}

    def _route(cookies: Any) -> str | None:
        pc = (cookies.get(PC_COOKIE) or "").strip()
        if PC_ID_RE.match(pc):
            return pc
        return LEGACY_ID if LEGACY_ID in tenants else None

    @app.api_route("/relay/ping", methods=["GET", "HEAD"])
    async def relay_ping() -> dict[str, Any]:
        return {"ok": True, "pc_online": bool(tenants), "pcs_online": len(tenants)}

    @app.get("/relay/status")
    async def relay_status(ids: str = "") -> dict[str, Any]:
        wanted = [i for i in ids.split(",") if PC_ID_RE.match(i)][:50]
        return {"online": {i: i in tenants for i in wanted}}

    @app.get("/pcs", response_class=HTMLResponse)
    async def pcs_page() -> HTMLResponse:
        return HTMLResponse(_PCS_HTML, headers={"Cache-Control": "no-store"})

    @app.api_route("/pc/{pc_id}", methods=["GET", "HEAD"])
    @app.api_route("/pc/{pc_id}/{rest:path}", methods=["GET", "HEAD"])
    async def select_pc(pc_id: str, request: Request, rest: str = "") -> Response:
        """Pick which PC this browser talks to, then continue at the same path on that PC."""
        if not PC_ID_RE.match(pc_id):
            return RedirectResponse("/pcs", status_code=302)
        target = "/" + rest.lstrip("/")
        if request.url.query:
            target = f"{target}?{request.url.query}"
        resp = RedirectResponse(target, status_code=302)
        resp.set_cookie(
            PC_COOKIE,
            pc_id,
            max_age=365 * 24 * 3600,
            path="/",
            samesite="lax",
            secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https",
        )
        return resp

    @app.websocket("/relay/agent")
    async def relay_agent(websocket: WebSocket) -> None:
        candidate = (websocket.query_params.get("secret") or "").strip()
        if secret and hmac.compare_digest(candidate, secret):
            pc_id = LEGACY_ID
        elif len(candidate) >= MIN_PC_SECRET_LEN:
            pc_id = derive_pc_id(candidate)
        else:
            await websocket.close(code=4403)
            return

        await websocket.accept()
        tenant = _Tenant(websocket)
        old = tenants.get(pc_id)
        tenants[pc_id] = tenant
        if old is not None and old.ws is not websocket:
            try:
                await old.ws.close(code=4000)
            except Exception:
                pass
        await tenant.send({"t": "hello", "pc_id": None if pc_id == LEGACY_ID else pc_id})

        try:
            while True:
                event = await websocket.receive()
                if event["type"] == "websocket.disconnect":
                    break
                raw_bytes = event.get("bytes")
                if raw_bytes is not None:
                    if len(raw_bytes) >= 25 and raw_bytes[0] == 1:
                        sid = raw_bytes[1:25].rstrip(b"\x00").decode("ascii", errors="ignore")
                        cws = tenant.client_ws.get(sid)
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
                    await tenant.send({"t": "pong"})
                elif mtype == "http_res":
                    fut = tenant.http_futures.pop(msg.get("id"), None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                elif mtype in ("ws_text", "ws_bin"):
                    cws = tenant.client_ws.get(msg.get("id"))
                    if cws is not None:
                        try:
                            if mtype == "ws_text":
                                await cws.send_text(msg.get("data", ""))
                            else:
                                await cws.send_bytes(base64.b64decode(msg.get("data_b64", "")))
                        except Exception:
                            pass
                elif mtype == "ws_close":
                    cws = tenant.client_ws.pop(msg.get("id"), None)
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
            if tenants.get(pc_id) is tenant:
                tenants.pop(pc_id, None)
            for fut in list(tenant.http_futures.values()):
                if not fut.done():
                    fut.set_exception(ConnectionError("PC bağlantısı koptu"))
            tenant.http_futures.clear()
            for cws in list(tenant.client_ws.values()):
                try:
                    await cws.close(code=1013)
                except Exception:
                    pass
            tenant.client_ws.clear()

    @app.websocket("/{path:path}")
    async def proxy_ws(websocket: WebSocket, path: str) -> None:
        if _is_blocked_local_path(path):
            await websocket.close(code=4403)
            return
        pc_id = _route(websocket.cookies)
        tenant = tenants.get(pc_id) if pc_id else None
        if tenant is None:
            await websocket.close(code=1013)
            return

        await websocket.accept()
        sid = secrets.token_hex(12)
        tenant.client_ws[sid] = websocket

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

        if not await tenant.send({"t": "ws_open", "id": sid, "path": full_path, "headers": fwd_headers}):
            tenant.client_ws.pop(sid, None)
            await websocket.close(code=1013)
            return

        try:
            while True:
                event = await websocket.receive()
                if event["type"] == "websocket.disconnect":
                    break
                if event.get("text") is not None:
                    await tenant.send({"t": "ws_text", "id": sid, "data": event["text"]})
                elif event.get("bytes") is not None:
                    b64 = base64.b64encode(event["bytes"]).decode("ascii")
                    await tenant.send({"t": "ws_bin", "id": sid, "data_b64": b64})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            tenant.client_ws.pop(sid, None)
            await tenant.send({"t": "ws_close", "id": sid, "code": 1000})

    @app.api_route("/", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    async def proxy_http(request: Request, path: str = "") -> Response:
        if _is_blocked_local_path(path):
            return JSONResponse({"detail": "Bu uç noktaya yalnızca PC üzerinden yerel erişilebilir."}, status_code=403)

        pc_id = _route(request.cookies)
        if pc_id is None and path in ("", "index.html"):
            return RedirectResponse("/pcs", status_code=302)
        tenant = tenants.get(pc_id) if pc_id else None
        if tenant is None:
            if path.startswith("api/"):
                return JSONResponse({"detail": "Bilgisayar şu an çevrimdışı."}, status_code=503)
            return HTMLResponse(_OFFLINE_HTML, status_code=503)

        req_id = secrets.token_hex(12)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        tenant.http_futures[req_id] = fut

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

        sent = await tenant.send(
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
            tenant.http_futures.pop(req_id, None)
            return JSONResponse({"detail": "Bilgisayar bağlantısı hazır değil."}, status_code=503)

        try:
            res_msg = await asyncio.wait_for(fut, timeout=30.0)
        except asyncio.TimeoutError:
            tenant.http_futures.pop(req_id, None)
            return JSONResponse({"detail": "Bilgisayar zamanında yanıt vermedi."}, status_code=504)
        except Exception:
            tenant.http_futures.pop(req_id, None)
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
