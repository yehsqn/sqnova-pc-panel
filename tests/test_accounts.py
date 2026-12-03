"""sqnova accounts: relay sign-in, PC linking, owner-only access and PC-side account auth."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from relay.accounts import AccountError, AccountService, hash_password, verify_password
from relay.db import Database


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ---------------------------------------------------------------------------
# Relay account service
# ---------------------------------------------------------------------------
def test_password_hash_roundtrip_and_tamper():
    h = hash_password("dogru-sifre-123")
    assert h.startswith("scrypt$") and "dogru-sifre-123" not in h
    assert verify_password("dogru-sifre-123", h)
    assert not verify_password("yanlis-sifre", h)
    assert not verify_password("dogru-sifre-123", "bozuk$hash")


def test_account_service_register_login_sessions_and_link_codes():
    async def scenario():
        svc = AccountService(Database("sqlite:///:memory:"))
        await svc.init()
        with pytest.raises(AccountError):
            await svc.register("gecersiz", "uzunsifre1")
        with pytest.raises(AccountError):
            await svc.register("a@b.co", "kisa")
        user = await svc.register("Ali@Example.com", "uzunsifre1")
        assert user["email"] == "ali@example.com"
        with pytest.raises(AccountError):
            await svc.register("ali@example.com", "baskasifre1")

        assert await svc.authenticate("ali@example.com", "yanlis") is None
        assert await svc.authenticate("yok@example.com", "uzunsifre1") is None
        assert (await svc.authenticate(" ALI@example.com ", "uzunsifre1"))["id"] == user["id"]

        token = await svc.create_session(user["id"], "test-agent")
        assert (await svc.resolve_session(token))["email"] == "ali@example.com"
        assert await svc.resolve_session("uydurma-token") is None
        await svc.delete_session(token)
        assert await svc.resolve_session(token) is None

        pc_id = "a" * 20
        code = svc.new_link_code(pc_id)
        assert len(code) == 7 and code[3] == "-"
        with pytest.raises(AccountError):
            await svc.redeem_link_code(user["id"], "ZZZ-ZZZ")
        assert await svc.redeem_link_code(user["id"], code.lower().replace("-", " "), "Ev PC") == pc_id
        with pytest.raises(AccountError):  # one-time code
            await svc.redeem_link_code(user["id"], code)
        assert (await svc.pc_owner(pc_id))["id"] == user["id"]
        assert [p["name"] for p in await svc.list_pcs(user["id"])] == ["Ev PC"]

        # Someone else cannot take over a linked PC with a fresh code.
        other = await svc.register("veli@example.com", "uzunsifre2")
        with pytest.raises(AccountError):
            await svc.redeem_link_code(other["id"], svc.new_link_code(pc_id))
        assert not await svc.unlink_pc(pc_id, other["id"])
        assert await svc.unlink_pc(pc_id, user["id"])
        assert await svc.pc_owner(pc_id) is None

    _run(scenario())


def test_database_url_kinds_and_turso_token(monkeypatch):
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    assert Database("").kind == "sqlite"
    assert Database("postgresql://u:p@h/db").kind == "pg"
    turso = Database("libsql://sqnova-relay-ekip.turso.io?authToken=qtoken")
    assert turso.kind == "libsql"
    assert turso._libsql_target() == ("libsql://sqnova-relay-ekip.turso.io", "qtoken")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "envtoken")
    assert turso._libsql_target() == ("libsql://sqnova-relay-ekip.turso.io", "envtoken")


def test_rate_limiter_blocks_after_failures():
    from relay.accounts import RateLimiter

    rl = RateLimiter(3, 60)
    for _ in range(3):
        assert rl.retry_after("ip:1") == 0
        rl.fail("ip:1")
    assert rl.retry_after("ip:1") > 0
    assert rl.retry_after("ip:2") == 0
    rl.reset("ip:1")
    assert rl.retry_after("ip:1") == 0


# ---------------------------------------------------------------------------
# Relay end-to-end: link a PC, owner-only access, identity forwarding
# ---------------------------------------------------------------------------
def test_relay_account_link_and_owner_only_access():
    import uvicorn
    import websockets

    from relay.ids import derive_pc_id
    from relay.server import create_relay_app

    relay_app = create_relay_app("", database_url="sqlite:///:memory:")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(relay_app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    pc_secret = "p" * 43
    pc_id = derive_pc_id(pc_secret)
    base, ws_base = f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}"

    async def recv_json(ws):
        return json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))

    async def answer(agent, extra_headers=()):
        msg = await recv_json(agent)
        assert msg["t"] == "http_req"
        headers = [["content-type", "text/plain"], *extra_headers]
        await agent.send(json.dumps({"t": "http_res", "id": msg["id"], "status": 200, "headers": headers,
                                     "body_b64": base64.b64encode(b"pc-ok").decode()}))
        return msg

    async def run():
        async with httpx.AsyncClient(timeout=5.0) as owner, httpx.AsyncClient(timeout=5.0) as stranger, \
                httpx.AsyncClient(timeout=5.0) as anon:
            async with websockets.connect(f"{ws_base}/relay/agent?secret={pc_secret}") as agent:
                assert await recv_json(agent) == {"t": "hello", "pc_id": pc_id, "owner": None}
                await agent.send(json.dumps({"t": "info", "hostname": "EV-PC"}))

                # Form posts (non-JSON) are refused: no cross-site account actions.
                bad = await owner.post(f"{base}/relay/account/register", data={"email": "x@y.co", "password": "12345678"})
                assert bad.status_code == 400

                reg = await owner.post(f"{base}/relay/account/register", json={"email": "sahip@example.com", "password": "guclusifre1"})
                assert reg.status_code == 200 and owner.cookies.get("sq_session")
                assert (await owner.get(f"{base}/relay/account/me")).json()["email"] == "sahip@example.com"
                assert (await anon.get(f"{base}/relay/account/me")).status_code == 401
                wrong = await stranger.post(f"{base}/relay/account/login", json={"email": "sahip@example.com", "password": "yanlis-sifre"})
                assert wrong.status_code == 401
                await stranger.post(f"{base}/relay/account/register", json={"email": "yabanci@example.com", "password": "guclusifre2"})

                # PC asks for a code, the owner redeems it on the phone.
                await agent.send(json.dumps({"t": "link_start"}))
                code_msg = await recv_json(agent)
                assert code_msg["t"] == "link_code" and code_msg["expires_in"] == 600
                bad_code = await owner.post(f"{base}/relay/account/pcs/link", json={"code": "AAA-AAA"})
                assert bad_code.status_code == 400
                linked = await owner.post(f"{base}/relay/account/pcs/link", json={"code": code_msg["code"]})
                assert linked.status_code == 200 and linked.json()["pc_id"] == pc_id
                ev = await recv_json(agent)
                assert ev["t"] == "linked" and ev["owner"]["email"] == "sahip@example.com"
                owner_id = ev["owner"]["id"]
                pcs = (await owner.get(f"{base}/relay/account/pcs")).json()["pcs"]
                assert pcs == [{"pc_id": pc_id, "name": "EV-PC", "created_at": pcs[0]["created_at"],
                                "last_seen_at": pcs[0]["last_seen_at"], "online": True}]
                assert (await stranger.get(f"{base}/relay/account/pcs")).json()["pcs"] == []

                # Signed-out visitors and other accounts cannot reach the linked PC.
                for c in (owner, stranger, anon):
                    await c.get(f"{base}/pc/{pc_id}/")
                assert anon.cookies.get("sq_pc") is None  # redirected to login instead
                anon.cookies.set("sq_pc", pc_id)
                assert (await anon.get(f"{base}/api/system")).status_code == 401
                assert (await anon.get(f"{base}/")).headers.get("location") == "/pcs"
                assert (await stranger.get(f"{base}/api/system")).status_code == 403

                # The owner gets through; identity travels in the message, never as a header,
                # visitor-supplied x-sqnova-* and the relay session cookie are stripped.
                t = asyncio.create_task(owner.get(
                    f"{base}/api/system",
                    headers={"x-sqnova-relay-user": "sahte", "x-sqnova-relay-auth": "sahte",
                             "cookie": f"a=1; sq_pc={pc_id}; sq_session={owner.cookies.get('sq_session')}"},
                ))
                msg = await answer(agent, extra_headers=[["set-cookie", "sq_session=ele-gecir; Path=/"]])
                res = await t
                assert res.text == "pc-ok"
                assert msg["user"] == {"id": owner_id, "email": "sahip@example.com"}
                names = {k.lower(): v for k, v in msg["headers"]}
                assert not any(k.startswith("x-sqnova-") for k in names)
                assert "sq_session" not in names.get("cookie", "")
                assert "sq_session" not in res.headers.get("set-cookie", "")
                assert owner.cookies.get("sq_session") != "ele-gecir"

                # Websockets: refused for strangers, carry the user for the owner.
                with pytest.raises(Exception):
                    async with websockets.connect(f"{ws_base}/ws/live",
                                                  additional_headers={"cookie": f"sq_pc={pc_id}"}) as ws:
                        await ws.recv()
                cookie = f"sq_pc={pc_id}; sq_session={owner.cookies.get('sq_session')}"
                async with websockets.connect(f"{ws_base}/ws/live", additional_headers={"cookie": cookie}):
                    open_msg = await recv_json(agent)
                    assert open_msg["t"] == "ws_open" and open_msg["user"]["id"] == owner_id
                    assert "sq_session" not in dict(open_msg["headers"]).get("cookie", "")

                # Unlink from the phone -> PC is told, and the PC is open (legacy mode) again.
                un = await owner.post(f"{base}/relay/account/pcs/{pc_id}/unlink", json={})
                assert un.status_code == 200
                while (ev := await recv_json(agent))["t"] != "unlinked":
                    pass
                t = asyncio.create_task(anon.get(f"{base}/api/system"))
                msg = await answer(agent)
                assert (await t).text == "pc-ok" and "user" not in msg

                # Logout clears the relay session.
                await owner.post(f"{base}/relay/account/logout", json={})
                assert (await owner.get(f"{base}/relay/account/me")).status_code == 401

            # Reconnecting PC learns its owner state from hello.
            await owner.post(f"{base}/relay/account/login", json={"email": "sahip@example.com", "password": "guclusifre1"})
            async with websockets.connect(f"{ws_base}/relay/agent?secret={pc_secret}") as agent:
                await recv_json(agent)
                await agent.send(json.dumps({"t": "link_start"}))
                code = (await recv_json(agent))["code"]
                await owner.post(f"{base}/relay/account/pcs/link", json={"code": code, "name": "Ofis"})
                await recv_json(agent)
            async with websockets.connect(f"{ws_base}/relay/agent?secret={pc_secret}") as agent:
                hello = await recv_json(agent)
                assert hello["owner"]["email"] == "sahip@example.com"
                # The PC itself can unlink.
                await agent.send(json.dumps({"t": "unlink"}))
                assert (await recv_json(agent))["t"] == "unlinked"
            assert (await owner.get(f"{base}/relay/account/pcs")).json()["pcs"] == []

    try:
        deadline = time.time() + 5.0
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        asyncio.run(run())
    finally:
        server.should_exit = True
        th.join(timeout=5)


def test_relay_login_rate_limit():
    from relay.server import create_relay_app

    client = TestClient(create_relay_app("", database_url="sqlite:///:memory:"))
    client.post("/relay/account/register", json={"email": "a@example.com", "password": "guclusifre1"})
    codes = [
        client.post("/relay/account/login", json={"email": "a@example.com", "password": "yanlis"}).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [401] * 10 and codes[10] == 429


# ---------------------------------------------------------------------------
# PC side: account identity from the bridge, link endpoints
# ---------------------------------------------------------------------------
class _Conn:
    def __init__(self, host: str, headers: dict[str, str]):
        self.client = type("C", (), {"host": host})()
        self.headers = headers
        self.cookies: dict[str, str] = {}
        self.query_params: dict[str, str] = {}


def test_auth_manager_account_connection_rules():
    from auth import ACCOUNT_DEVICE_ID, AuthManager

    auth = AuthManager("123456", "k" * 32)
    good = {"x-sqnova-relay-user": "owner1", "x-sqnova-relay-auth": auth.relay_auth_secret}
    assert not auth.is_account_connection(_Conn("127.0.0.1", good))  # not linked yet
    auth.account_owner_id = "owner1"
    assert auth.is_account_connection(_Conn("127.0.0.1", good))
    assert auth.current_device(_Conn("127.0.0.1", good)) == (True, ACCOUNT_DEVICE_ID)
    assert not auth.is_account_connection(_Conn("192.168.1.20", good))  # LAN cannot use it
    assert not auth.is_account_connection(_Conn("127.0.0.1", {**good, "x-sqnova-relay-auth": "tahmin"}))
    assert not auth.is_account_connection(_Conn("127.0.0.1", {**good, "x-sqnova-relay-user": "baskasi"}))
    assert not auth.is_account_connection(_Conn("127.0.0.1", {"x-sqnova-relay-user": "owner1"}))


def test_relay_client_identity_headers_strip_smuggled_values():
    from modules.relay_client import RelayBridgeClient

    c = RelayBridgeClient(8765, "https://relay.example", "s" * 40, account_secret="gizli")
    smuggled = [("X-Sqnova-Relay-Auth", "sahte"), ("cookie", "a=1")]
    assert c._identity_headers({}, smuggled) == [("cookie", "a=1")]
    out = c._identity_headers({"user": {"id": "u1", "email": "e"}}, smuggled)
    assert ("x-sqnova-relay-user", "u1") in out and ("x-sqnova-relay-auth", "gizli") in out
    assert ("X-Sqnova-Relay-Auth", "sahte") not in out


@pytest.fixture()
def pc_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app import create_app
    from config import PanelConfig

    monkeypatch.setenv("PANEL_SKIP_SAVE", "1")
    monkeypatch.setenv("PANEL_CONFIG_PATH", str(tmp_path / "panel_config.json"))
    cfg = PanelConfig(host="127.0.0.1", port=8765, pin="246810", secret_key="k" * 32,
                      upload_dir=str(tmp_path), allow_shell=False)
    app = create_app(cfg)
    return app, cfg


def test_pc_account_events_and_bridge_login(pc_app, monkeypatch):
    app, cfg = pc_app
    auth = app.state.auth
    tunnel = app.state.tunnel
    assert tunnel.account_secret == auth.relay_auth_secret

    loop_client = TestClient(app, client=("127.0.0.1", 50000))
    bridge = {"x-sqnova-relay-user": "owner1", "x-sqnova-relay-auth": auth.relay_auth_secret,
              "x-forwarded-for": "203.0.113.5"}
    assert loop_client.get("/api/system", headers=bridge).status_code == 401  # not linked

    app.state.on_account_event({"t": "linked", "owner": {"id": "owner1", "email": "sahip@example.com"}})
    assert cfg.account_owner_id == "owner1" and auth.account_owner_id == "owner1"
    st = loop_client.get("/api/auth/status", headers=bridge).json()
    assert st["authenticated"] is True and st["account"] == "sahip@example.com"
    assert loop_client.get("/api/system", headers=bridge).status_code == 200
    assert loop_client.get("/api/auth/token", headers=bridge).json()["token"] is None
    # Without the bridge secret the same request is rejected.
    assert loop_client.get("/api/system", headers={**bridge, "x-sqnova-relay-auth": "x"}).status_code == 401

    # Relay reconnect without owner info (DB down) keeps the owner; explicit None clears it.
    app.state.on_account_event({"t": "unlinked"})
    assert cfg.account_owner_id == "" and auth.account_owner_id == ""
    assert loop_client.get("/api/system", headers=bridge).status_code == 401


def test_pc_local_link_endpoints(pc_app, monkeypatch):
    app, cfg = pc_app
    tunnel = app.state.tunnel
    local = TestClient(app)  # "testclient" counts as a direct local request
    remote = TestClient(app, client=("127.0.0.1", 50000))

    assert remote.get("/api/local/account", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 403
    state = local.get("/api/local/account").json()
    assert state == {"linked": False, "email": None, "code": None, "code_expires_in": 0, "error": None,
                     "relay_connected": False}
    assert local.post("/api/local/account/link-code").status_code == 409  # relay not connected

    monkeypatch.setattr(tunnel, "get_state", lambda: {"provider": "render_relay", "status": "connected"})

    def fake_request():
        app.state.on_account_event({"t": "link_code", "code": "K7M-42Q", "expires_in": 600})
        return True

    monkeypatch.setattr(tunnel, "request_link_code", fake_request)
    got = local.post("/api/local/account/link-code").json()
    assert got["code"] == "K7M-42Q" and 590 <= got["code_expires_in"] <= 600

    def fake_unlink():
        app.state.on_account_event({"t": "unlinked"})
        return True

    app.state.on_account_event({"t": "linked", "owner": {"id": "o", "email": "e@example.com"}})
    assert local.get("/api/local/account").json()["linked"] is True
    monkeypatch.setattr(tunnel, "unlink_account", fake_unlink)
    assert local.post("/api/local/account/unlink").json()["linked"] is False
    assert "Hesaba Bağla" in local.get("/qr").text
