"""Stream Deck-style tactile macros and shortcut actions."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from config import PanelConfig

MACRO_KINDS = {
    "combo",
    "snippet",
    "app",
    "url",
    "window_snap",
    "virtual_desktop",
    "media",
    "power",
    "panic_mute",
}

_WINDOW_SNAP_COMBOS = {
    "left": "win+left",
    "right": "win+right",
    "maximize": "win+up",
    "minimize": "win+down",
    "show_desktop": "win+d",
}

_VDESK_COMBOS = {
    "prev": "ctrl+win+left",
    "next": "ctrl+win+right",
    "new": "ctrl+win+d",
    "close": "ctrl+win+f4",
    "overview": "win+tab",
}

DEFAULT_MACRO_COLORS = (
    "#38bdf8",
    "#818cf8",
    "#22c55e",
    "#f59e0b",
    "#ef4444",
    "#ec4899",
    "#06b6d4",
    "#a855f7",
)


def default_macros() -> list[dict[str, Any]]:
    """Return built-in Stream Deck-style tactile shortcuts for Windows."""
    return [
        {"id": "snip", "name": "Ekran Alıntısı", "icon": "✂️", "color": "#38bdf8", "kind": "combo", "value": "win+shift+s", "confirm": False},
        {"id": "desktop", "name": "Masaüstü", "icon": "🖥️", "color": "#818cf8", "kind": "window_snap", "value": "show_desktop", "confirm": False},
        {"id": "vdesk_prev", "name": "Önceki Masa", "icon": "◀️", "color": "#06b6d4", "kind": "virtual_desktop", "value": "prev", "confirm": False},
        {"id": "vdesk_next", "name": "Sonraki Masa", "icon": "▶️", "color": "#06b6d4", "kind": "virtual_desktop", "value": "next", "confirm": False},
        {"id": "snap_left", "name": "Sola Yasla", "icon": "◧", "color": "#22c55e", "kind": "window_snap", "value": "left", "confirm": False},
        {"id": "snap_right", "name": "Sağa Yasla", "icon": "◨", "color": "#22c55e", "kind": "window_snap", "value": "right", "confirm": False},
        {"id": "snap_max", "name": "Tam Ekran", "icon": "⬜", "color": "#f59e0b", "kind": "window_snap", "value": "maximize", "confirm": False},
        {"id": "task_view", "name": "Görev Görünümü", "icon": "🪟", "color": "#a855f7", "kind": "virtual_desktop", "value": "overview", "confirm": False},
    ]


def _sanitize_color(raw: str | None) -> str:
    val = str(raw or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", val):
        return val.lower()
    return "#38bdf8"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "macro"


def execute_macro(macro: dict[str, Any], config: "PanelConfig") -> dict[str, Any]:
    """Execute a saved or built-in macro action on Windows."""
    from modules import apps_commands, audio_power, screen_input

    kind = str(macro.get("kind") or "combo").strip()
    value = str(macro.get("value") or "").strip()
    name = str(macro.get("name") or "Makro")

    if kind == "combo":
        if not value:
            raise ValueError("Kısayol tuşu boş olamaz.")
        screen_input.press_key_combo(value)
        return {"ok": True, "macro": name, "kind": kind, "message": f"{name} çalıştırıldı ({value})."}

    if kind == "snippet":
        if not value:
            raise ValueError("Metin boş olamaz.")
        screen_input.type_unicode_text(value)
        return {"ok": True, "macro": name, "kind": kind, "message": f"Metin yazıldı: {name}"}

    if kind == "app":
        if not value:
            raise ValueError("Uygulama kimliği boş olamaz.")
        res = apps_commands.launch_quick_app(config, value)
        return {"ok": True, "macro": name, "kind": kind, "message": f"Başlatıldı: {res.get('launched', value)}"}

    if kind == "url":
        res = apps_commands.open_url_on_pc(value)
        return {"ok": True, "macro": name, "kind": kind, "message": f"Açıldı: {res.get('opened', value)}"}

    if kind == "window_snap":
        combo = _WINDOW_SNAP_COMBOS.get(value)
        if not combo:
            raise ValueError(f"Desteklenmeyen pencere düzeni: {value}")
        screen_input.press_key_combo(combo)
        return {"ok": True, "macro": name, "kind": kind, "message": f"Pencere düzeni uygulandı: {name}"}

    if kind == "virtual_desktop":
        combo = _VDESK_COMBOS.get(value)
        if not combo:
            raise ValueError(f"Desteklenmeyen sanal masaüstü komutu: {value}")
        screen_input.press_key_combo(combo)
        return {"ok": True, "macro": name, "kind": kind, "message": f"Sanal masaüstü: {name}"}

    if kind == "media":
        audio_power.send_media_action(value)
        return {"ok": True, "macro": name, "kind": kind, "message": f"Medya komutu: {name}"}

    if kind == "power":
        res = audio_power.run_power_action(value)
        return {"ok": True, "macro": name, "kind": kind, "message": res.get("message", name)}

    if kind == "panic_mute":
        target = value.lower() not in ("false", "0", "off", "unmute")
        res = audio_power.panic_mute(target)
        return {
            "ok": True,
            "macro": name,
            "kind": kind,
            "message": "Acil Sessiz: Hoparlör ve mikrofon kapatıldı." if res.get("muted") else "Ses ve mikrofon açıldı.",
        }

    raise ValueError(f"Desteklenmeyen makro türü: {kind}")


def upsert_macro(config: "PanelConfig", payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a macro entry on PanelConfig and persist."""
    from config import save_config

    name = str(payload.get("name") or "").strip()[:36]
    kind = str(payload.get("kind") or "combo").strip()
    value = str(payload.get("value") or "").strip()[:300]
    icon = str(payload.get("icon") or "⚡").strip()[:8] or "⚡"
    color = _sanitize_color(payload.get("color"))
    confirm = bool(payload.get("confirm", False))

    if not name:
        raise ValueError("Makro adı boş olamaz.")
    if kind not in MACRO_KINDS:
        raise ValueError(f"Geçersiz makro türü: {kind}")
    if kind != "panic_mute" and not value:
        raise ValueError("Makro değeri/komutu boş olamaz.")
    if kind == "panic_mute" and not value:
        value = "mute"

    macros = list(getattr(config, "macros", None) or [])
    macro_id = str(payload.get("id") or "").strip()

    if macro_id:
        for idx, item in enumerate(macros):
            if item.get("id") == macro_id:
                updated = {
                    "id": macro_id,
                    "name": name,
                    "icon": icon,
                    "color": color,
                    "kind": kind,
                    "value": value,
                    "confirm": confirm,
                }
                macros[idx] = updated
                config.macros = macros
                if not os.environ.get("PANEL_SKIP_SAVE"):
                    save_config(config)
                return updated

    base_slug = _slugify(name)
    existing_ids = {str(item.get("id")) for item in macros}
    new_id = macro_id if (macro_id and macro_id not in existing_ids) else base_slug
    counter = 2
    while new_id in existing_ids:
        new_id = f"{base_slug}-{counter}"
        counter += 1

    created = {
        "id": new_id,
        "name": name,
        "icon": icon,
        "color": color,
        "kind": kind,
        "value": value,
        "confirm": confirm,
    }
    macros.append(created)
    config.macros = macros
    if not os.environ.get("PANEL_SKIP_SAVE"):
        save_config(config)
    return created


def delete_macro(config: "PanelConfig", macro_id: str) -> dict[str, str]:
    """Delete a macro by ID and persist."""
    from config import save_config

    macros = list(getattr(config, "macros", None) or [])
    kept = [item for item in macros if item.get("id") != macro_id]
    if len(kept) == len(macros):
        raise KeyError(f"Makro bulunamadı: {macro_id}")
    config.macros = kept
    if not os.environ.get("PANEL_SKIP_SAVE"):
        save_config(config)
    return {"removed": macro_id}
