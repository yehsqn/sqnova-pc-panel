# Kalıcı Sunucu Kurulumu (GitHub + Render)

Render üzerine hafif röle (relay) sunucusunu kurduğunuzda paneliniz **sabit ve kalıcı bir `https://...onrender.com` adresine** sahip olur. Cloudflare/SSH adreslerinin değişmesi veya DNS gecikmesi tamamen ortadan kalkar.

## 1. Projeyi GitHub'a Yükleyin
1. GitHub'da yeni (tercihen **Private** veya Public) bir repo oluşturun.
2. Bu klasörde sırasıyla çalıştırın (`panel_config.json`, `qr_kod.png`, `bin/`, `.venv/` zaten `.gitignore` içindedir):
   ```powershell
   git init
   git add .
   git commit -m "sqnova PC Kontrol Paneli"
   git branch -M main
   git remote add origin https://github.com/KULLANICI/REPO.git
   git push -u origin main
   ```

## 2. Render'da Ücretsiz Web Service Oluşturun
1. [render.com](https://render.com) hesabınıza GitHub ile giriş yapın.
2. **New +** -> **Blueprint** seçeneğini seçip GitHub reponuzu bağlayın (`render.yaml` dosyasını otomatik algılar).
3. Kurulum tamamlandıktan sonra Render servisinizin:
   - **Kalıcı URL'sini** kopyalayın (Örn: `https://sqnova-pc-relay.onrender.com`)
   - **Environment** sekmesindeki `RELAY_SECRET` değerini kopyalayın.

## 3. PC Paneline Bağlayın
Panelin içindeki **Genel -> 🌍 Uzaktan Erişim -> ☁️ Kalıcı Render Sunucu Ayarı** bölümüne URL ve `RELAY_SECRET` değerini girip **Kaydet ve Bağlan** butonuna basın (veya `panel_config.json` içine `"relay_url"` ve `"relay_secret"` ekleyin).

> **İpucu (7/24 Uyanık Tutma):** PC açıkken panel her 5 dakikada bir Render'a keepalive sinyali gönderir. PC kapalıyken de Render'ın uyku moduna geçmemesi için ücretsiz bir izleme servisine (ör. UptimeRobot / cron-job.org) `https://SIZIN-ADRES.onrender.com/relay/ping` adresini 5 dakikalık ping olarak ekleyebilirsiniz.
