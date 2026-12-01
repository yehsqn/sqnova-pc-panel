"""Quick app launcher, URL opener, and optional shell runner."""

from __future__ import annotations

import os
import re
import subprocess
import urllib.parse
import webbrowser
from typing import Any

from config import PanelConfig, _default_quick_apps, save_config


def launch_quick_app(cfg: PanelConfig, app_id: str) -> dict[str, Any]:
    """Launch a configured quick app or URL on the Windows desktop."""
    app = next((item for item in cfg.quick_apps if item.get("id") == app_id), None)
    if not app:
        app = next((item for item in _default_quick_apps() if item.get("id") == app_id), None)
    if not app:
        raise KeyError(f"Uygulama bulunamadı: {app_id}")

    cmd = app["command"].strip()
    if cmd.startswith(("http://", "https://")):
        webbrowser.open(cmd)
    else:
        try:
            subprocess.Popen(
                [cmd],
                shell=False,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        except FileNotFoundError:
            if cmd.lower() == "wt.exe":
                subprocess.Popen(
                    ["cmd.exe"],
                    shell=False,
                    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
            else:
                raise
    return {"launched": app["name"], "command": cmd}


def open_url_on_pc(url: str) -> dict[str, str]:
    """Open an HTTP/HTTPS URL in the PC's default browser."""
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("Yalnızca http:// veya https:// adresleri açılabilir.")
    webbrowser.open(cleaned)
    return {"opened": cleaned}


def search_youtube_on_pc(query: str) -> dict[str, str]:
    """Open a YouTube search query in the PC's default browser."""
    cleaned = query.strip()
    if not cleaned:
        raise ValueError("Arama metni boş olamaz.")
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(cleaned)}"
    webbrowser.open(url)
    return {"query": cleaned, "opened": url}


def run_shell_command(cfg: PanelConfig, command: str) -> dict[str, Any]:
    """Run a PowerShell command only when explicitly enabled in panel_config.json."""
    if not cfg.allow_shell:
        raise PermissionError(
            "Uzaktan terminal güvenlik nedeniyle kapalı. Açmak için panel_config.json içinde 'allow_shell': true yapın."
        )

    cleaned = command.strip()
    if not cleaned:
        raise ValueError("Boş komut çalıştırılamaz.")

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", cleaned],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=os.path.expanduser("~"),
    )
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-2000:],
    }


def add_quick_app(cfg: PanelConfig, name: str, command: str) -> dict[str, str]:
    """Add a custom quick-launch app or URL and persist to config."""
    clean_name = name.strip()
    clean_cmd = command.strip()
    if not clean_name or not clean_cmd:
        raise ValueError("Uygulama adı ve komut/bağlantı boş olamaz.")

    slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "app"
    existing_ids = {item.get("id") for item in cfg.quick_apps}
    app_id = slug
    counter = 2
    while app_id in existing_ids:
        app_id = f"{slug}-{counter}"
        counter += 1

    entry = {"id": app_id, "name": clean_name, "icon": "zap", "command": clean_cmd}
    cfg.quick_apps.append(entry)
    if not os.environ.get("PANEL_SKIP_SAVE"):
        save_config(cfg)
    return entry


def remove_quick_app(cfg: PanelConfig, app_id: str) -> dict[str, str]:
    """Remove a quick-launch entry by ID and persist to config."""
    before = len(cfg.quick_apps)
    cfg.quick_apps = [item for item in cfg.quick_apps if item.get("id") != app_id]
    if len(cfg.quick_apps) == before:
        raise KeyError(f"Uygulama bulunamadı: {app_id}")
    if not os.environ.get("PANEL_SKIP_SAVE"):
        save_config(cfg)
    return {"removed": app_id}
