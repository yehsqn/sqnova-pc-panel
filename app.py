"""FastAPI backend and WebSocket server for the Phone PC Control Panel."""

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import qrcode

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from auth import ACCOUNT_DEVICE_ID, SESSION_COOKIE_NAME, AuthManager
from config import BASE_DIR, DEFAULT_RELAY_URL, PanelConfig, effective_relay, load_config, save_config
from modules.alerts import send_screen_alert
from modules.apps_commands import (
    add_quick_app,
    get_phone_app_hub,
    launch_phone_app,
    launch_quick_app,
    open_or_focus_app,
    open_url_on_pc,
    remove_quick_app,
    run_shell_command,
    search_youtube_on_pc,
)
from modules.audio_power import (
    get_audio_state,
    get_brightness,
    get_mic_audio_state,
    get_now_playing,
    list_audio_sessions,
    list_power_plans,
    panic_mute,
    run_power_action,
    send_media_action,
    set_app_session_volume,
    set_audio_volume,
    set_brightness,
    set_mic_audio_state,
    set_power_plan,
    toggle_mute,
)
from modules.control_lock import ControlLockManager
from modules.deck_store import DECK_TEMPLATES, WIDGET_CATALOG, apply_deck_template, sanitize_deck_config
from modules.integrations import (
    WebhookStore,
    control_docker_container,
    get_hacker_news,
    get_markets_crypto,
    detect_pc_location,
    get_weather,
    is_auto_city,
    reverse_geocode,
    ha_get_states,
    ha_toggle_entity,
    list_docker_containers,
    obs_get_status,
    obs_run_action,
)
from modules.macros import delete_macro, execute_macro, upsert_macro
from modules.mic_stream import list_input_devices, stream_microphone_pcm
from modules.devices import PENDING_TTL_SECONDS, DeviceStore
from modules.peripherals import PeripheralHub, set_input_tuning
from modules.remote_tunnel import RemoteTunnelManager
from modules.voice_commands import execute_voice_command
from modules.files_clipboard import (
    create_folder,
    delete_entry,
    get_clipboard_text,
    list_directory,
    open_entry_on_pc,
    resolve_safe_path,
    sanitize_filename,
    set_clipboard_text,
)
from modules.screen_input import (
    ScreenCaptureError,
    capture_screen_frame,
    capture_screen_jpeg,
    encode_screen_grab,
    grab_screen_raw,
    click_mouse,
    get_cursor_state,
    list_monitors,
    mouse_button,
    move_mouse_normalized,
    move_mouse_relative,
    press_key_combo,
    scroll_mouse,
    type_unicode_text,
)
from modules.system_monitor import (
    get_system_snapshot,
    get_wol_info,
    list_grouped_processes,
    list_local_ai_sessions,
    list_processes,
    terminate_process,
    terminate_process_group,
)
from modules.windows_mgr import click_dialog_action, control_window, list_open_windows

STATIC_DIR = BASE_DIR / "static"

ROOT_LABELS = {
    "home": "Ana Klasör",
    "desktop": "Masaüstü",
    "downloads": "İndirilenler",
    "documents": "Belgeler",
    "pictures": "Resimler",
}


class LoginRequest(BaseModel):
    pin: str = Field(..., min_length=1, max_length=32)
    device_name: str = Field("", max_length=60)


class DeviceRenameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class DeviceSettingsRequest(BaseModel):
    require_device_approval: bool


class MouseActionRequest(BaseModel):
    action: str  # move_rel | move_abs | click | scroll
    dx: int = 0
    dy: int = 0
    nx: float = 0.5
    ny: float = 0.5
    monitor: int = 1
    button: str = "left"
    double: bool = False
    delta: int = 0


class KeyActionRequest(BaseModel):
    text: str | None = None
    combo: str | None = None


class VolumeRequest(BaseModel):
    level: int = Field(..., ge=0, le=100)


class MuteRequest(BaseModel):
    muted: bool | None = None


class PowerRequest(BaseModel):
    action: str
    delay_seconds: int = Field(0, ge=0, le=86400)


class ClipboardRequest(BaseModel):
    text: str


class UrlRequest(BaseModel):
    url: str


class YoutubeSearchRequest(BaseModel):
    query: str


class ShellRequest(BaseModel):
    command: str


class AlertRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    title: str = Field("Telefon Mesajı", max_length=100)
    mode: str = "popup"  # popup | toast | both
    level: str = "info"  # info | warning | error | question
    beep: bool = True
    speak: bool = False


class BrightnessRequest(BaseModel):
    level: int = Field(..., ge=0, le=100)


class FileActionRequest(BaseModel):
    root: str = "downloads"
    path: str = ""
    name: str = ""


class QuickAppCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    command: str = Field(..., min_length=1, max_length=300)


class ControlLockRequest(BaseModel):
    remote_locked: bool | None = None
    pc_input_locked: bool | None = None


class RemoteToggleRequest(BaseModel):
    enabled: bool


class RelayConfigRequest(BaseModel):
    relay_url: str = Field("", max_length=300)
    relay_secret: str = Field("", max_length=300)


class VoiceCommandRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=400)
    confirmed: bool = False


class AppSessionVolumeRequest(BaseModel):
    app_id: str = Field(..., min_length=1, max_length=120)
    volume: int | None = Field(None, ge=0, le=100)
    muted: bool | None = None


class MicControlRequest(BaseModel):
    volume: int | None = Field(None, ge=0, le=100)
    muted: bool | None = None


class PanicMuteRequest(BaseModel):
    muted: bool = True


class PowerPlanRequest(BaseModel):
    guid: str = Field(..., min_length=32, max_length=40)


class MacroUpsertRequest(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1, max_length=36)
    icon: str = "⚡"
    color: str = "#38bdf8"
    kind: str = "combo"
    value: str = ""
    confirm: bool = False


class DeckConfigRequest(BaseModel):
    active_page: str = ""
    pages: list[dict[str, Any]] = Field(default_factory=list)


class DeckTemplateRequest(BaseModel):
    template_id: str = Field(..., min_length=1, max_length=40)


class DeskNotesRequest(BaseModel):
    notes: str = Field("", max_length=10000)


class DeskTodosRequest(BaseModel):
    todos: list[dict[str, Any]] = Field(default_factory=list)


class LocationRequest(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)


class IntegrationsConfigRequest(BaseModel):
    weather_city: str | None = None
    ping_host: str | None = None
    obs: dict[str, Any] | None = None
    home_assistant: dict[str, Any] | None = None
    docker_enabled: bool | None = None
    regenerate_webhook_secret: bool = False


class ObsActionRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=40)
    scene: str = Field("", max_length=120)


class WebhookIncomingRequest(BaseModel):
    title: str = Field("Webhook", max_length=80)
    message: str = Field("", max_length=400)
    level: str = "info"
    source: str = Field("external", max_length=40)
    value: str = Field("", max_length=40)
    notify_pc: bool = False


class HaToggleRequest(BaseModel):
    entity_id: str = Field(..., min_length=3, max_length=100)


class ProcessGroupKillRequest(BaseModel):
    pids: list[int] = Field(..., min_length=1, max_length=40)


class AiActionRequest(BaseModel):
    intent: str = "allow"
    app: str = ""


class PeripheralRgbRequest(BaseModel):
    color_hex: str = Field("#00f5a0", max_length=12)
    secondary_hex: str = Field("#00d9f5", max_length=12)
    mode: str = Field("static", max_length=24)
    brightness: int = Field(100, ge=0, le=100)
    target: str = Field("all", max_length=20)
    sync_ui: bool = True


class PeripheralTuningRequest(BaseModel):
    mouse_speed: int | None = Field(None, ge=1, le=20)
    pointer_precision: bool | None = None
    wheel_lines: int | None = Field(None, ge=1, le=20)
    keyboard_speed: int | None = Field(None, ge=0, le=31)


class PeripheralDriverSaveRequest(BaseModel):
    role: str = Field("keyboard", max_length=24)
    exe_path: str = Field("", max_length=500)
    name: str = Field("", max_length=80)


class PeripheralDriverLaunchRequest(BaseModel):
    exe_path: str = Field(..., min_length=1, max_length=500)


class PeripheralConflictFixRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=40)


class PhoneAppLaunchRequest(BaseModel):
    kind: str = Field("query", max_length=24)
    target: str = Field("", max_length=500)
    name: str = Field("", max_length=140)
    hwnd: int = 0


_PROXY_HEADER_NAMES = (
    "cf-connecting-ip",
    "cf-ray",
    "x-forwarded-for",
    "x-forwarded-proto",
    "x-forwarded-host",
    "forwarded",
    "via",
)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1", "testserver"}


def _is_local_direct_request(request: Request) -> bool:
    """Return True only when the request comes directly from localhost (never via tunnel proxy)."""
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "testclient"):
        return False

    for hdr in _PROXY_HEADER_NAMES:
        if hdr in request.headers:
            return False

    raw_host = (request.headers.get("host") or "").strip().lower()
    if raw_host:
        if raw_host.startswith("["):
            host_only = raw_host.split("]", 1)[0] + "]"
        else:
            host_only = raw_host.split(":", 1)[0]
        if host_only not in _LOCAL_HOSTS:
            return False

    return True


def _is_https_request(request: Request) -> bool:
    return (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower() == "https"
    )


def _client_ip(request: Request) -> str:
    direct = request.client.host if request.client else "unknown"
    if direct in ("127.0.0.1", "::1", "testclient"):
        cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            return xff.split(",", 1)[0].strip() or direct
    return direct


def _make_qr_base64(url: str) -> str:
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f172a", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def create_app(cfg: PanelConfig | None = None, tunnel_manager: RemoteTunnelManager | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    config = cfg or load_config()
    auth = AuthManager(config.pin, config.secret_key, config.session_ttl_seconds)

    def _save_cfg() -> None:
        if not os.environ.get("PANEL_SKIP_SAVE"):
            save_config(config)

    device_store = DeviceStore(config, save=_save_cfg)
    auth.device_check = device_store.is_valid  # type: ignore[method-assign]
    auth.device_touch = device_store.touch  # type: ignore[method-assign]
    # Live websockets per device, so revoking a device also drops its open connections.
    live_sockets: dict[str | None, set[WebSocket]] = {}
    control_lock = ControlLockManager()
    webhook_store = WebhookStore()
    peripheral_hub = PeripheralHub(config.peripherals)
    pairing_code = secrets.token_urlsafe(16)
    tunnel = tunnel_manager or RemoteTunnelManager(
        port=config.port,
        enabled=config.remote_access,
        cloudflared_token=config.cloudflared_token,
        fixed_public_url=config.public_url,
        relay_url=effective_relay(config)[0],
        relay_secret=effective_relay(config)[1],
    )

    app = FastAPI(title="PC Kontrol Paneli", version="1.0.0")
    app.state.config = config
    app.state.auth = auth
    app.state.control_lock = control_lock
    app.state.pairing_code = pairing_code
    app.state.tunnel = tunnel
    app.state.webhook_store = webhook_store
    app.state.peripheral_hub = peripheral_hub
    app.state.device_store = device_store

    # ---- sqnova account link (shared relay) ----
    auth.account_owner_id = config.account_owner_id
    account_state: dict[str, Any] = {"code": None, "code_expires_at": 0.0, "error": None}
    account_lock = threading.Lock()

    def _set_account_owner(owner: dict[str, Any] | None) -> None:
        new_id = str((owner or {}).get("id") or "")[:64]
        new_email = str((owner or {}).get("email") or "")[:254]
        with account_lock:
            if new_id == config.account_owner_id and new_email == config.account_owner_email:
                return
            config.account_owner_id = new_id
            config.account_owner_email = new_email
            auth.account_owner_id = new_id
            if new_id:
                account_state.update(code=None, code_expires_at=0.0, error=None)
        if not os.environ.get("PANEL_SKIP_SAVE"):
            save_config(config)

    def _on_account_event(event: dict[str, Any]) -> None:
        kind = event.get("t")
        if kind in ("hello", "linked"):
            owner = event.get("owner")
            _set_account_owner(owner if isinstance(owner, dict) else None)
        elif kind == "unlinked":
            _set_account_owner(None)
        elif kind == "link_code":
            with account_lock:
                account_state.update(
                    code=str(event.get("code") or "") or None,
                    code_expires_at=time.time() + float(event.get("expires_in") or 600),
                    error=None,
                )
        elif kind == "link_error":
            with account_lock:
                account_state.update(code=None, code_expires_at=0.0, error=str(event.get("error") or "Bağlantı hatası."))

    tunnel.account_secret = auth.relay_auth_secret
    tunnel.on_account_event = _on_account_event
    app.state.account_state = account_state
    app.state.on_account_event = _on_account_event

    def _account_payload() -> dict[str, Any]:
        tstate = tunnel.get_state()
        with account_lock:
            code_left = int(account_state["code_expires_at"] - time.time())
            code = account_state["code"] if code_left > 0 else None
            return {
                "linked": bool(config.account_owner_id),
                "email": config.account_owner_email or None,
                "code": code,
                "code_expires_in": max(0, code_left) if code else 0,
                "error": account_state["error"],
                "relay_connected": tstate.get("provider") == "render_relay" and tstate.get("status") == "connected",
            }

    def _track_ws(websocket: WebSocket) -> None:
        _, did = auth.current_device(websocket)
        for key in list(live_sockets):
            live_sockets[key] = {w for w in live_sockets[key] if w.client_state.name != "DISCONNECTED"}
        live_sockets.setdefault(did, set()).add(websocket)

    async def _close_device_sockets(did: str | None) -> None:
        for ws in list(live_sockets.pop(did, set())):
            try:
                await ws.close(code=4401)
            except Exception:
                pass

    def _set_session_cookie(resp: Response, request: Request, token: str) -> None:
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=config.session_ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request),
        )

    def require_user(request: Request) -> None:
        auth.require_auth(request)

    def require_control_unlocked(request: Request) -> None:
        auth.require_auth(request)
        if control_lock.remote_locked:
            raise HTTPException(
                status_code=423,
                detail="Kontrol devre dışı (Yalnızca İzleme Modu aktif). Önce kontrol kilidini açın.",
            )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def no_cache_ui(request: Request, call_next):
        response = await call_next(request)
        p = request.url.path
        if p in ("/", "/static/app.js", "/static/deck.js", "/static/style.css", "/manifest.json"):
            response.headers["Cache-Control"] = "no-store"
        elif p.endswith(".png") or p.endswith(".ico"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        return response

    @app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/manifest.json")
    async def manifest() -> FileResponse:
        return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")

    @app.get("/apple-touch-icon.png")
    @app.get("/apple-touch-icon-precomposed.png")
    @app.get("/favicon.ico")
    async def apple_touch_icon() -> FileResponse:
        return FileResponse(STATIC_DIR / "apple-touch-icon.png", media_type="image/png")

    def _build_qr_payload() -> dict[str, Any]:
        from modules.system_monitor import get_default_route_ip, get_network_addresses, pick_primary_ip

        addresses = get_network_addresses()
        primary_ip = pick_primary_ip(addresses, get_default_route_ip())
        local_url = f"http://{primary_ip}:{config.port}"
        local_pair_url = f"{local_url}/pair?code={app.state.pairing_code}"
        local_qr_b64 = _make_qr_base64(local_pair_url)

        t_state = tunnel.get_state()
        remote_url = t_state.get("public_url")
        remote_pair_url = f"{remote_url}/pair?code={app.state.pairing_code}" if remote_url else None
        remote_qr_b64 = _make_qr_base64(remote_pair_url) if remote_pair_url else None
        return {
            "tunnel": t_state,
            "pin": config.pin,
            "local_url": local_url,
            "local_pair_url": local_pair_url,
            "local_qr_b64": local_qr_b64,
            "remote_url": remote_url,
            "remote_pair_url": remote_pair_url,
            "remote_qr_b64": remote_qr_b64,
            "addresses": addresses,
        }

    @app.get("/api/local/qr-data")
    async def local_qr_data(request: Request) -> dict[str, Any]:
        if not _is_local_direct_request(request):
            raise HTTPException(status_code=403, detail="QR verilerine yalnızca bu bilgisayardan doğrudan erişilebilir.")
        return await asyncio.to_thread(_build_qr_payload)

    # ---- Account link (only from this PC's own screen) ----
    def _require_local(request: Request) -> None:
        if not _is_local_direct_request(request):
            raise HTTPException(status_code=403, detail="Hesap bağlama yalnızca bu bilgisayardan yapılabilir.")

    @app.get("/api/local/account")
    async def local_account_status(request: Request) -> dict[str, Any]:
        _require_local(request)
        return _account_payload()

    @app.post("/api/local/account/link-code")
    async def local_account_link_code(request: Request) -> dict[str, Any]:
        _require_local(request)
        state = _account_payload()
        if not state["relay_connected"]:
            raise HTTPException(status_code=409, detail="Önce uzaktan erişim (sqnova relay) bağlanmalı. Birkaç saniye bekleyip tekrar deneyin.")
        with account_lock:
            account_state.update(code=None, code_expires_at=0.0, error=None)
        if not await asyncio.to_thread(tunnel.request_link_code):
            raise HTTPException(status_code=502, detail="Relay'e ulaşılamadı. Tekrar deneyin.")
        for _ in range(50):  # wait up to 5 s for the relay's reply
            state = _account_payload()
            if state["code"] or state["error"]:
                break
            await asyncio.sleep(0.1)
        return state

    @app.post("/api/local/account/unlink")
    async def local_account_unlink(request: Request) -> dict[str, Any]:
        _require_local(request)
        # The relay is the authority: unlinking only locally would be undone on the next connect.
        if not _account_payload()["relay_connected"] or not await asyncio.to_thread(tunnel.unlink_account):
            raise HTTPException(status_code=409, detail="Relay bağlantısı yok; hesap bağlantısı şu an kaldırılamıyor.")
        for _ in range(50):
            if not config.account_owner_id:
                break
            await asyncio.sleep(0.1)
        return _account_payload()

    @app.post("/api/local/tunnel/restart")
    async def local_tunnel_restart(request: Request) -> dict[str, Any]:
        if not _is_local_direct_request(request):
            raise HTTPException(status_code=403, detail="Bu işleme yalnızca bu bilgisayardan doğrudan erişilebilir.")
        config.remote_access = True
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        await asyncio.to_thread(tunnel.restart)
        return tunnel.get_state()

    @app.post("/api/local/tunnel/switch")
    async def local_tunnel_switch(request: Request) -> dict[str, Any]:
        if not _is_local_direct_request(request):
            raise HTTPException(status_code=403, detail="Bu işleme yalnızca bu bilgisayardan doğrudan erişilebilir.")
        config.remote_access = True
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return await asyncio.to_thread(tunnel.switch_provider)

    @app.get("/qr", response_class=HTMLResponse)
    async def local_qr_page(request: Request) -> HTMLResponse:
        """Localhost-only pairing QR page so the PC user can scan easily."""
        if not _is_local_direct_request(request):
            raise HTTPException(status_code=403, detail="QR sayfasına yalnızca bu bilgisayardan erişilebilir.")

        payload = await asyncio.to_thread(_build_qr_payload)
        addresses = payload["addresses"]
        initial_b64 = payload["remote_qr_b64"] or payload["local_qr_b64"]
        initial_json = json.dumps(payload, ensure_ascii=False)

        ips_html = "".join(
            f"<li><b>{html.escape(a['interface'])}</b>: http://{html.escape(a['ip'])}:{config.port}</li>"
            for a in addresses
        )
        page = f"""<!DOCTYPE html>
<html lang="tr">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PC Eşleştirme QR Kodu</title>
<style>
  *{{box-sizing:border-box;}}
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#090e1a;color:#f1f5f9;font-family:Segoe UI,sans-serif;padding:20px;}}
  .card{{background:#111827;border:1px solid rgba(148,163,184,.2);border-radius:20px;padding:24px;max-width:460px;width:100%;text-align:center;box-shadow:0 24px 60px rgba(0,0,0,.45);}}
  .brand{{background:#fff;padding:6px 14px;border-radius:12px;max-width:190px;height:auto;margin:0 auto 14px;display:block;}}
  .tabs{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:14px 0 12px;}}
  .tab-btn{{appearance:none;border:1px solid rgba(148,163,184,.22);background:#1a2335;color:#cbd5e1;border-radius:10px;padding:9px 8px;font-size:.82rem;font-weight:600;cursor:pointer;}}
  .tab-btn.active{{background:linear-gradient(135deg,#38bdf8,#6366f1);border-color:transparent;color:#fff;}}
  .status-row{{display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;}}
  .pill{{display:inline-flex;align-items:center;gap:6px;background:#1a2335;border:1px solid rgba(148,163,184,.2);border-radius:999px;padding:5px 11px;font-size:.78rem;color:#e2e8f0;}}
  .dot{{width:8px;height:8px;border-radius:50%;background:#f59e0b;}}
  .dot.ok{{background:#22c55e;box-shadow:0 0 8px #22c55e;}}
  .dot.err{{background:#ef4444;}}
  .mini-btn{{appearance:none;border:1px solid rgba(148,163,184,.25);background:#1a2335;color:#f1f5f9;border-radius:999px;padding:5px 10px;font-size:.76rem;font-weight:600;cursor:pointer;}}
  .qr-wrap{{display:flex;justify-content:center;margin:10px 0;}}
  .qr{{background:#fff;padding:12px;border-radius:16px;width:240px;max-width:100%;height:auto;display:block;}}
  .url-box{{background:#090e1a;border:1px solid rgba(148,163,184,.18);border-radius:10px;padding:9px 10px;font-size:.8rem;color:#38bdf8;word-break:break-all;margin:8px 0;}}
  .pin{{font-size:1.55rem;letter-spacing:.25em;font-weight:700;color:#38bdf8;margin:4px 0 12px;}}
  ul{{text-align:left;font-size:.85rem;color:#cbd5e1;padding-left:18px;margin:8px 0 0;}}
  .hidden{{display:none;}}
</style></head>
<body><div class="card">
  <img class="brand" src="/static/logo.png" alt="sqnova Software" />
  <h2 style="margin:0 0 6px;">Telefonla Okut & Bağlan</h2>
  <p style="margin:0;color:#94a3b8;font-size:.86rem;">iPhone veya Android kamerasıyla QR kodu okutun.</p>
  <div id="acct-box" style="background:#0b1220;border:1px solid rgba(56,189,248,.35);border-radius:14px;padding:14px;margin:6px 0 12px;text-align:left;">
    <div style="font-weight:600;margin-bottom:4px;">👤 sqnova Hesabı</div>
    <div id="acct-text" style="color:#94a3b8;font-size:.84rem;line-height:1.45;">Durum kontrol ediliyor…</div>
    <div id="acct-code" class="hidden" style="font-family:Consolas,monospace;font-size:2rem;letter-spacing:.25em;text-align:center;margin:10px 0 4px;color:#f8fafc;"></div>
    <div id="acct-code-sub" class="hidden" style="color:#94a3b8;font-size:.78rem;text-align:center;"></div>
    <div style="display:flex;gap:8px;margin-top:10px;">
      <button id="acct-link-btn" class="mini-btn hidden" type="button">🔗 Hesaba Bağla</button>
      <button id="acct-unlink-btn" class="mini-btn hidden" type="button">Bağlantıyı Kaldır</button>
    </div>
  </div>
  <div class="tabs">
    <button id="tab-remote" class="tab-btn active" type="button">🌍 Farklı İnternet (4G/5G)</button>
    <button id="tab-local" class="tab-btn" type="button">🏠 Aynı Wi-Fi (Yerel)</button>
  </div>
  <div id="remote-status-bar" class="status-row">
    <span class="pill"><span id="tunnel-dot" class="dot"></span><span id="tunnel-label">Hazırlanıyor...</span></span>
    <button id="restart-tunnel-btn" class="mini-btn" type="button">🔄 Tüneli Yenile</button>
    <button id="switch-tunnel-btn" class="mini-btn" type="button">🔀 Sağlayıcı Değiştir</button>
  </div>
  <div class="qr-wrap">
    <img id="qr-img" class="qr" src="data:image/png;base64,{initial_b64}" alt="QR Kod" />
  </div>
  <div id="qr-wait-msg" class="hidden" style="color:#fbbf24;font-size:.82rem;margin-bottom:8px;"></div>
  <div class="url-box" id="active-url">{html.escape(payload["remote_url"] or payload["local_url"])}</div>
  <button id="copy-url-btn" class="mini-btn" type="button" style="margin-bottom:10px;">🔗 Adresi Kopyala</button>
  <div style="color:#94a3b8;font-size:.82rem;">Manuel Giriş PIN Kodu:</div>
  <div class="pin">{html.escape(config.pin)}</div>
  <ul id="lan-list">{ips_html}</ul>
  <p style="margin:14px 0 0;color:#94a3b8;font-size:.8rem;">Bu bir <b style="color:#f1f5f9;">sqnova software</b> ürünüdür.</p>
</div>
<script>
(() => {{
  let data = {initial_json};
  let mode = "remote";
  const $ = (id) => document.getElementById(id);

  function render() {{
    const t = data.tunnel || {{}};
    const dot = $("tunnel-dot");
    const lbl = $("tunnel-label");
    dot.className = "dot";
    if (!t.enabled || t.status === "disabled") {{
      lbl.textContent = "Uzaktan erişim kapalı";
    }} else if (t.status === "downloading") {{
      const pct = t.download_progress != null ? ` %${{t.download_progress}}` : "";
      lbl.textContent = `Tünel aracı indiriliyor${{pct}}`;
    }} else if (t.status === "verifying") {{
      lbl.textContent = "DNS & bağlantı doğrulanıyor...";
    }} else if (t.status === "connected" && data.remote_url) {{
      dot.classList.add("ok");
      if (t.provider === "render_relay") {{
        lbl.textContent = "Uzaktan erişim aktif (Kalıcı Render)";
      }} else if (t.provider === "localhost_run") {{
        lbl.textContent = "Uzaktan erişim aktif (Yedek Tünel)";
      }} else {{
        lbl.textContent = "Uzaktan erişim aktif (Cloudflare)";
      }}
    }} else if (t.status === "error") {{
      dot.classList.add("err");
      lbl.textContent = "Tünel hatası — yeniden deneniyor";
    }} else {{
      lbl.textContent = "Tünel bağlanıyor...";
    }}

    $("tab-remote").classList.toggle("active", mode === "remote");
    $("tab-local").classList.toggle("active", mode === "local");

    const waitEl = $("qr-wait-msg");
    if (mode === "remote") {{
      if (t.status === "connected" && data.remote_qr_b64 && data.remote_url) {{
        $("qr-img").src = "data:image/png;base64," + data.remote_qr_b64;
        $("qr-img").classList.remove("hidden");
        waitEl.classList.add("hidden");
        $("active-url").textContent = data.remote_url;
      }} else {{
        $("qr-img").classList.add("hidden");
        waitEl.classList.remove("hidden");
        if (t.status === "verifying") {{
          waitEl.textContent = "Tünel açıldı, telefonun hemen erişebilmesi için DNS doğrulaması yapılıyor (5-15 sn)...";
        }} else if (t.error && (t.error.includes("429") || t.error.includes("Tunnelstore"))) {{
          waitEl.textContent = "Cloudflare yoğun — yedek tünele geçiliyor...";
        }} else {{
          waitEl.textContent = t.error ? ("Hata: " + t.error) : "Farklı internet bağlantısı hazırlanıyor, birkaç saniye bekleyin...";
        }}
        $("active-url").textContent = "Bekleniyor...";
      }}
    }} else {{
      $("qr-img").src = "data:image/png;base64," + data.local_qr_b64;
      $("qr-img").classList.remove("hidden");
      waitEl.classList.add("hidden");
      $("active-url").textContent = data.local_url;
    }}
  }}

  $("tab-remote").addEventListener("click", () => {{ mode = "remote"; render(); }});
  $("tab-local").addEventListener("click", () => {{ mode = "local"; render(); }});
  $("copy-url-btn").addEventListener("click", async () => {{
    const url = mode === "remote" ? (data.remote_pair_url || data.remote_url) : (data.local_pair_url || data.local_url);
    if (!url) return;
    try {{ await navigator.clipboard.writeText(url); $("copy-url-btn").textContent = "✅ Kopyalandı"; setTimeout(() => $("copy-url-btn").textContent = "🔗 Adresi Kopyala", 1800); }} catch (_) {{}}
  }});
  $("restart-tunnel-btn").addEventListener("click", async () => {{
    $("restart-tunnel-btn").disabled = true;
    await fetch("/api/local/tunnel/restart", {{ method: "POST" }}).catch(() => {{}});
    setTimeout(() => {{ $("restart-tunnel-btn").disabled = false; poll(); }}, 800);
  }});
  $("switch-tunnel-btn").addEventListener("click", async () => {{
    $("switch-tunnel-btn").disabled = true;
    await fetch("/api/local/tunnel/switch", {{ method: "POST" }}).catch(() => {{}});
    setTimeout(() => {{ $("switch-tunnel-btn").disabled = false; poll(); }}, 800);
  }});

  async function poll() {{
    try {{
      const res = await fetch("/api/local/qr-data", {{ cache: "no-store" }});
      if (res.ok) {{
        data = await res.json();
        render();
      }}
    }} catch (_) {{}}
    const connected = data.tunnel && data.tunnel.status === "connected" && data.remote_url;
    setTimeout(poll, connected ? 15000 : 2000);
  }}

  let acct = null;
  function renderAccount() {{
    const a = acct || {{}};
    const txt = $("acct-text"), code = $("acct-code"), sub = $("acct-code-sub");
    $("acct-link-btn").classList.toggle("hidden", !!a.linked);
    $("acct-unlink-btn").classList.toggle("hidden", !a.linked);
    code.classList.toggle("hidden", !a.code || a.linked);
    sub.classList.toggle("hidden", !a.code || a.linked);
    if (a.linked) {{
      txt.innerHTML = "✅ Bu bilgisayar <b style='color:#f8fafc'></b> hesabına bağlı. Telefonda giriş yapınca QR gerekmez.";
      txt.querySelector("b").textContent = a.email || "";
    }} else if (a.code) {{
      txt.textContent = "Telefonda sqnova → Bilgisayarlarım → Bilgisayar ekle bölümüne bu kodu yazın:";
      code.textContent = a.code;
      sub.textContent = "Kod " + Math.ceil(a.code_expires_in / 60) + " dakika geçerli.";
    }} else if (a.error) {{
      txt.textContent = a.error;
    }} else {{
      txt.textContent = a.relay_connected
        ? "Hesabınıza bağlayın; telefonda bir kez giriş yapınca her açılışta QR okutmanız gerekmez."
        : "Uzaktan erişim bağlanınca bu bilgisayarı hesabınıza bağlayabilirsiniz.";
    }}
    $("acct-link-btn").disabled = !a.relay_connected;
  }}
  async function acctCall(path, method) {{
    try {{
      const r = await fetch(path, {{ method: method || "GET", cache: "no-store" }});
      const j = await r.json().catch(() => ({{}}));
      if (!r.ok) {{ acct = Object.assign({{}}, acct, {{ error: j.detail || "Hata", code: null }}); }} else {{ acct = j; }}
    }} catch (_) {{}}
    renderAccount();
  }}
  $("acct-link-btn").addEventListener("click", async () => {{
    $("acct-link-btn").disabled = true;
    await acctCall("/api/local/account/link-code", "POST");
  }});
  $("acct-unlink-btn").addEventListener("click", async () => {{
    if (!confirm("Bu bilgisayarın hesap bağlantısı kaldırılsın mı?")) return;
    await acctCall("/api/local/account/unlink", "POST");
  }});
  (function acctPoll() {{
    acctCall("/api/local/account").finally(() => setTimeout(acctPoll, acct && acct.code && !acct.linked ? 2000 : 6000));
  }})();

  render();
  setTimeout(poll, 2000);
}})();
</script>
</body></html>"""
        return HTMLResponse(page)

    @app.get("/pair")
    async def pair_with_qr(request: Request, code: str = "") -> RedirectResponse:
        """One-click QR pairing endpoint using a startup-scoped token."""
        if not code or not secrets.compare_digest(code, app.state.pairing_code):
            return RedirectResponse(url="/?pair=invalid", status_code=302)
        did = await asyncio.to_thread(
            device_store.add, "", request.headers.get("user-agent", ""), _client_ip(request), "qr"
        )
        token = auth.create_session_token(did)
        resp = RedirectResponse(url=f"/#pair_token={token}", status_code=302)
        _set_session_cookie(resp, request, token)
        return resp

    @app.get("/api/auth/token", dependencies=[Depends(require_user)])
    async def get_persistent_token(request: Request) -> dict[str, Any]:
        """Issue a fresh long-lived token for saving this PC on the phone (same paired device)."""
        _, did = auth.current_device(request)
        if did == ACCOUNT_DEVICE_ID:
            # Account sessions live on the relay; no PC token is handed out for them.
            return {"token": None, "ttl_seconds": 0}
        return {
            "token": auth.create_session_token(did),
            "ttl_seconds": config.session_ttl_seconds,
        }

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        account = auth.is_account_connection(request)
        return {
            "authenticated": account or auth.is_request_authenticated(request),
            "allow_shell": config.allow_shell,
            "account": config.account_owner_email if account else None,
        }

    @app.post("/api/auth/login")
    async def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        ok, retry_after = auth.verify_pin(_client_ip(request), payload.pin)
        if not ok:
            if retry_after > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Çok fazla hatalı deneme. {retry_after} saniye bekleyin.",
                )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Hatalı PIN.")

        ua = request.headers.get("user-agent", "")
        ip = _client_ip(request)
        local = _is_local_direct_request(request)
        if local or not config.require_device_approval:
            did = await asyncio.to_thread(device_store.add, payload.device_name, ua, ip, "pin-local" if local else "pin")
            token = auth.create_session_token(did)
            _set_session_cookie(response, request, token)
            return {"ok": True, "token": token, "allow_shell": config.allow_shell}

        try:
            req = device_store.create_pending(payload.device_name, ua, ip)
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "ok": True,
            "pending": True,
            "request_id": req["id"],
            "device_name": req["name"],
            "expires_in": PENDING_TTL_SECONDS,
        }

    @app.get("/api/auth/pending/{request_id}")
    async def login_pending(request_id: str, request: Request, response: Response) -> dict[str, Any]:
        """Polled by a device waiting for approval. The request id is a 192-bit secret."""
        req = device_store.get_pending(request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="İstek bulunamadı. Lütfen tekrar giriş yapın.")
        st = req["status"]
        if st == "pending":
            return {"status": "pending", "expires_in": max(0, int(PENDING_TTL_SECONDS - (time.time() - req["created"])))}
        if st == "denied":
            raise HTTPException(status_code=403, detail="Bu cihaz bilgisayarda reddedildi.")
        if st == "approved":
            did = device_store.claim(request_id)
            if did:
                token = auth.create_session_token(did)
                _set_session_cookie(response, request, token)
                return {"status": "approved", "token": token, "allow_shell": config.allow_shell}
        raise HTTPException(status_code=410, detail="Onay süresi doldu. Lütfen tekrar giriş yapın.")

    @app.post("/api/auth/logout")
    async def logout(request: Request, response: Response) -> dict[str, bool]:
        ok, did = auth.current_device(request)
        if ok and did and did != ACCOUNT_DEVICE_ID:
            await asyncio.to_thread(device_store.revoke, did)
            await _close_device_sockets(did)
        response.delete_cookie(SESSION_COOKIE_NAME)
        return {"ok": True}

    # ---- Paired devices & sessions ----
    @app.get("/api/devices", dependencies=[Depends(require_user)])
    async def api_devices(request: Request) -> dict[str, Any]:
        _, did = auth.current_device(request)
        return {
            "devices": device_store.list(),
            "pending": device_store.list_pending(),
            "current": did,
            "legacy_sessions_allowed": config.legacy_sessions_allowed,
            "require_device_approval": config.require_device_approval,
        }

    @app.post("/api/devices/{device_id}/revoke", dependencies=[Depends(require_user)])
    async def api_device_revoke(device_id: str) -> dict[str, Any]:
        if device_id == "legacy":
            await asyncio.to_thread(device_store.revoke_legacy)
            await _close_device_sockets(None)
            return {"ok": True}
        if not await asyncio.to_thread(device_store.revoke, device_id):
            raise HTTPException(status_code=404, detail="Cihaz bulunamadı.")
        await _close_device_sockets(device_id)
        return {"ok": True}

    @app.post("/api/devices/revoke-others", dependencies=[Depends(require_user)])
    async def api_device_revoke_others(request: Request) -> dict[str, Any]:
        _, did = auth.current_device(request)
        others = [d["id"] for d in device_store.list() if d["id"] != did]
        count = await asyncio.to_thread(device_store.revoke_all_except, did)
        for other in others:
            await _close_device_sockets(other)
        await _close_device_sockets(None)
        return {"ok": True, "revoked": count}

    @app.post("/api/devices/{device_id}/rename", dependencies=[Depends(require_user)])
    async def api_device_rename(device_id: str, payload: DeviceRenameRequest) -> dict[str, Any]:
        if not await asyncio.to_thread(device_store.rename, device_id, payload.name):
            raise HTTPException(status_code=404, detail="Cihaz bulunamadı.")
        return {"ok": True}

    @app.post("/api/devices/pending/{request_id}/{decision}", dependencies=[Depends(require_user)])
    async def api_device_decide(request_id: str, decision: str) -> dict[str, Any]:
        if decision not in ("approve", "deny"):
            raise HTTPException(status_code=400, detail="Geçersiz karar.")
        req = await asyncio.to_thread(device_store.decide, request_id, decision == "approve", "device")
        if req is None:
            raise HTTPException(status_code=404, detail="İstek bulunamadı veya süresi doldu.")
        return {"ok": True, "status": req["status"]}

    @app.post("/api/devices/settings", dependencies=[Depends(require_user)])
    async def api_device_settings(payload: DeviceSettingsRequest, request: Request) -> dict[str, Any]:
        # Turning approval OFF weakens security, so only allow it from the PC itself.
        if not payload.require_device_approval and not _is_local_direct_request(request):
            raise HTTPException(status_code=403, detail="Cihaz onayı yalnızca bu bilgisayarın kendisinden kapatılabilir.")
        config.require_device_approval = payload.require_device_approval
        await asyncio.to_thread(_save_cfg)
        return {"ok": True, "require_device_approval": config.require_device_approval}

    @app.get("/api/system", dependencies=[Depends(require_user)])
    async def api_system() -> dict[str, Any]:
        return await asyncio.to_thread(get_system_snapshot, config.ping_host)

    @app.get("/api/wol-info", dependencies=[Depends(require_user)])
    async def api_wol_info() -> dict[str, Any]:
        return await asyncio.to_thread(get_wol_info)

    @app.get("/api/processes", dependencies=[Depends(require_user)])
    async def api_processes(q: str = "", limit: int = 50) -> dict[str, Any]:
        procs = await asyncio.to_thread(list_processes, q, limit)
        return {"processes": procs}

    @app.get("/api/processes/grouped", dependencies=[Depends(require_user)])
    async def api_processes_grouped(limit: int = 12) -> dict[str, Any]:
        groups = await asyncio.to_thread(list_grouped_processes, limit)
        return {"groups": groups}

    @app.post("/api/processes/group-kill", dependencies=[Depends(require_control_unlocked)])
    async def api_processes_group_kill(payload: ProcessGroupKillRequest) -> dict[str, Any]:
        return await asyncio.to_thread(terminate_process_group, payload.pids)

    @app.post("/api/processes/{pid}/kill", dependencies=[Depends(require_control_unlocked)])
    async def api_kill_process(pid: int) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(terminate_process, pid)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"İşlem sonlandırılamadı: {exc}") from exc

    @app.get("/api/monitors", dependencies=[Depends(require_user)])
    async def api_monitors() -> dict[str, Any]:
        return {"monitors": await asyncio.to_thread(list_monitors)}

    @app.get("/api/screen.jpg", dependencies=[Depends(require_user)])
    async def api_screen_snapshot(
        monitor: int = 1,
        quality: int = 60,
        width: int = 1280,
        zoom: float = 1.0,
        cx: float = 0.5,
        cy: float = 0.5,
        follow_cursor: bool = False,
    ) -> Response:
        try:
            if zoom > 1.02:
                data = await asyncio.to_thread(
                    capture_screen_jpeg, monitor, quality, width, zoom, cx, cy, follow_cursor
                )
            else:
                data = await asyncio.to_thread(capture_screen_jpeg, monitor, quality, width)
            return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except ScreenCaptureError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/input/mouse", dependencies=[Depends(require_control_unlocked)])
    async def api_mouse(payload: MouseActionRequest) -> dict[str, str]:
        def _exec() -> None:
            if payload.action == "move_rel":
                move_mouse_relative(payload.dx, payload.dy)
            elif payload.action == "move_abs":
                move_mouse_normalized(payload.nx, payload.ny, payload.monitor)
            elif payload.action == "click":
                click_mouse(payload.button, payload.double)
            elif payload.action == "tap":
                move_mouse_normalized(payload.nx, payload.ny, payload.monitor)
                click_mouse(payload.button, payload.double)
            elif payload.action == "scroll":
                scroll_mouse(payload.delta)
            else:
                raise ValueError("Geçersiz fare komutu.")

        try:
            await asyncio.to_thread(_exec)
            return {"status": "ok"}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/input/key", dependencies=[Depends(require_control_unlocked)])
    async def api_key(payload: KeyActionRequest) -> dict[str, str]:
        try:
            if payload.text:
                await asyncio.to_thread(type_unicode_text, payload.text)
            elif payload.combo:
                await asyncio.to_thread(press_key_combo, payload.combo)
            else:
                raise ValueError("Metin veya tuş kombinasyonu gerekli.")
            return {"status": "ok"}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/audio", dependencies=[Depends(require_user)])
    async def api_audio_get() -> dict[str, Any]:
        return await asyncio.to_thread(get_audio_state)

    @app.post("/api/audio/volume", dependencies=[Depends(require_user)])
    async def api_audio_volume(payload: VolumeRequest) -> dict[str, Any]:
        return await asyncio.to_thread(set_audio_volume, payload.level)

    @app.post("/api/audio/mute", dependencies=[Depends(require_user)])
    async def api_audio_mute(payload: MuteRequest) -> dict[str, Any]:
        return await asyncio.to_thread(toggle_mute, payload.muted)

    @app.post("/api/media/{action}", dependencies=[Depends(require_control_unlocked)])
    async def api_media(action: str) -> dict[str, str]:
        try:
            return await asyncio.to_thread(send_media_action, action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/power", dependencies=[Depends(require_control_unlocked)])
    async def api_power(payload: PowerRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(run_power_action, payload.action, payload.delay_seconds)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/brightness", dependencies=[Depends(require_user)])
    async def api_brightness_get() -> dict[str, Any]:
        return await asyncio.to_thread(get_brightness)

    @app.post("/api/brightness", dependencies=[Depends(require_user)])
    async def api_brightness_set(payload: BrightnessRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(set_brightness, payload.level)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/alert", dependencies=[Depends(require_user)])
    async def api_send_alert(payload: AlertRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                send_screen_alert,
                payload.message,
                payload.title,
                payload.mode,
                payload.level,
                payload.beep,
                payload.speak,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/windows", dependencies=[Depends(require_user)])
    async def api_windows_list() -> dict[str, Any]:
        return {"windows": await asyncio.to_thread(list_open_windows)}

    @app.post("/api/windows/{hwnd}/{action}", dependencies=[Depends(require_control_unlocked)])
    async def api_windows_control(hwnd: int, action: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(control_window, hwnd, action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/windows/{hwnd}/preview.jpg", dependencies=[Depends(require_user)])
    async def api_window_preview(hwnd: int, width: int = 380) -> Response:
        def _snap() -> bytes:
            grab = grab_screen_raw(monitor_index=1, window_hwnd=int(hwnd))
            data, _ = encode_screen_grab(grab, quality=46, max_width=max(180, min(800, int(width))), draw_cursor=False)
            return data or b""

        try:
            jpeg = await asyncio.to_thread(_snap)
            if not jpeg:
                raise HTTPException(status_code=404, detail="Önizleme alınamadı")
            return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except ScreenCaptureError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/phone-apps", dependencies=[Depends(require_user)])
    async def api_phone_apps(refresh: int = 0) -> dict[str, Any]:
        return await asyncio.to_thread(get_phone_app_hub, config, bool(refresh))

    @app.post("/api/phone-apps/launch", dependencies=[Depends(require_control_unlocked)])
    async def api_phone_apps_launch(payload: PhoneAppLaunchRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                launch_phone_app, config, payload.kind, payload.target, payload.name, int(payload.hwnd)
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/clipboard", dependencies=[Depends(require_user)])
    async def api_clipboard_get() -> dict[str, str]:
        return {"text": await asyncio.to_thread(get_clipboard_text)}

    @app.post("/api/clipboard", dependencies=[Depends(require_user)])
    async def api_clipboard_set(payload: ClipboardRequest) -> dict[str, str]:
        await asyncio.to_thread(set_clipboard_text, payload.text)
        return {"status": "ok"}

    @app.get("/api/files/roots", dependencies=[Depends(require_user)])
    async def api_file_roots() -> dict[str, Any]:
        roots = [
            {"key": k, "label": ROOT_LABELS.get(k, k.title()), "path": str(v)}
            for k, v in config.file_roots.items()
        ]
        return {"roots": roots, "upload_dir": config.upload_dir}

    @app.get("/api/files/list", dependencies=[Depends(require_user)])
    async def api_files_list(root: str = "downloads", path: str = "") -> dict[str, Any]:
        try:
            return await asyncio.to_thread(list_directory, config.file_roots, root, path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/files/download", dependencies=[Depends(require_user)])
    async def api_files_download(root: str = "downloads", path: str = "") -> FileResponse:
        try:
            target = resolve_safe_path(config.file_roots, root, path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
        return FileResponse(target, filename=target.name)

    @app.post("/api/files/upload", dependencies=[Depends(require_user)])
    async def api_files_upload(
        file: UploadFile = File(...),
        root: str = Form("downloads"),
        path: str = Form(""),
    ) -> dict[str, Any]:
        try:
            if root and root in config.file_roots:
                dest_dir = resolve_safe_path(config.file_roots, root, path)
            else:
                dest_dir = Path(config.upload_dir).resolve()
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = sanitize_filename(file.filename or "yuklenen_dosya")
        dest_file = dest_dir / safe_name

        # Avoid silent overwrite by suffixing if file exists
        if dest_file.exists():
            stem = dest_file.stem
            suffix = dest_file.suffix
            counter = 1
            while dest_file.exists():
                dest_file = dest_dir / f"{stem}_{counter}{suffix}"
                counter += 1

        content = await file.read()
        await asyncio.to_thread(dest_file.write_bytes, content)
        return {"filename": dest_file.name, "size": len(content), "saved_to": str(dest_file)}

    @app.post("/api/files/mkdir", dependencies=[Depends(require_user)])
    async def api_files_mkdir(payload: FileActionRequest) -> dict[str, str]:
        try:
            return await asyncio.to_thread(create_folder, config.file_roots, payload.root, payload.path, payload.name)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/files/open", dependencies=[Depends(require_user)])
    async def api_files_open(payload: FileActionRequest) -> dict[str, str]:
        try:
            return await asyncio.to_thread(open_entry_on_pc, config.file_roots, payload.root, payload.path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/files/delete", dependencies=[Depends(require_user)])
    async def api_files_delete(payload: FileActionRequest) -> dict[str, str]:
        try:
            return await asyncio.to_thread(delete_entry, config.file_roots, payload.root, payload.path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/apps", dependencies=[Depends(require_user)])
    async def api_apps() -> dict[str, Any]:
        return {"apps": config.quick_apps, "allow_shell": config.allow_shell}

    @app.post("/api/apps", dependencies=[Depends(require_user)])
    async def api_add_app(payload: QuickAppCreateRequest) -> dict[str, str]:
        try:
            return await asyncio.to_thread(add_quick_app, config, payload.name, payload.command)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/apps/{app_id}", dependencies=[Depends(require_user)])
    async def api_remove_app(app_id: str) -> dict[str, str]:
        try:
            return await asyncio.to_thread(remove_quick_app, config, app_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/apps/{app_id}/launch", dependencies=[Depends(require_control_unlocked)])
    async def api_launch_app(app_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(launch_quick_app, config, app_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Başlatılamadı: {exc}") from exc

    @app.post("/api/open-url", dependencies=[Depends(require_control_unlocked)])
    async def api_open_url(payload: UrlRequest) -> dict[str, str]:
        try:
            return await asyncio.to_thread(open_url_on_pc, payload.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/youtube/search", dependencies=[Depends(require_control_unlocked)])
    async def api_youtube_search(payload: YoutubeSearchRequest) -> dict[str, str]:
        try:
            return await asyncio.to_thread(search_youtube_on_pc, payload.query)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/shell", dependencies=[Depends(require_control_unlocked)])
    async def api_shell(payload: ShellRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(run_shell_command, config, payload.command)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/control-lock", dependencies=[Depends(require_user)])
    async def api_get_control_lock() -> dict[str, Any]:
        return control_lock.get_state()

    @app.post("/api/control-lock", dependencies=[Depends(require_user)])
    async def api_set_control_lock(payload: ControlLockRequest) -> dict[str, Any]:
        try:
            if payload.remote_locked is not None:
                control_lock.set_remote_locked(payload.remote_locked)
            if payload.pc_input_locked is not None:
                await asyncio.to_thread(control_lock.set_pc_input_locked, payload.pc_input_locked)
            return control_lock.get_state()
        except (PermissionError, RuntimeError) as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.get("/api/audio/inputs", dependencies=[Depends(require_user)])
    async def api_audio_inputs() -> dict[str, Any]:
        return await asyncio.to_thread(list_input_devices)

    @app.get("/api/remote/status", dependencies=[Depends(require_user)])
    async def api_remote_status() -> dict[str, Any]:
        return tunnel.get_state()

    @app.post("/api/remote/toggle", dependencies=[Depends(require_user)])
    async def api_remote_toggle(payload: RemoteToggleRequest) -> dict[str, Any]:
        config.remote_access = payload.enabled
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        await asyncio.to_thread(tunnel.set_enabled, payload.enabled)
        return tunnel.get_state()

    @app.post("/api/remote/restart", dependencies=[Depends(require_user)])
    async def api_remote_restart() -> dict[str, Any]:
        config.remote_access = True
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        await asyncio.to_thread(tunnel.restart)
        return tunnel.get_state()

    @app.post("/api/remote/switch", dependencies=[Depends(require_user)])
    async def api_remote_switch() -> dict[str, Any]:
        config.remote_access = True
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return await asyncio.to_thread(tunnel.switch_provider)

    @app.post("/api/remote/relay-config", dependencies=[Depends(require_user)])
    async def api_remote_relay_config(payload: RelayConfigRequest) -> dict[str, Any]:
        url = payload.relay_url.strip().rstrip("/")
        secret = payload.relay_secret.strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="Render URL 'https://' veya 'http://' ile başlamalıdır.")
        if url and url != DEFAULT_RELAY_URL and not secret:
            raise HTTPException(status_code=400, detail="Kendi relay sunucunuz için RELAY_SECRET değeri gereklidir.")
        config.relay_url = url
        config.relay_secret = secret
        config.remote_access = True
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        eff_url, eff_secret, _ = effective_relay(config)
        return await asyncio.to_thread(tunnel.configure_relay, eff_url, eff_secret)

    @app.post("/api/voice/command", dependencies=[Depends(require_control_unlocked)])
    async def api_voice_command(payload: VoiceCommandRequest) -> dict[str, Any]:
        return await asyncio.to_thread(execute_voice_command, payload.text, config, payload.confirmed)

    # ---- PhoneBox Deck, Per-App Audio Mixer, Power Plans, Macros & Integrations ----

    @app.get("/api/audio/sessions", dependencies=[Depends(require_user)])
    async def api_audio_sessions() -> dict[str, Any]:
        sessions, mic = await asyncio.gather(
            asyncio.to_thread(list_audio_sessions),
            asyncio.to_thread(get_mic_audio_state),
        )
        return {"sessions": sessions, "mic": mic}

    @app.post("/api/audio/sessions/set", dependencies=[Depends(require_user)])
    async def api_audio_session_set(payload: AppSessionVolumeRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(set_app_session_volume, payload.app_id, payload.volume, payload.muted)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/audio/mic", dependencies=[Depends(require_user)])
    async def api_audio_mic_set(payload: MicControlRequest) -> dict[str, Any]:
        return await asyncio.to_thread(set_mic_audio_state, payload.volume, payload.muted)

    @app.post("/api/audio/panic-mute", dependencies=[Depends(require_user)])
    async def api_audio_panic_mute(payload: PanicMuteRequest) -> dict[str, Any]:
        return await asyncio.to_thread(panic_mute, payload.muted)

    @app.get("/api/audio/now-playing", dependencies=[Depends(require_user)])
    async def api_audio_now_playing() -> dict[str, Any]:
        return await asyncio.to_thread(get_now_playing)

    @app.get("/api/system/power-plans", dependencies=[Depends(require_user)])
    async def api_power_plans_list() -> dict[str, Any]:
        return {"plans": await asyncio.to_thread(list_power_plans)}

    @app.post("/api/system/power-plans", dependencies=[Depends(require_control_unlocked)])
    async def api_power_plans_set(payload: PowerPlanRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(set_power_plan, payload.guid)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/macros", dependencies=[Depends(require_user)])
    async def api_macros_list() -> dict[str, Any]:
        return {"macros": list(config.macros)}

    @app.post("/api/macros", dependencies=[Depends(require_user)])
    async def api_macros_upsert(payload: MacroUpsertRequest) -> dict[str, Any]:
        try:
            macro = upsert_macro(config, payload.model_dump())
            return {"macro": macro, "macros": list(config.macros)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/macros/{macro_id}", dependencies=[Depends(require_user)])
    async def api_macros_delete(macro_id: str) -> dict[str, Any]:
        try:
            res = delete_macro(config, macro_id)
            return {**res, "macros": list(config.macros)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/macros/{macro_id}/run", dependencies=[Depends(require_control_unlocked)])
    async def api_macros_run(macro_id: str) -> dict[str, Any]:
        macro = next((m for m in config.macros if m.get("id") == macro_id), None)
        if not macro:
            raise HTTPException(status_code=404, detail=f"Makro bulunamadı: {macro_id}")
        try:
            return await asyncio.to_thread(execute_macro, macro, config)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/deck", dependencies=[Depends(require_user)])
    async def api_deck_get() -> dict[str, Any]:
        templates = [
            {"id": tid, "name": t["name"], "description": t["description"], "page_count": len(t["pages"])}
            for tid, t in DECK_TEMPLATES.items()
        ]
        return {
            "deck": sanitize_deck_config(config.deck_config),
            "catalog": WIDGET_CATALOG,
            "templates": templates,
            "notes": config.desk_notes,
            "todos": list(config.desk_todos),
            "weather_city": config.weather_city,
            "ping_host": config.ping_host,
        }

    @app.put("/api/deck", dependencies=[Depends(require_user)])
    async def api_deck_put(payload: DeckConfigRequest) -> dict[str, Any]:
        sanitized = sanitize_deck_config(payload.model_dump())
        config.deck_config = sanitized
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return {"deck": sanitized}

    @app.post("/api/deck/template", dependencies=[Depends(require_user)])
    async def api_deck_apply_template(payload: DeckTemplateRequest) -> dict[str, Any]:
        try:
            new_deck = apply_deck_template(payload.template_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        config.deck_config = new_deck
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return {"deck": new_deck}

    @app.put("/api/desk/notes", dependencies=[Depends(require_user)])
    async def api_desk_notes_put(payload: DeskNotesRequest) -> dict[str, Any]:
        config.desk_notes = payload.notes
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return {"notes": config.desk_notes}

    @app.put("/api/desk/todos", dependencies=[Depends(require_user)])
    async def api_desk_todos_put(payload: DeskTodosRequest) -> dict[str, Any]:
        clean_todos: list[dict[str, Any]] = []
        for idx, item in enumerate(payload.todos[:50]):
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text") or "").strip()[:140]
            if not txt:
                continue
            tid = str(item.get("id") or f"t-{idx + 1}")[:32]
            clean_todos.append({"id": tid, "text": txt, "done": bool(item.get("done", False))})
        config.desk_todos = clean_todos
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return {"todos": clean_todos}

    @app.get("/api/desk/weather", dependencies=[Depends(require_user)])
    async def api_desk_weather(city: str = "") -> dict[str, Any]:
        manual = (city or config.weather_city or "").strip()
        if not is_auto_city(manual):
            data = await get_weather(manual)
            return {**data, "location_source": "manual"}
        coords = config.weather_coords or {}
        if coords.get("lat") is not None and time.time() - float(coords.get("ts", 0)) < 30 * 86400:
            data = await get_weather("", coords=coords)
            return {**data, "location_source": "phone"}
        pc_loc = await detect_pc_location()
        if pc_loc:
            data = await get_weather("", coords=pc_loc)
            return {**data, "location_source": pc_loc["source"]}
        data = await get_weather("Istanbul")
        return {**data, "location_source": "default"}

    @app.post("/api/desk/location", dependencies=[Depends(require_user)])
    async def api_desk_location(payload: LocationRequest) -> dict[str, Any]:
        """The phone reports its GPS position for automatic weather (only used while the city is 'automatic')."""
        name = await reverse_geocode(payload.lat, payload.lon)
        config.weather_coords = {"lat": round(payload.lat, 3), "lon": round(payload.lon, 3), "name": name, "ts": int(time.time())}
        await asyncio.to_thread(_save_cfg)
        return {"ok": True, "name": name}

    @app.get("/api/desk/ai-sessions", dependencies=[Depends(require_user)])
    async def api_desk_ai_sessions() -> dict[str, Any]:
        return {"sessions": await asyncio.to_thread(list_local_ai_sessions)}

    @app.post("/api/desk/ai-action", dependencies=[Depends(require_control_unlocked)])
    async def api_desk_ai_action(payload: AiActionRequest) -> dict[str, Any]:
        def _exec() -> dict[str, Any]:
            if payload.app.strip():
                try:
                    open_or_focus_app(payload.app.strip(), config)
                    import time as _t
                    _t.sleep(0.35)
                except Exception:
                    pass
            return click_dialog_action("deny" if payload.intent == "deny" else "allow")

        return await asyncio.to_thread(_exec)

    @app.get("/api/desk/markets", dependencies=[Depends(require_user)])
    async def api_desk_markets() -> dict[str, Any]:
        return await get_markets_crypto()

    @app.get("/api/desk/news", dependencies=[Depends(require_user)])
    async def api_desk_news() -> dict[str, Any]:
        return await get_hacker_news(5)

    def _safe_integrations_view() -> dict[str, Any]:
        integ = config.integrations or {}
        obs = integ.get("obs") or {}
        ha = integ.get("home_assistant") or {}
        return {
            "weather_city": config.weather_city,
            "ping_host": config.ping_host,
            "obs": {
                "enabled": bool(obs.get("enabled", False)),
                "host": str(obs.get("host") or "127.0.0.1"),
                "port": int(obs.get("port") or 4455),
                "has_password": bool(obs.get("password")),
            },
            "home_assistant": {
                "enabled": bool(ha.get("enabled", False)),
                "url": str(ha.get("url") or ""),
                "has_token": bool(ha.get("token")),
                "entities": list(ha.get("entities") or []),
            },
            "docker_enabled": bool(integ.get("docker_enabled", True)),
            "webhook_secret": str(integ.get("webhook_secret") or ""),
        }

    @app.get("/api/integrations/config", dependencies=[Depends(require_user)])
    async def api_integrations_config_get() -> dict[str, Any]:
        return _safe_integrations_view()

    @app.put("/api/integrations/config", dependencies=[Depends(require_user)])
    async def api_integrations_config_put(payload: IntegrationsConfigRequest) -> dict[str, Any]:
        if payload.weather_city is not None:
            # Empty (or "otomatik") switches the weather widget to automatic location.
            config.weather_city = "" if is_auto_city(payload.weather_city) else payload.weather_city.strip()[:60]
        if payload.ping_host is not None and payload.ping_host.strip():
            config.ping_host = payload.ping_host.strip()[:64]

        integ = dict(config.integrations or {})
        if isinstance(payload.obs, dict):
            obs = dict(integ.get("obs") or {})
            if "enabled" in payload.obs:
                obs["enabled"] = bool(payload.obs["enabled"])
            if "host" in payload.obs and str(payload.obs["host"]).strip():
                obs["host"] = str(payload.obs["host"]).strip()[:120]
            if "port" in payload.obs:
                obs["port"] = max(1, min(65535, int(payload.obs["port"] or 4455)))
            if payload.obs.get("password"):
                obs["password"] = str(payload.obs["password"])
            integ["obs"] = obs

        if isinstance(payload.home_assistant, dict):
            ha = dict(integ.get("home_assistant") or {})
            if "enabled" in payload.home_assistant:
                ha["enabled"] = bool(payload.home_assistant["enabled"])
            if "url" in payload.home_assistant:
                ha["url"] = str(payload.home_assistant["url"] or "").strip().rstrip("/")[:200]
            if payload.home_assistant.get("token"):
                ha["token"] = str(payload.home_assistant["token"]).strip()
            if "entities" in payload.home_assistant and isinstance(payload.home_assistant["entities"], list):
                ha["entities"] = [str(e).strip() for e in payload.home_assistant["entities"][:30] if str(e).strip()]
            integ["home_assistant"] = ha

        if payload.docker_enabled is not None:
            integ["docker_enabled"] = bool(payload.docker_enabled)
        if payload.regenerate_webhook_secret:
            integ["webhook_secret"] = secrets.token_hex(12)

        config.integrations = integ
        if not os.environ.get("PANEL_SKIP_SAVE"):
            await asyncio.to_thread(save_config, config)
        return _safe_integrations_view()

    @app.get("/api/integrations/obs/status", dependencies=[Depends(require_user)])
    async def api_obs_status() -> dict[str, Any]:
        return await obs_get_status((config.integrations or {}).get("obs") or {})

    @app.post("/api/integrations/obs/action", dependencies=[Depends(require_control_unlocked)])
    async def api_obs_action(payload: ObsActionRequest) -> dict[str, Any]:
        obs_cfg = (config.integrations or {}).get("obs") or {}
        if not obs_cfg.get("enabled", False):
            raise HTTPException(status_code=400, detail="OBS entegrasyonu kapalı.")
        try:
            return await obs_run_action(obs_cfg, payload.action, payload.scene)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/webhooks", dependencies=[Depends(require_user)])
    async def api_webhooks_list() -> dict[str, Any]:
        return {"events": webhook_store.list_events()}

    @app.delete("/api/webhooks", dependencies=[Depends(require_user)])
    async def api_webhooks_clear() -> dict[str, str]:
        webhook_store.clear()
        return {"status": "cleared"}

    @app.post("/api/webhooks/incoming")
    async def api_webhooks_incoming(payload: WebhookIncomingRequest, request: Request) -> dict[str, Any]:
        expected_secret = str((config.integrations or {}).get("webhook_secret") or "")
        provided_secret = (request.headers.get("x-webhook-secret") or request.query_params.get("secret") or "").strip()
        secret_ok = bool(expected_secret and provided_secret and secrets.compare_digest(provided_secret, expected_secret))
        if not secret_ok and not auth.is_request_authenticated(request):
            raise HTTPException(status_code=401, detail="Geçersiz webhook anahtarı veya oturum.")

        event = webhook_store.add_event(
            title=payload.title,
            message=payload.message,
            level=payload.level,
            source=payload.source,
            value=payload.value,
        )
        if payload.notify_pc and payload.message.strip():
            alert_lvl = payload.level if payload.level in ("info", "warning", "error") else "info"
            await asyncio.to_thread(
                send_screen_alert,
                payload.message,
                payload.title or "Webhook Bildirimi",
                "toast",
                alert_lvl,
                True,
                False,
            )
        return {"ok": True, "event": event}

    @app.get("/api/integrations/docker", dependencies=[Depends(require_user)])
    async def api_docker_list() -> dict[str, Any]:
        enabled = bool((config.integrations or {}).get("docker_enabled", True))
        return await asyncio.to_thread(list_docker_containers, enabled)

    @app.post("/api/integrations/docker/{container_id}/{action}", dependencies=[Depends(require_control_unlocked)])
    async def api_docker_control(container_id: str, action: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(control_docker_container, container_id, action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/integrations/ha/states", dependencies=[Depends(require_user)])
    async def api_ha_states() -> dict[str, Any]:
        return await ha_get_states((config.integrations or {}).get("home_assistant") or {})

    @app.post("/api/integrations/ha/toggle", dependencies=[Depends(require_control_unlocked)])
    async def api_ha_toggle(payload: HaToggleRequest) -> dict[str, Any]:
        try:
            return await ha_toggle_entity((config.integrations or {}).get("home_assistant") or {}, payload.entity_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---- Peripherals, Drivers & Cross-Brand RGB Sync Hub ----
    @app.get("/api/peripherals", dependencies=[Depends(require_user)])
    async def api_peripherals_scan(refresh: int = 0) -> dict[str, Any]:
        return await asyncio.to_thread(peripheral_hub.scan, bool(refresh), config.peripherals)

    @app.post("/api/peripherals/rgb", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_rgb(payload: PeripheralRgbRequest) -> dict[str, Any]:
        res = await asyncio.to_thread(
            peripheral_hub.apply_sync,
            payload.color_hex,
            payload.mode,
            payload.brightness,
            payload.target,
            payload.secondary_hex,
            payload.sync_ui,
        )
        config.peripherals.update(res.get("state") or {})
        if not os.environ.get("PANEL_SKIP_SAVE"):
            save_config(config)
        return res

    @app.post("/api/peripherals/tuning", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_tuning(payload: PeripheralTuningRequest) -> dict[str, Any]:
        tuning = await asyncio.to_thread(
            set_input_tuning,
            payload.mouse_speed,
            payload.pointer_precision,
            payload.wheel_lines,
            payload.keyboard_speed,
        )
        return {"ok": True, "tuning": tuning}

    @app.post("/api/peripherals/driver/save", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_driver_save(payload: PeripheralDriverSaveRequest) -> dict[str, Any]:
        role = payload.role.strip().lower()
        clean_path = payload.exe_path.strip().strip('"')
        if role == "keyboard":
            config.peripherals["keyboard_driver_path"] = clean_path
        elif role == "mouse":
            config.peripherals["mouse_driver_path"] = clean_path
        else:
            extra = list(config.peripherals.get("custom_drivers") or [])
            if clean_path:
                extra = [d for d in extra if d.get("exe_path") != clean_path]
                extra.insert(0, {"name": payload.name.strip() or Path(clean_path).stem, "exe_path": clean_path})
            config.peripherals["custom_drivers"] = extra[:16]
        if not os.environ.get("PANEL_SKIP_SAVE"):
            save_config(config)
        return {"ok": True, "peripherals": config.peripherals}

    @app.post("/api/peripherals/driver/launch", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_driver_launch(payload: PeripheralDriverLaunchRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(peripheral_hub.launch_driver_exe, payload.exe_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/peripherals/fix-conflict", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_fix_conflict(payload: PeripheralConflictFixRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(peripheral_hub.fix_conflict, payload.action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/peripherals/openrgb/start", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_openrgb_start(admin: int = 0) -> dict[str, Any]:
        return await asyncio.to_thread(peripheral_hub.start_openrgb_server, bool(admin))

    @app.post("/api/peripherals/openrgb/install", dependencies=[Depends(require_control_unlocked)])
    async def api_peripherals_openrgb_install() -> dict[str, Any]:
        return await asyncio.to_thread(peripheral_hub.install_openrgb_winget)

    @app.get("/api/peripherals/openrgb/install-status", dependencies=[Depends(require_user)])
    async def api_peripherals_openrgb_install_status() -> dict[str, Any]:
        return await asyncio.to_thread(peripheral_hub.install_status)

    @app.websocket("/ws/control")
    async def ws_control(websocket: WebSocket) -> None:
        if not auth.is_websocket_authenticated(websocket):
            await websocket.close(code=4401)
            return
        _track_ws(websocket)

        await websocket.accept()

        async def telemetry_loop() -> None:
            while True:
                snapshot = await asyncio.to_thread(get_system_snapshot, config.ping_host)
                try:
                    audio = await asyncio.to_thread(get_audio_state)
                except Exception:
                    audio = {"volume": 0, "muted": False}
                events = webhook_store.list_events()
                await websocket.send_json(
                    {
                        "type": "telemetry",
                        "system": snapshot,
                        "audio": audio,
                        "control_lock": control_lock.get_state(),
                        "remote": tunnel.get_state(),
                        "webhooks_count": len(events),
                        "latest_webhook": events[0] if events else None,
                    }
                )
                await asyncio.sleep(2.5)

        sender_task = asyncio.create_task(telemetry_loop())
        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                if control_lock.remote_locked:
                    continue
                mtype = msg.get("type")
                if mtype == "m":
                    move_mouse_relative(int(msg.get("x", 0)), int(msg.get("y", 0)))
                elif mtype == "mouse_move":
                    move_mouse_relative(int(msg.get("dx", 0)), int(msg.get("dy", 0)))
                elif mtype == "mouse_click":
                    dbl = bool(msg.get("double", False))
                    btn = msg.get("button", "left")
                    if dbl:
                        await asyncio.to_thread(click_mouse, btn, True)
                    else:
                        click_mouse(btn, False)
                elif mtype == "mouse_scroll":
                    scroll_mouse(int(msg.get("delta", 0)))
                elif mtype == "mouse_down":
                    mouse_button(str(msg.get("button", "left")), True)
                elif mtype == "mouse_up":
                    mouse_button(str(msg.get("button", "left")), False)
                elif mtype == "move_abs":
                    move_mouse_normalized(
                        float(msg.get("nx", 0.5)),
                        float(msg.get("ny", 0.5)),
                        int(msg.get("monitor", 1)),
                    )
                elif mtype == "tap_screen":
                    nx = float(msg.get("nx", 0.5))
                    ny = float(msg.get("ny", 0.5))
                    mon = int(msg.get("monitor", 1))
                    btn = msg.get("button", "left")
                    dbl = bool(msg.get("double", False))

                    def _tap() -> None:
                        move_mouse_normalized(nx, ny, mon)
                        click_mouse(btn, dbl)

                    await asyncio.to_thread(_tap)
                elif mtype == "type_text":
                    txt = str(msg.get("text", ""))
                    if txt:
                        await asyncio.to_thread(type_unicode_text, txt)
                elif mtype == "key_press":
                    key = str(msg.get("key", ""))
                    if key:
                        try:
                            await asyncio.to_thread(press_key_combo, key)
                        except ValueError:
                            pass
                elif mtype == "key_combo":
                    combo = str(msg.get("combo", ""))
                    if combo:
                        try:
                            await asyncio.to_thread(press_key_combo, combo)
                        except ValueError:
                            pass
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            sender_task.cancel()

    @app.websocket("/ws/screen")
    async def ws_screen(websocket: WebSocket) -> None:
        if not auth.is_websocket_authenticated(websocket):
            await websocket.close(code=4401)
            return
        _track_ws(websocket)

        await websocket.accept()
        settings = {
            "active": False,
            "monitor": 1,
            "fps": 20,
            "quality": 45,
            "width": 900,
            "use_ack": False,
            "zoom": 1.0,
            "cx": 0.5,
            "cy": 0.5,
            "follow_cursor": False,
            "draw_cursor": True,
            "cursor_sync": False,
            "window_hwnd": 0,
        }
        max_in_flight = 4
        in_flight = 0
        adaptive_scale = 1.0
        window_open = asyncio.Event()
        window_open.set()
        send_lock = asyncio.Lock()
        last_roi: dict[str, float] = {"left": 0.0, "top": 0.0, "w": 1.0, "h": 1.0, "zoom": 1.0}

        async def cursor_sync() -> None:
            """Push real PC cursor position ~20Hz, independent of (possibly slow) video frames."""
            last_sent: tuple[float, float, int] | None = None
            idle_ticks = 0
            while True:
                await asyncio.sleep(0.05)
                if not settings["active"] or not settings["cursor_sync"]:
                    continue
                try:
                    mon_idx = int(settings["monitor"])
                    nx, ny, mw, mh = get_cursor_state(mon_idx)
                except Exception:
                    continue
                key = (round(nx, 4), round(ny, 4), mon_idx)
                idle_ticks += 1
                if key == last_sent and idle_ticks < 20:
                    continue
                idle_ticks = 0
                last_sent = key
                async with send_lock:
                    await websocket.send_json({"type": "cursor", "nx": nx, "ny": ny, "mw": mw, "mh": mh})

        async def receiver() -> None:
            nonlocal in_flight
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                if msg.get("type") == "ack":
                    in_flight = max(0, in_flight - 1)
                    if in_flight < max_in_flight:
                        window_open.set()
                    continue
                if "use_ack" in msg:
                    settings["use_ack"] = bool(msg["use_ack"])
                if "active" in msg:
                    settings["active"] = bool(msg["active"])
                    if settings["active"]:
                        in_flight = 0
                        window_open.set()
                if "monitor" in msg:
                    settings["monitor"] = int(msg["monitor"])
                if "fps" in msg:
                    settings["fps"] = max(1, min(60, int(msg["fps"])))
                if "quality" in msg:
                    settings["quality"] = max(22, min(90, int(msg["quality"])))
                if "width" in msg:
                    settings["width"] = max(480, min(1920, int(msg["width"])))
                if "zoom" in msg:
                    settings["zoom"] = max(1.0, min(4.0, float(msg["zoom"])))
                if "cx" in msg:
                    settings["cx"] = max(0.0, min(1.0, float(msg["cx"])))
                if "cy" in msg:
                    settings["cy"] = max(0.0, min(1.0, float(msg["cy"])))
                if "follow_cursor" in msg:
                    settings["follow_cursor"] = bool(msg["follow_cursor"])
                if "draw_cursor" in msg:
                    settings["draw_cursor"] = bool(msg["draw_cursor"])
                if "cursor_sync" in msg:
                    settings["cursor_sync"] = bool(msg["cursor_sync"])
                if "window_hwnd" in msg:
                    settings["window_hwnd"] = max(0, int(msg.get("window_hwnd") or 0))

        recv_task = asyncio.create_task(receiver())
        cursor_task = asyncio.create_task(cursor_sync())

        def _grab_snapshot() -> dict[str, Any]:
            zoomed = settings["zoom"] > 1.02
            return {
                "monitor_index": settings["monitor"],
                "zoom": settings["zoom"] if zoomed else 1.0,
                "cx": settings["cx"] if zoomed else 0.5,
                "cy": settings["cy"] if zoomed else 0.5,
                "follow_cursor": settings["follow_cursor"] and zoomed,
                "window_hwnd": int(settings["window_hwnd"]),
            }

        def _grab_at(not_before: float, params: dict[str, Any]):
            # Runs in a worker thread: wait for the frame slot, then capture.
            delay = not_before - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            return grab_screen_raw(**params)

        # Two-stage pipeline: while frame N is encoded and sent, frame N+1 is
        # already being captured in another thread. GDI capture (~20 ms) is the
        # slowest step, so overlapping it roughly doubles the achievable FPS.
        pending: asyncio.Task[Any] | None = None
        prev_signature: bytes | None = None
        last_sent_at = 0.0
        settings_key: tuple[Any, ...] | None = None
        try:
            while True:
                if not settings["active"]:
                    if pending is not None:
                        pending.cancel()
                        pending = None
                    prev_signature = None
                    await asyncio.sleep(0.15)
                    continue

                if pending is None:
                    pending = asyncio.create_task(asyncio.to_thread(_grab_at, 0.0, _grab_snapshot()))
                try:
                    grab = await pending
                except ScreenCaptureError as exc:
                    pending = None
                    await websocket.send_json({"type": "status", "error": str(exc)})
                    await asyncio.sleep(1.0)
                    continue

                interval = 1.0 / settings["fps"]
                next_at = max(time.monotonic(), grab.ts + interval)
                pending = asyncio.create_task(asyncio.to_thread(_grab_at, next_at, _grab_snapshot()))

                if settings["use_ack"] and in_flight >= max_in_flight:
                    window_open.clear()
                    try:
                        await asyncio.wait_for(window_open.wait(), timeout=0.14)
                    except asyncio.TimeoutError:
                        in_flight = 0
                        window_open.set()

                eff_q = max(24, int(round(settings["quality"] * (0.72 + 0.28 * adaptive_scale))))
                eff_w = max(640, int(round(settings["width"] * (0.78 + 0.22 * adaptive_scale))))
                key = (eff_q, eff_w, settings["monitor"], settings["draw_cursor"], settings["window_hwnd"])
                now = time.monotonic()
                # Skip unchanged frames, but refresh at least every 1.5 s and after any setting change.
                force = key != settings_key or now - last_sent_at > 1.5
                settings_key = key
                frame, signature = await asyncio.to_thread(
                    encode_screen_grab,
                    grab,
                    eff_q,
                    eff_w,
                    settings["draw_cursor"],
                    None if force else prev_signature,
                )
                prev_signature = signature
                if frame is None:
                    continue

                roi = grab.roi
                if any(abs(roi.get(k, 0.0) - last_roi.get(k, 0.0)) > 0.004 for k in ("left", "top", "w", "h", "zoom")):
                    last_roi = dict(roi)
                    async with send_lock:
                        await websocket.send_json({"type": "roi", **roi})

                if settings["use_ack"]:
                    in_flight += 1
                    if in_flight >= max_in_flight:
                        window_open.clear()
                t_send = time.monotonic()
                async with send_lock:
                    await websocket.send_bytes(frame)
                last_sent_at = time.monotonic()
                send_dt = last_sent_at - t_send
                if send_dt > 0.07:
                    adaptive_scale = max(0.35, adaptive_scale - 0.12)
                elif send_dt < 0.025 and adaptive_scale < 1.0:
                    adaptive_scale = min(1.0, adaptive_scale + 0.06)
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            if pending is not None:
                pending.cancel()
            recv_task.cancel()
            cursor_task.cancel()

    @app.websocket("/ws/audio-in")
    async def ws_audio_in(websocket: WebSocket) -> None:
        if not auth.is_websocket_authenticated(websocket):
            await websocket.close(code=4401)
            return
        _track_ws(websocket)

        await websocket.accept()
        dev_param = websocket.query_params.get("device")
        device_idx = int(dev_param) if dev_param and dev_param.lstrip("-").isdigit() else None

        queue: asyncio.Queue[bytes] = asyncio.Queue()
        stop_event = asyncio.Event()

        async def _capture() -> None:
            try:
                await websocket.send_json({"type": "audio_format", "samplerate": 16000, "channels": 1})
                await stream_microphone_pcm(device_idx, queue, stop_event)
            except Exception as exc:
                try:
                    await websocket.send_json({"type": "error", "error": str(exc)})
                except Exception:
                    pass
                stop_event.set()

        async def _watch_disconnect() -> None:
            try:
                while True:
                    await websocket.receive_text()
            except Exception:
                stop_event.set()

        cap_task = asyncio.create_task(_capture())
        disc_task = asyncio.create_task(_watch_disconnect())
        try:
            while not stop_event.is_set():
                try:
                    chunk = await asyncio.wait_for(queue.get(), timeout=0.3)
                    await websocket.send_bytes(chunk)
                except asyncio.TimeoutError:
                    continue
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            stop_event.set()
            cap_task.cancel()
            disc_task.cancel()

    return app


app = create_app()
