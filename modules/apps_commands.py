"""Quick app launcher, URL opener, and optional shell runner."""

from __future__ import annotations

import base64
import difflib
import glob
import json
import os
import re
import subprocess
import time
import urllib.parse
import webbrowser
from typing import Any

import psutil

from config import PanelConfig, _default_quick_apps, save_config
from modules.windows_mgr import control_window, list_open_windows

_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_APPS_CACHE: dict[str, Any] = {"ts": 0.0, "apps": []}


def _fold(text: str) -> str:
    return " ".join((text or "").replace("İ", "i").replace("I", "ı").lower().translate(_TR_FOLD).split())


def _clean_app_query(raw: str) -> str:
    folded = _fold(raw)
    folded = re.sub(r"['’](?:i|ı|u|ü|yi|yı|yu|yü|a|e|ya|ye|da|de|ta|te)\b", " ", folded)
    folded = re.sub(
        r"\b(?:uygulamasini|uygulamasi|uygulama|programini|programi|program|penceresini|penceresi|pencere)\b",
        " ",
        folded,
    )
    tokens = [t for t in re.split(r"[^a-z0-9.+_-]+", folded) if t]
    while len(tokens) > 1 and tokens[-1] in ("i", "u", "yi", "yu", "a", "e", "ya", "ye"):
        tokens.pop()
    return " ".join(tokens).strip()


def list_installed_apps(force: bool = False) -> list[dict[str, str]]:
    """Discover installed Windows StartApps and Start Menu shortcuts with a 5-min cache."""
    now = time.monotonic()
    cached = _APPS_CACHE.get("apps") or []
    if not force and cached and (now - float(_APPS_CACHE.get("ts", 0.0))) < 300.0:
        return list(cached)

    discovered: list[dict[str, str]] = []
    seen_names: set[str] = set()

    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
    )
    try:
        enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=4,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw_out = (proc.stdout or "").strip()
        if proc.returncode == 0 and raw_out:
            items = json.loads(raw_out)
            if isinstance(items, dict):
                items = [items]
            for it in items:
                name = str(it.get("Name") or "").strip()
                app_id = str(it.get("AppID") or "").strip()
                if not name or not app_id:
                    continue
                key = _fold(name)
                if key not in seen_names:
                    seen_names.add(key)
                    discovered.append({"name": name, "folded": key, "kind": "startapp", "target": app_id})
    except Exception:
        pass

    roots = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.path.expanduser("~"), "Desktop"),
    ]
    for root in roots:
        if not root or not os.path.exists(root):
            continue
        for lnk in glob.glob(os.path.join(root, "**", "*.lnk"), recursive=True):
            name = os.path.splitext(os.path.basename(lnk))[0].strip()
            key = _fold(name)
            if name and key and key not in seen_names:
                seen_names.add(key)
                discovered.append({"name": name, "folded": key, "kind": "lnk", "target": lnk})

    _APPS_CACHE["ts"] = now
    _APPS_CACHE["apps"] = discovered
    return list(discovered)


def _match_score(query: str, candidate: str) -> float:
    if not query or not candidate:
        return 0.0
    if query == candidate:
        return 1.0
    if candidate.startswith(query + " ") or candidate.startswith(query):
        return 0.94
    q_words = query.split()
    c_words = candidate.split()
    if all(any(cw == qw or cw.startswith(qw) for cw in c_words) for qw in q_words):
        return 0.9
    if query in candidate:
        return 0.85
    return difflib.SequenceMatcher(None, query, candidate).ratio()


def open_or_focus_app(query: str, cfg: PanelConfig) -> dict[str, Any]:
    """Focus a running matching window, or launch a quick/installed Windows app by name."""
    cleaned = _clean_app_query(query)
    if not cleaned:
        raise ValueError("Uygulama adı anlaşılamadı.")

    # 1. Focus an already-open window matching title or process name
    best_win: tuple[float, dict[str, Any]] | None = None
    for w in list_open_windows():
        proc_name = ""
        try:
            proc_name = os.path.splitext(psutil.Process(w["pid"]).name())[0]
        except Exception:
            pass
        score = max(_match_score(cleaned, _fold(w.get("title", ""))), _match_score(cleaned, _fold(proc_name)))
        if score >= 0.72 and (best_win is None or score > best_win[0]):
            best_win = (score, w)
    if best_win is not None:
        win = best_win[1]
        control_window(win["hwnd"], "focus")
        return {"launched": win["title"], "mode": "focused"}

    # 2. Match configured Quick Apps
    best_quick: tuple[float, dict[str, str]] | None = None
    for app in list(cfg.quick_apps) + list(_default_quick_apps()):
        score = max(_match_score(cleaned, _fold(app.get("name", ""))), _match_score(cleaned, _fold(app.get("id", ""))))
        if score >= 0.74 and (best_quick is None or score > best_quick[0]):
            best_quick = (score, app)
    if best_quick is not None:
        res = launch_quick_app(cfg, best_quick[1]["id"])
        return {**res, "mode": "quick_app"}

    # 3. Match installed Windows StartApps or Start Menu shortcuts
    installed = list_installed_apps()
    best_inst: tuple[float, dict[str, str]] | None = None
    for entry in installed:
        score = _match_score(cleaned, entry["folded"])
        if score >= 0.68 and (best_inst is None or score > best_inst[0]):
            best_inst = (score, entry)
    if best_inst is not None:
        chosen = best_inst[1]
        if chosen["kind"] == "startapp":
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{chosen['target']}"],
                shell=False,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        else:
            os.startfile(chosen["target"])
        return {"launched": chosen["name"], "mode": chosen["kind"], "command": chosen["target"]}

    raise KeyError(f"Uygulama bulunamadı: {query.strip()}")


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


_NOISE_APP_WORDS = (
    "uninstall", "kaldır", "readme", "benioku", "help", "yardım", "manual",
    "website", "web sitesi", "license", "lisans", "updater", "güncelle",
    "setup", "install", "kurulum", "diagnostic", "tanılama", "crash",
    "documentation", "release notes", "command prompt", "node.js command",
)


def get_phone_app_hub(cfg: PanelConfig, refresh: bool = False) -> dict[str, Any]:
    """Return open PC windows (as mobile multitasking cards) and installed PC apps (as mobile app launcher grid)."""
    running = list_open_windows()
    launcher: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _find_running_hwnd(label: str) -> int:
        fl = _fold(label)
        if not fl:
            return 0
        for w in running:
            if _match_score(fl, _fold(w.get("app_name", ""))) >= 0.78 or _match_score(fl, _fold(w.get("title", ""))) >= 0.8:
                return int(w["hwnd"])
        return 0

    for q in cfg.quick_apps:
        nm = str(q.get("name") or "").strip()
        fk = _fold(nm)
        if not nm or fk in seen:
            continue
        seen.add(fk)
        launcher.append(
            {
                "name": nm,
                "kind": "quick",
                "target": str(q.get("id") or ""),
                "pinned": True,
                "running_hwnd": _find_running_hwnd(nm),
            }
        )

    for inst in list_installed_apps(force=refresh):
        nm = str(inst.get("name") or "").strip()
        fk = str(inst.get("folded") or _fold(nm))
        if not nm or len(nm) < 2 or fk in seen:
            continue
        if any(bad in fk for bad in _NOISE_APP_WORDS):
            continue
        seen.add(fk)
        launcher.append(
            {
                "name": nm,
                "kind": inst["kind"],
                "target": inst["target"],
                "pinned": False,
                "running_hwnd": _find_running_hwnd(nm),
            }
        )
        if len(launcher) >= 60:
            break

    return {"running": running, "apps": launcher}


def launch_phone_app(
    cfg: PanelConfig,
    kind: str,
    target: str,
    name: str = "",
    hwnd: int = 0,
) -> dict[str, Any]:
    """Focus existing PC window or launch installed PC app and detect its foreground HWND for Phone App Mode."""
    if hwnd > 0:
        try:
            control_window(int(hwnd), "focus")
            wins = list_open_windows()
            matched = next((w for w in wins if int(w["hwnd"]) == int(hwnd)), None)
            return {
                "ok": True,
                "hwnd": int(hwnd),
                "title": matched["title"] if matched else (name or "Uygulama"),
                "app_name": matched.get("app_name", name) if matched else name,
            }
        except Exception:
            pass

    before_hwnds = {int(w["hwnd"]) for w in list_open_windows()}

    if kind == "quick":
        launch_quick_app(cfg, target)
    elif kind == "startapp":
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{target}"],
            shell=False,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    elif kind == "lnk" and os.path.exists(target):
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        open_or_focus_app(name or target, cfg)

    folded_name = _fold(name or target)
    found_win: dict[str, Any] | None = None
    for _ in range(14):
        time.sleep(0.15)
        wins = list_open_windows()
        # Prefer brand-new window first
        for w in wins:
            if int(w["hwnd"]) not in before_hwnds:
                found_win = w
                break
        if found_win:
            break
        # Or window matching launched app name
        if folded_name:
            for w in wins:
                if _match_score(folded_name, _fold(w.get("app_name", ""))) >= 0.76 or _match_score(folded_name, _fold(w.get("title", ""))) >= 0.76:
                    found_win = w
                    break
            if found_win:
                break

    if found_win is not None:
        try:
            control_window(int(found_win["hwnd"]), "focus")
        except Exception:
            pass
        return {
            "ok": True,
            "hwnd": int(found_win["hwnd"]),
            "title": found_win.get("title") or name,
            "app_name": found_win.get("app_name") or name,
        }

    return {"ok": True, "hwnd": 0, "title": name or target, "app_name": name or target}
