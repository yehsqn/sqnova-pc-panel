"""Turkish natural-language voice command parser and executor."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

from config import PanelConfig
from modules import alerts, apps_commands, audio_power, screen_input

_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def normalize_tr(text: str) -> str:
    """Lowercase and normalize Turkish whitespace/punctuation while preserving letters."""
    return " ".join((text or "").replace("İ", "i").replace("I", "ı").lower().strip().split())


def fold_tr(text: str) -> str:
    """Fold Turkish diacritics to ASCII equivalents for resilient matching."""
    return normalize_tr(text).translate(_TR_FOLD)


def _extract_first_int(text: str) -> int | None:
    m = re.search(r"\b(\d{1,3})\b", text)
    return int(m.group(1)) if m else None


def execute_voice_command(text: str, config: PanelConfig, confirmed: bool = False) -> dict[str, Any]:
    """Parse a Turkish voice phrase and execute the matching PC control action."""
    raw = (text or "").strip()
    if not raw:
        return {
            "ok": False,
            "action": "empty",
            "reply": "Komut metni boş.",
            "requires_confirm": False,
            "confirm_prompt": None,
        }

    folded = fold_tr(raw)
    clean = re.sub(r"[.,!?;:]+", " ", folded).strip()
    clean = " ".join(clean.split())

    def _ok(action: str, reply: str) -> dict[str, Any]:
        return {
            "ok": True,
            "action": action,
            "reply": reply,
            "requires_confirm": False,
            "confirm_prompt": None,
        }

    def _confirm(action: str, prompt: str) -> dict[str, Any]:
        return {
            "ok": False,
            "action": action,
            "reply": prompt,
            "requires_confirm": True,
            "confirm_prompt": prompt,
        }

    # 1. Explicit text typing: "yaz <metin>" / "metin yaz <metin>"
    m_type = re.match(r"^(?:metin\s+)?yaz\s+(.+)$", raw, flags=re.IGNORECASE)
    if m_type:
        payload_txt = m_type.group(1).strip()
        screen_input.type_unicode_text(payload_txt)
        return _ok("type_text", f"Yazıldı: {payload_txt}")

    # 2. On-screen alert/message: "mesaj gonder <msg>" / "uyari gonder <msg>" / "ekrana mesaj <msg>"
    m_alert = re.match(
        r"^(?:ekrana\s+)?(?:mesaj|uyarı|uyari)\s*(?:gönder|gonder|yaz)?\s+(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if m_alert:
        msg_txt = m_alert.group(1).strip()
        alerts.send_screen_alert(msg_txt, title="Sesli Mesaj", mode="both", level="info", beep=True, speak=False)
        return _ok("send_alert", f"PC ekranına mesaj gönderildi: {msg_txt}")

    # 3. YouTube & Google search
    m_yt = re.match(r"^youtube(?:'da|'de|da|de|\s+da|\s+de|\s+uzerinde)?\s+(.+?)\s+(?:ara|ac|oynat|cal)$", clean)
    if not m_yt:
        m_yt = re.match(r"^youtube(?:'da|'de|da|de)?\s+(?:ara|ac)\s+(.+)$", clean)
    if m_yt:
        q = m_yt.group(1).strip()
        apps_commands.search_youtube_on_pc(q)
        return _ok("youtube_search", f"YouTube'da aranıyor: {q}")

    m_google = re.match(r"^google(?:'da|'de|da|de|\s+da|\s+de)?\s+(.+?)\s+(?:ara|ac)$", clean)
    if m_google:
        q = m_google.group(1).strip()
        apps_commands.open_url_on_pc(f"https://www.google.com/search?q={quote_plus(q)}")
        return _ok("google_search", f"Google'da aranıyor: {q}")

    # 4. PhoneBox Audio / Panic Mute / Microphone / Power Plan shortcuts
    if any(p in clean for p in ("acil sessiz kapat", "acil sessizi kapat", "sesi geri ac")):
        audio_power.panic_mute(False)
        return _ok("panic_unmute", "Hoparlör ve mikrofon tekrar açıldı.")

    if any(p in clean for p in ("acil sessiz", "her seyi sustur", "tum sesi kapat")):
        audio_power.panic_mute(True)
        return _ok("panic_mute", "Acil Sessiz: Hoparlör ve mikrofon susturuldu.")

    if "mikrofon" in clean:
        if any(w in clean for w in ("kapat", "sustur", "sessiz")):
            audio_power.set_mic_audio_state(muted=True)
            return _ok("mic_mute", "PC mikrofonu susturuldu.")
        if "ac" in clean:
            audio_power.set_mic_audio_state(muted=False)
            return _ok("mic_unmute", "PC mikrofonu açıldı.")

    for kw, label in (
        ("yuksek performans", "yüksek performans"),
        ("nihai performans", "nihai performans"),
        ("dengeli", "dengeli"),
        ("guc tasarrufu", "güç tasarrufu"),
    ):
        if kw in clean:
            plans = audio_power.list_power_plans()
            match_plan = next((p for p in plans if kw in fold_tr(p.get("name", ""))), None)
            if match_plan:
                audio_power.set_power_plan(match_plan["guid"])
                return _ok("power_plan", f"Güç planı değiştirildi: {match_plan['name']}")
            return _ok("power_plan_missing", f"'{label}' güç planı bulunamadı.")

    # 4b. Audio controls
    if "ses" in clean:
        if any(w in clean for w in ("kapat", "sessiz", "sustur", "kisik")):
            if "kis" in clean and "sessiz" not in clean and "kapat" not in clean:
                cur = audio_power.get_audio_state().get("volume", 50)
                new_vol = max(0, cur - 15)
                audio_power.set_audio_volume(new_vol)
                return _ok("volume_down", f"Ses %{new_vol} seviyesine düşürüldü.")
            audio_power.toggle_mute(True)
            return _ok("mute", "Bilgisayar sesi kapatıldı.")

        if any(w in clean for w in ("fulle", "sonla", "maksimum", "en yuksek")):
            audio_power.set_audio_volume(100)
            return _ok("volume_set", "Ses %100 yapıldı.")

        lvl = _extract_first_int(clean)
        if lvl is not None:
            lvl = max(0, min(100, lvl))
            audio_power.set_audio_volume(lvl)
            return _ok("volume_set", f"Ses %{lvl} yapıldı.")

        if any(w in clean for w in ("artir", "arttir", "yukselt", "ac")):
            st = audio_power.get_audio_state()
            if st.get("muted"):
                audio_power.toggle_mute(False)
                if "art" not in clean and "yuksel" not in clean:
                    return _ok("unmute", "Bilgisayar sesi açıldı.")
            new_vol = min(100, st.get("volume", 50) + 15)
            audio_power.set_audio_volume(new_vol)
            return _ok("volume_up", f"Ses %{new_vol} seviyesine çıkarıldı.")

        if any(w in clean for w in ("kis", "azalt", "dusur", "indir")):
            cur = audio_power.get_audio_state().get("volume", 50)
            new_vol = max(0, cur - 15)
            audio_power.set_audio_volume(new_vol)
            return _ok("volume_down", f"Ses %{new_vol} seviyesine düşürüldü.")

    # 5. Screen Brightness
    if "parlak" in clean:
        lvl = _extract_first_int(clean)
        if lvl is not None:
            lvl = max(0, min(100, lvl))
            audio_power.set_brightness(lvl)
            return _ok("brightness_set", f"Ekran parlaklığı %{lvl} yapıldı.")

    # 6. Power & screen state
    if "kapatma" in clean and "iptal" in clean:
        audio_power.run_power_action("cancel_shutdown")
        return _ok("cancel_shutdown", "Planlı kapatma iptal edildi.")

    m_timer = re.search(r"(\d+)\s*(?:dk|dakika)\s*(?:sonra)?\s*(?:bilgisayari\s*)?kapat", clean)
    if m_timer:
        mins = max(1, min(1440, int(m_timer.group(1))))
        if not confirmed:
            return _confirm("power_shutdown_timer", f"Bilgisayar {mins} dakika sonra kapatılsın mı?")
        audio_power.run_power_action("shutdown", mins * 60)
        return _ok("power_shutdown_timer", f"Bilgisayar {mins} dakika sonra kapatılacak.")

    if "ekrani" in clean or "ekran" in clean:
        if "kilitle" in clean or "kilit" in clean:
            audio_power.run_power_action("lock")
            return _ok("power_lock", "Bilgisayar ekranı kilitlendi.")
        if "kapat" in clean:
            audio_power.run_power_action("monitor_off")
            return _ok("monitor_off", "Monitör kapatıldı.")
        if "ac" in clean:
            audio_power.run_power_action("monitor_on")
            return _ok("monitor_on", "Monitör açıldı.")
        if "tam" in clean:
            screen_input.press_key_combo("f")
            return _ok("fullscreen", "Tam ekran açılıp kapatıldı.")

    if any(p in clean for p in ("bilgisayari uyut", "uyku modu", "uykuya al")):
        if not confirmed:
            return _confirm("power_sleep", "Bilgisayar uyku moduna alınsın mı?")
        audio_power.run_power_action("sleep")
        return _ok("power_sleep", "Bilgisayar uyku moduna alınıyor.")

    if any(p in clean for p in ("yeniden baslat", "restart")):
        if not confirmed:
            return _confirm("power_restart", "Bilgisayar yeniden başlatılsın mı?")
        audio_power.run_power_action("restart")
        return _ok("power_restart", "Bilgisayar yeniden başlatılıyor.")

    if any(p in clean for p in ("bilgisayari kapat", "sistemi kapat", "pc yi kapat", "pcyi kapat")):
        if not confirmed:
            return _confirm("power_shutdown", "Bilgisayar kapatılsın mı?")
        audio_power.run_power_action("shutdown", 0)
        return _ok("power_shutdown", "Bilgisayar kapatılıyor.")

    # 7. Media & Video controls
    if any(w in clean for w in ("oynat", "devam et", "duraklat", "durdur", "calistir")):
        if clean in ("durdur", "muzik durdur", "muzigi durdur", "videoyu durdur", "duraklat", "oynat", "devam et"):
            audio_power.send_media_action("play_pause")
            return _ok("media_play_pause", "Oynatma durumu değiştirildi.")
        if "duraklat" in clean or "devam" in clean or "oynat" in clean:
            audio_power.send_media_action("play_pause")
            return _ok("media_play_pause", "Oynatma durumu değiştirildi.")

    if any(w in clean for w in ("sonraki", "siradaki", "atla", "gec")):
        audio_power.send_media_action("next")
        return _ok("media_next", "Sonraki parçaya geçildi.")

    if any(w in clean for w in ("onceki", "geri don")):
        audio_power.send_media_action("prev")
        return _ok("media_prev", "Önceki parçaya geçildi.")

    if "ileri sar" in clean:
        screen_input.press_key_combo("l")
        return _ok("seek_forward", "Video 10 saniye ileri sarıldı.")

    if "geri sar" in clean:
        screen_input.press_key_combo("j")
        return _ok("seek_backward", "Video 10 saniye geri sarıldı.")

    # 8. Desktop & Browser shortcuts
    shortcut_phrases = [
        (("yeni sekme",), "ctrl+t", "Yeni sekme açıldı."),
        (("sekme kapat", "sekmeyi kapat"), "ctrl+w", "Sekme kapatıldı."),
        (("pencere kapat", "pencereyi kapat", "uygulamayi kapat"), "alt+f4", "Aktif pencere kapatıldı."),
        (("masaustu", "masaustunu goster"), "win+d", "Masaüstü gösterildi."),
        (("geri al",), "ctrl+z", "Son işlem geri alındı."),
        (("kopyala",), "ctrl+c", "Seçim kopyalandı."),
        (("yapistir",), "ctrl+v", "Pano yapıştırıldı."),
        (("sayfayi yenile", "yenile"), "f5", "Sayfa yenilendi."),
        (("enter bas", "enter"), "enter", "Enter tuşuna basıldı."),
    ]
    for triggers, combo, reply in shortcut_phrases:
        if any(t in clean for t in triggers):
            screen_input.press_key_combo(combo)
            return _ok(f"combo_{combo}", reply)

    # 9. Quick Apps matching (e.g. "youtube ac", "spotify ac", "not defteri ac")
    for app_item in config.quick_apps:
        app_id = fold_tr(app_item.get("id", ""))
        app_name = fold_tr(app_item.get("name", ""))
        if (app_id and app_id in clean) or (app_name and app_name in clean):
            apps_commands.launch_quick_app(config, app_item["id"])
            return _ok("launch_app", f"{app_item['name']} açıldı.")

    return {
        "ok": False,
        "action": "unknown",
        "reply": f'"{raw}" komutu anlaşılamadı. Örnek: "sesi 40 yap", "YouTube\'da lofi aç", "ekranı kilitle".',
        "requires_confirm": False,
        "confirm_prompt": None,
    }
