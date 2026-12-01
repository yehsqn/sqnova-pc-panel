"""Generate native Windows .ico icon and Desktop / Start Menu / Startup app shortcuts."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from pathlib import Path

from PIL import Image

from install_autostart import install_autostart

BASE_DIR = Path(__file__).resolve().parent


def generate_app_icon(out_path: Path | None = None, src_path: Path | None = None) -> Path:
    """Convert static/icon-192.png into a multi-resolution Windows .ico file."""
    src = src_path or (BASE_DIR / "static" / "icon-192.png")
    dst = out_path or (BASE_DIR / "static" / "sqnova.ico")
    dst.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as img:
        rgba = img.convert("RGBA")
        sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        rgba.save(dst, format="ICO", sizes=sizes)
    return dst


def _ps_quote(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def _windows_special_dirs() -> tuple[Path, Path]:
    """Resolve real Desktop (handling OneDrive redirection) and Start Menu Programs dirs."""
    ps_script = (
        "@{desktop=[Environment]::GetFolderPath('Desktop');"
        "programs=[Environment]::GetFolderPath('Programs')} | ConvertTo-Json -Compress"
    )
    try:
        enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            data = json.loads(proc.stdout.strip())
            return Path(data["desktop"]), Path(data["programs"])
    except Exception:
        pass

    desktop = Path.home() / "Desktop"
    programs = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return desktop, programs


def create_windows_shortcut(
    lnk_path: Path,
    target: Path,
    arguments: str,
    workdir: Path,
    icon_path: Path,
    description: str,
) -> Path:
    """Create a Windows .lnk shortcut via WScript.Shell without console artifacts."""
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps_script = "\n".join(
        [
            "$ws = New-Object -ComObject WScript.Shell",
            f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk_path))})",
            f"$sc.TargetPath = {_ps_quote(str(target))}",
            f"$sc.Arguments = {_ps_quote(arguments)}",
            f"$sc.WorkingDirectory = {_ps_quote(str(workdir))}",
            f"$sc.IconLocation = {_ps_quote(str(icon_path) + ',0')}",
            f"$sc.Description = {_ps_quote(description)}",
            "$sc.Save()",
        ]
    )
    enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-EncodedCommand", enc],
        capture_output=True,
        text=True,
        timeout=8,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"Kısayol oluşturulamadı: {lnk_path}")
    return lnk_path


def install_desktop_and_start_menu() -> dict[str, Path]:
    """Generate icon and install Desktop, Start Menu, and Windows Startup entries."""
    icon_path = generate_app_icon()
    pythonw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = BASE_DIR / ".venv" / "Scripts" / "python.exe"

    tray_script = BASE_DIR / "tray_app.py"
    args = f'"{tray_script}" --open'
    desc = "sqnova PC Kontrol Paneli — Telefon & Uzaktan Yönetim Uygulaması"

    desktop_dir, programs_dir = _windows_special_dirs()
    desktop_lnk = create_windows_shortcut(
        desktop_dir / "sqnova PC Kontrol.lnk",
        pythonw,
        args,
        BASE_DIR,
        icon_path,
        desc,
    )
    start_lnk = create_windows_shortcut(
        programs_dir / "sqnova PC Kontrol.lnk",
        pythonw,
        args,
        BASE_DIR,
        icon_path,
        desc,
    )
    startup_vbs = install_autostart()
    return {
        "icon": icon_path,
        "desktop": desktop_lnk,
        "start_menu": start_lnk,
        "startup": startup_vbs,
    }


def main() -> None:
    res = install_desktop_and_start_menu()
    print("[+] Uygulama ikonu:", res["icon"])
    print("[+] Masaüstü kısayolu:", res["desktop"])
    print("[+] Başlat Menüsü uygulaması:", res["start_menu"])
    print("[+] Windows otomatik başlatma:", res["startup"])


if __name__ == "__main__":
    main()
