"""System telemetry and process management module."""

from __future__ import annotations

from pathlib import Path
import os
import platform
import socket
import subprocess
import time
from typing import Any
import winreg

import psutil

_GPU_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_PING_CACHE: dict[str, dict[str, Any]] = {}

PROTECTED_PROCESS_NAMES = {
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "winlogon.exe",
    "dwm.exe",
}


def get_network_addresses() -> list[dict[str, str]]:
    """Return active non-loopback IPv4 addresses and MACs (Wi-Fi, Ethernet, Tailscale, etc.)."""
    addresses: list[dict[str, str]] = []
    stats = psutil.net_if_stats()
    all_addrs = psutil.net_if_addrs()

    mac_by_iface: dict[str, str] = {}
    for iface, addrs in all_addrs.items():
        for addr in addrs:
            if addr.family == psutil.AF_LINK and addr.address and addr.address != "00-00-00-00-00-00":
                mac_by_iface[iface] = addr.address.replace("-", ":").upper()
                break

    for iface, addrs in all_addrs.items():
        if iface in stats and not stats[iface].isup:
            continue
        for addr in addrs:
            if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                if addr.address.startswith("169.254."):
                    continue
                addresses.append(
                    {
                        "interface": iface,
                        "ip": addr.address,
                        "mac": mac_by_iface.get(iface, ""),
                    }
                )
    return addresses


VIRTUAL_ADAPTER_KEYWORDS = (
    "vethernet",
    "virtual",
    "vmware",
    "vbox",
    "wsl",
    "docker",
    "hyper-v",
    "loopback",
    "bluetooth",
    "radmin",
    "hamachi",
    "zerotier",
    "tailscale",
)


def get_default_route_ip() -> str | None:
    """Detect the OS's primary outbound LAN IP without sending packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith(("127.", "169.254.")):
                return ip
    except OSError:
        pass
    return None


def pick_primary_ip(addresses: list[dict[str, str]], default_route_ip: str | None = None) -> str:
    """Choose the best reachable LAN IP while ignoring virtual/tunnel adapters."""
    if default_route_ip:
        for item in addresses:
            iface = item["interface"].lower()
            if item["ip"] == default_route_ip and not any(k in iface for k in VIRTUAL_ADAPTER_KEYWORDS):
                return default_route_ip

    if not addresses:
        return default_route_ip or "127.0.0.1"

    for item in addresses:
        ip = item["ip"]
        iface = item["interface"].lower()
        if any(k in iface for k in VIRTUAL_ADAPTER_KEYWORDS) or ip.startswith("192.168.56."):
            continue
        if ("wi-fi" in iface or "wifi" in iface or "wlan" in iface or "kablosuz" in iface or "ethernet" in iface or "yerel" in iface) and ip.startswith(("192.168.", "10.", "172.")):
            return ip

    for item in addresses:
        iface = item["interface"].lower()
        if not any(k in iface for k in VIRTUAL_ADAPTER_KEYWORDS):
            return item["ip"]

    return addresses[0]["ip"]


def get_wol_info() -> dict[str, Any]:
    """Return MAC addresses and Windows Fast Startup status for Wake-on-LAN setup."""
    fast_startup_enabled: bool | None = None
    try:
        key_path = r"SYSTEM\CurrentControlSet\Control\Session Manager\Power"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            val, _ = winreg.QueryValueEx(key, "HiberbootEnabled")
            fast_startup_enabled = bool(val)
    except OSError:
        fast_startup_enabled = None

    adapters = [a for a in get_network_addresses() if a.get("mac")]
    return {
        "hostname": socket.gethostname(),
        "adapters": adapters,
        "fast_startup_enabled": fast_startup_enabled,
    }


def _parse_nvidia_float(raw: str) -> float | None:
    txt = (raw or "").strip()
    if not txt or "n/a" in txt.lower() or "not supported" in txt.lower():
        return None
    try:
        return round(float(txt), 1)
    except ValueError:
        return None


def get_gpu_stats() -> dict[str, Any]:
    """Query NVIDIA GPU usage, VRAM, temperature, power, fan, and clock via nvidia-smi."""
    now = time.monotonic()
    cached = _GPU_CACHE.get("data")
    if cached is not None and (now - float(_GPU_CACHE.get("ts", 0.0))) < 2.0:
        return dict(cached)

    fallback = {
        "available": False,
        "name": "",
        "util_percent": 0.0,
        "mem_used_mb": 0,
        "mem_total_mb": 0,
        "temp_c": 0,
        "power_w": None,
        "fan_percent": None,
        "clock_mhz": None,
    }
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,fan.speed,clocks.gr",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 5:
                pw = _parse_nvidia_float(parts[5]) if len(parts) > 5 else None
                fan = _parse_nvidia_float(parts[6]) if len(parts) > 6 else None
                clk = _parse_nvidia_float(parts[7]) if len(parts) > 7 else None
                result = {
                    "available": True,
                    "name": parts[0],
                    "util_percent": round(float(parts[1]), 1),
                    "mem_used_mb": int(float(parts[2])),
                    "mem_total_mb": int(float(parts[3])),
                    "temp_c": int(float(parts[4])),
                    "power_w": pw,
                    "fan_percent": int(round(fan)) if fan is not None else None,
                    "clock_mhz": int(round(clk)) if clk is not None else None,
                }
                _GPU_CACHE["ts"] = now
                _GPU_CACHE["data"] = result
                return dict(result)
    except Exception:
        pass

    _GPU_CACHE["ts"] = now
    _GPU_CACHE["data"] = fallback
    return dict(fallback)


def get_ping_ms(host: str = "1.1.1.1") -> dict[str, Any]:
    """Measure fast TCP latency to host (port 443/53) with 10s TTL cache."""
    target = (host or "1.1.1.1").strip()[:64] or "1.1.1.1"
    now = time.monotonic()
    cached = _PING_CACHE.get(target)
    if cached and (now - float(cached.get("ts", 0.0))) < 10.0:
        return dict(cached["data"])

    ms: float | None = None
    for port in (443, 53):
        t0 = time.perf_counter()
        try:
            with socket.create_connection((target, port), timeout=0.8):
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                break
        except OSError:
            continue

    data = {"host": target, "ms": ms, "ok": ms is not None}
    _PING_CACHE[target] = {"ts": now, "data": data}
    return dict(data)


def get_system_snapshot(ping_host: str = "1.1.1.1") -> dict[str, Any]:
    """Collect CPU, RAM, GPU, Ping, disk, battery, network, and uptime metrics."""
    cpu_percent = psutil.cpu_percent(interval=0.1)
    cpu_per_core = psutil.cpu_percent(interval=0.0, percpu=True)
    mem = psutil.virtual_memory()
    boot_time = psutil.boot_time()
    uptime_seconds = max(0, int(time.time() - boot_time))

    disks: list[dict[str, Any]] = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts.lower() or not part.fstype:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
            disks.append(
                {
                    "device": part.device,
                    "mountpoint": part.mountpoint,
                    "total_gb": round(usage.total / (1024**3), 1),
                    "used_gb": round(usage.used / (1024**3), 1),
                    "free_gb": round(usage.free / (1024**3), 1),
                    "percent": round(usage.percent, 1),
                }
            )
        except (PermissionError, OSError):
            continue

    battery_info: dict[str, Any] | None = None
    try:
        batt = psutil.sensors_battery()
        if batt is not None:
            battery_info = {
                "percent": round(batt.percent, 1),
                "plugged": bool(batt.power_plugged),
                "secs_left": None if batt.secsleft in (psutil.POWER_TIME_UNKNOWN, psutil.POWER_TIME_UNLIMITED) else int(batt.secsleft),
            }
    except Exception:
        battery_info = None

    net = psutil.net_io_counters()
    return {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "uptime_seconds": uptime_seconds,
        "cpu": {
            "percent": round(cpu_percent, 1),
            "cores": psutil.cpu_count(logical=True) or 1,
            "per_core": [round(c, 1) for c in cpu_per_core],
        },
        "memory": {
            "total_gb": round(mem.total / (1024**3), 2),
            "used_gb": round(mem.used / (1024**3), 2),
            "available_gb": round(mem.available / (1024**3), 2),
            "percent": round(mem.percent, 1),
        },
        "gpu": get_gpu_stats(),
        "ping": get_ping_ms(ping_host),
        "disks": disks,
        "battery": battery_info,
        "network": {
            "bytes_sent": net.bytes_sent,
            "bytes_recv": net.bytes_recv,
        },
        "addresses": get_network_addresses(),
    }


def list_processes(query: str = "", limit: int = 50) -> list[dict[str, Any]]:
    """Return top running processes sorted by memory/CPU usage."""
    q = query.strip().lower()
    items: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "status"]):
        try:
            info = proc.info
            name = info.get("name") or ""
            if q and q not in name.lower() and q != str(info.get("pid")):
                continue
            mem_info = info.get("memory_info")
            mem_mb = round(mem_info.rss / (1024**2), 1) if mem_info else 0.0
            items.append(
                {
                    "pid": info["pid"],
                    "name": name,
                    "cpu": round(info.get("cpu_percent") or 0.0, 1),
                    "memory_mb": mem_mb,
                    "protected": name.lower() in PROTECTED_PROCESS_NAMES or info["pid"] == os.getpid(),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    items.sort(key=lambda x: (x["memory_mb"], x["cpu"]), reverse=True)
    return items[: max(1, min(limit, 200))]


def terminate_process(pid: int) -> dict[str, Any]:
    """Terminate a non-protected user process by PID."""
    if pid <= 4 or pid == os.getpid():
        raise PermissionError("Sistem veya panelin kendi işlemi sonlandırılamaz.")

    proc = psutil.Process(pid)
    name = proc.name()
    if name.lower() in PROTECTED_PROCESS_NAMES:
        raise PermissionError(f"Kritik sistem işlemi sonlandırılamaz: {name}")

    proc.terminate()
    try:
        proc.wait(timeout=3)
    except psutil.TimeoutExpired:
        proc.kill()
    return {"pid": pid, "name": name, "terminated": True}


_FRIENDLY_EXE_MAP = {
    "code.exe": "Visual Studio Code",
    "brave.exe": "Brave",
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "firefox.exe": "Firefox",
    "claude.exe": "Claude",
    "antigravity.exe": "Antigravity",
    "cursor.exe": "Cursor",
    "discord.exe": "Discord",
    "spotify.exe": "Spotify",
    "node.exe": "Node.js",
    "python.exe": "Python",
    "pythonw.exe": "Python",
    "windowsterminal.exe": "Terminal",
    "obs64.exe": "OBS Studio",
    "docker desktop.exe": "Docker Desktop",
    "steam.exe": "Steam",
}


def list_grouped_processes(limit: int = 12) -> list[dict[str, Any]]:
    """Aggregate processes by application name (like PhoneBox Top CPU / Procs sheet)."""
    groups: dict[str, dict[str, Any]] = {}
    cores = max(1, psutil.cpu_count(logical=True) or 1)
    for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
        try:
            info = proc.info
            raw_name = (info.get("name") or "").strip()
            if not raw_name or raw_name.lower() in ("system idle process", "system", "registry"):
                continue
            low = raw_name.lower()
            friendly = _FRIENDLY_EXE_MAP.get(low) or (raw_name[:-4] if low.endswith(".exe") else raw_name)
            mem_info = info.get("memory_info")
            mem_mb = round(mem_info.rss / (1024**2), 1) if mem_info else 0.0
            cpu_pct = round((info.get("cpu_percent") or 0.0) / cores, 1)
            protected = low in PROTECTED_PROCESS_NAMES or info["pid"] == os.getpid()

            grp = groups.get(low)
            pid_entry = {"pid": info["pid"], "name": raw_name, "cpu": cpu_pct, "memory_mb": mem_mb, "protected": protected}
            if grp is None:
                groups[low] = {
                    "exe": low,
                    "name": friendly,
                    "count": 1,
                    "cpu": cpu_pct,
                    "memory_mb": mem_mb,
                    "protected": protected,
                    "pids": [pid_entry],
                }
            else:
                grp["count"] += 1
                grp["cpu"] = round(grp["cpu"] + cpu_pct, 1)
                grp["memory_mb"] = round(grp["memory_mb"] + mem_mb, 1)
                grp["protected"] = grp["protected"] and protected
                grp["pids"].append(pid_entry)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    result = list(groups.values())
    for grp in result:
        grp["pids"].sort(key=lambda x: (x["memory_mb"], x["cpu"]), reverse=True)
    result.sort(key=lambda g: (g["memory_mb"] + g["cpu"] * 12), reverse=True)
    return result[: max(1, min(limit, 40))]


def terminate_process_group(pids: list[int]) -> dict[str, Any]:
    """Safely terminate multiple non-protected PIDs belonging to a process group."""
    terminated: list[int] = []
    skipped: list[int] = []
    for raw_pid in pids[:40]:
        pid = int(raw_pid)
        try:
            terminate_process(pid)
            terminated.append(pid)
        except Exception:
            skipped.append(pid)
    return {"terminated": terminated, "skipped": skipped}


def list_local_ai_sessions() -> list[dict[str, Any]]:
    """Detect active AI coding apps and recent Claude / Antigravity workspace sessions."""
    sessions: list[dict[str, Any]] = []
    now = time.time()

    ai_proc_map = {
        "claude.exe": ("Claude", "claude"),
        "antigravity.exe": ("Antigravity", "antigravity"),
        "cursor.exe": ("Cursor", "cursor"),
        "codex.exe": ("Codex", "codex"),
    }
    seen_tools: set[str] = set()
    for proc in psutil.process_iter(["pid", "name", "create_time", "cpu_percent"]):
        try:
            info = proc.info
            low = (info.get("name") or "").lower()
            if low in ai_proc_map and low not in seen_tools:
                seen_tools.add(low)
                tool_label, app_key = ai_proc_map[low]
                elapsed_min = max(1, int((now - float(info.get("create_time") or now)) / 60))
                active = (info.get("cpu_percent") or 0.0) > 1.5
                sessions.append(
                    {
                        "id": f"proc-{app_key}",
                        "tool": tool_label,
                        "app": app_key,
                        "name": f"{tool_label} Masaüstü",
                        "status": "working" if active else "idle",
                        "elapsed_min": elapsed_min,
                        "pid": info["pid"],
                    }
                )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    # Recent Claude Code project folders (~/.claude/projects) modified within 24h
    claude_dir = Path.home() / ".claude" / "projects"
    if claude_dir.exists():
        try:
            dirs = sorted(
                (p for p in claude_dir.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:4]
            for d in dirs:
                age_min = max(0, int((now - d.stat().st_mtime) / 60))
                if age_min <= 1440:
                    proj_name = d.name.replace("--", "/").split("-")[-1] or d.name
                    sessions.append(
                        {
                            "id": f"claude-{d.name[:24]}",
                            "tool": "Claude Code",
                            "app": "claude",
                            "name": proj_name[:28],
                            "status": "working" if age_min <= 3 else "idle",
                            "elapsed_min": age_min,
                            "pid": None,
                        }
                    )
        except Exception:
            pass

    # Recent Antigravity brain conversations (~/.gemini/antigravity/brain) modified within 24h
    agy_dir = Path.home() / ".gemini" / "antigravity" / "brain"
    if agy_dir.exists():
        try:
            dirs = sorted(
                (p for p in agy_dir.iterdir() if p.is_dir() and not p.name.startswith(".")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:4]
            for d in dirs:
                age_min = max(0, int((now - d.stat().st_mtime) / 60))
                if age_min <= 1440:
                    sessions.append(
                        {
                            "id": f"agy-{d.name[:12]}",
                            "tool": "Antigravity",
                            "app": "antigravity",
                            "name": f"Oturum {d.name[:8]}",
                            "status": "working" if age_min <= 2 else "idle",
                            "elapsed_min": age_min,
                            "pid": None,
                        }
                    )
        except Exception:
            pass

    return sessions[:10]
