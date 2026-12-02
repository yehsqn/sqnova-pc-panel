"""Launcher for the Phone PC Control Panel with QR pairing output."""

from __future__ import annotations

import atexit
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser

import psutil
import qrcode
import uvicorn

from app import create_app
from config import BASE_DIR, PanelConfig, effective_relay, load_config
from modules.remote_tunnel import RemoteTunnelManager, stop_orphaned_tunnels
from modules.system_monitor import (
    get_default_route_ip as _get_default_route_ip,
    get_network_addresses,
    pick_primary_ip as _pick_primary_ip,
)


def _stop_previous_instances() -> None:
    """Stop any older running start_panel.py processes so the new instance can bind cleanly."""
    current_pid = os.getpid()
    skip_pids = {current_pid, os.getppid()}
    try:
        for ancestor in psutil.Process(current_pid).parents():
            skip_pids.add(ancestor.pid)
    except Exception:
        pass

    targets: list[psutil.Process] = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = proc.info["pid"]
            if pid in skip_pids:
                continue
            name = (proc.info.get("name") or "").lower()
            if "python" not in name:
                continue
            cmdline = " ".join(proc.info.get("cmdline") or []).lower()
            if "start_panel.py" in cmdline:
                targets.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    for proc in targets:
        try:
            proc.terminate()
        except Exception:
            pass
    if targets:
        psutil.wait_procs(targets, timeout=3)
        for proc in targets:
            if proc.is_running():
                try:
                    proc.kill()
                except Exception:
                    pass


def _ensure_utf8_console() -> None:
    if sys.stdout is None or sys.stderr is None:
        log_fh = open(BASE_DIR / "panel.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh
        if sys.stderr is None:
            sys.stderr = log_fh

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _has_firewall_rule(port: int) -> bool:
    try:
        proc = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", "name=all"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return str(port) in proc.stdout
    except Exception:
        return True


def _print_qr_safely(pair_url: str) -> None:
    """Print QR code to terminal without crashing on legacy Windows codepages."""
    qr = qrcode.QRCode(border=1)
    qr.add_data(pair_url)
    qr.make(fit=True)

    try:
        encoding = (sys.stdout.encoding or "").lower()
        if "utf" in encoding:
            qr.print_ascii(invert=True)
            return
    except Exception:
        pass

    # Pure ASCII fallback works on cp1254, cp857, cp437, and every Windows cmd.exe
    for row in qr.get_matrix():
        print("  " + "".join("##" if cell else "  " for cell in row))


def _save_qr_png(pair_url: str) -> None:
    try:
        qr = qrcode.QRCode(box_size=8, border=2)
        qr.add_data(pair_url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img.save(BASE_DIR / "qr_kod.png")
    except Exception:
        pass


def _write_connection_artifacts(
    cfg: PanelConfig,
    addresses: list[dict[str, str]],
    base_url: str,
    pairing_code: str,
    remote_url: str | None,
) -> None:
    qr_target = f"{remote_url}/pair?code={pairing_code}" if remote_url else f"{base_url}/pair?code={pairing_code}"
    _save_qr_png(qr_target)

    remote_line = (
        f"Uzaktan Erisim (Farkli Internet): {remote_url}"
        if remote_url
        else (
            "Uzaktan Erisim (Farkli Internet): Hazirlaniyor (http://127.0.0.1:"
            f"{cfg.port}/qr sayfasindan canli takip edebilirsiniz)"
            if cfg.remote_access
            else "Uzaktan Erisim (Farkli Internet): Kapali"
        )
    )
    info_lines = [
        remote_line,
        f"Yerel Ana Adres (Ayni Wi-Fi): {base_url}",
        f"Yerel QR Sayfasi: http://127.0.0.1:{cfg.port}/qr",
        f"PIN Kodu: {cfg.pin}",
        *[f"{a['interface']}: http://{a['ip']}:{cfg.port} (MAC: {a.get('mac', '-')})" for a in addresses],
    ]
    try:
        (BASE_DIR / "baglanti_bilgisi.txt").write_text("\n".join(info_lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def main() -> None:
    _ensure_utf8_console()
    _stop_previous_instances()
    cfg = load_config()
    stop_orphaned_tunnels(cfg.port, BASE_DIR / "bin")

    addresses = get_network_addresses()
    primary_ip = _pick_primary_ip(addresses, _get_default_route_ip())
    base_url = f"http://{primary_ip}:{cfg.port}"

    pairing_holder: dict[str, str] = {"code": ""}

    def _on_tunnel_url(new_url: str | None) -> None:
        if pairing_holder["code"]:
            _write_connection_artifacts(cfg, addresses, base_url, pairing_holder["code"], new_url)
        if new_url:
            print(f"[TUNEL] Farkli internet adresi hazir: {new_url}")

    tunnel = RemoteTunnelManager(
        port=cfg.port,
        enabled=cfg.remote_access,
        bin_dir=BASE_DIR / "bin",
        cloudflared_token=cfg.cloudflared_token,
        fixed_public_url=cfg.public_url,
        on_url_change=_on_tunnel_url,
        relay_url=effective_relay(cfg)[0],
        relay_secret=effective_relay(cfg)[1],
    )
    app = create_app(cfg, tunnel_manager=tunnel)
    pairing_holder["code"] = app.state.pairing_code
    atexit.register(tunnel.stop)

    remote_url: str | None = None
    if cfg.remote_access and os.environ.get("PANEL_NO_TUNNEL") != "1":
        has_binary = tunnel.find_cloudflared() is not None
        tunnel.start()
        if has_binary:
            remote_url = tunnel.wait_for_url(timeout=6.0)
        else:
            print("[*] Ilk kurulum: cloudflared tunel araci arka planda indiriliyor...")
            remote_url = tunnel.wait_for_url(timeout=0.5)

    pair_url = f"{remote_url}/pair?code={app.state.pairing_code}" if remote_url else f"{base_url}/pair?code={app.state.pairing_code}"
    _write_connection_artifacts(cfg, addresses, base_url, app.state.pairing_code, remote_url)

    print("=" * 58)
    print("  sqnova PC KONTROL PANELI BASLATILDI")
    print("  Bu bir sqnova software urunudur.")
    print("=" * 58)
    print(f"  PIN Kodu        : {cfg.pin}")
    if remote_url:
        print(f"  Uzaktan Adres   : {remote_url}")
    elif cfg.remote_access:
        print("  Uzaktan Adres   : Hazirlaniyor (/qr sayfasinda otomatik gorunecek)")
    else:
        print("  Uzaktan Adres   : Kapali")
    print(f"  Yerel Adres     : {base_url}")
    print(f"  Yerel QR Sayfasi: http://127.0.0.1:{cfg.port}/qr")
    for addr in addresses:
        print(f"  - {addr['interface']:<18}: http://{addr['ip']}:{cfg.port}")
    if not _has_firewall_rule(cfg.port):
        print("-" * 58)
        print(f"  [!] Telefon ayni Wi-Fi'dan baglanamiyorsa Ag-Izni-Ver.bat dosyasini")
        print(f"      calistirarak TCP {cfg.port} portuna guvenlik duvari izni verin.")
    print("-" * 58)
    print("  Telefon kamerasi ile QR kodu okutup tek tikla baglan:")
    print()

    _print_qr_safely(pair_url)

    print()
    print("  QR dosyasi da kaydedildi: qr_kod.png")
    print("  Durdurmak icin Ctrl+C tuslarina basin.")
    print("=" * 58)

    if os.environ.get("PANEL_NO_BROWSER") != "1":
        def _open_qr() -> None:
            time.sleep(1.0)
            webbrowser.open(f"http://127.0.0.1:{cfg.port}/qr")

        threading.Thread(target=_open_qr, daemon=True).start()

    use_colors = hasattr(sys.stderr, "isatty") and sys.stderr.isatty()
    try:
        uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info", use_colors=use_colors)
    finally:
        tunnel.stop()


def _run_watchdog() -> None:
    """Keep start_panel.py alive in background by restarting if it exits unexpectedly."""
    _ensure_utf8_console()
    env = os.environ.copy()
    env["PANEL_NO_BROWSER"] = "1"
    script_path = str(Path(__file__).resolve())
    while True:
        proc = subprocess.Popen([sys.executable, script_path], env=env, cwd=str(BASE_DIR))
        code = proc.wait()
        if code == 0:
            break
        time.sleep(3)


if __name__ == "__main__":
    if "--watchdog" in sys.argv[1:]:
        _run_watchdog()
    else:
        main()
