@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys, fastapi, uvicorn, qrcode, mss, pycaw, sounddevice, numpy" >nul 2>&1
    if not errorlevel 1 goto :run_panel
    echo [!] Sanal ortam baska bir bilgisayardan tasindigi veya eksik oldugu icin yenileniyor...
)

if exist ".venv" (
    rmdir /s /q ".venv" >nul 2>&1
)

echo [*] Bu bilgisayardaki Python 3 araniyor...
set "PY_EXE="
set "PY_ARG="

py -3 -c "import venv" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARG=-3"
    goto :found_py
)

python -c "import sys, venv; assert 'WindowsApps' not in sys.executable" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=python"
    goto :found_py
)

for /d %%D in ("%LocalAppData%\Programs\Python\Python3*") do call :try_py "%%~D\python.exe"
if defined PY_EXE goto :found_py

for /d %%D in ("%ProgramFiles%\Python3*") do call :try_py "%%~D\python.exe"
if defined PY_EXE goto :found_py

for /d %%D in ("%LocalAppData%\Python\pythoncore-*") do call :try_py "%%~D\python.exe"
if defined PY_EXE goto :found_py

where winget >nul 2>&1
if not errorlevel 1 (
    echo [*] Python 3 bulunamadi. Winget ile Python 3.12 kuruluyor...
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    for /d %%D in ("%LocalAppData%\Programs\Python\Python3*") do call :try_py "%%~D\python.exe"
    if defined PY_EXE goto :found_py
    for /d %%D in ("%ProgramFiles%\Python3*") do call :try_py "%%~D\python.exe"
    if defined PY_EXE goto :found_py
)

echo [HATA] Bu bilgisayarda Python 3 bulunamadi!
echo Lutfen https://www.python.org/downloads/ adresinden Python 3.12 kurun ("Add Python to PATH" kutusunu isaretleyin) ve tekrar deneyin.
pause
exit /b 1

:try_py
if defined PY_EXE goto :eof
if not exist "%~1" goto :eof
"%~1" -c "import venv" >nul 2>&1
if not errorlevel 1 set "PY_EXE=%~1"
goto :eof

:found_py
echo [*] Bulunan Python: "%PY_EXE%" %PY_ARG%
echo [*] Sanal ortam ve kutuphaneler kuruluyor (ilk seferde 1-2 dk surebilir)...
"%PY_EXE%" %PY_ARG% -m venv ".venv"
if errorlevel 1 (
    echo [HATA] Sanal ortam olusturulamadi.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\pip.exe" install -r requirements.txt
if errorlevel 1 (
    echo [HATA] Kutuphaneler yuklenemedi. Internet baglantinizi kontrol edin.
    pause
    exit /b 1
)

:run_panel
if /i "%~1"=="--setup-only" exit /b 0
if /i "%~1"=="--console" (
    ".venv\Scripts\python.exe" start_panel.py
    pause
    exit /b 0
)
if exist ".venv\Scripts\pythonw.exe" (
    start "sqnova PC Kontrol" ".venv\Scripts\pythonw.exe" start_panel.py
) else (
    start "sqnova PC Kontrol" /min ".venv\Scripts\python.exe" start_panel.py
)
echo [*] sqnova PC Kontrol Paneli arka planda baslatildi!
echo [*] QR sayfasi aciliyor (http://127.0.0.1:8765/qr)...
timeout /t 2 /nobreak >nul
exit /b 0
