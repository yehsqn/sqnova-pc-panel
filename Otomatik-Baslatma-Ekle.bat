@echo off
chcp 65001 >nul
cd /d "%~dp0"
call Start-Panel.bat --setup-only
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" install_autostart.py
pause
