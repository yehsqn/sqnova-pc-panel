@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [*] Arka planda calisan sqnova PC Kontrol Paneli ve uzaktan erisim tuneli durduruluyor...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.CommandLine -like '*tray_app.py*' -or $_.CommandLine -like '*start_panel.py*' -or $_.CommandLine -like '*127.0.0.1:8765*' -or $_.ExecutablePath -like '*\bin\cloudflared.exe' -or ($_.CommandLine -like '*localhost.run*' -and $_.CommandLine -like '*127.0.0.1:8765*')) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo [*] Panel durduruldu.
pause
