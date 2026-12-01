"""PhoneBox-style customizable Desk widget catalog, templates, and layout sanitizer."""

from __future__ import annotations

import copy
import re
from typing import Any

WIDGET_CATALOG: list[dict[str, Any]] = [
    {"type": "clock", "name": "Saat & Tarih", "icon": "🕒", "category": "Masaüstü", "defaultSpan": 1, "desc": "Büyük masaüstü dijital saati ve tarih"},
    {"type": "weather", "name": "Hava Durumu", "icon": "🌤️", "category": "Masaüstü", "defaultSpan": 1, "desc": "Seçili şehir için canlı sıcaklık ve durum"},
    {"type": "pomodoro", "name": "Pomodoro & Sayaç", "icon": "🍅", "category": "Masaüstü", "defaultSpan": 1, "desc": "25/5/15 dk odak sayacı ve zil uyarısı"},
    {"type": "notes", "name": "Hızlı Notlar", "icon": "📝", "category": "Masaüstü", "defaultSpan": 2, "desc": "PC ile senkron masaüstü karalama defteri"},
    {"type": "checklist", "name": "Yapılacaklar Listesi", "icon": "✅", "category": "Masaüstü", "defaultSpan": 2, "desc": "Tamamlanabilir görev listesi"},
    {"type": "cpu_ram", "name": "CPU & RAM Monitör", "icon": "📊", "category": "Sistem", "defaultSpan": 1, "desc": "Canlı işlemci ve bellek kullanımı"},
    {"type": "gpu_ping", "name": "GPU & Ping Durumu", "icon": "🎮", "category": "Sistem", "defaultSpan": 1, "desc": "NVIDIA GPU sıcaklığı, yükü ve anlık ping"},
    {"type": "network", "name": "Ağ Trafiği", "icon": "🌐", "category": "Sistem", "defaultSpan": 1, "desc": "Canlı indirme ve yükleme hızı"},
    {"type": "power_plan", "name": "Güç Planı Seçici", "icon": "⚡", "category": "Sistem", "defaultSpan": 1, "desc": "Windows Yüksek Performans / Dengeli geçişi"},
    {"type": "quick_power", "name": "Hızlı Güç & Ekran", "icon": "⏻", "category": "Sistem", "defaultSpan": 1, "desc": "Kilitle, ekranı kapat, uyku ve ses uyarısı"},
    {"type": "now_playing", "name": "Şu An Çalan", "icon": "🎶", "category": "Ses & Medya", "defaultSpan": 2, "desc": "Aktif medya başlığı, sanatçı ve oynatma tuşları"},
    {"type": "master_audio", "name": "Ana Ses & Acil Sessiz", "icon": "🔊", "category": "Ses & Medya", "defaultSpan": 1, "desc": "Ses, mikrofon ve tek tuşla Acil Sessiz"},
    {"type": "app_mixer", "name": "Uygulama Ses Mikseri", "icon": "🎚️", "category": "Ses & Medya", "defaultSpan": 2, "desc": "Açık uygulamaların ayrı ses kaydırıcıları"},
    {"type": "macro_pad", "name": "Makro Pad (Deck)", "icon": "🎹", "category": "Makro", "defaultSpan": 2, "desc": "Stream Deck tarzı renkli kısayol ve snippet tuşları"},
    {"type": "obs_deck", "name": "OBS Studio Kontrol", "icon": "🎥", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "Sahne değiştirme, yayın/kayıt ve tekrar arabelleği"},
    {"type": "webhooks", "name": "Gelen Webhook Akışı", "icon": "🔔", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "curl veya CI/CD servislerinden gelen canlı bildirimler"},
    {"type": "docker", "name": "Docker Konteynerler", "icon": "🐳", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "Konteyner durumu ve başlat/durdur/yeniden başlat"},
    {"type": "home_assistant", "name": "Home Assistant", "icon": "🏠", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "Akıllı ev cihaz durumları ve aç/kapa anahtarları"},
]

VALID_WIDGET_TYPES = {item["type"] for item in WIDGET_CATALOG}

DECK_TEMPLATES: dict[str, dict[str, Any]] = {
    "desk_default": {
        "id": "desk_default",
        "name": "Masaüstü Paneli (Önerilen)",
        "description": "Saat, hava durumu, sistem, medya, uygulama ses mikseri ve makroları içeren dengeli 3 sayfalık kurulum.",
        "pages": [
            {
                "id": "desk",
                "name": "Masaüstü",
                "widgets": [
                    {"id": "w-clock", "type": "clock", "colSpan": 1},
                    {"id": "w-weather", "type": "weather", "colSpan": 1},
                    {"id": "w-cpu", "type": "cpu_ram", "colSpan": 1},
                    {"id": "w-gpu", "type": "gpu_ping", "colSpan": 1},
                    {"id": "w-now", "type": "now_playing", "colSpan": 2},
                    {"id": "w-pomo", "type": "pomodoro", "colSpan": 1},
                    {"id": "w-audio", "type": "master_audio", "colSpan": 1},
                ],
            },
            {
                "id": "studio",
                "name": "Ses & Makro",
                "widgets": [
                    {"id": "w-macros", "type": "macro_pad", "colSpan": 2},
                    {"id": "w-mixer", "type": "app_mixer", "colSpan": 2},
                    {"id": "w-plan", "type": "power_plan", "colSpan": 1},
                    {"id": "w-qpow", "type": "quick_power", "colSpan": 1},
                    {"id": "w-notes", "type": "notes", "colSpan": 2},
                ],
            },
            {
                "id": "devops",
                "name": "Yayın & DevOps",
                "widgets": [
                    {"id": "w-obs", "type": "obs_deck", "colSpan": 2},
                    {"id": "w-hooks", "type": "webhooks", "colSpan": 2},
                    {"id": "w-docker", "type": "docker", "colSpan": 2},
                    {"id": "w-ha", "type": "home_assistant", "colSpan": 2},
                    {"id": "w-todo", "type": "checklist", "colSpan": 2},
                ],
            },
        ],
    },
    "audio_studio": {
        "id": "audio_studio",
        "name": "Ses & Medya Stüdyosu",
        "description": "Uygulama bazlı ses mikseri, mikrofon, Acil Sessiz ve Şu An Çalan odaklı stüdyo düzeni.",
        "pages": [
            {
                "id": "audio-main",
                "name": "Ses Stüdyosu",
                "widgets": [
                    {"id": "w-now-a", "type": "now_playing", "colSpan": 2},
                    {"id": "w-aud-a", "type": "master_audio", "colSpan": 1},
                    {"id": "w-clk-a", "type": "clock", "colSpan": 1},
                    {"id": "w-mix-a", "type": "app_mixer", "colSpan": 2},
                    {"id": "w-mac-a", "type": "macro_pad", "colSpan": 2},
                ],
            }
        ],
    },
    "macro_station": {
        "id": "macro_station",
        "name": "Makro & Üretkenlik Deck",
        "description": "Hızlı pencere/sanal masaüstü makroları, güç planı, Pomodoro ve yapılacaklar.",
        "pages": [
            {
                "id": "macro-main",
                "name": "Makro Deck",
                "widgets": [
                    {"id": "w-mac-m", "type": "macro_pad", "colSpan": 2},
                    {"id": "w-pom-m", "type": "pomodoro", "colSpan": 1},
                    {"id": "w-pln-m", "type": "power_plan", "colSpan": 1},
                    {"id": "w-cpu-m", "type": "cpu_ram", "colSpan": 1},
                    {"id": "w-qpw-m", "type": "quick_power", "colSpan": 1},
                    {"id": "w-tod-m", "type": "checklist", "colSpan": 2},
                ],
            }
        ],
    },
    "creator_devops": {
        "id": "creator_devops",
        "name": "Yayın & DevOps Kokpiti",
        "description": "OBS Studio sahne/kayıt kontrolü, NVIDIA GPU + Ping, gelen webhook'lar ve Docker.",
        "pages": [
            {
                "id": "creator-main",
                "name": "Kokpit",
                "widgets": [
                    {"id": "w-obs-c", "type": "obs_deck", "colSpan": 2},
                    {"id": "w-gpu-c", "type": "gpu_ping", "colSpan": 1},
                    {"id": "w-net-c", "type": "network", "colSpan": 1},
                    {"id": "w-wh-c", "type": "webhooks", "colSpan": 2},
                    {"id": "w-dk-c", "type": "docker", "colSpan": 2},
                    {"id": "w-ha-c", "type": "home_assistant", "colSpan": 2},
                ],
            }
        ],
    },
}


def default_deck_config() -> dict[str, Any]:
    """Return a deep copy of the default PhoneBox-style 3-page desk deck layout."""
    tpl = DECK_TEMPLATES["desk_default"]
    return {
        "active_page": tpl["pages"][0]["id"],
        "pages": copy.deepcopy(tpl["pages"]),
    }


def apply_deck_template(template_id: str) -> dict[str, Any]:
    """Build a fresh deck layout from a named template."""
    tpl = DECK_TEMPLATES.get(template_id)
    if not tpl:
        raise KeyError(f"Şablon bulunamadı: {template_id}")
    return {
        "active_page": tpl["pages"][0]["id"],
        "pages": copy.deepcopy(tpl["pages"]),
    }


def _safe_id(raw: Any, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(raw or "").strip()).strip("-")
    return cleaned[:40] if cleaned else fallback


def sanitize_deck_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a custom Deck pages/widgets layout payload."""
    if not isinstance(raw, dict):
        return default_deck_config()

    raw_pages = raw.get("pages")
    if not isinstance(raw_pages, list) or not raw_pages:
        return default_deck_config()

    clean_pages: list[dict[str, Any]] = []
    seen_page_ids: set[str] = set()

    for idx, page in enumerate(raw_pages[:12]):
        if not isinstance(page, dict):
            continue
        pid = _safe_id(page.get("id"), f"page-{idx + 1}")
        while pid in seen_page_ids:
            pid = f"{pid}-{idx + 1}"
        seen_page_ids.add(pid)
        pname = str(page.get("name") or f"Sayfa {idx + 1}").strip()[:28] or f"Sayfa {idx + 1}"

        clean_widgets: list[dict[str, Any]] = []
        seen_w_ids: set[str] = set()
        raw_widgets = page.get("widgets") if isinstance(page.get("widgets"), list) else []
        for w_idx, widget in enumerate(raw_widgets[:30]):
            if not isinstance(widget, dict):
                continue
            wtype = str(widget.get("type") or "").strip()
            if wtype not in VALID_WIDGET_TYPES:
                continue
            wid = _safe_id(widget.get("id"), f"w-{wtype}-{w_idx + 1}")
            while wid in seen_w_ids:
                wid = f"{wid}-{w_idx + 1}"
            seen_w_ids.add(wid)
            span_val = 2 if int(widget.get("colSpan", 1) or 1) >= 2 else 1
            clean_widgets.append({"id": wid, "type": wtype, "colSpan": span_val})

        clean_pages.append({"id": pid, "name": pname, "widgets": clean_widgets})

    if not clean_pages:
        return default_deck_config()

    active_page = str(raw.get("active_page") or clean_pages[0]["id"])
    if active_page not in {p["id"] for p in clean_pages}:
        active_page = clean_pages[0]["id"]

    return {"active_page": active_page, "pages": clean_pages}
