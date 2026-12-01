# sqnova PC Kontrol Paneli

Windows bilgisayarınızı telefondan yönetmenizi sağlayan hızlı, güvenli ve PhoneBox tarzı OLED Deck arayüzlü uzaktan kontrol uygulaması.

## Öne Çıkan Özellikler

- **Canlı Ekran & İmleç Kontrolü**: 30 FPS'e kadar canlı canvas akışı, yakınlaştırma (ROI zoom), kare üzerinde gerçek zamanlı imleç çizimi ve düşük gecikmeli touchpad.
- **Türkçe Sesli Komutlar**: *"Claude uygulamasını aç izin ver"*, *"Sesi %40 yap"*, *"Ekranı kilitle"* gibi tek veya çok adımlı Türkçe komutlar.
- **PhoneBox Pro Deck (6 Sayfa & 37 Widget)**: OLED saat, analog/kelime/dünya saatleri, hava durumu + AQI + ay evresi, dairesel CPU/RAM/GPU göstergeleri, anlık süreç sonlandırma, AI oturumları (`✓ İzin Ver` / `✕ Reddet`), döviz/kripto ve Hacker News akışı.
- **Windows Sistem Tepsisi Uygulaması**: Konsol penceresi açmadan arka planda çalışır, QR kod / bağlantı URL'sini tek tıkla açar.
- **Kalıcı Uzaktan Erişim (Render Relay)**: Farklı internet ağlarından sabit `https://...onrender.com` adresi üzerinden kesintisiz bağlantı.

---

## Hızlı Kurulum (Windows)

### Seçenek 1 — Tek Satır PowerShell Kurulumu (Önerilen)

PowerShell'i açıp şu komutu yapıştırın:

```powershell
irm https://raw.githubusercontent.com/yehsqn/sqnova-pc-panel/main/install.ps1 | iex
```

Bu komut uygulamayı `%LOCALAPPDATA%\sqnova-pc-panel` klasörüne indirir, Python 3 / `.venv` ortamını otomatik kurar, **Masaüstü + Başlat Menüsü + Otomatik Başlatma** kısayollarını oluşturur ve uygulamayı sistem tepsisinde başlatır.

### Seçenek 2 — ZIP İndirip Tek Tıkla Kurulum

1. Yukarıdaki yeşil **Code** -> **Download ZIP** seçeneği ile projeyi indirin ve bir klasöre çıkarın.
2. Klasör içindeki **[Kurulum.bat](Kurulum.bat)** dosyasına çift tıklayın.

> İlk çalıştırmada sisteminizde Python 3 yoksa `winget` üzerinden otomatik olarak Python 3.12 kurulmaya çalışılır.

---

## Kalıcı Uzaktan Erişim Kurulumu (İsteğe Bağlı)

Farklı Wi-Fi veya mobil veriden sabit bir adres ile bağlanmak için [RENDER_KURULUM.md](RENDER_KURULUM.md) rehberini takip edebilirsiniz.

## Güvenlik Notu

Her bilgisayarda ilk açılışta rastgele **6 haneli PIN** ve imzalama anahtarı içeren `panel_config.json` yerel olarak oluşturulur. `panel_config.json`, `qr_kod.png`, `baglanti_bilgisi.txt` ve `.venv/` `.gitignore` içindedir ve GitHub reposuna gönderilmez.
