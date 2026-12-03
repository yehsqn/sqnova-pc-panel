# sqnova Hesap Sistemi ve Otomatik Kurulum Planı

> Durum: Taslak — onay bekliyor · Tarih: 2026-12-03

## 1. Hedef

- Kullanıcı telefonda **bir kez** e-posta + şifreyle giriş yapar; QR okutma derdi biter.
- Kendi hesabına istediği kadar PC ekler, listeden dokunup bağlanır.
- PC açılınca panel **arkada, yönetici yetkisiyle, pencere açmadan** başlar ve hesabına bağlanır.
- Başka bir bilgisayara kurulduğunda donanım ve çakışan yazılımlar (MSI Center, Synapse, iCUE…) **otomatik algılanır** ve tek onayla düzeltilir.
- Şarjlı ekipmanların (mouse, klavye, kontrolcü, kulaklık) **pil yüzdesi** panelde görünür, düşükse uyarı verilir.

## 2. Bugünkü durum (neden QR sürekli isteniyor?)

| Parça | Bugün |
|---|---|
| Relay (`relay/server.py`, Render) | PC'ler `relay_pc_secret` ile bağlanır, `pc_id` bundan türetilir. Kullanıcı kavramı yok. PC listesi telefonun `localStorage`'ında. |
| PC yetkisi (`auth.py`, `modules/devices.py`) | Her telefon QR/PIN ile ayrı "cihaz" olarak eşleşir, 1 yıllık token alır. |
| Sorun | `panel_config.json` içinde aynı iPhone'dan **10 ayrı QR eşleşmesi** var. Token telefonda kalıcı olmuyor: iOS'ta ana ekran uygulaması (PWA) ile tarayıcının (Brave) depolaması ayrı; QR tarayıcıda açılıp token oraya yazılıyor. Brave Shields de depolamayı silebiliyor. |

Hesap sistemi bunu kökten çözer: giriş, kullanılan uygulamanın (PWA) **içinde** yapılır ve oturum relay alan adındaki kalıcı, `HttpOnly` bir çerezde tutulur.

## 3. Mimari

```
 Telefon (PWA)                    Render Relay                         PC (panel)
 ─────────────                    ────────────                         ──────────
 /login  ── e-posta+şifre ──▶  users / sessions (Postgres)
 /pcs    ◀── kendi PC'leri ──  pcs (owner_id)
 /pc/<id>/... ─ istek ──────▶  oturum doğrula + PC sahibi mi?
                               http_req {..., "user": "<user_id>"} ──▶ relay_client (WS, pc_secret ile kimlikli)
                                                                       │ yerel isteğe ekler:
                                                                       │   x-sqnova-relay-user: <user_id>
                                                                       │   x-sqnova-relay-auth: <süreç içi gizli anahtar>
                                                                       ▼
                                                                     app.py: kullanıcı == owner_user_id → yetkili
```

**Kimlik aktarımı neden güvenli:**
- Kullanıcı kimliği HTTP başlığı olarak değil, relay ↔ PC arasındaki **ajan WebSocket'indeki JSON alanı** olarak gider. O kanala sadece relay yazabilir (TLS + PC kendi `pc_secret`'ı ile bağlı). Ziyaretçi bu alanı taklit edemez.
- `relay_client` yerel istekleri `127.0.0.1:8765`'e yaparken bir **süreç içi gizli anahtar** ekler (her açılışta yeniden üretilir, diske yazılmaz). Böylece yerel ağdaki biri `x-sqnova-relay-user` başlığını elle göndererek giriş yapamaz.
- PC yalnızca kendi kayıtlı sahibini (`owner_user_id`) kabul eder; relay hatalı yönlendirse bile başkasının hesabı PC'ye giremez.

## 4. Veritabanı

**Sağlayıcı: Turso (libSQL, ücretsiz plan).** SQL SQLite lehçesinde; yerel testlerle aynı şema kullanılır. Render'da `DATABASE_URL=libsql://…` ve `TURSO_AUTH_TOKEN` tanımlanır. (PostgreSQL desteği de kodda duruyor.)

Erişim: `relay/db.py` — üretimde `libsql`, yerelde/testlerde standart `sqlite3`. Şema açılışta `CREATE TABLE IF NOT EXISTS` ile kurulur.

| Tablo | Alanlar |
|---|---|
| `users` | `id (uuid)`, `email (unique, küçük harf)`, `password_hash`, `created_at`, `email_verified_at` |
| `sessions` | `id`, `user_id`, `token_hash (sha256)`, `user_agent`, `created_at`, `last_seen_at`, `expires_at` |
| `pcs` | `pc_id (pk)`, `owner_id`, `name`, `created_at`, `last_seen_at` |
| `link_codes` | relay belleğinde tutulur (10 dk geçerli), DB gerekmez |

- Şifreler `hashlib.scrypt` (standart kütüphane) ile tuzlanıp hashlenir; düz şifre hiçbir yerde tutulmaz.
- Oturum token'ı DB'de yalnızca hash olarak saklanır; çerez: `sq_session`, 1 yıl, `HttpOnly`, `Secure`, `SameSite=Lax`.
- Giriş denemeleri IP + e-posta başına sınırlanır.

## 5. PC ekleme (eşleştirme) akışı

1. PC'de panel ilk açıldığında hesaba bağlı değilse tepsi bildirimi ve yerel panelde **"Hesaba Bağla"** ekranı çıkar.
2. PC ajan WebSocket'i üzerinden relay'den **6 haneli kod** ister (örn. `K7M-42Q`, 10 dk geçerli).
3. Kullanıcı telefonda *Bilgisayarlarım → PC Ekle* deyip kodu girer.
4. Relay `pcs` tablosuna `pc_id → owner_id` yazar ve PC'ye `{"t": "linked", "owner": "<user_id>", "email": "..."}` gönderir.
5. PC `owner_user_id`'yi `panel_config.json`'a kaydeder. Bundan sonra hiçbir şey gerekmez.

Bağlantıyı kaldırma: telefondan "PC'yi kaldır" veya PC tepsisinden "Hesap bağlantısını kes".

## 6. Geriye uyumluluk

- Hesaba bağlı **olmayan** PC'ler bugünkü gibi çalışır (QR/PIN).
- Hesaba bağlı PC'de yerel ağdan PIN girişi **yedek** olarak kalır (internet yoksa). Ayarlardan kapatılabilir.
- Relay'de hesaba bağlı bir PC'ye **sadece sahibi** erişebilir; QR ile eşleşmiş eski token'lar relay üzerinden geçersiz olur.

## 7. Otomatik başlatma

Bugünkü Başlangıç klasörü VBS betiği yönetici yetkisi vermiyor (MSI servisleri ve Razer işlemleri için gerekli).

- Kurulumda **bir kez** UAC onayıyla Görev Zamanlayıcı görevi oluşturulur:
  `schtasks /Create /TN "sqnova Panel" /SC ONLOGON /RL HIGHEST /TR "<.venv>\pythonw.exe tray_app.py"`
- Eski VBS kaldırılır; tepsideki "Otomatik başlat" anahtarı bu görevi açıp kapatır.
- Not: Windows oturumu açılınca başlar (oturum açmadan önce değil). Kilit ekranında da çalışması istenirse ileride Windows servisi seçeneği değerlendirilir.
- Tek örnek kilidi: aynı anda iki panel çalışmasını engelle.

## 8. Uyumluluk Sihirbazı (otomatik algılama)

Bu oturumda bulunan sorunlar başka PC'lerde de çıkacak. İlk kurulumda ve her açılışta:

| Algılanan | Önerilen düzeltme |
|---|---|
| MSI Center Mystic Light çalışıyor ve anakart doğrudan HID ile kontrol ediliyor | Servisleri durdur + başlangıcı Manuel yap |
| Razer Synapse açık, Chroma Connect → Apps kapalı | Synapse'ta Apps'i aç (önerilen) veya Synapse'ı kapat |
| Corsair iCUE açık ve RAM OpenRGB'de | iCUE'yu kapat |
| Windows Dinamik Aydınlatma bir cihazı kilitliyor | Önceliği düzelt |
| OpenRGB kurulu değil / yönetici değil | Kur / yönetici olarak başlat |
| Yazılımın erişemediği RGB (örn. kendi kumandalı fan hub'ı) | Kullanıcıya bilgi: "Hub'ın 5V ARGB kablosunu anakart JARGB'ye takın" |

- Sihirbaz listeyi gösterir, kullanıcı **tek onayla** hepsini uygular.
- Seçimler kaydedilir; MSI Center gibi servisleri geri açan programlar varsa panel her açılışta kayıtlı düzeltmeyi **sessizce yeniden uygular**.
- Mevcut `scan()` / `fix_conflict()` altyapısı genişletilir; yeni kod tabanı gerekmez.

## 9. Şarjlı ekipmanların pil durumu

Kablosuz mouse, klavye, kulaklık ve kontrolcülerin şarjı panelde (telefonda) gösterilir, düşükse uyarı verilir.

**Bu PC'de doğrulandı (2026-12-03):**

| Cihaz | Yöntem | Okunan |
|---|---|---|
| Razer Cobra Pro (Kablosuz) `1532:00B0` | Doğrudan HID, Razer komutu sınıf `0x07` / `0x80` (seviye, 0–255) ve `0x84` (şarj oluyor mu), işlem kimliği `0x1F` | `0xE6` → **%90**, şarjda değil |
| Xbox Wireless Controller | Windows Bluetooth pil özelliği `{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2` | **%63** |
| iPhone (Bluetooth) | Aynı Windows özelliği | %99 |

**Kaynaklar (öncelik sırasıyla):**
1. **Doğrudan HID sürücüleri:** Razer (yukarıdaki komut, tüm kablosuz Razer cihazlarında ortak). Logitech HID++ (`0x1000`/`0x1004` pil özelliği), SteelSeries, Corsair gibi markalar sonradan eklenir.
2. **Windows Bluetooth pil özelliği:** Bluetooth'la bağlı her cihaz için marka bağımsız, ek sürücü gerekmez.
3. **OpenRGB / üretici SDK'ları:** Desteklediği cihazlarda yedek kaynak.
4. **Desteklenmeyen 2.4G cihazlar** (örn. Keychron / GamePower Sense TKL `05AC:024F`): üreticiye özel protokol araştırılır. Bulunamazsa "pil bilgisi yok" gösterilir.

**Davranış:**
- Pil durumu her 60 sn'de bir okunur (RGB komutlarıyla çakışmaması için HID kilidi paylaşılır). Synapse açıkken Razer okuması yine çalışır, çünkü salt-okuma komutu.
- `/api/peripherals/battery` → `[{name, category, percent, charging, source}]`; mevcut "Çevre Birimleri" kartında ve kokpitte yeni **"Şarj Durumu"** widget'ında gösterilir.
- %20 altında telefona/panele bildirim (mevcut `modules/alerts.py`), şarja takılınca bildirim kapanır.
- Hesap sistemiyle birlikte: PC listesinde her PC'nin yanında en düşük pilli cihaz görünür ("Mouse %12").

## 10. Uygulama aşamaları

| # | Aşama | Dosyalar | Bitti sayılır |
|---|---|---|---|
| 0 | Mevcut commit edilmemiş işleri commit et, `feat/accounts` dalı aç | — | Temiz çalışma alanı |
| 1 | Relay: DB katmanı, kayıt/giriş/çıkış/`me`, oturumlar, DB tabanlı `/pcs` | `relay/server.py`, `relay/db.py`, `relay/accounts.py`, `relay/requirements.txt`, `render.yaml` | Testlerle kayıt → giriş → PC listesi çalışıyor |
| 2 | Eşleştirme: kod üretimi, `linked` mesajı, PC'de `owner_user_id` | `relay/server.py`, `modules/relay_client.py`, `config.py`, `app.py`, `tray_app.py` | Kodla PC hesaba ekleniyor |
| 3 | Kimlik aktarımı ve PC tarafı yetki | `relay/server.py`, `modules/relay_client.py`, `auth.py`, `app.py` | Giriş yapan sahibi PIN/QR olmadan bağlanıyor; başkası giremiyor |
| 4 | Telefon arayüzü: giriş/kayıt, PC listesi, PC ekle, çıkış | relay HTML'leri, `static/app.js`, `static/index.html` | iPhone PWA'da bir kez giriş, kalıcı |
| 5 | Otomatik başlatma: Görev Zamanlayıcı + tek örnek kilidi | `install_autostart.py`, `install.ps1`, `tray_app.py` | Yeniden başlatınca panel yönetici olarak arkada açık |
| 6 | Uyumluluk Sihirbazı | `modules/peripherals.py`, `static/app.js` | Temiz bir PC'de tek onayla tüm çakışmalar çözülüyor |
| 7 | Şarjlı ekipmanların pil durumu: Razer HID + Windows Bluetooth, API, widget, düşük pil uyarısı | `modules/peripherals.py` (veya yeni `modules/battery.py`), `app.py`, `modules/alerts.py`, `static/app.js`, `static/index.html` | Razer mouse ve Xbox kontrolcüsünün yüzdesi panelde, %20 altı uyarı |
| 8 | Sonra: şifre sıfırlama e-postası, 2FA (TOTP), PC'yi başka hesapla paylaşma | — | — |

Her aşama ayrı commit; 1–3 birlikte canlıya çıkar (tek başına anlamlı değiller). 7. aşama hesap sisteminden bağımsızdır, istenirse ilk önce yapılabilir.

## 11. Güvenlik notları

- Relay artık tüm PC'lere erişimin anahtarı: hesap ele geçirilirse PC'ler de ele geçirilir. → Güçlü şifre zorunluluğu, oturum listesi ve "diğer oturumları kapat", 7. aşamada 2FA.
- `allow_shell` varsayılan kapalı kalır.
- `RELAY_SECRET`, DB bağlantı adresi Render ortam değişkeni olur; repoya girmez.
- Relay'e gelen `x-sqnova-*` başlıkları her zaman silinir.

## 12. Karar bekleyen sorular

1. ~~Veritabanı~~ → **Turso** seçildi.
2. **E-posta doğrulama / şifre sıfırlama** şimdi mi (e-posta servisi gerekir), 7. aşamada mı?
3. **PC ekleme:** 6 haneli kod (önerilen) mi, yoksa PC'de e-posta/şifre girerek mi?
4. **Yerel PIN yedeği** hesaba bağlı PC'lerde açık kalsın mı?
