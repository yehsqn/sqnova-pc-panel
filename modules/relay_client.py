"""PC-side reverse WebSocket bridge client for the Render cloud relay."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import threading
from typing import Any, Callable
from urllib.parse import quote

import httpx
import websockets

_RECONNECT_BACKOFF = (2, 5, 10, 15)
_RELAY_USER_HEADER = "x-sqnova-relay-user"
_RELAY_AUTH_HEADER = "x-sqnova-relay-auth"
# Account/link messages from the relay handed to the app (hello owner, link codes, …).
_ACCOUNT_EVENTS = ("link_code", "link_error", "linked", "unlinked")


class RelayBridgeClient:
    """Maintains an outbound persistent WebSocket to the Render relay server."""

    def __init__(
        self,
        local_port: int,
        relay_url: str,
        relay_secret: str,
        on_status: Callable[[str, str | None, str | None], None] | None = None,
        account_secret: str = "",
        on_account_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._local_port = int(local_port)
        self._relay_url = relay_url.strip().rstrip("/")
        self._relay_secret = relay_secret.strip()
        self._on_status = on_status
        self._account_secret = account_secret
        self._on_account_event = on_account_event

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._async_stop: asyncio.Event | None = None
        self._agent_ws: Any = None
        self._send_lock: asyncio.Lock | None = None

    def _identity_headers(self, msg: dict[str, Any], headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """Drop any x-sqnova-* a visitor smuggled in; add the account identity the relay vouched for."""
        clean = [(k, v) for k, v in headers if not k.lower().startswith("x-sqnova-")]
        user = msg.get("user")
        if isinstance(user, dict) and user.get("id") and self._account_secret:
            clean.append((_RELAY_USER_HEADER, str(user["id"])))
            clean.append((_RELAY_AUTH_HEADER, self._account_secret))
        return clean

    def _emit_account(self, event: dict[str, Any]) -> None:
        if self._on_account_event is not None:
            try:
                self._on_account_event(event)
            except Exception:
                pass

    def send_control(self, payload: dict[str, Any]) -> bool:
        """Thread-safe: send a control message (link_start, unlink) on the live agent socket."""
        loop, ws, lock = self._loop, self._agent_ws, self._send_lock
        if loop is None or ws is None or lock is None:
            return False

        async def _send() -> None:
            async with lock:
                await ws.send(json.dumps(payload))

        try:
            asyncio.run_coroutine_threadsafe(_send(), loop).result(timeout=5.0)
            return True
        except Exception:
            return False

    def request_link_code(self) -> bool:
        return self.send_control({"t": "link_start"})

    def unlink_account(self) -> bool:
        return self.send_control({"t": "unlink"})

    def _ws_endpoint(self) -> str:
        base = self._relay_url
        if base.startswith("https://"):
            ws_base = "wss://" + base[8:]
        elif base.startswith("http://"):
            ws_base = "ws://" + base[7:]
        else:
            ws_base = "wss://" + base
        return f"{ws_base}/relay/agent?secret={quote(self._relay_secret, safe='')}"

    def _emit_status(self, status: str, public_url: str | None, error: str | None) -> None:
        if self._on_status is not None:
            try:
                self._on_status(status, public_url, error)
            except Exception:
                pass

    async def _keepalive_loop(self, stop_ev: asyncio.Event) -> None:
        async with httpx.AsyncClient(timeout=10.0) as client:
            while not stop_ev.is_set():
                try:
                    await asyncio.wait_for(stop_ev.wait(), timeout=300.0)
                    break
                except asyncio.TimeoutError:
                    pass
                try:
                    await client.get(f"{self._relay_url}/relay/ping")
                except Exception:
                    pass

    async def _handle_http(
        self,
        agent_ws: Any,
        send_lock: asyncio.Lock,
        http_client: httpx.AsyncClient,
        msg: dict[str, Any],
    ) -> None:
        req_id = msg["id"]
        method = msg.get("method", "GET")
        path = msg.get("path", "/")
        headers = self._identity_headers(msg, [(k, v) for k, v in msg.get("headers", [])])
        body = base64.b64decode(msg.get("body_b64", ""))
        url = f"http://127.0.0.1:{self._local_port}{path}"

        try:
            resp = await http_client.request(method, url, headers=headers, content=body)
            res_payload = {
                "t": "http_res",
                "id": req_id,
                "status": resp.status_code,
                "headers": [[k, v] for k, v in resp.headers.multi_items()],
                "body_b64": base64.b64encode(resp.content).decode("ascii"),
            }
        except Exception as exc:
            err_body = json.dumps({"detail": f"Yerel panel hatası: {exc}"}).encode("utf-8")
            res_payload = {
                "t": "http_res",
                "id": req_id,
                "status": 502,
                "headers": [["content-type", "application/json"]],
                "body_b64": base64.b64encode(err_body).decode("ascii"),
            }

        async with send_lock:
            await agent_ws.send(json.dumps(res_payload))

    async def _pump_local_ws(
        self,
        sid: str,
        path: str,
        headers: list[list[str]],
        agent_ws: Any,
        send_lock: asyncio.Lock,
        local_sockets: dict[str, Any],
        user: dict[str, Any] | None = None,
    ) -> None:
        local_url = f"ws://127.0.0.1:{self._local_port}{path}"
        extra_headers = self._identity_headers(
            {"user": user},
            [(k, v) for k, v in headers if k.lower() in ("cookie", "authorization", "user-agent")],
        )
        is_video = path.startswith("/ws/screen")
        latest_video: dict[str, bytes | None] = {"frame": None}
        video_ready = asyncio.Event()
        pump_stop = asyncio.Event()

        async def _video_sender(sid_hdr: bytes) -> None:
            while not pump_stop.is_set():
                await video_ready.wait()
                video_ready.clear()
                frame = latest_video["frame"]
                latest_video["frame"] = None
                if frame is None:
                    continue
                payload = b"\x01" + sid_hdr + frame
                try:
                    async with send_lock:
                        await agent_ws.send(payload)
                except Exception:
                    break

        video_task: asyncio.Task[None] | None = None
        try:
            async with websockets.connect(
                local_url,
                additional_headers=extra_headers,
                max_size=20 * 1024 * 1024,
                open_timeout=10,
            ) as lws:
                local_sockets[sid] = lws
                sid_header = sid.encode("ascii", errors="ignore")[:24].ljust(24, b"\x00")
                if is_video:
                    video_task = asyncio.create_task(_video_sender(sid_header))
                async for frame in lws:
                    if isinstance(frame, str):
                        payload = json.dumps({"t": "ws_text", "id": sid, "data": frame})
                        async with send_lock:
                            await agent_ws.send(payload)
                    elif is_video:
                        latest_video["frame"] = frame
                        video_ready.set()
                    else:
                        payload = b"\x01" + sid_header + frame
                        async with send_lock:
                            await agent_ws.send(payload)
        except Exception:
            pass
        finally:
            pump_stop.set()
            video_ready.set()
            if video_task is not None:
                video_task.cancel()
            local_sockets.pop(sid, None)
            try:
                async with send_lock:
                    await agent_ws.send(json.dumps({"t": "ws_close", "id": sid, "code": 1000}))
            except Exception:
                pass

    async def _session_loop(self) -> None:
        stop_ev = asyncio.Event()
        self._async_stop = stop_ev
        keepalive_task = asyncio.create_task(self._keepalive_loop(stop_ev))
        attempt = 0

        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=30.0) as http_client:
                while not self._stop_event.is_set() and not stop_ev.is_set():
                    self._emit_status("starting", None, None)
                    local_sockets: dict[str, Any] = {}
                    ws_tasks: dict[str, asyncio.Task[None]] = {}
                    send_lock = asyncio.Lock()

                    try:
                        async with websockets.connect(
                            self._ws_endpoint(),
                            max_size=35 * 1024 * 1024,
                            ping_interval=20,
                            ping_timeout=20,
                            open_timeout=15,
                        ) as agent_ws:
                            attempt = 0
                            self._agent_ws = agent_ws
                            self._send_lock = send_lock
                            self._emit_status("connected", self._relay_url, None)

                            stop_task = asyncio.create_task(stop_ev.wait())
                            try:
                                while not self._stop_event.is_set() and not stop_ev.is_set():
                                    recv_task = asyncio.create_task(agent_ws.recv())
                                    done, _ = await asyncio.wait(
                                        {recv_task, stop_task},
                                        return_when=asyncio.FIRST_COMPLETED,
                                    )
                                    if stop_task in done or stop_ev.is_set():
                                        recv_task.cancel()
                                        break
                                    raw = recv_task.result()
                                    msg = json.loads(raw)
                                    mtype = msg.get("t")

                                    if mtype == "hello":
                                        # Shared relay: this PC lives at <relay>/pc/<id>.
                                        pc_id = str(msg.get("pc_id") or "")
                                        if pc_id:
                                            self._emit_status("connected", f"{self._relay_url}/pc/{pc_id}", None)
                                            if "owner" in msg:
                                                self._emit_account({"t": "hello", "owner": msg.get("owner")})
                                            async with send_lock:
                                                await agent_ws.send(
                                                    json.dumps({"t": "info", "hostname": socket.gethostname()})
                                                )
                                        continue
                                    if mtype in _ACCOUNT_EVENTS:
                                        self._emit_account(msg)
                                        continue
                                    if mtype == "http_req":
                                        asyncio.create_task(
                                            self._handle_http(agent_ws, send_lock, http_client, msg)
                                        )
                                    elif mtype == "ws_open":
                                        sid = msg["id"]
                                        task = asyncio.create_task(
                                            self._pump_local_ws(
                                                sid,
                                                msg.get("path", "/"),
                                                msg.get("headers", []),
                                                agent_ws,
                                                send_lock,
                                                local_sockets,
                                                msg.get("user") if isinstance(msg.get("user"), dict) else None,
                                            )
                                        )
                                        ws_tasks[sid] = task
                                    elif mtype == "ws_text":
                                        lws = local_sockets.get(msg.get("id"))
                                        if lws is not None:
                                            try:
                                                await lws.send(msg.get("data", ""))
                                            except Exception:
                                                pass
                                    elif mtype == "ws_bin":
                                        lws = local_sockets.get(msg.get("id"))
                                        if lws is not None:
                                            try:
                                                await lws.send(base64.b64decode(msg.get("data_b64", "")))
                                            except Exception:
                                                pass
                                    elif mtype == "ws_close":
                                        sid = msg.get("id")
                                        lws = local_sockets.pop(sid, None)
                                        if lws is not None:
                                            try:
                                                await lws.close()
                                            except Exception:
                                                pass
                                        t = ws_tasks.pop(sid, None)
                                        if t is not None:
                                            t.cancel()
                            finally:
                                stop_task.cancel()
                    except Exception as exc:
                        if self._stop_event.is_set() or stop_ev.is_set():
                            break
                        self._emit_status("error", None, f"Render röle bağlantı hatası: {exc}")
                    finally:
                        self._agent_ws = None
                        self._send_lock = None
                        for lws in list(local_sockets.values()):
                            try:
                                await lws.close()
                            except Exception:
                                pass
                        local_sockets.clear()
                        for t in list(ws_tasks.values()):
                            t.cancel()
                        ws_tasks.clear()

                    if self._stop_event.is_set() or stop_ev.is_set():
                        break
                    delay = _RECONNECT_BACKOFF[min(attempt, len(_RECONNECT_BACKOFF) - 1)]
                    attempt += 1
                    try:
                        await asyncio.wait_for(stop_ev.wait(), timeout=delay)
                    except asyncio.TimeoutError:
                        pass
        finally:
            keepalive_task.cancel()
            try:
                await keepalive_task
            except Exception:
                pass

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._session_loop())
        finally:
            loop.close()
            self._loop = None
            self._async_stop = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_thread, name="relay-bridge", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        loop = self._loop
        stop_ev = self._async_stop
        if loop is not None and stop_ev is not None:
            try:
                loop.call_soon_threadsafe(stop_ev.set)
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=4)
