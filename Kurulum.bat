@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ==========================================================
echo   sqnova PC Kontrol Paneli - Tek Tikla Kurulum
echo ==========================================================
echo.
echo [1/4] Python ortami ve gerekli paketler hazirlaniyor...
call Start-Panel.bat --setup-only
if errorlevel 1 exit /b 1

echo.
echo [2/4] Masaustu, Baslat Menusu ve Oto-Baslat kisayollari kuruluyor...
".venv\Scripts\python.exe" install_app.py
if errorlevel 1 (
    echo [HATA] Kisayollar olusturulamadi.
    pause
    exit /b 1
)

echo.
echo [3/4] Windows Guvenlik Duvari izni (TCP 8765) ekleniyor...
powershell -NoProfile -Command "try { Start-Process netsh -ArgumentList 'advfirewall firewall delete rule name=PCKontrolPaneli8765' -Verb RunAs -Wait -ErrorAction Stop } catch {}" >nul 2>&1
powershell -NoProfile -Command "try { Start-Process netsh -ArgumentList 'advfirewall firewall add rule name=PCKontrolPaneli8765 dir=in action=allow protocol=TCP localport=8765 profile=any' -Verb RunAs -Wait -ErrorAction Stop } catch { Write-Host '[Bilgi] Guvenlik duvari UAC izni atlandi; panel yerel/relay modunda acilacak.' }"

echo.
echo [4/4] sqnova PC Kontrol sistem tepsisi uygulamasi baslatiliyor...
if exist ".venv\Scripts\pythonw.exe" (
    start "sqnova PC Kontrol" ".venv\Scripts\pythonw.exe" tray_app.py --open
) else (
    start "sqnova PC Kontrol" /min ".venv\Scripts\python.exe" tray_app.py --open
)

timeout /t 2 /nobreak >nul
echo.
echo ==========================================================
echo   Kurulum tamamlandi!
echo   - Masaustu ve Baslat Menusu kisayolu: "sqnova PC Kontrol"
echo   - Sistem tepsisindeki (saat yani) simgeden QR ve URL'ye ulasabilirsiniz.
echo ==========================================================
pause
