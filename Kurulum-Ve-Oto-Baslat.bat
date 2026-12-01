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
echo [2/3] Windows acilisinda otomatik baslatma ekleniyor...
".venv\Scripts\python.exe" install_autostart.py

echo.
echo [3/3] Windows Guvenlik Duvari izni (TCP 8765) aciliyor...
powershell -NoProfile -Command "Start-Process netsh -ArgumentList 'advfirewall firewall delete rule name=PCKontrolPaneli8765' -Verb RunAs -Wait" >nul 2>&1
powershell -NoProfile -Command "Start-Process netsh -ArgumentList 'advfirewall firewall add rule name=PCKontrolPaneli8765 dir=in action=allow protocol=TCP localport=8765 profile=any' -Verb RunAs -Wait"

echo.
echo Kurulum tamamlandi! Panel arka planda baslatiliyor...
if exist ".venv\Scripts\pythonw.exe" (
    start "sqnova PC Kontrol" ".venv\Scripts\pythonw.exe" start_panel.py
) else (
    start "sqnova PC Kontrol" /min ".venv\Scripts\python.exe" start_panel.py
)
timeout /t 2 /nobreak >nul
echo Panel arka planda calisiyor. Bu pencereyi kapatabilirsiniz.
pause
