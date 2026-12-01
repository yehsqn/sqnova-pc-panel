@echo off
cd /d "%~dp0"
echo sqnova PC Kontrol Paneli Yonetici olarak baslatiliyor...
powershell -NoProfile -Command "Start-Process cmd.exe -ArgumentList '/c cd /d \"%~dp0\" && Start-Panel.bat' -Verb RunAs"
