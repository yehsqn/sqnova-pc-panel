"""Register or remove automatic Windows logon startup for the PC Control Panel."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
SHORTCUT_VBS = STARTUP_DIR / "PCKontrolPaneli.vbs"


def install_autostart() -> Path:
    """Create a silent Startup VBScript that launches the tray app on Windows logon."""
    pythonw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = BASE_DIR / ".venv" / "Scripts" / "python.exe"
    script = BASE_DIR / "tray_app.py"

    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    vbs_content = (
        'Set WshShell = CreateObject("WScript.Shell")\n'
        'Set WshEnv = WshShell.Environment("PROCESS")\n'
        'WshEnv("PANEL_NO_BROWSER") = "1"\n'
        f'WshShell.CurrentDirectory = "{BASE_DIR}"\n'
        f'WshShell.Run """{pythonw}"" ""{script}""", 0, False\n'
    )
    SHORTCUT_VBS.write_text(vbs_content, encoding="utf-16")
    return SHORTCUT_VBS


def is_autostart_enabled() -> bool:
    """Return True if the Windows logon Startup VBScript is currently installed."""
    return SHORTCUT_VBS.exists()


def remove_autostart() -> bool:
    """Remove the Startup VBScript if present."""
    if SHORTCUT_VBS.exists():
        SHORTCUT_VBS.unlink()
        return True
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="PC Kontrol Paneli otomatik başlatma yöneticisi")
    parser.add_argument("--remove", action="store_true", help="Otomatik başlatmayı kaldır")
    args = parser.parse_args()

    if args.remove:
        removed = remove_autostart()
        print("Otomatik başlatma kaldırıldı." if removed else "Otomatik başlatma zaten kurulu değil.")
    else:
        target = install_autostart()
        print(f"Otomatik başlatma eklendi: {target}")
        print("Bilgisayar her açıldığında panel arka planda otomatik başlayacaktır.")


if __name__ == "__main__":
    main()
