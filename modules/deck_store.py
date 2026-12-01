"""PhoneBox-style customizable Desk widget catalog, templates, and layout sanitizer."""

from __future__ import annotations

import copy
import re
from typing import Any

WIDGET_CATALOG: list[dict[str, Any]] = [
    # Zaman & Hava
    {"type": "clock", "name": "Saat & Hava (Kompakt)", "icon": "🕒", "category": "Saat & Hava", "defaultSpan": 1, "desc": "Dijital saat, saniye ve tarih"},
    {"type": "clock_hero", "name": "PhoneBox Saat & Durum", "icon": "⌚", "category": "Saat & Hava", "defaultSpan": 2, "desc": "Devasa saniyeli OLED saat, canlı hava ve PC durumu"},
    {"type": "analog_clock", "name": "Analog Saat", "icon": "🕰️", "category": "Saat & Hava", "defaultSpan": 1, "desc": "Gerçek zamanlı SVG akrep, yelkovan ve saniye"},
    {"type": "word_clock", "name": "Kelime Saati (TR)", "icon": "💬", "category": "Saat & Hava", "defaultSpan": 1, "desc": "Saati Türkçe doğal cümleyle gösterir"},
    {"type": "world_clocks", "name": "Dünya Saatleri", "icon": "🌍", "category": "Saat & Hava", "defaultSpan": 2, "desc": "İstanbul, Londra, New York, Tokyo saat dilimleri"},
    {"type": "calendar_month", "name": "Aylık Takvim", "icon": "📅", "category": "Saat & Hava", "defaultSpan": 1, "desc": "Bugünü vurgulayan kompakt aylık takvim"},
    {"type": "weather", "name": "Hava Durumu + AQI", "icon": "🌤️", "category": "Saat & Hava", "defaultSpan": 1, "desc": "Canlı sıcaklık, nem ve Avrupa hava kalitesi"},
    {"type": "forecast_weather", "name": "Saatlik & 5 Günlük Hava + Ay", "icon": "⛅", "category": "Saat & Hava", "defaultSpan": 2, "desc": "Saatlik sıcaklıklar, 5 günlük tahmin, gün doğumu/batımı ve Ay evresi"},

    # Sistem & Donanım
    {"type": "system_gauges", "name": "OLED Ring Göstergeler", "icon": "🎛️", "category": "Sistem", "defaultSpan": 2, "desc": "CPU, GPU, RAM ve GPU Sıcaklık/Watt yuvarlak halkaları"},
    {"type": "system_charts", "name": "Canlı Alan Grafikleri", "icon": "📈", "category": "Sistem", "defaultSpan": 2, "desc": "CPU %, GPU % ve Ağ trafiği canlı alan eğrileri"},
    {"type": "top_processes", "name": "En Ağır Uygulamalar", "icon": "🧩", "category": "Sistem", "defaultSpan": 2, "desc": "Gruplanmış uygulama listesi ve tek tıkla işlem penceresi"},
    {"type": "cpu_ram", "name": "CPU & RAM Monitör", "icon": "📊", "category": "Sistem", "defaultSpan": 1, "desc": "Kompakt işlemci ve bellek kullanımı"},
    {"type": "gpu_ping", "name": "GPU & Ping Durumu", "icon": "🎮", "category": "Sistem", "defaultSpan": 1, "desc": "NVIDIA GPU sıcaklığı, yükü ve anlık ping"},
    {"type": "network", "name": "Ağ Trafiği", "icon": "🌐", "category": "Sistem", "defaultSpan": 1, "desc": "Canlı indirme ve yükleme hızı"},
    {"type": "power_plan", "name": "Güç Planı Seçici", "icon": "⚡", "category": "Sistem", "defaultSpan": 1, "desc": "Windows Yüksek Performans / Dengeli geçişi"},
    {"type": "quick_power", "name": "Hızlı Güç & Ekran", "icon": "⏻", "category": "Sistem", "defaultSpan": 1, "desc": "Kilitle, ekranı kapat, uyku ve ses uyarısı"},

    # AI, Piyasa & Üretkenlik
    {"type": "ai_sessions", "name": "AI Ajanlar & Tek Tık Onay", "icon": "🤖", "category": "AI & Üretkenlik", "defaultSpan": 2, "desc": "Aktif Claude / Antigravity / Cursor oturumları ve tek tık İzin Ver"},
    {"type": "pomodoro", "name": "Pomodoro & Sayaç", "icon": "🍅", "category": "AI & Üretkenlik", "defaultSpan": 1, "desc": "25/5/15 dk odak sayacı ve zil uyarısı"},
    {"type": "daily_progress", "name": "Gün/Hafta/Ay/Yıl İlerleme", "icon": "⏳", "category": "AI & Üretkenlik", "defaultSpan": 1, "desc": "Günün, haftanın, ayın ve yılın yüzde çubukları"},
    {"type": "quick_timer", "name": "Hızlı Geri Sayım", "icon": "⏲️", "category": "AI & Üretkenlik", "defaultSpan": 1, "desc": "1 / 3 / 5 / 10 / 15 / 25 dk hızlı alarm sayacı"},
    {"type": "stopwatch_counter", "name": "Kronometre & Sayaç", "icon": "⏱️", "category": "AI & Üretkenlik", "defaultSpan": 1, "desc": "Başlat/duraklat kronometre ve + / - el sayacı"},
    {"type": "breathing_calm", "name": "Nefes Egzersizi (4-4-4-4)", "icon": "🫁", "category": "AI & Üretkenlik", "defaultSpan": 1, "desc": "Animasyonlu kutu nefesi rahatlama egzersizi"},
    {"type": "daily_quote", "name": "Günün Sözü", "icon": "✨", "category": "AI & Üretkenlik", "defaultSpan": 1, "desc": "Odak ve ilham verici alıntılar"},
    {"type": "notes", "name": "Hızlı Notlar", "icon": "📝", "category": "AI & Üretkenlik", "defaultSpan": 2, "desc": "PC ile senkron masaüstü karalama defteri"},
    {"type": "checklist", "name": "Yapılacaklar Listesi", "icon": "✅", "category": "AI & Üretkenlik", "defaultSpan": 2, "desc": "Tamamlanabilir görev listesi"},
    {"type": "markets_crypto", "name": "Döviz (TRY) & Kripto", "icon": "💹", "category": "AI & Üretkenlik", "defaultSpan": 2, "desc": "USD/TRY, EUR/TRY, GBP/TRY eğrileri + BTC, ETH, SOL"},
    {"type": "hacker_news", "name": "Hacker News Akışı", "icon": "📰", "category": "AI & Üretkenlik", "defaultSpan": 2, "desc": "Gündemdeki teknoloji haberleri (tıklayınca PC'de açılır)"},

    # Ses, Makro & Yayın / DevOps
    {"type": "now_playing", "name": "Şu An Çalan", "icon": "🎶", "category": "Ses & Makro", "defaultSpan": 2, "desc": "Aktif medya başlığı, sanatçı ve oynatma tuşları"},
    {"type": "master_audio", "name": "Ana Ses & Acil Sessiz", "icon": "🔊", "category": "Ses & Makro", "defaultSpan": 1, "desc": "Ses, mikrofon ve tek tuşla Acil Sessiz"},
    {"type": "volume_knob", "name": "Dikey Ses Kontrol", "icon": "🎚️", "category": "Ses & Makro", "defaultSpan": 1, "desc": "PhoneBox tarzı dikey ses fader, - / + ve sustur"},
    {"type": "app_mixer", "name": "Uygulama Ses Mikseri", "icon": "🎛️", "category": "Ses & Makro", "defaultSpan": 2, "desc": "Açık uygulamaların ayrı ses kaydırıcıları"},
    {"type": "macro_pad", "name": "Makro Pad (Deck)", "icon": "🎹", "category": "Ses & Makro", "defaultSpan": 2, "desc": "Stream Deck tarzı renkli kısayol ve snippet tuşları"},
    {"type": "obs_deck", "name": "OBS Studio Kontrol", "icon": "🎥", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "Sahne değiştirme, yayın/kayıt ve tekrar arabelleği"},
    {"type": "on_air_banner", "name": "ON AIR Yayın Tabelası", "icon": "🔴", "category": "Yayın & DevOps", "defaultSpan": 1, "desc": "OBS yayın/kayıt durumuna göre parlayan ON AIR göstergesi"},
    {"type": "webhooks", "name": "Gelen Webhook Akışı", "icon": "🔔", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "curl veya CI/CD servislerinden gelen canlı bildirimler"},
    {"type": "docker", "name": "Docker Konteynerler", "icon": "🐳", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "Konteyner durumu ve başlat/durdur/yeniden başlat"},
    {"type": "home_assistant", "name": "Home Assistant", "icon": "🏠", "category": "Yayın & DevOps", "defaultSpan": 2, "desc": "Akıllı ev cihaz durumları ve aç/kapa anahtarları"},
]

VALID_WIDGET_TYPES = {item["type"] for item in WIDGET_CATALOG}

DECK_TEMPLATES: dict[str, dict[str, Any]] = {
    "desk_default": {
        "id": "desk_default",
        "name": "Masaüstü Paneli (3 Sayfa)",
        "description": "PhoneBox OLED göstergeleri, AI ajan kontrolü, saat, medya, uygulama ses mikseri ve makrolar.",
        "pages": [
            {
                "id": "desk",
                "name": "Masaüstü",
                "widgets": [
                    {"id": "w-clockhero", "type": "clock_hero", "colSpan": 2},
                    {"id": "w-gauges", "type": "system_gauges", "colSpan": 2},
                    {"id": "w-now", "type": "now_playing", "colSpan": 2},
                    {"id": "w-ai", "type": "ai_sessions", "colSpan": 2},
                    {"id": "w-audio", "type": "master_audio", "colSpan": 1},
                    {"id": "w-pomo", "type": "pomodoro", "colSpan": 1},
                ],
            },
            {
                "id": "studio",
                "name": "Ses & Makro",
                "widgets": [
                    {"id": "w-macros", "type": "macro_pad", "colSpan": 2},
                    {"id": "w-mixer", "type": "app_mixer", "colSpan": 2},
                    {"id": "w-procs", "type": "top_processes", "colSpan": 2},
                    {"id": "w-plan", "type": "power_plan", "colSpan": 1},
                    {"id": "w-qpow", "type": "quick_power", "colSpan": 1},
                ],
            },
            {
                "id": "devops",
                "name": "Piyasa & DevOps",
                "widgets": [
                    {"id": "w-mkt", "type": "markets_crypto", "colSpan": 2},
                    {"id": "w-obs", "type": "obs_deck", "colSpan": 2},
                    {"id": "w-hooks", "type": "webhooks", "colSpan": 2},
                    {"id": "w-docker", "type": "docker", "colSpan": 2},
                    {"id": "w-todo", "type": "checklist", "colSpan": 2},
                ],
            },
        ],
    },
    "phonebox_pro": {
        "id": "phonebox_pro",
        "name": "PhoneBox Pro (6 Sayfa — Tam Koleksiyon)",
        "description": "Tüm PhoneBox ekran görüntüleri: Ana Ekran, Canlı Grafikler, AI & Odak, Ses & Makro, Piyasa & Dünya, Yayın & DevOps.",
        "pages": [
            {
                "id": "pro-home",
                "name": "Ana Ekran",
                "widgets": [
                    {"id": "p-ch", "type": "clock_hero", "colSpan": 2},
                    {"id": "p-sg", "type": "system_gauges", "colSpan": 2},
                    {"id": "p-np", "type": "now_playing", "colSpan": 2},
                    {"id": "p-mac", "type": "macro_pad", "colSpan": 2},
                ],
            },
            {
                "id": "pro-sys",
                "name": "Sistem",
                "widgets": [
                    {"id": "p-sc", "type": "system_charts", "colSpan": 2},
                    {"id": "p-tp", "type": "top_processes", "colSpan": 2},
                    {"id": "p-vk", "type": "volume_knob", "colSpan": 1},
                    {"id": "p-pp", "type": "power_plan", "colSpan": 1},
                ],
            },
            {
                "id": "pro-ai",
                "name": "AI & Odak",
                "widgets": [
                    {"id": "p-ai", "type": "ai_sessions", "colSpan": 2},
                    {"id": "p-pm", "type": "pomodoro", "colSpan": 1},
                    {"id": "p-dp", "type": "daily_progress", "colSpan": 1},
                    {"id": "p-td", "type": "checklist", "colSpan": 2},
                    {"id": "p-nt", "type": "notes", "colSpan": 2},
                ],
            },
            {
                "id": "pro-world",
                "name": "Piyasa & Dünya",
                "widgets": [
                    {"id": "p-mk", "type": "markets_crypto", "colSpan": 2},
                    {"id": "p-wc", "type": "world_clocks", "colSpan": 2},
                    {"id": "p-fw", "type": "forecast_weather", "colSpan": 2},
                    {"id": "p-cal", "type": "calendar_month", "colSpan": 1},
                    {"id": "p-ac", "type": "analog_clock", "colSpan": 1},
                    {"id": "p-hn", "type": "hacker_news", "colSpan": 2},
                ],
            },
            {
                "id": "pro-media",
                "name": "Ses & Araçlar",
                "widgets": [
                    {"id": "p-mx", "type": "app_mixer", "colSpan": 2},
                    {"id": "p-ma", "type": "master_audio", "colSpan": 1},
                    {"id": "p-qt", "type": "quick_timer", "colSpan": 1},
                    {"id": "p-sw", "type": "stopwatch_counter", "colSpan": 1},
                    {"id": "p-br", "type": "breathing_calm", "colSpan": 1},
                ],
            },
            {
                "id": "pro-ops",
                "name": "Yayın & DevOps",
                "widgets": [
                    {"id": "p-oa", "type": "on_air_banner", "colSpan": 1},
                    {"id": "p-qp", "type": "quick_power", "colSpan": 1},
                    {"id": "p-ob", "type": "obs_deck", "colSpan": 2},
                    {"id": "p-wh", "type": "webhooks", "colSpan": 2},
                    {"id": "p-dk", "type": "docker", "colSpan": 2},
                    {"id": "p-ha", "type": "home_assistant", "colSpan": 2},
                ],
            },
        ],
    },
    "audio_studio": {
        "id": "audio_studio",
        "name": "Ses & Medya Stüdyosu",
        "description": "Uygulama bazlı ses mikseri, dikey ses fader, Acil Sessiz ve Şu An Çalan odaklı stüdyo düzeni.",
        "pages": [
            {
                "id": "audio-main",
                "name": "Ses Stüdyosu",
                "widgets": [
                    {"id": "w-now-a", "type": "now_playing", "colSpan": 2},
                    {"id": "w-aud-a", "type": "master_audio", "colSpan": 1},
                    {"id": "w-vkb-a", "type": "volume_knob", "colSpan": 1},
                    {"id": "w-mix-a", "type": "app_mixer", "colSpan": 2},
                    {"id": "w-mac-a", "type": "macro_pad", "colSpan": 2},
                ],
            }
        ],
    },
    "macro_station": {
        "id": "macro_station",
        "name": "Makro & Üretkenlik Deck",
        "description": "Hızlı pencere/sanal masaüstü makroları, AI onayı, Pomodoro ve yapılacaklar.",
        "pages": [
            {
                "id": "macro-main",
                "name": "Makro Deck",
                "widgets": [
                    {"id": "w-mac-m", "type": "macro_pad", "colSpan": 2},
                    {"id": "w-ai-m", "type": "ai_sessions", "colSpan": 2},
                    {"id": "w-pom-m", "type": "pomodoro", "colSpan": 1},
                    {"id": "w-pln-m", "type": "power_plan", "colSpan": 1},
                    {"id": "w-tod-m", "type": "checklist", "colSpan": 2},
                ],
            }
        ],
    },
    "creator_devops": {
        "id": "creator_devops",
        "name": "Yayın & DevOps Kokpiti",
        "description": "ON AIR tabelası, OBS Studio sahne/kayıt kontrolü, canlı alan grafikleri, webhook ve Docker.",
        "pages": [
            {
                "id": "creator-main",
                "name": "Kokpit",
                "widgets": [
                    {"id": "w-oa-c", "type": "on_air_banner", "colSpan": 1},
                    {"id": "w-gpu-c", "type": "gpu_ping", "colSpan": 1},
                    {"id": "w-obs-c", "type": "obs_deck", "colSpan": 2},
                    {"id": "w-sc-c", "type": "system_charts", "colSpan": 2},
                    {"id": "w-wh-c", "type": "webhooks", "colSpan": 2},
                    {"id": "w-dk-c", "type": "docker", "colSpan": 2},
                ],
            }
        ],
    },
    "nightstand_calm": {
        "id": "nightstand_calm",
        "name": "Gece & Odak Modu",
        "description": "Kelime saati, analog saat, nefes egzersizi, 5 günlük hava + Ay evresi ve günün sözü.",
        "pages": [
            {
                "id": "calm-main",
                "name": "Gece & Odak",
                "widgets": [
                    {"id": "w-wc-n", "type": "word_clock", "colSpan": 1},
                    {"id": "w-ac-n", "type": "analog_clock", "colSpan": 1},
                    {"id": "w-fw-n", "type": "forecast_weather", "colSpan": 2},
                    {"id": "w-br-n", "type": "breathing_calm", "colSpan": 1},
                    {"id": "w-qt-n", "type": "daily_quote", "colSpan": 1},
                ],
            }
        ],
    },
}


def default_deck_config() -> dict[str, Any]:
    """Return a deep copy of the default 3-page desk deck layout."""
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

    for idx, page in enumerate(raw_pages[:16]):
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
