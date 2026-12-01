@echo off
cd /d "%~dp0"
echo Windows Guvenlik Duvari'nda sqnova PC Kontrol Paneli (TCP 8765) izni aciliyor...
powershell -NoProfile -Command "Start-Process netsh -ArgumentList 'advfirewall firewall delete rule name=PCKontrolPaneli8765' -Verb RunAs -Wait" >nul 2>&1
powershell -NoProfile -Command "Start-Process netsh -ArgumentList 'advfirewall firewall add rule name=PCKontrolPaneli8765 dir=in action=allow protocol=TCP localport=8765 profile=any' -Verb RunAs -Wait"
echo Islem tamamlandi. Telefon ayni Wi-Fi agindaysa artik baglanabilir.
pause
