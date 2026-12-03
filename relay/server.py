"""Always-on Render cloud relay server bridging remote requests to the user's PC."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

try:  # package import on Render (uvicorn relay.server:app) and in tests
    from relay.accounts import LINK_CODE_TTL_SECONDS, SESSION_COOKIE, SESSION_TTL_SECONDS, AccountError, AccountService
    from relay.db import Database
    from relay.ids import MIN_PC_SECRET_LEN, PC_ID_RE, derive_pc_id
except ImportError:  # pragma: no cover - running the file directly
    from accounts import (  # type: ignore[no-redef]
        LINK_CODE_TTL_SECONDS,
        SESSION_COOKIE,
        SESSION_TTL_SECONDS,
        AccountError,
        AccountService,
    )
    from db import Database  # type: ignore[no-redef]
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
    <p style="margin:14px 0 0;"><a href="/pcs" style="color:#38bdf8;">Bilgisayarlarım</a></p>
    <div class="brand">Bu bir <strong style="color:#f8fafc;">sqnova software</strong> ürünüdür.</div>
  </div>
</body>
</html>"""


_PCS_HTML = (Path(__file__).resolve().parent / "pcs.html").read_text(encoding="utf-8")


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
# Identity headers only the PC-side bridge may set; anything a visitor sends is dropped.
_SQNOVA_HEADER_PREFIX = "x-sqnova-"


def _strip_session_cookie(cookie_header: str) -> str:
    """Drop the relay account cookie before forwarding: a PC must never see a user's relay session."""
    kept = []
    for part in cookie_header.split(";"):
        name = part.split("=", 1)[0].strip()
        if name and name != SESSION_COOKIE:
            kept.append(part.strip())
    return "; ".join(kept)


def _forwardable_headers(items: Any, allowed: set[str] | None = None) -> list[list[str]]:
    out: list[list[str]] = []
    for k, v in items:
        kl = k.lower()
        if kl in _HOP_BY_HOP_HEADERS or kl in _CLIENT_IP_HEADERS or kl.startswith(_SQNOVA_HEADER_PREFIX):
            continue
        if allowed is not None and kl not in allowed:
            continue
        if kl == "cookie":
            v = _strip_session_cookie(v)
            if not v:
                continue
        out.append([k, v])
    return out


def _is_https(request: Request | WebSocket) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme).split(",", 1)[0].strip() == "https"


class _Tenant:
    """One connected PC: its agent socket plus the requests and client sockets in flight."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.lock = asyncio.Lock()
        self.http_futures: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.client_ws: dict[str, WebSocket] = {}
        self.owner: dict[str, Any] | None = None  # account that owns this PC, if linked
        # False while the owner could not be read from the database: access is refused
        # (fail closed) instead of treating the PC as unlinked and open.
        self.owner_known = False
        self.hostname = ""

    async def send(self, payload: dict[str, Any]) -> bool:
        try:
            async with self.lock:
                await self.ws.send_text(json.dumps(payload))
            return True
        except Exception:
            return False


def create_relay_app(relay_secret: str | None = None, database_url: str | None = None) -> FastAPI:
    """Shared relay: many PCs, each reachable at /pc/<id>; optional legacy single-PC secret.

    Users sign in with an account (stored in DATABASE_URL: Postgres in production,
    SQLite locally). A PC linked to an account is reachable only by its owner.
    """
    secret = (relay_secret if relay_secret is not None else os.environ.get("RELAY_SECRET", "")).strip()
    app = FastAPI(title="sqnova PC Relay", version="3.0.0")
    tenants: dict[str, _Tenant] = {}
    accounts = AccountService(Database(database_url if database_url is not None else os.environ.get("DATABASE_URL")))
    app.state.accounts = accounts
    ready_lock = asyncio.Lock()
    ready = {"done": False}

    async def _ready() -> AccountService:
        if not ready["done"]:
            async with ready_lock:
                if not ready["done"]:
                    await accounts.init()
                    ready["done"] = True
        return accounts

    async def _current_user(conn: Request | WebSocket) -> dict[str, Any] | None:
        token = conn.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        return await (await _ready()).resolve_session(token)

    def _set_session(resp: Response, request: Request, token: str) -> None:
        resp.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_TTL_SECONDS,
            path="/",
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
        )

    async def _json_body(request: Request) -> dict[str, Any]:
        # JSON-only bodies: a cross-site form post cannot send application/json without CORS.
        if "application/json" not in (request.headers.get("content-type") or ""):
            raise AccountError("İstek biçimi geçersiz.")
        try:
            data = await request.json()
        except Exception as exc:
            raise AccountError("İstek biçimi geçersiz.") from exc
        return data if isinstance(data, dict) else {}

    def _err(exc: Exception, code: int = 400) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=code)

    async def _load_owner(tenant: _Tenant, pc_id: str) -> None:
        try:
            tenant.owner = await (await _ready()).pc_owner(pc_id)
            tenant.owner_known = True
            if tenant.owner is not None:
                await accounts.touch_pc(pc_id)
        except Exception:
            tenant.owner_known = False

    async def _authorize(
        tenant: _Tenant, pc_id: str, conn: Request | WebSocket
    ) -> tuple[str, dict[str, Any] | None]:
        """('ok'|'login'|'forbidden'|'unavailable', user). Unlinked PCs keep the old open behaviour."""
        if not tenant.owner_known:
            await _load_owner(tenant, pc_id)
            if not tenant.owner_known:
                return "unavailable", None
        if tenant.owner is None:
            return "ok", None
        user = await _current_user(conn)
        if user is None:
            return "login", None
        if user["id"] != tenant.owner["id"]:
            return "forbidden", user
        return "ok", user

    # -- account API ---------------------------------------------------------
    @app.post("/relay/account/register")
    async def account_register(request: Request) -> Response:
        svc = await _ready()
        ip = _client_ip_from_headers(request.headers, request.client.host if request.client else "")
        wait = svc.login_limiter.retry_after(f"ip:{ip}")
        if wait:
            return _err(AccountError(f"Çok fazla deneme. {wait} saniye sonra tekrar deneyin."), 429)
        try:
            body = await _json_body(request)
            user = await svc.register(str(body.get("email") or ""), str(body.get("password") or ""))
        except AccountError as exc:
            svc.login_limiter.fail(f"ip:{ip}")
            return _err(exc)
        token = await svc.create_session(user["id"], request.headers.get("user-agent", ""))
        resp = JSONResponse({"ok": True, "email": user["email"]})
        _set_session(resp, request, token)
        return resp

    @app.post("/relay/account/login")
    async def account_login(request: Request) -> Response:
        svc = await _ready()
        ip = _client_ip_from_headers(request.headers, request.client.host if request.client else "")
        try:
            body = await _json_body(request)
        except AccountError as exc:
            return _err(exc)
        email = str(body.get("email") or "").strip().lower()
        keys = (f"ip:{ip}", f"email:{email}")
        wait = svc.login_limiter.retry_after(*keys)
        if wait:
            return _err(AccountError(f"Çok fazla hatalı deneme. {wait} saniye sonra tekrar deneyin."), 429)
        user = await svc.authenticate(email, str(body.get("password") or ""))
        if user is None:
            svc.login_limiter.fail(*keys)
            return _err(AccountError("E-posta veya şifre hatalı."), 401)
        svc.login_limiter.reset(f"email:{email}")
        token = await svc.create_session(user["id"], request.headers.get("user-agent", ""))
        resp = JSONResponse({"ok": True, "email": user["email"]})
        _set_session(resp, request, token)
        return resp

    @app.post("/relay/account/logout")
    async def account_logout(request: Request) -> Response:
        svc = await _ready()
        await svc.delete_session(request.cookies.get(SESSION_COOKIE))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @app.get("/relay/account/me")
    async def account_me(request: Request) -> Response:
        user = await _current_user(request)
        if user is None:
            return _err(AccountError("Giriş yapılmamış."), 401)
        return JSONResponse({"id": user["id"], "email": user["email"]}, headers={"Cache-Control": "no-store"})

    @app.get("/relay/account/pcs")
    async def account_pcs(request: Request) -> Response:
        user = await _current_user(request)
        if user is None:
            return _err(AccountError("Giriş yapılmamış."), 401)
        pcs = await accounts.list_pcs(user["id"])
        for pc in pcs:
            t = tenants.get(pc["pc_id"])
            pc["online"] = t is not None
            if not pc["name"] and t is not None:
                pc["name"] = t.hostname
        return JSONResponse({"pcs": pcs}, headers={"Cache-Control": "no-store"})

    @app.post("/relay/account/pcs/link")
    async def account_link_pc(request: Request) -> Response:
        user = await _current_user(request)
        if user is None:
            return _err(AccountError("Giriş yapılmamış."), 401)
        key = f"user:{user['id']}"
        wait = accounts.link_limiter.retry_after(key)
        if wait:
            return _err(AccountError(f"Çok fazla hatalı kod. {wait} saniye sonra tekrar deneyin."), 429)
        try:
            body = await _json_body(request)
            code = str(body.get("code") or "")
            pending_pc = accounts.peek_link_code(code) or ""
            name = str(body.get("name") or "").strip() or (tenants[pending_pc].hostname if pending_pc in tenants else "")
            pc_id = await accounts.redeem_link_code(user["id"], code, name)
        except AccountError as exc:
            accounts.link_limiter.fail(key)
            return _err(exc)
        tenant = tenants.get(pc_id)
        if tenant is not None:
            tenant.owner = {"id": user["id"], "email": user["email"]}
            await tenant.send({"t": "linked", "owner": tenant.owner})
        return JSONResponse({"ok": True, "pc_id": pc_id})

    @app.post("/relay/account/pcs/{pc_id}/unlink")
    async def account_unlink_pc(pc_id: str, request: Request) -> Response:
        user = await _current_user(request)
        if user is None:
            return _err(AccountError("Giriş yapılmamış."), 401)
        if not PC_ID_RE.match(pc_id) or not await accounts.unlink_pc(pc_id, user["id"]):
            return _err(AccountError("Bilgisayar bulunamadı."), 404)
        tenant = tenants.get(pc_id)
        if tenant is not None:
            tenant.owner = None
            await tenant.send({"t": "unlinked"})
        return JSONResponse({"ok": True})

    @app.post("/relay/account/pcs/{pc_id}/rename")
    async def account_rename_pc(pc_id: str, request: Request) -> Response:
        user = await _current_user(request)
        if user is None:
            return _err(AccountError("Giriş yapılmamış."), 401)
        try:
            body = await _json_body(request)
            ok = PC_ID_RE.match(pc_id) is not None and await accounts.rename_pc(user["id"], pc_id, str(body.get("name") or ""))
        except AccountError as exc:
            return _err(exc)
        return JSONResponse({"ok": True}) if ok else _err(AccountError("Bilgisayar bulunamadı."), 404)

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
        tenant = tenants.get(pc_id)
        if tenant is not None and tenant.owner_known and tenant.owner is not None:
            # Linked PC: send signed-out visitors to the login page instead of a 401.
            user = await _current_user(request)
            if user is None:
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
            secure=_is_https(request),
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
        if pc_id != LEGACY_ID:
            await _load_owner(tenant, pc_id)
        else:
            tenant.owner_known = True
        old = tenants.get(pc_id)
        tenants[pc_id] = tenant
        if old is not None and old.ws is not websocket:
            try:
                await old.ws.close(code=4000)
            except Exception:
                pass
        hello: dict[str, Any] = {"t": "hello", "pc_id": None if pc_id == LEGACY_ID else pc_id}
        if tenant.owner_known:
            # Omitted when the database was unreachable, so the PC keeps its last known owner.
            hello["owner"] = tenant.owner
        await tenant.send(hello)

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
                elif mtype == "info":
                    tenant.hostname = str(msg.get("hostname") or "")[:80]
                elif mtype == "link_start":
                    if pc_id == LEGACY_ID:
                        await tenant.send(
                            {"t": "link_error", "error": "Bu bilgisayar eski tek-PC modunda; hesaba bağlamak için paylaşılan relay kullanılmalı."}
                        )
                    else:
                        code = (await _ready()).new_link_code(pc_id)
                        await tenant.send({"t": "link_code", "code": code, "expires_in": LINK_CODE_TTL_SECONDS})
                elif mtype == "unlink":
                    if pc_id != LEGACY_ID:
                        await (await _ready()).unlink_pc(pc_id)
                        tenant.owner = None
                        tenant.owner_known = True
                    await tenant.send({"t": "unlinked"})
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
        decision, user = await _authorize(tenant, pc_id, websocket)
        if decision != "ok":
            await websocket.close(code=4401 if decision == "login" else 4403 if decision == "forbidden" else 1013)
            return

        await websocket.accept()
        sid = secrets.token_hex(12)
        tenant.client_ws[sid] = websocket

        full_path = "/" + path.lstrip("/")
        if websocket.url.query:
            full_path = f"{full_path}?{websocket.url.query}"

        fwd_headers = _forwardable_headers(websocket.headers.items(), {"cookie", "authorization", "user-agent"})
        direct_ip = websocket.client.host if websocket.client else "unknown"
        fwd_headers.append(["x-forwarded-for", _client_ip_from_headers(websocket.headers, direct_ip)])
        fwd_headers.append(["x-forwarded-proto", "https"])

        open_msg: dict[str, Any] = {"t": "ws_open", "id": sid, "path": full_path, "headers": fwd_headers}
        if user is not None:
            open_msg["user"] = user
        if not await tenant.send(open_msg):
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

        decision, user = await _authorize(tenant, pc_id, request)
        if decision == "unavailable":
            return JSONResponse({"detail": "Hesap sunucusuna ulaşılamıyor, birazdan tekrar deneyin."}, status_code=503)
        if decision == "login":
            if path.startswith("api/") or request.method != "GET":
                return JSONResponse({"detail": "Bu bilgisayara erişmek için hesabınıza giriş yapın."}, status_code=401)
            return RedirectResponse("/pcs", status_code=302)
        if decision == "forbidden":
            return JSONResponse({"detail": "Bu bilgisayar başka bir hesaba bağlı."}, status_code=403)

        req_id = secrets.token_hex(12)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        tenant.http_futures[req_id] = fut

        body = await request.body()
        full_path = "/" + path.lstrip("/")
        if request.url.query:
            full_path = f"{full_path}?{request.url.query}"

        headers_list = _forwardable_headers(request.headers.items())
        direct_ip = request.client.host if request.client else "unknown"
        headers_list.append(["x-forwarded-for", _client_ip_from_headers(request.headers, direct_ip)])
        headers_list.append(["x-forwarded-proto", "https"])

        req_msg: dict[str, Any] = {
            "t": "http_req",
            "id": req_id,
            "method": request.method,
            "path": full_path,
            "headers": headers_list,
            "body_b64": base64.b64encode(body).decode("ascii"),
        }
        if user is not None:
            req_msg["user"] = user
        sent = await tenant.send(req_msg)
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
            # A PC may not set or clear the relay's own account cookie.
            if kl == "set-cookie" and str(v).split("=", 1)[0].strip() == SESSION_COOKIE:
                continue
            resp.headers.append(k, v)
        return resp

    return app


app = create_relay_app()
