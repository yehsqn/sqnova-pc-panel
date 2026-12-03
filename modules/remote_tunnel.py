"""Cross-network remote access via Cloudflare Tunnel with automatic SSH failover."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx
import psutil

from config import BASE_DIR
from modules.relay_client import RelayBridgeClient

CLOUDFLARED_URL_AMD64 = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
)
CLOUDFLARED_URL_386 = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-386.exe"
)
TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
LHR_LIFE_RE = re.compile(r"https://[a-z0-9.-]+\.lhr\.life", re.IGNORECASE)
_MIN_BINARY_BYTES = 1_000_000
_BACKOFF_SECONDS = (3, 6, 12, 20, 30)
_CF_RATE_LIMIT_COOLDOWN = 600.0


def stop_orphaned_tunnels(port: int, bin_dir: Path | None = None) -> None:
    """Terminate any leftover cloudflared or localhost.run ssh processes targeting this port."""
    target_bin = str((bin_dir or (BASE_DIR / "bin")).resolve()).lower()
    port_tokens = (f"127.0.0.1:{port}", f"localhost:{port}")
    targets: list[psutil.Process] = []

    for proc in psutil.process_iter(["pid", "name", "cmdline", "exe"]):
        try:
            name = (proc.info.get("name") or "").lower()
            exe_path = (proc.info.get("exe") or "").lower()
            cmdline = " ".join(proc.info.get("cmdline") or []).lower()

            is_cf = "cloudflared" in name or "cloudflared" in exe_path
            is_ssh_tunnel = ("ssh" in name) and ("localhost.run" in cmdline) and any(
                tok in cmdline for tok in port_tokens
            )
            if is_cf and (any(tok in cmdline for tok in port_tokens) or (target_bin and target_bin in exe_path)):
                targets.append(proc)
            elif is_ssh_tunnel:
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


class RemoteTunnelManager:
    """Manages an automatic Cloudflare Tunnel subprocess for cross-network access."""

    def __init__(
        self,
        port: int,
        enabled: bool = True,
        bin_dir: Path | None = None,
        cloudflared_token: str = "",
        fixed_public_url: str = "",
        on_url_change: Callable[[str | None], None] | None = None,
        verify_before_ready: bool = True,
        preferred_provider: str = "auto",
        relay_url: str = "",
        relay_secret: str = "",
    ) -> None:
        self._port = int(port)
        self._bin_dir = Path(bin_dir) if bin_dir else (BASE_DIR / "bin")
        self._cloudflared_token = cloudflared_token.strip()
        self._fixed_public_url = fixed_public_url.strip().rstrip("/")
        self._on_url_change = on_url_change
        self._verify_before_ready = bool(verify_before_ready)
        self._preferred_provider = preferred_provider
        self._relay_url = relay_url.strip().rstrip("/")
        self._relay_secret = relay_secret.strip()

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._url_ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._relay_client: RelayBridgeClient | None = None

        self._enabled = bool(enabled)
        if self._relay_url and self._relay_secret:
            initial_provider = "render_relay"
        elif self._cloudflared_token:
            initial_provider = "cloudflare_named"
        else:
            initial_provider = "cloudflare_quick"
        self._active_provider = initial_provider
        self._cf_cooldown_until = 0.0
        self._status = "starting" if self._enabled else "disabled"
        self._public_url: str | None = None
        self._error: str | None = None
        self._download_progress: int | None = None
        self._started_at: float | None = None
        # Account bridge (set by the app before start): per-process secret + event sink.
        self.account_secret = ""
        self.on_account_event: Callable[[dict[str, Any]], None] | None = None

    def request_link_code(self) -> bool:
        client = self._relay_client
        return client.request_link_code() if client is not None else False

    def unlink_account(self) -> bool:
        client = self._relay_client
        return client.unlink_account() if client is not None else False

    @property
    def provider(self) -> str:
        with self._lock:
            return self._active_provider

    def find_ssh(self) -> Path | None:
        """Locate OpenSSH client binary on Windows for localhost.run failover."""
        found = shutil.which("ssh")
        if found:
            candidate = Path(found)
            if candidate.is_file():
                return candidate
        fallback = Path(r"C:\Windows\System32\OpenSSH\ssh.exe")
        if fallback.is_file():
            return fallback
        return None

    def find_cloudflared(self) -> Path | None:
        """Locate a valid local cloudflared executable in bin_dir or system PATH."""
        local_exe = self._bin_dir / "cloudflared.exe"
        try:
            if local_exe.is_file() and local_exe.stat().st_size > _MIN_BINARY_BYTES:
                return local_exe
        except OSError:
            pass

        found = shutil.which("cloudflared")
        if found:
            candidate = Path(found)
            try:
                if candidate.is_file() and candidate.stat().st_size > _MIN_BINARY_BYTES:
                    return candidate
            except OSError:
                pass
        return None

    def _download_url(self) -> str:
        machine = platform.machine().lower()
        if machine in ("x86", "i386", "i686"):
            return CLOUDFLARED_URL_386
        return CLOUDFLARED_URL_AMD64

    def ensure_cloudflared(self) -> Path:
        """Return existing cloudflared.exe or download it atomically to bin_dir."""
        existing = self.find_cloudflared()
        if existing:
            return existing

        self._bin_dir.mkdir(parents=True, exist_ok=True)
        dest = self._bin_dir / "cloudflared.exe"
        tmp_path = self._bin_dir / "cloudflared.exe.tmp"

        with self._lock:
            self._status = "downloading"
            self._download_progress = 0
            self._error = None

        url = self._download_url()
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=120.0) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length") or 0)
                downloaded = 0
                with tmp_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if self._stop_event.is_set():
                            raise InterruptedError("İndirme durduruldu.")
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = min(100, int((downloaded * 100) / total))
                            with self._lock:
                                self._download_progress = pct

            if tmp_path.stat().st_size <= _MIN_BINARY_BYTES:
                raise RuntimeError("İndirilen cloudflared dosyası eksik görünüyor.")
            tmp_path.replace(dest)
            with self._lock:
                self._download_progress = 100
            return dest
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def _build_command(self, exe: Path) -> list[str]:
        if self._cloudflared_token:
            return [
                str(exe),
                "tunnel",
                "--no-autoupdate",
                "run",
                "--token",
                self._cloudflared_token,
            ]
        return [
            str(exe),
            "tunnel",
            "--no-autoupdate",
            "--url",
            f"http://127.0.0.1:{self._port}",
        ]

    def _build_ssh_command(self, ssh_exe: Path) -> list[str]:
        return [
            str(ssh_exe),
            "-T",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=NUL",
            "-o",
            "BatchMode=yes",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ServerAliveCountMax=3",
            "-o",
            "ConnectTimeout=12",
            "-o",
            "ExitOnForwardFailure=yes",
            "-R",
            f"80:127.0.0.1:{self._port}",
            "nokey@localhost.run",
        ]

    def _notify_url_change(self, new_url: str | None) -> None:
        if self._on_url_change is not None:
            try:
                self._on_url_change(new_url)
            except Exception:
                pass

    def _terminate_proc(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None

    def _probe_health_url(self, url: str) -> bool:
        try:
            resp = httpx.get(f"{url}/api/health", timeout=6.0)
            return resp.status_code == 200
        except Exception:
            return False

    def _wait_and_verify(
        self,
        url: str,
        provider: str,
        proc: subprocess.Popen[str],
        run_stop: threading.Event,
    ) -> bool:
        if not self._verify_before_ready:
            return True

        with self._lock:
            if not self._stop_event.is_set() and not run_stop.is_set() and self._proc is proc:
                self._status = "verifying"
                self._error = None

        initial_wait = 4.0 if provider == "cloudflare_quick" else 1.0
        if self._stop_event.wait(initial_wait):
            return False

        attempts = 8 if provider == "cloudflare_quick" else 4
        retry_sleep = 2.5 if provider == "cloudflare_quick" else 1.5
        for _ in range(attempts):
            if self._stop_event.is_set() or run_stop.is_set() or proc.poll() is not None:
                return False
            if self._probe_health_url(url):
                return True
            if self._stop_event.wait(retry_sleep):
                return False
        return False

    def _mark_connected(self, provider_name: str, url_val: str | None) -> None:
        changed = False
        with self._lock:
            changed = self._public_url != url_val or self._status != "connected"
            self._status = "connected"
            self._active_provider = provider_name
            self._public_url = url_val
            self._error = None
            self._started_at = time.time()
        self._url_ready.set()
        if changed:
            self._notify_url_change(url_val)

    def _run_loop(self) -> None:
        attempt = 0
        force_ssh_next = False
        while not self._stop_event.is_set():
            ssh_exe = self.find_ssh()
            with self._lock:
                pref = self._preferred_provider
            if self._cloudflared_token:
                provider = "cloudflare_named"
            elif force_ssh_next and ssh_exe is not None:
                provider = "localhost_run"
                force_ssh_next = False
            elif pref == "localhost_run" and ssh_exe is not None:
                provider = "localhost_run"
            elif time.monotonic() < self._cf_cooldown_until and ssh_exe is not None:
                provider = "localhost_run"
            else:
                provider = "cloudflare_quick"

            if provider == "localhost_run":
                if ssh_exe is None:
                    provider = "cloudflare_quick"
                else:
                    cmd = self._build_ssh_command(ssh_exe)
            if provider != "localhost_run":
                try:
                    exe = self.ensure_cloudflared()
                except InterruptedError:
                    break
                except Exception as exc:
                    if provider == "cloudflare_quick" and ssh_exe is not None:
                        force_ssh_next = True
                        with self._lock:
                            self._status = "starting"
                            self._error = None
                            self._download_progress = None
                        continue
                    with self._lock:
                        self._status = "error"
                        self._error = f"cloudflared indirilemedi: {exc}"
                        self._download_progress = None
                    delay = _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
                    attempt += 1
                    if self._stop_event.wait(delay):
                        break
                    continue
                cmd = self._build_command(exe)

            if self._stop_event.is_set():
                break

            with self._lock:
                self._active_provider = provider
                self._status = "starting"
                self._download_progress = None
                self._error = None

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                )
            except Exception as exc:
                if provider == "cloudflare_quick" and ssh_exe is not None:
                    force_ssh_next = True
                    continue
                with self._lock:
                    self._status = "error"
                    self._error = f"Tünel başlatılamadı: {exc}"
                delay = _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
                attempt += 1
                if self._stop_event.wait(delay):
                    break
                continue

            with self._lock:
                self._proc = proc

            last_err: str | None = None
            rate_limited = False
            connected_in_run = False
            verify_failed = False
            candidate_url: str | None = None
            verified_started_url: str | None = None
            run_stop = threading.Event()
            verify_thread: threading.Thread | None = None

            def _launch_verify(target_url: str) -> None:
                nonlocal verify_thread, verified_started_url
                if verified_started_url == target_url:
                    return
                verified_started_url = target_url
                if not self._verify_before_ready:
                    nonlocal connected_in_run, attempt
                    connected_in_run = True
                    attempt = 0
                    self._mark_connected(provider, target_url)
                    return

                def _worker() -> None:
                    nonlocal connected_in_run, attempt, verify_failed
                    ok = self._wait_and_verify(target_url, provider, proc, run_stop)
                    if self._stop_event.is_set() or run_stop.is_set():
                        return
                    with self._lock:
                        still_same = self._proc is proc
                    if not still_same:
                        return
                    if ok:
                        connected_in_run = True
                        attempt = 0
                        self._mark_connected(provider, target_url)
                    elif proc.poll() is None:
                        verify_failed = True
                        try:
                            proc.terminate()
                        except Exception:
                            pass

                verify_thread = threading.Thread(target=_worker, name="tunnel-verify", daemon=True)
                verify_thread.start()

            try:
                if proc.stdout is not None:
                    for line in proc.stdout:
                        if self._stop_event.is_set():
                            break
                        text = line.strip()
                        if not text:
                            continue

                        if provider == "cloudflare_named":
                            if "registered tunnel connection" in text.lower():
                                connected_in_run = True
                                attempt = 0
                                self._mark_connected(provider, self._fixed_public_url or None)
                        elif provider == "cloudflare_quick":
                            match = TRYCLOUDFLARE_RE.search(text)
                            if match:
                                candidate_url = match.group(0).rstrip("/")
                                if not self._verify_before_ready:
                                    _launch_verify(candidate_url)
                                else:
                                    with self._lock:
                                        if self._proc is proc and self._status != "connected":
                                            self._status = "verifying"
                            if candidate_url and "registered tunnel connection" in text.lower():
                                _launch_verify(candidate_url)
                        else:
                            match = LHR_LIFE_RE.search(text)
                            if match:
                                url_val = match.group(0).rstrip("/")
                                _launch_verify(url_val)

                        lowered = text.lower()
                        if "429" in lowered or "tunnelstore" in lowered or "too many requests" in lowered:
                            rate_limited = True
                        if "err " in lowered or "failed" in lowered or "permission denied" in lowered:
                            last_err = text[-220:]
                proc.wait()
            except Exception as exc:
                last_err = str(exc)
            finally:
                run_stop.set()
                self._terminate_proc()
                if verify_thread is not None and verify_thread.is_alive():
                    verify_thread.join(timeout=1.5)

            if self._stop_event.is_set():
                break

            had_url = False
            with self._lock:
                had_url = self._public_url is not None
                self._public_url = None
                self._started_at = None
            self._url_ready.clear()
            if had_url:
                self._notify_url_change(None)

            if provider == "cloudflare_quick" and not connected_in_run:
                if rate_limited or verify_failed:
                    self._cf_cooldown_until = time.monotonic() + _CF_RATE_LIMIT_COOLDOWN
                if ssh_exe is not None:
                    force_ssh_next = True
                    with self._lock:
                        self._status = "starting"
                        self._error = None
                    continue

            with self._lock:
                self._status = "error" if (last_err and not connected_in_run) else "starting"
                if last_err:
                    self._error = last_err

            delay = _BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)]
            attempt += 1
            if self._stop_event.wait(delay):
                break

    def _on_relay_status(self, status: str, public_url: str | None, error: str | None) -> None:
        if status == "connected" and public_url:
            self._mark_connected("render_relay", public_url)
            return
        had_url = False
        with self._lock:
            had_url = self._public_url is not None
            self._active_provider = "render_relay"
            self._status = status
            self._public_url = None
            self._error = error
            if status != "connected":
                self._started_at = None
        self._url_ready.clear()
        if had_url:
            self._notify_url_change(None)

    def start(self) -> None:
        """Start the tunnel or Render relay worker thread if enabled."""
        with self._lock:
            if not self._enabled:
                self._status = "disabled"
                return
            if self._relay_url and self._relay_secret:
                if self._relay_client is not None:
                    return
                self._stop_event.clear()
                self._url_ready.clear()
                self._active_provider = "render_relay"
                self._status = "starting"
                self._error = None
                client = RelayBridgeClient(
                    local_port=self._port,
                    relay_url=self._relay_url,
                    relay_secret=self._relay_secret,
                    on_status=self._on_relay_status,
                    account_secret=self.account_secret,
                    on_account_event=self.on_account_event,
                )
                self._relay_client = client
                client.start()
                return
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._url_ready.clear()
            self._status = "starting"
            self._error = None
            self._thread = threading.Thread(target=self._run_loop, name="remote-tunnel", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop the tunnel process / relay client and background worker thread."""
        self._stop_event.set()
        self._terminate_proc()
        with self._lock:
            relay_client = self._relay_client
            self._relay_client = None
            thread = self._thread
            self._thread = None
            had_url = self._public_url is not None
            self._public_url = None
            self._started_at = None
            self._download_progress = None
            self._status = "disabled" if not self._enabled else "stopped"
        self._url_ready.clear()
        if relay_client is not None:
            relay_client.stop()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=4)
        if had_url:
            self._notify_url_change(None)

    def restart(self) -> None:
        """Restart the tunnel cleanly to obtain a fresh connection."""
        with self._lock:
            self._enabled = True
        self.stop()
        self.start()

    def configure_relay(self, relay_url: str, relay_secret: str) -> dict[str, Any]:
        """Update Render relay configuration at runtime and restart the connection."""
        clean_url = relay_url.strip().rstrip("/")
        clean_secret = relay_secret.strip()
        with self._lock:
            self._relay_url = clean_url
            self._relay_secret = clean_secret
            self._enabled = True
            if clean_url and clean_secret:
                self._active_provider = "render_relay"
            else:
                self._active_provider = "cloudflare_named" if self._cloudflared_token else "cloudflare_quick"
        self.restart()
        return self.get_state()

    def switch_provider(self) -> dict[str, Any]:
        """Switch between Cloudflare Quick Tunnel and localhost.run SSH tunnel."""
        with self._lock:
            has_relay = bool(self._relay_url and self._relay_secret)
        if has_relay or self._cloudflared_token:
            self.restart()
            return self.get_state()

        with self._lock:
            current = self._active_provider
            if current == "localhost_run":
                self._preferred_provider = "cloudflare_quick"
                self._cf_cooldown_until = 0.0
            elif self.find_ssh() is not None:
                self._preferred_provider = "localhost_run"

        self.restart()
        return self.get_state()

    def set_enabled(self, enabled: bool) -> None:
        """Enable or disable remote tunnel access at runtime."""
        with self._lock:
            self._enabled = bool(enabled)
        if enabled:
            self.start()
        else:
            self.stop()

    def wait_for_url(self, timeout: float = 8.0) -> str | None:
        """Block up to timeout seconds until the tunnel URL is ready."""
        self._url_ready.wait(timeout=max(0.0, timeout))
        with self._lock:
            return self._public_url

    def get_state(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of the tunnel state."""
        with self._lock:
            return {
                "enabled": self._enabled,
                "status": self._status,
                "public_url": self._public_url,
                "error": self._error,
                "download_progress": self._download_progress,
                "provider": self._active_provider,
                "started_at": self._started_at,
                "relay_configured": bool(self._relay_url and self._relay_secret),
                "relay_url": self._relay_url,
            }
