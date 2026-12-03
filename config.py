"""Configuration management for the Phone PC Control Panel."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from modules.deck_store import default_deck_config, sanitize_deck_config
from relay.ids import derive_pc_id

# Shared relay hosted for every sqnova install: each PC registers with its own secret.
DEFAULT_RELAY_URL = "https://sqnova-pc-relay.onrender.com"
from modules.macros import default_macros

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "panel_config.json"


def _default_pin() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


def _default_quick_apps() -> list[dict[str, str]]:
    return [
        {"id": "explorer", "name": "Dosya Gezgini", "icon": "folder", "command": "explorer.exe"},
        {"id": "notepad", "name": "Not Defteri", "icon": "file-text", "command": "notepad.exe"},
        {"id": "calc", "name": "Hesap Makinesi", "icon": "calculator", "command": "calc.exe"},
        {"id": "taskmgr", "name": "Görev Yöneticisi", "icon": "activity", "command": "taskmgr.exe"},
        {"id": "terminal", "name": "Terminal", "icon": "terminal", "command": "wt.exe"},
        {"id": "browser", "name": "Tarayıcı", "icon": "globe", "command": "https://www.google.com"},
        {"id": "youtube", "name": "YouTube", "icon": "play", "command": "https://www.youtube.com"},
        {"id": "spotify", "name": "Spotify", "icon": "music", "command": "https://open.spotify.com"},
        {"id": "netflix", "name": "Netflix", "icon": "tv", "command": "https://www.netflix.com"},
        {"id": "twitch", "name": "Twitch", "icon": "video", "command": "https://www.twitch.tv"},
    ]


def _default_integrations() -> dict[str, Any]:
    return {
        "obs": {"enabled": False, "host": "127.0.0.1", "port": 4455, "password": ""},
        "home_assistant": {"enabled": False, "url": "", "token": "", "entities": []},
        "webhook_secret": secrets.token_hex(12),
        "docker_enabled": True,
    }


def _merge_integrations(raw: Any) -> dict[str, Any]:
    base = _default_integrations()
    if not isinstance(raw, dict):
        return base
    if isinstance(raw.get("obs"), dict):
        base["obs"].update({k: v for k, v in raw["obs"].items() if k in ("enabled", "host", "port", "password")})
    if isinstance(raw.get("home_assistant"), dict):
        base["home_assistant"].update(
            {k: v for k, v in raw["home_assistant"].items() if k in ("enabled", "url", "token", "entities")}
        )
    if raw.get("webhook_secret"):
        base["webhook_secret"] = str(raw["webhook_secret"]).strip()
    if "docker_enabled" in raw:
        base["docker_enabled"] = bool(raw["docker_enabled"])
    return base


def _default_peripherals() -> dict[str, Any]:
    return {
        "color_hex": "#00f5a0",
        "secondary_hex": "#00d9f5",
        "mode": "static",
        "brightness": 100,
        "target": "all",
        "sync_ui": True,
        "ambilight": False,
        "keyboard_driver_path": "",
        "mouse_driver_path": "",
        "custom_drivers": [],
    }


def _merge_peripherals(raw: Any) -> dict[str, Any]:
    base = _default_peripherals()
    if not isinstance(raw, dict):
        return base
    for key in ("color_hex", "secondary_hex", "mode", "target", "keyboard_driver_path", "mouse_driver_path"):
        if key in raw and isinstance(raw[key], str):
            base[key] = raw[key].strip()
    if "brightness" in raw:
        try:
            base["brightness"] = max(0, min(100, int(raw["brightness"])))
        except (TypeError, ValueError):
            pass
    for bkey in ("sync_ui", "ambilight"):
        if bkey in raw:
            base[bkey] = bool(raw[bkey])
    if isinstance(raw.get("custom_drivers"), list):
        base["custom_drivers"] = [d for d in raw["custom_drivers"] if isinstance(d, dict)][:20]
    return base


@dataclass
class PanelConfig:
    """Persisted runtime configuration for the control panel."""

    host: str = "0.0.0.0"
    port: int = 8765
    pin: str = field(default_factory=_default_pin)
    secret_key: str = field(default_factory=lambda: secrets.token_hex(32))
    session_ttl_seconds: int = 365 * 24 * 3600
    upload_dir: str = field(default_factory=lambda: str(Path.home() / "Downloads" / "PhonePanel"))
    allow_shell: bool = False
    remote_access: bool = True
    cloudflared_token: str = ""
    public_url: str = ""
    relay_url: str = ""
    relay_secret: str = ""  # only for a self-hosted relay in single-PC mode
    # Private per-PC secret for the shared relay (the public PC id is derived from it).
    relay_pc_secret: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    quick_apps: list[dict[str, str]] = field(default_factory=_default_quick_apps)
    deck_config: dict[str, Any] = field(default_factory=default_deck_config)
    macros: list[dict[str, Any]] = field(default_factory=default_macros)
    desk_notes: str = ""
    desk_todos: list[dict[str, Any]] = field(default_factory=list)
    weather_city: str = ""  # empty = automatic location
    # Last location the phone reported for automatic weather ({lat, lon, name, ts}).
    weather_coords: dict[str, Any] = field(default_factory=dict)
    ping_host: str = "1.1.1.1"
    integrations: dict[str, Any] = field(default_factory=_default_integrations)
    peripherals: dict[str, Any] = field(default_factory=_default_peripherals)
    # Paired devices (id -> metadata). A session token is valid only while its device is listed.
    devices: dict[str, Any] = field(default_factory=dict)
    # New PIN logins must be approved on the PC (or by an already paired device).
    require_device_approval: bool = True
    # Tokens issued before device pairing existed keep working until revoked once.
    legacy_sessions_allowed: bool = True
    # sqnova account this PC is linked to on the shared relay (empty = not linked).
    # Requests the relay forwards for this account are accepted without PIN/QR.
    account_owner_id: str = ""
    account_owner_email: str = ""

    @property
    def file_roots(self) -> dict[str, Path]:
        """Return safe named root directories for the file manager."""
        home = Path.home()
        candidates = {
            "home": home,
            "desktop": home / "Desktop",
            "downloads": home / "Downloads",
            "documents": home / "Documents",
            "pictures": home / "Pictures",
        }
        return {k: v.resolve() for k, v in candidates.items() if v.exists()}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config(config_path: Path | None = None) -> PanelConfig:
    """Load config from JSON file, creating it with secure defaults on first run."""
    path = config_path or Path(os.environ.get("PANEL_CONFIG_PATH", DEFAULT_CONFIG_PATH))
    data: dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}

    existing_apps = list(data.get("quick_apps") or [])
    existing_ids = {item.get("id") for item in existing_apps if isinstance(item, dict)}
    merged_apps = list(existing_apps)
    added_defaults = False
    for default_app in _default_quick_apps():
        if default_app["id"] not in existing_ids:
            merged_apps.append(default_app)
            added_defaults = True

    default_upload_dir = Path.home() / "Downloads" / "PhonePanel"
    raw_upload_dir = str(data.get("upload_dir") or default_upload_dir)
    upload_path = Path(raw_upload_dir)
    try:
        upload_path.mkdir(parents=True, exist_ok=True)
    except OSError:
        upload_path = default_upload_dir
        upload_path.mkdir(parents=True, exist_ok=True)

    env_remote = os.environ.get("PANEL_REMOTE_ACCESS")
    if env_remote is not None:
        remote_access = env_remote.strip().lower() not in ("0", "false", "no", "off")
    else:
        remote_access = bool(data.get("remote_access", True))

    raw_macros = data.get("macros")
    macros = list(raw_macros) if isinstance(raw_macros, list) else default_macros()
    raw_todos = data.get("desk_todos")
    desk_todos = [t for t in raw_todos if isinstance(t, dict)] if isinstance(raw_todos, list) else []

    cfg = PanelConfig(
        host=str(data.get("host", "0.0.0.0")),
        port=int(data.get("port", 8765)),
        pin=str(os.environ.get("PANEL_PIN") or data.get("pin") or _default_pin()),
        secret_key=str(os.environ.get("PANEL_SECRET") or data.get("secret_key") or secrets.token_hex(32)),
        session_ttl_seconds=int(data.get("session_ttl_seconds", 365 * 24 * 3600)),
        upload_dir=str(upload_path),
        allow_shell=bool(data.get("allow_shell", False)),
        remote_access=remote_access,
        cloudflared_token=str(os.environ.get("PANEL_CLOUDFLARED_TOKEN") or data.get("cloudflared_token") or ""),
        public_url=str(os.environ.get("PANEL_PUBLIC_URL") or data.get("public_url") or ""),
        relay_url=str(os.environ.get("PANEL_RELAY_URL") or data.get("relay_url") or "").strip().rstrip("/"),
        relay_secret=str(os.environ.get("PANEL_RELAY_SECRET") or data.get("relay_secret") or "").strip(),
        relay_pc_secret=str(data.get("relay_pc_secret") or secrets.token_urlsafe(32)),
        quick_apps=merged_apps or _default_quick_apps(),
        deck_config=sanitize_deck_config(data.get("deck_config")) if "deck_config" in data else default_deck_config(),
        macros=macros,
        desk_notes=str(data.get("desk_notes") or ""),
        desk_todos=desk_todos,
        # The old default "Istanbul" was never a real choice; treat it as automatic.
        weather_city="" if str(data.get("weather_city") or "").strip().lower() in ("", "istanbul") else str(data.get("weather_city")).strip()[:60],
        weather_coords=dict(data.get("weather_coords") or {}) if isinstance(data.get("weather_coords"), dict) else {},
        ping_host=str(data.get("ping_host") or "1.1.1.1").strip() or "1.1.1.1",
        integrations=_merge_integrations(data.get("integrations")),
        peripherals=_merge_peripherals(data.get("peripherals")),
        devices={k: v for k, v in (data.get("devices") or {}).items() if isinstance(v, dict)}
        if isinstance(data.get("devices"), dict)
        else {},
        require_device_approval=bool(data.get("require_device_approval", True)),
        legacy_sessions_allowed=bool(data.get("legacy_sessions_allowed", True)),
        account_owner_id=str(data.get("account_owner_id") or "").strip()[:64],
        account_owner_email=str(data.get("account_owner_email") or "").strip()[:254],
    )

    if (
        not path.exists()
        or added_defaults
        or str(upload_path) != raw_upload_dir
        or "remote_access" not in data
        or "deck_config" not in data
        or "relay_pc_secret" not in data
    ) and not os.environ.get("PANEL_SKIP_SAVE"):
        save_config(cfg, path)

    return cfg


def save_config(cfg: PanelConfig, config_path: Path | None = None) -> None:
    """Persist configuration safely to disk."""
    path = config_path or Path(os.environ.get("PANEL_CONFIG_PATH", DEFAULT_CONFIG_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")


def effective_relay(cfg: PanelConfig) -> tuple[str, str, str | None]:
    """(relay_url, secret, pc_id) the PC should use.

    A custom relay URL with its own RELAY_SECRET keeps the old single-PC mode
    (pc_id None). Otherwise the PC joins the shared relay with its private
    per-PC secret and is reachable at <relay>/pc/<pc_id>.
    """
    url = (cfg.relay_url or DEFAULT_RELAY_URL).strip().rstrip("/")
    custom = (cfg.relay_secret or "").strip()
    if custom and url != DEFAULT_RELAY_URL:
        return url, custom, None
    return url, cfg.relay_pc_secret, derive_pc_id(cfg.relay_pc_secret)


def permanent_url(cfg: PanelConfig) -> str:
    """Address that works from anywhere: <relay>/pc/<id> on the shared relay, else the relay itself."""
    url, _, pc_id = effective_relay(cfg)
    return f"{url}/pc/{pc_id}" if pc_id else url
