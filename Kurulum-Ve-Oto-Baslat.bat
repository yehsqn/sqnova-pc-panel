@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==========================================================
echo   sqnova PC Kontrol Paneli - Yeni PC Kurulumu
echo ==========================================================
echo.
echo [1/3] Python ortami ve kutuphaneler hazirlaniyor...
call Start-Panel.bat --setup-only
if errorlevel 1 exit /b 1

echo.
echo [2/3] Masaustu, Baslat Menusu ve Windows otomatik baslatma kuruluyor...
".venv\Scripts\python.exe" install_app.py

echo.
echo [3/3] Windows Guvenlik Duvari izni (TCP 8765) aciliyor...
powershell -NoProfile -Command "try { Start-Process netsh -ArgumentList 'advfirewall firewall delete rule name=PCKontrolPaneli8765' -Verb RunAs -Wait -ErrorAction Stop } catch {}" >nul 2>&1
powershell -NoProfile -Command "try { Start-Process netsh -ArgumentList 'advfirewall firewall add rule name=PCKontrolPaneli8765 dir=in action=allow protocol=TCP localport=8765 profile=any' -Verb RunAs -Wait -ErrorAction Stop } catch { Write-Host '[Bilgi] Guvenlik duvari UAC izni atlandi.' }"

echo.
echo Kurulum tamamlandi! Uygulama sistem tepsisinde baslatiliyor...
if exist ".venv\Scripts\pythonw.exe" (
    start "sqnova PC Kontrol" ".venv\Scripts\pythonw.exe" tray_app.py --open
) else (
    start "sqnova PC Kontrol" /min ".venv\Scripts\python.exe" tray_app.py --open
)
timeout /t 2 /nobreak >nul
echo Panel arka planda calisiyor. Bu pencereyi kapatabilirsiniz.
pause
