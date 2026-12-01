"""Native Windows System Tray application and chromeless desktop launcher for sqnova PC Kontrol."""

from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
import pyperclip
import pystray

from config import PanelConfig, load_config
from install_autostart import install_autostart, is_autostart_enabled, remove_autostart
from modules.remote_tunnel import stop_orphaned_tunnels

BASE_DIR = Path(__file__).resolve().parent
_MUTEX_NAME = "Local\\SqnovaPCKontrolTrayMutex"
_ERROR_ALREADY_EXISTS = 183


def _ensure_pythonw_streams() -> None:
    """Ensure stdout/stderr exist under pythonw.exe so prints never raise."""
    log_path = BASE_DIR / "panel.log"
    if sys.stdout is None:
        sys.stdout = open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
    if sys.stderr is None:
        sys.stderr = sys.stdout


def _best_share_url(cfg: PanelConfig) -> str:
    """Return the preferred connection URL (Render permanent URL or local QR URL)."""
    relay = (cfg.relay_url or "").strip().rstrip("/")
    if relay:
        return relay
    pub = (cfg.public_url or "").strip().rstrip("/")
    if pub:
        return pub
    return f"http://127.0.0.1:{cfg.port}/qr"


def build_tray_icon_image(icon_path: Path | None = None) -> Image.Image:
    """Load the sqnova icon at 64x64 RGBA for the Windows notification area."""
    candidate = icon_path or (BASE_DIR / "static" / "icon-192.png")
    if candidate.exists():
        try:
            with Image.open(candidate) as im:
                return im.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        except Exception:
            pass

    fallback = Image.new("RGBA", (64, 64), (15, 23, 42, 255))
    draw = ImageDraw.Draw(fallback)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(56, 189, 248, 255))
    draw.rectangle((18, 20, 46, 44), fill=(6, 10, 20, 255))
    return fallback


def _find_chromium_app_browser() -> str | None:
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        os.path.expandvars(r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ]
    for cand in candidates:
        if cand and os.path.exists(cand):
            return cand
    return None


def open_app_window(url: str) -> None:
    """Open URL inside a clean chromeless Edge/Chrome/Brave app window (no terminal/tabs)."""
    browser = _find_chromium_app_browser()
    if browser:
        try:
            subprocess.Popen(
                [browser, f"--app={url}", "--window-size=480,780"],
                cwd=str(BASE_DIR),
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def _acquire_single_instance_mutex() -> tuple[Any | None, bool]:
    """Acquire a per-user Windows named mutex; returns (handle, already_running)."""
    if sys.platform != "win32":
        return None, False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    already = kernel32.GetLastError() == _ERROR_ALREADY_EXISTS
    if already and handle:
        kernel32.CloseHandle(handle)
        return None, True
    return handle, False


def _wait_for_health(port: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/api/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


class BackendSupervisor:
    """Manages the hidden start_panel.py FastAPI + Relay process with auto-restart."""

    def __init__(self, port: int) -> None:
        self._port = int(port)
        self._stop_ev = threading.Event()
        self._restart_ev = threading.Event()
        self._proc_lock = threading.Lock()
        self._proc: subprocess.Popen[Any] | None = None
        self._thread: threading.Thread | None = None

    def _python_exe(self) -> str:
        pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
        if pyw.exists():
            return str(pyw)
        py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
        if py.exists():
            return str(py)
        return sys.executable

    def _kill_child(self) -> None:
        with self._proc_lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            stop_orphaned_tunnels(self._port)
        except Exception:
            pass

    def _run(self) -> None:
        env = dict(os.environ)
        env["PANEL_NO_BROWSER"] = "1"
        env["PYTHONUTF8"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        while not self._stop_ev.is_set():
            self._restart_ev.clear()
            proc = subprocess.Popen(
                [self._python_exe(), str(BASE_DIR / "start_panel.py")],
                cwd=str(BASE_DIR),
                env=env,
                creationflags=flags,
            )
            with self._proc_lock:
                self._proc = proc

            while proc.poll() is None:
                if self._stop_ev.is_set() or self._restart_ev.is_set():
                    break
                time.sleep(0.35)

            self._kill_child()
            if self._stop_ev.is_set():
                break
            if self._restart_ev.is_set():
                continue
            self._stop_ev.wait(timeout=2.5)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, name="BackendSupervisor", daemon=True)
        self._thread.start()

    def restart(self) -> None:
        self._restart_ev.set()

    def stop(self) -> None:
        self._stop_ev.set()
        self._kill_child()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)


def main() -> None:
    _ensure_pythonw_streams()
    parser = argparse.ArgumentParser(description="sqnova PC Kontrol Sistem Tepsisi Uygulaması")
    parser.add_argument("--open", action="store_true", help="Başlarken uygulama penceresini aç")
    args, _ = parser.parse_known_args()

    cfg = load_config()
    mutex_handle, already_running = _acquire_single_instance_mutex()
    qr_url = f"http://127.0.0.1:{cfg.port}/qr"

    if already_running:
        open_app_window(qr_url)
        return

    supervisor = BackendSupervisor(cfg.port)
    supervisor.start()

    def _current_cfg() -> PanelConfig:
        try:
            return load_config()
        except Exception:
            return cfg

    def on_open_qr(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        open_app_window(f"http://127.0.0.1:{_current_cfg().port}/qr")

    def on_open_render(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        url = _best_share_url(_current_cfg())
        open_app_window(url)

    def on_copy_url(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        url = _best_share_url(_current_cfg())
        try:
            pyperclip.copy(url)
            icon.notify(f"Bağlantı kopyalandı: {url}", "sqnova PC Kontrol")
        except Exception:
            pass

    def on_restart(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        supervisor.restart()
        try:
            icon.notify("Panel arka planda yeniden başlatılıyor...", "sqnova PC Kontrol")
        except Exception:
            pass

    def on_toggle_autostart(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        try:
            if is_autostart_enabled():
                remove_autostart()
                icon.notify("Windows açılışında başlatma kapatıldı.", "sqnova PC Kontrol")
            else:
                install_autostart()
                icon.notify("Windows açılışında otomatik başlatma açıldı.", "sqnova PC Kontrol")
            icon.update_menu()
        except Exception as exc:
            try:
                icon.notify(f"Hata: {exc}", "sqnova PC Kontrol")
            except Exception:
                pass

    def on_open_log(_icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        log_file = BASE_DIR / "panel.log"
        if log_file.exists():
            os.startfile(str(log_file))

    def on_exit(icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        supervisor.stop()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(lambda _it: f"● sqnova PC Kontrol • PIN: {_current_cfg().port and _current_cfg().pin}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("📱 Bağlantı & QR Penceresini Aç", on_open_qr, default=True),
        pystray.MenuItem(
            "🌐 Kalıcı Render Adresini Aç",
            on_open_render,
            visible=lambda _it: bool((_current_cfg().relay_url or "").strip()),
        ),
        pystray.MenuItem("📋 Bağlantı Adresini Kopyala", on_copy_url),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("🔄 Paneli Yeniden Başlat", on_restart),
        pystray.MenuItem(
            "Windows Açılışında Otomatik Başlat",
            on_toggle_autostart,
            checked=lambda _it: is_autostart_enabled(),
        ),
        pystray.MenuItem("📄 Günlüğü Aç (panel.log)", on_open_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("❌ Çıkış", on_exit),
    )

    icon = pystray.Icon("sqnova-pc-panel", build_tray_icon_image(), "sqnova PC Kontrol Paneli", menu)

    def _on_ready(ic: pystray.Icon) -> None:
        ic.visible = True
        _wait_for_health(cfg.port, timeout=8.0)
        if args.open and os.environ.get("PANEL_NO_BROWSER") != "1":
            open_app_window(qr_url)
        else:
            try:
                ic.notify("Arka planda çalışıyor. Sağ tık menüsünden yönetebilirsiniz.", "sqnova PC Kontrol")
            except Exception:
                pass

    try:
        icon.run(setup=_on_ready)
    finally:
        supervisor.stop()
        if mutex_handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass


if __name__ == "__main__":
    main()
