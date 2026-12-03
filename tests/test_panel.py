"""Automated tests for the Phone PC Control Panel."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app
from config import PanelConfig, load_config


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PANEL_SKIP_SAVE", "1")
    monkeypatch.setenv("PANEL_CONFIG_PATH", str(tmp_path / "panel_config.json"))
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    cfg = PanelConfig(
        host="127.0.0.1",
        port=8765,
        pin="246810",
        secret_key="test-secret-key-for-unit-tests",
        upload_dir=str(upload_dir),
        allow_shell=False,
    )
    app = create_app(cfg)
    client = TestClient(app)
    return app, client, cfg


def test_health_and_unauthenticated_access(test_env):
    _, client, _ = test_env
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    res_sys = client.get("/api/system")
    assert res_sys.status_code == 401


def test_login_and_rate_limiting(test_env):
    _, client, cfg = test_env
    for _ in range(4):
        bad = client.post("/api/auth/login", json={"pin": "000000"})
        assert bad.status_code == 401

    locked = client.post("/api/auth/login", json={"pin": "000000"})
    assert locked.status_code == 429

    # Valid PIN from another fresh app instance works
    fresh_client = TestClient(create_app(cfg))
    ok = fresh_client.post("/api/auth/login", json={"pin": cfg.pin})
    assert ok.status_code == 200
    assert ok.json()["ok"] is True

    status_res = fresh_client.get("/api/auth/status")
    assert status_res.status_code == 200
    assert status_res.json()["authenticated"] is True


def test_qr_pairing_endpoint(test_env):
    app, client, cfg = test_env
    bad = client.get("/pair?code=wrong", follow_redirects=False)
    assert bad.status_code == 302
    assert "pair=invalid" in bad.headers["location"]

    good = client.get(f"/pair?code={app.state.pairing_code}", follow_redirects=False)
    assert good.status_code == 302
    assert good.headers["location"].startswith("/#pair_token=")

    token_from_fragment = good.headers["location"].split("pair_token=", 1)[1]
    assert len(token_from_fragment) > 10

    # Cookie-based access works
    sys_res = client.get("/api/system")
    assert sys_res.status_code == 200
    assert "cpu" in sys_res.json()

    # Pure Bearer token access works without cookies (e.g. iOS standalone PWA)
    bare_client = TestClient(app)
    bearer_res = bare_client.get("/api/system", headers={"Authorization": f"Bearer {token_from_fragment}"})
    assert bearer_res.status_code == 200

    tok_res = bare_client.get("/api/auth/token", headers={"Authorization": f"Bearer {token_from_fragment}"})
    assert tok_res.status_code == 200
    assert tok_res.json()["ttl_seconds"] == cfg.session_ttl_seconds


def test_system_processes_and_protection(test_env):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    procs = client.get("/api/processes?limit=10")
    assert procs.status_code == 200
    assert len(procs.json()["processes"]) > 0

    # Killing own process must be forbidden
    self_kill = client.post(f"/api/processes/{os.getpid()}/kill")
    assert self_kill.status_code == 403


def test_screen_audio_and_monitors(test_env):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    mons = client.get("/api/monitors")
    assert mons.status_code == 200
    assert len(mons.json()["monitors"]) >= 1

    shot = client.get("/api/screen.jpg?monitor=1&quality=50&width=640")
    assert shot.status_code in (200, 503)
    if shot.status_code == 200:
        assert shot.headers["content-type"] == "image/jpeg"
        assert shot.content[:2] == b"\xff\xd8"

    audio = client.get("/api/audio")
    assert audio.status_code == 200
    assert 0 <= audio.json()["volume"] <= 100


def test_screen_jpeg_encoding_with_mock(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    import io
    from PIL import Image
    import app as app_module

    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color=(12, 34, 56)).save(buf, format="JPEG")
    sample_jpeg = buf.getvalue()
    monkeypatch.setattr(app_module, "capture_screen_jpeg", lambda *args, **kwargs: sample_jpeg)

    shot = client.get("/api/screen.jpg?monitor=1&quality=50&width=640")
    assert shot.status_code == 200
    assert shot.headers["content-type"] == "image/jpeg"
    assert shot.content[:2] == b"\xff\xd8"


def test_file_manager_traversal_and_upload(test_env):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    roots = client.get("/api/files/roots")
    assert roots.status_code == 200
    root_keys = [r["key"] for r in roots.json()["roots"]]
    assert len(root_keys) >= 1

    traversal = client.get(f"/api/files/list?root={root_keys[0]}&path=../../Windows")
    assert traversal.status_code == 403

    # Upload to fallback upload_dir by passing non-existent root key
    upload = client.post(
        "/api/files/upload",
        data={"root": "custom_upload", "path": ""},
        files={"file": ("merhaba.txt", b"selam pc", "text/plain")},
    )
    assert upload.status_code == 200
    saved = Path(cfg.upload_dir) / upload.json()["filename"]
    assert saved.exists()
    assert saved.read_bytes() == b"selam pc"


def test_shell_disabled_by_default(test_env):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    res = client.post("/api/shell", json={"command": "echo hi"})
    assert res.status_code == 403


def test_websocket_auth_and_telemetry(test_env):
    _, client, cfg = test_env
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/control") as ws:
            ws.receive_text()

    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    token = login.json()["token"]
    with client.websocket_connect(f"/ws/control?token={token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "telemetry"
        assert "cpu" in msg["system"]


def test_load_config_generates_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("PANEL_PIN", raising=False)
    monkeypatch.delenv("PANEL_SECRET", raising=False)
    monkeypatch.delenv("PANEL_SKIP_SAVE", raising=False)
    cfg_path = tmp_path / "panel_config.json"
    cfg = load_config(cfg_path)
    assert cfg_path.exists()
    assert len(cfg.pin) == 6
    assert cfg.allow_shell is False
    assert cfg.session_ttl_seconds == 365 * 24 * 3600


def test_load_config_merges_missing_default_apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import json

    monkeypatch.delenv("PANEL_SKIP_SAVE", raising=False)
    cfg_path = tmp_path / "panel_config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "pin": "999888",
                "secret_key": "keep-this-secret",
                "quick_apps": [{"id": "notepad", "name": "Not Defteri", "icon": "file-text", "command": "notepad.exe"}],
            }
        ),
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    ids = {a["id"] for a in cfg.quick_apps}
    assert {"notepad", "youtube", "spotify", "netflix", "twitch"}.issubset(ids)
    assert cfg.pin == "999888"
    assert cfg.secret_key == "keep-this-secret"


def test_wol_info_and_youtube_controls(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    wol = client.get("/api/wol-info")
    assert wol.status_code == 200
    assert "adapters" in wol.json()
    assert "fast_startup_enabled" in wol.json()

    apps = client.get("/api/apps")
    assert apps.status_code == 200
    app_ids = {a["id"] for a in apps.json()["apps"]}
    assert {"youtube", "spotify", "netflix", "twitch"}.issubset(app_ids)

    opened_urls: list[str] = []
    import modules.apps_commands as apps_mod

    monkeypatch.setattr(apps_mod.webbrowser, "open", lambda u: opened_urls.append(u) or True)
    yt = client.post("/api/youtube/search", json={"query": "lofi hip hop"})
    assert yt.status_code == 200
    assert "youtube.com/results?search_query=lofi+hip+hop" in yt.json()["opened"]
    assert opened_urls == [yt.json()["opened"]]


def test_monitor_on_and_off_actions(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    import modules.audio_power as ap

    nudges: list[tuple[int, int]] = []
    monkeypatch.setattr(ap, "move_mouse_relative", lambda dx, dy: nudges.append((dx, dy)))
    monkeypatch.setattr(ap.ctypes.windll.user32, "PostMessageW", lambda *args: 1)

    res_off = client.post("/api/power", json={"action": "monitor_off"})
    assert res_off.status_code == 200

    res_on = client.post("/api/power", json={"action": "monitor_on"})
    assert res_on.status_code == 200
    assert nudges == [(1, 0), (-1, 0)]


def test_local_qr_page_and_cp1254_safe_qr(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    res = client.get("/qr")
    assert res.status_code == 200
    assert "data:image/png;base64," in res.text
    assert cfg.pin in res.text

    import io
    import start_panel

    buf = io.TextIOWrapper(io.BytesIO(), encoding="cp1254")
    monkeypatch.setattr(start_panel.sys, "stdout", buf)
    start_panel._print_qr_safely("http://192.168.1.10:8765/pair?code=test123")
    buf.flush()
    buf.seek(0)
    rendered = buf.read()
    assert "##" in rendered


def test_screen_alert_endpoint(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    import modules.alerts as alerts_mod

    called: list[tuple[str, str, str]] = []
    monkeypatch.setattr(alerts_mod, "_show_popup_async", lambda t, m, l: called.append(("popup", t, m)))
    monkeypatch.setattr(alerts_mod, "_show_toast_async", lambda t, m, l: called.append(("toast", t, m)))
    monkeypatch.setattr(alerts_mod, "_speak_async", lambda m: called.append(("speak", "", m)))
    monkeypatch.setattr(alerts_mod, "_play_beep_async", lambda: called.append(("beep", "", "")))

    res = client.post(
        "/api/alert",
        json={
            "title": "Uyarı",
            "message": "Yemek hazır!",
            "mode": "both",
            "level": "warning",
            "beep": True,
            "speak": True,
        },
    )
    assert res.status_code == 200
    assert res.json()["sent"] is True
    assert ("popup", "Uyarı", "Yemek hazır!") in called
    assert ("toast", "Uyarı", "Yemek hazır!") in called
    assert ("speak", "", "Yemek hazır!") in called
    assert ("beep", "", "") in called


def test_windows_brightness_files_and_custom_apps(test_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})
    monkeypatch.setenv("PANEL_SKIP_SAVE", "1")

    # Windows list & brightness endpoints respond cleanly
    win_res = client.get("/api/windows")
    assert win_res.status_code == 200
    assert isinstance(win_res.json()["windows"], list)

    br_res = client.get("/api/brightness")
    assert br_res.status_code == 200
    assert "supported" in br_res.json()

    # Custom app add + remove
    add_res = client.post("/api/apps", json={"name": "Deneme Site", "command": "https://example.com"})
    assert add_res.status_code == 200
    app_id = add_res.json()["id"]

    del_app = client.delete(f"/api/apps/{app_id}")
    assert del_app.status_code == 200

    # Safe file mkdir + delete inside a temporary root
    safe_root = tmp_path / "safe_root"
    safe_root.mkdir()
    monkeypatch.setattr(type(cfg), "file_roots", property(lambda self: {"temp": safe_root}))

    mk = client.post("/api/files/mkdir", json={"root": "temp", "path": "", "name": "TestKlasor"})
    assert mk.status_code == 200
    assert (safe_root / "TestKlasor").is_dir()

    # Cannot delete root itself
    del_root = client.post("/api/files/delete", json={"root": "temp", "path": ""})
    assert del_root.status_code == 403

    del_sub = client.post("/api/files/delete", json={"root": "temp", "path": "TestKlasor"})
    assert del_sub.status_code == 200
    assert not (safe_root / "TestKlasor").exists()


def test_pick_primary_ip_skips_virtual_adapters_and_audio_fallback(test_env, monkeypatch: pytest.MonkeyPatch):
    from modules.system_monitor import pick_primary_ip

    adapters = [
        {"interface": "vEthernet (WSL)", "ip": "172.24.80.1"},
        {"interface": "VirtualBox Host-Only Network", "ip": "192.168.56.1"},
        {"interface": "Kablosuz Ağ Bağlantısı", "ip": "192.168.1.55"},
    ]
    assert pick_primary_ip(adapters, default_route_ip="192.168.1.55") == "192.168.1.55"
    assert pick_primary_ip(adapters, default_route_ip=None) == "192.168.1.55"

    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})
    import modules.audio_power as ap

    monkeypatch.setattr(ap, "_get_volume_interface", lambda: (_ for _ in ()).throw(RuntimeError("No speakers")))
    res = client.get("/api/audio")
    assert res.status_code == 200
    assert res.json()["available"] is False


def test_control_lock_remote_and_physical_input(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    state_res = client.get("/api/control-lock")
    assert state_res.status_code == 200
    assert state_res.json()["remote_locked"] is False

    # Enable watch-only remote lock
    lock_res = client.post("/api/control-lock", json={"remote_locked": True})
    assert lock_res.status_code == 200
    assert lock_res.json()["remote_locked"] is True

    # Control endpoints return 423 while watch-only mode is active
    blocked_mouse = client.post("/api/input/mouse", json={"action": "click", "button": "left"})
    assert blocked_mouse.status_code == 423
    blocked_power = client.post("/api/power", json={"action": "lock"})
    assert blocked_power.status_code == 423

    # Read-only monitoring still works
    assert client.get("/api/system").status_code == 200

    # Unlock remote control
    unlock_res = client.post("/api/control-lock", json={"remote_locked": False})
    assert unlock_res.json()["remote_locked"] is False

    # Physical PC mouse/keyboard hook lock works without admin
    ok_lock = client.post("/api/control-lock", json={"pc_input_locked": True})
    assert ok_lock.status_code == 200
    assert ok_lock.json()["pc_input_locked"] is True

    ok_unlock = client.post("/api/control-lock", json={"pc_input_locked": False})
    assert ok_unlock.status_code == 200
    assert ok_unlock.json()["pc_input_locked"] is False

    # Verify error path when hook creation fails
    import modules.control_lock as cl_mod

    monkeypatch.setattr(cl_mod.user32, "SetWindowsHookExW", lambda *args: None)
    denied = client.post("/api/control-lock", json={"pc_input_locked": True})
    assert denied.status_code == 403


def test_microphone_inputs_resample_and_websocket(test_env, monkeypatch: pytest.MonkeyPatch):
    import numpy as np
    from modules.mic_stream import resample_to_target_pcm16

    # 0.1s of 44100Hz stereo int16 -> 0.1s of 16000Hz mono int16 (1600 samples = 3200 bytes)
    stereo = np.full((4410, 2), 1000, dtype=np.int16)
    pcm = resample_to_target_pcm16(stereo, src_rate=44100, channels=2)
    assert len(pcm) == 3200

    _, client, cfg = test_env
    # Unauthenticated WS rejected
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/audio-in") as ws:
            ws.receive_text()

    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    token = login.json()["token"]

    inputs_res = client.get("/api/audio/inputs")
    assert inputs_res.status_code == 200
    assert "devices" in inputs_res.json()

    import app as app_module

    async def fake_stream(device_idx, queue, stop_event):
        await queue.put(pcm)
        stop_event.set()

    monkeypatch.setattr(app_module, "stream_microphone_pcm", fake_stream)
    with client.websocket_connect(f"/ws/audio-in?token={token}") as ws:
        fmt = ws.receive_json()
        assert fmt["type"] == "audio_format"
        assert fmt["samplerate"] == 16000
        chunk = ws.receive_bytes()
        assert chunk == pcm


def test_portable_upload_dir_fallback_and_autostart_utf16(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import json
    import install_autostart as ia

    # Simulate panel_config.json copied from another PC with an uncreatable drive/path
    cfg_path = tmp_path / "panel_config.json"
    cfg_path.write_text(json.dumps({"upload_dir": "Z:\\NonExistentUser\\Downloads\\PhonePanel"}), encoding="utf-8")
    monkeypatch.delenv("PANEL_SKIP_SAVE", raising=False)
    cfg = load_config(cfg_path)
    assert Path(cfg.upload_dir).exists()

    # Verify autostart VBS writes UTF-16 with PANEL_NO_BROWSER=1
    fake_startup = tmp_path / "Startup"
    fake_vbs = fake_startup / "PCKontrolPaneli.vbs"
    monkeypatch.setattr(ia, "STARTUP_DIR", fake_startup)
    monkeypatch.setattr(ia, "SHORTCUT_VBS", fake_vbs)

    created = ia.install_autostart()
    assert created.exists()
    content = created.read_text(encoding="utf-16")
    assert 'PANEL_NO_BROWSER' in content
    assert ia.remove_autostart() is True
    assert not created.exists()


def test_pythonw_null_stdout_stderr_redirects_to_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import start_panel

    monkeypatch.setattr(start_panel, "BASE_DIR", tmp_path)
    monkeypatch.setattr(start_panel.sys, "stdout", None)
    monkeypatch.setattr(start_panel.sys, "stderr", None)

    start_panel._ensure_utf8_console()
    assert start_panel.sys.stdout is not None
    assert start_panel.sys.stderr is not None
    print("pythonw background log ok")
    start_panel.sys.stdout.flush()
    assert (tmp_path / "panel.log").exists()
    start_panel.sys.stdout.close()


def test_qr_endpoint_blocks_proxied_tunnel_requests(test_env):
    _, client, _ = test_env
    # Direct localhost works
    assert client.get("/qr").status_code == 200
    assert client.get("/api/local/qr-data").status_code == 200

    # Any Cloudflare / proxy header or external Host header must be blocked (403)
    for bad_headers in (
        {"CF-Connecting-IP": "1.2.3.4"},
        {"CF-Ray": "89abc-IST"},
        {"X-Forwarded-For": "1.2.3.4"},
        {"Host": "demo-app.trycloudflare.com"},
    ):
        assert client.get("/qr", headers=bad_headers).status_code == 403
        assert client.get("/api/local/qr-data", headers=bad_headers).status_code == 403
        assert client.post("/api/local/tunnel/restart", headers=bad_headers).status_code == 403


def test_remote_tunnel_manager_parses_url_and_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import threading
    from modules import remote_tunnel as rt

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_exe = fake_bin / "cloudflared.exe"
    fake_exe.write_bytes(b"MZ" + b"\x00" * 1_100_000)

    seen_urls: list[str | None] = []

    class FakeProc:
        def __init__(self, *args, **kwargs):
            self._stop_ev = threading.Event()
            self._lines = [
                "2026-12-01T15:00:00Z INF +-----------------------------------------+\n",
                "2026-12-01T15:00:00Z INF |  https://demo-test.trycloudflare.com    |\n",
                "2026-12-01T15:00:00Z INF +-----------------------------------------+\n",
                "2026-12-01T15:00:01Z INF Registered tunnel connection connIndex=0\n",
            ]
            self.stdout = self._iter_lines()

        def _iter_lines(self):
            for line in self._lines:
                yield line
            self._stop_ev.wait(timeout=10.0)

        def poll(self):
            return 0 if self._stop_ev.is_set() else None

        def wait(self, timeout=None):
            self._stop_ev.wait(timeout=timeout)
            return 0

        def terminate(self):
            self._stop_ev.set()

        def kill(self):
            self._stop_ev.set()

    monkeypatch.setattr(rt.subprocess, "Popen", lambda *a, **kw: FakeProc())
    monkeypatch.setenv("PANEL_SKIP_SAVE", "1")

    manager = rt.RemoteTunnelManager(
        port=8765,
        enabled=True,
        bin_dir=fake_bin,
        on_url_change=lambda u: seen_urls.append(u),
        verify_before_ready=False,
    )
    cfg = PanelConfig(
        host="127.0.0.1",
        port=8765,
        pin="246810",
        secret_key="test-secret-key-for-unit-tests",
        upload_dir=str(tmp_path),
        remote_access=True,
    )
    app = create_app(cfg, tunnel_manager=manager)
    client = TestClient(app)
    client.post("/api/auth/login", json={"pin": cfg.pin})

    try:
        manager.start()
        url = manager.wait_for_url(timeout=3.0)
        assert url == "https://demo-test.trycloudflare.com"
        assert "https://demo-test.trycloudflare.com" in seen_urls

        st = client.get("/api/remote/status")
        assert st.status_code == 200
        assert st.json()["enabled"] is True

        off = client.post("/api/remote/toggle", json={"enabled": False})
        assert off.status_code == 200
        assert off.json()["enabled"] is False
        assert off.json()["status"] == "disabled"

        on = client.post("/api/remote/restart")
        assert on.status_code == 200
        assert on.json()["enabled"] is True
        url2 = manager.wait_for_url(timeout=3.0)
        assert url2 == "https://demo-test.trycloudflare.com"
    finally:
        manager.stop()


def test_client_ip_uses_forwarded_header_only_from_loopback(test_env):
    _, client, _ = test_env
    # 5 failed attempts from forwarded IP A should lock out only IP A, not IP B
    for _ in range(5):
        client.post("/api/auth/login", json={"pin": "000000"}, headers={"CF-Connecting-IP": "198.51.100.10"})

    locked = client.post("/api/auth/login", json={"pin": "000000"}, headers={"CF-Connecting-IP": "198.51.100.10"})
    assert locked.status_code == 429

    other_ip = client.post("/api/auth/login", json={"pin": "000000"}, headers={"CF-Connecting-IP": "198.51.100.20"})
    assert other_ip.status_code == 401


def test_ws_control_mouse_move_and_scroll_direct(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    import app as app_module

    moves: list[tuple[int, int]] = []
    scrolls: list[int] = []
    clicks: list[tuple[str, bool]] = []
    monkeypatch.setattr(app_module, "move_mouse_relative", lambda dx, dy: moves.append((dx, dy)))
    monkeypatch.setattr(app_module, "scroll_mouse", lambda delta: scrolls.append(delta))
    monkeypatch.setattr(app_module, "click_mouse", lambda btn, dbl: clicks.append((btn, dbl)))

    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    token = login.json()["token"]
    with client.websocket_connect(f"/ws/control?token={token}") as ws:
        ws.send_json({"type": "mouse_move", "dx": 14, "dy": -9})
        ws.send_json({"type": "mouse_scroll", "delta": 120})
        ws.send_json({"type": "mouse_click", "button": "left", "double": False})
        # Receive initial telemetry so the server processes the preceding frames
        msg = ws.receive_json()
        assert msg["type"] == "telemetry"

    assert moves == [(14, -9)]
    assert scrolls == [120]
    assert clicks == [("left", False)]


def test_remote_tunnel_falls_back_to_localhost_run_on_429(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import threading
    from modules import remote_tunnel as rt

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_exe = fake_bin / "cloudflared.exe"
    fake_exe.write_bytes(b"MZ" + b"\x00" * 1_100_000)

    fake_ssh = tmp_path / "ssh.exe"
    fake_ssh.write_bytes(b"MZ")

    calls: list[list[str]] = []

    class FakeCf429Proc:
        def __init__(self):
            self.stdout = iter([
                "2026-12-01T16:00:00Z ERR quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed\n"
            ])

        def poll(self):
            return 1

        def wait(self, timeout=None):
            return 1

        def terminate(self):
            pass

        def kill(self):
            pass

    class FakeSshProc:
        def __init__(self):
            self._stop_ev = threading.Event()
            self.stdout = self._iter_lines()

        def _iter_lines(self):
            yield "abcd1234.app.lhr.life tunneled with tls termination, https://abcd1234.app.lhr.life\n"
            self._stop_ev.wait(timeout=10.0)

        def poll(self):
            return 0 if self._stop_ev.is_set() else None

        def wait(self, timeout=None):
            self._stop_ev.wait(timeout=timeout)
            return 0

        def terminate(self):
            self._stop_ev.set()

        def kill(self):
            self._stop_ev.set()

    def fake_popen(cmd, *args, **kwargs):
        calls.append(cmd)
        if "cloudflared" in str(cmd[0]).lower():
            return FakeCf429Proc()
        return FakeSshProc()

    monkeypatch.setattr(rt.subprocess, "Popen", fake_popen)

    manager = rt.RemoteTunnelManager(port=8765, enabled=True, bin_dir=fake_bin, verify_before_ready=False)
    monkeypatch.setattr(manager, "find_ssh", lambda: fake_ssh)

    try:
        manager.start()
        url = manager.wait_for_url(timeout=4.0)
        assert url == "https://abcd1234.app.lhr.life"
        st = manager.get_state()
        assert st["provider"] == "localhost_run"
        assert st["status"] == "connected"
        assert st["error"] is None
        assert len(calls) >= 2
    finally:
        manager.stop()


def test_ws_screen_streams_jpeg_with_ack_flow_control(test_env, monkeypatch: pytest.MonkeyPatch):
    import io
    from PIL import Image
    import app as app_module

    _, client, cfg = test_env
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color=(20, 80, 140)).save(buf, format="JPEG")
    sample_jpeg = buf.getvalue()
    _mock_screen_pipeline(monkeypatch, app_module, sample_jpeg)

    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    token = login.json()["token"]

    with client.websocket_connect(f"/ws/screen?token={token}") as ws:
        ws.send_json({"active": True, "monitor": 1, "fps": 10, "quality": 42, "width": 854, "use_ack": True})
        frame1 = ws.receive_bytes()
        assert frame1[:2] == b"\xff\xd8"
        ws.send_json({"type": "ack"})
        frame2 = ws.receive_bytes()
        assert frame2[:2] == b"\xff\xd8"


def test_remote_tunnel_verifies_before_ready_and_switches_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import threading
    import time
    from modules import remote_tunnel as rt

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_exe = fake_bin / "cloudflared.exe"
    fake_exe.write_bytes(b"MZ" + b"\x00" * 1_100_000)

    fake_ssh = tmp_path / "ssh.exe"
    fake_ssh.write_bytes(b"MZ")

    class FakeCfProc:
        def __init__(self):
            self._stop_ev = threading.Event()
            self.stdout = self._iter_lines()

        def _iter_lines(self):
            yield "2026-12-01T15:00:00Z INF https://verify-me.trycloudflare.com\n"
            yield "2026-12-01T15:00:00Z INF Registered tunnel connection connIndex=0\n"
            self._stop_ev.wait(timeout=10.0)

        def poll(self):
            return 0 if self._stop_ev.is_set() else None

        def wait(self, timeout=None):
            self._stop_ev.wait(timeout=timeout)
            return 0

        def terminate(self):
            self._stop_ev.set()

        def kill(self):
            self._stop_ev.set()

    class FakeSshProc:
        def __init__(self):
            self._stop_ev = threading.Event()
            self.stdout = self._iter_lines()

        def _iter_lines(self):
            yield "switch999.app.lhr.life tunneled with tls termination, https://switch999.app.lhr.life\n"
            self._stop_ev.wait(timeout=10.0)

        def poll(self):
            return 0 if self._stop_ev.is_set() else None

        def wait(self, timeout=None):
            self._stop_ev.wait(timeout=timeout)
            return 0

        def terminate(self):
            self._stop_ev.set()

        def kill(self):
            self._stop_ev.set()

    def fake_popen(cmd, *args, **kwargs):
        if "cloudflared" in str(cmd[0]).lower():
            return FakeCfProc()
        return FakeSshProc()

    monkeypatch.setattr(rt.subprocess, "Popen", fake_popen)
    monkeypatch.setenv("PANEL_SKIP_SAVE", "1")

    manager = rt.RemoteTunnelManager(port=8765, enabled=True, bin_dir=fake_bin, verify_before_ready=True)
    monkeypatch.setattr(manager, "find_ssh", lambda: fake_ssh)

    probe_ready = threading.Event()

    def fake_wait_and_verify(url, provider, proc, run_stop):
        with manager._lock:
            manager._status = "verifying"
        if provider == "cloudflare_quick":
            probe_ready.wait(timeout=3.0)
        return not run_stop.is_set()

    monkeypatch.setattr(manager, "_wait_and_verify", fake_wait_and_verify)

    cfg = PanelConfig(
        host="127.0.0.1",
        port=8765,
        pin="246810",
        secret_key="test-secret-key-for-unit-tests",
        upload_dir=str(tmp_path),
        remote_access=True,
    )
    app = create_app(cfg, tunnel_manager=manager)
    client = TestClient(app)
    client.post("/api/auth/login", json={"pin": cfg.pin})

    try:
        manager.start()
        deadline = time.time() + 3.0
        while time.time() < deadline and manager.get_state()["status"] != "verifying":
            time.sleep(0.02)
        assert manager.get_state()["status"] == "verifying"
        assert manager.get_state()["public_url"] is None

        probe_ready.set()
        url = manager.wait_for_url(timeout=3.0)
        assert url == "https://verify-me.trycloudflare.com"
        assert manager.get_state()["provider"] == "cloudflare_quick"

        # Local tunnel switch blocked over proxied request
        assert client.post("/api/local/tunnel/switch", headers={"CF-Connecting-IP": "1.2.3.4"}).status_code == 403

        # Switch provider via authenticated API to localhost_run
        sw = client.post("/api/remote/switch")
        assert sw.status_code == 200
        url2 = manager.wait_for_url(timeout=3.0)
        assert url2 == "https://switch999.app.lhr.life"
        assert manager.get_state()["provider"] == "localhost_run"

        # Switch back via local endpoint
        sw2 = client.post("/api/local/tunnel/switch")
        assert sw2.status_code == 200
        url3 = manager.wait_for_url(timeout=3.0)
        assert url3 == "https://verify-me.trycloudflare.com"
        assert manager.get_state()["provider"] == "cloudflare_quick"
    finally:
        probe_ready.set()
        manager.stop()


def test_voice_command_parser_and_endpoint(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    from modules import apps_commands, audio_power, screen_input

    vol_calls: list[int] = []
    yt_calls: list[str] = []
    typed_calls: list[str] = []
    power_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(audio_power, "set_audio_volume", lambda lvl: vol_calls.append(lvl) or {"volume": lvl, "muted": False})
    monkeypatch.setattr(apps_commands, "search_youtube_on_pc", lambda q: yt_calls.append(q) or {"opened": q})
    monkeypatch.setattr(screen_input, "type_unicode_text", lambda t: typed_calls.append(t))
    monkeypatch.setattr(audio_power, "run_power_action", lambda a, d=0: power_calls.append((a, d)) or {"action": a})

    r1 = client.post("/api/voice/command", json={"text": "sesi %40 yap"})
    assert r1.status_code == 200
    assert r1.json()["ok"] is True
    assert vol_calls == [40]

    r2 = client.post("/api/voice/command", json={"text": "YouTube'da lofi hip hop aç"})
    assert r2.status_code == 200
    assert r2.json()["ok"] is True
    assert yt_calls == ["lofi hip hop"]

    r3 = client.post("/api/voice/command", json={"text": "yaz merhaba dünya"})
    assert r3.status_code == 200
    assert r3.json()["ok"] is True
    assert typed_calls == ["merhaba dünya"]

    r4 = client.post("/api/voice/command", json={"text": "bilgisayarı kapat"})
    assert r4.status_code == 200
    assert r4.json()["requires_confirm"] is True
    assert power_calls == []

    r5 = client.post("/api/voice/command", json={"text": "bilgisayarı kapat", "confirmed": True})
    assert r5.status_code == 200
    assert r5.json()["ok"] is True
    assert power_calls == [("shutdown", 0)]


def test_relay_server_http_ws_and_blocks_qr():
    import asyncio
    import base64
    import json
    import socket
    import threading
    import time

    import httpx
    import uvicorn
    import websockets

    from relay.server import create_relay_app

    relay_app = create_relay_app("secret123", database_url="sqlite:///:memory:")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(uvicorn.Config(relay_app, host="127.0.0.1", port=port, log_level="warning"))
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()
    try:
        deadline = time.time() + 5.0
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started

        async def _exercise():
            base = f"http://127.0.0.1:{port}"
            ws_base = f"ws://127.0.0.1:{port}"
            async with httpx.AsyncClient(timeout=5.0) as client:
                ping_off = await client.get(f"{base}/relay/ping")
                assert ping_off.status_code == 200
                assert ping_off.json()["pc_online"] is False

                assert (await client.get(f"{base}/api/system")).status_code == 503
                assert (await client.get(f"{base}/qr")).status_code == 403
                assert (await client.get(f"{base}/api/local/qr-data")).status_code == 403

                # Wrong secret rejected
                with pytest.raises(Exception):
                    async with websockets.connect(f"{ws_base}/relay/agent?secret=wrong") as ws:
                        await ws.recv()

                async with websockets.connect(f"{ws_base}/relay/agent?secret=secret123") as agent_ws:
                    hello = json.loads(await agent_ws.recv())
                    assert hello == {"t": "hello", "pc_id": None, "owner": None}  # legacy single-PC secret
                    ping_on = await client.get(f"{base}/relay/ping")
                    assert ping_on.json()["pc_online"] is True

                    req_task = asyncio.create_task(client.get(f"{base}/api/health"))
                    req_msg = json.loads(await asyncio.wait_for(agent_ws.recv(), timeout=5.0))
                    assert req_msg["t"] == "http_req"
                    assert req_msg["path"] == "/api/health"
                    await agent_ws.send(
                        json.dumps(
                            {
                                "t": "http_res",
                                "id": req_msg["id"],
                                "status": 200,
                                "headers": [
                                    ["content-type", "application/json"],
                                    ["set-cookie", "pc_panel_session=tok123; Path=/; HttpOnly"],
                                ],
                                "body_b64": base64.b64encode(b'{"status":"ok"}').decode("ascii"),
                            }
                        )
                    )
                    proxied = await asyncio.wait_for(req_task, timeout=5.0)
                    assert proxied.status_code == 200
                    assert proxied.json() == {"status": "ok"}
                    assert "pc_panel_session=tok123" in proxied.headers.get("set-cookie", "")

        asyncio.run(_exercise())
    finally:
        server.should_exit = True
        srv_thread.join(timeout=3.0)


def test_remote_relay_config_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PANEL_SKIP_SAVE", "1")
    cfg = PanelConfig(
        host="127.0.0.1",
        port=8765,
        pin="246810",
        secret_key="test-secret-key-for-unit-tests",
        upload_dir=str(tmp_path),
        remote_access=True,
    )
    app = create_app(cfg)
    client = TestClient(app)
    client.post("/api/auth/login", json={"pin": cfg.pin})

    bad = client.post("/api/remote/relay-config", json={"relay_url": "ftp://invalid", "relay_secret": "abc"})
    assert bad.status_code == 400

    missing_sec = client.post("/api/remote/relay-config", json={"relay_url": "https://demo.onrender.com", "relay_secret": ""})
    assert missing_sec.status_code == 400

    # Prevent real outbound WS connection in unit test
    monkeypatch.setattr(app.state.tunnel, "configure_relay", lambda u, s: {"enabled": True, "provider": "render_relay", "relay_configured": True, "relay_url": u})
    ok = client.post("/api/remote/relay-config", json={"relay_url": "https://demo.onrender.com/", "relay_secret": "mysec"})
    assert ok.status_code == 200
    assert ok.json()["provider"] == "render_relay"
    assert cfg.relay_url == "https://demo.onrender.com"
    assert cfg.relay_secret == "mysec"


def test_audio_sessions_mic_panic_mute_and_power_plans(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    import modules.audio_power as ap

    fake_state = {"vol": 0.65, "muted": 0, "mic_muted": 0, "master_muted": 0}

    class FakeSimpleVol:
        def GetMasterVolume(self):
            return fake_state["vol"]

        def SetMasterVolume(self, val, _ctx):
            fake_state["vol"] = val

        def GetMute(self):
            return fake_state["muted"]

        def SetMute(self, val, _ctx):
            fake_state["muted"] = int(val)

    class FakeProc:
        def __init__(self, name, pid):
            self._name = name
            self.pid = pid

        def name(self):
            return self._name

    class FakeSession:
        def __init__(self, name, pid, state=1):
            self.Process = FakeProc(name, pid) if name else None
            self.SimpleAudioVolume = FakeSimpleVol()
            self.State = state

    class FakeEndpoint:
        def __init__(self, key):
            self._key = key

        def GetMasterVolumeLevelScalar(self):
            return 0.8

        def SetMasterVolumeLevelScalar(self, val, _ctx):
            pass

        def GetMute(self):
            return fake_state[self._key]

        def SetMute(self, val, _ctx):
            fake_state[self._key] = int(val)

    monkeypatch.setattr(ap.AudioUtilities, "GetAllSessions", staticmethod(lambda: [FakeSession("brave.exe", 1234, 1)]))
    monkeypatch.setattr(ap, "_get_volume_interface", lambda: FakeEndpoint("master_muted"))
    monkeypatch.setattr(ap, "_get_mic_volume_interface", lambda: FakeEndpoint("mic_muted"))

    sess = client.get("/api/audio/sessions")
    assert sess.status_code == 200
    assert sess.json()["sessions"][0]["id"] == "brave.exe"
    assert sess.json()["mic"]["available"] is True

    set_res = client.post("/api/audio/sessions/set", json={"app_id": "brave.exe", "volume": 40, "muted": True})
    assert set_res.status_code == 200
    assert set_res.json()["volume"] == 40
    assert set_res.json()["muted"] is True

    mic_res = client.post("/api/audio/mic", json={"muted": True})
    assert mic_res.status_code == 200
    assert mic_res.json()["muted"] is True

    panic_res = client.post("/api/audio/panic-mute", json={"muted": True})
    assert panic_res.status_code == 200
    assert panic_res.json()["muted"] is True
    assert fake_state["master_muted"] == 1
    assert fake_state["mic_muted"] == 1

    # Mock powercfg /list & /setactive
    sample_out = (
        "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Dengeli) *\n"
        "Power Scheme GUID: 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c  (Yüksek performans)\n"
    )
    active_guid = {"val": "381b4222-f694-41f0-9685-ff5bb260df2e"}

    class FakeProcOut:
        def __init__(self, stdout="", rc=0):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = rc

    def fake_run(cmd, **_kw):
        if cmd[:2] == ["powercfg", "/list"]:
            lines = [
                f"Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Dengeli){' *' if active_guid['val'] == '381b4222-f694-41f0-9685-ff5bb260df2e' else ''}",
                f"Power Scheme GUID: 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c  (Yüksek performans){' *' if active_guid['val'] == '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c' else ''}",
            ]
            return FakeProcOut("\n".join(lines))
        if cmd[:2] == ["powercfg", "/setactive"]:
            active_guid["val"] = cmd[2]
            return FakeProcOut("")
        return FakeProcOut("")

    monkeypatch.setattr(ap.subprocess, "run", fake_run)
    plans = client.get("/api/system/power-plans")
    assert plans.status_code == 200
    assert len(plans.json()["plans"]) == 2

    bad_plan = client.post("/api/system/power-plans", json={"guid": "not-a-valid-guid-string-at-all-123"})
    assert bad_plan.status_code == 400

    sw = client.post("/api/system/power-plans", json={"guid": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"})
    assert sw.status_code == 200
    assert active_guid["val"] == "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"


def test_macros_crud_and_execution(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    import modules.screen_input as si

    sent_combos: list[str] = []
    sent_texts: list[str] = []
    monkeypatch.setattr(si, "press_key_combo", lambda c: sent_combos.append(c))
    monkeypatch.setattr(si, "type_unicode_text", lambda t: sent_texts.append(t))

    lst = client.get("/api/macros")
    assert lst.status_code == 200
    assert any(m["id"] == "snip" for m in lst.json()["macros"])

    created = client.post(
        "/api/macros",
        json={"name": "E-posta İmza", "icon": "✉️", "color": "#22c55e", "kind": "snippet", "value": "saygılar@sqnova.com"},
    )
    assert created.status_code == 200
    mid = created.json()["macro"]["id"]

    run_res = client.post(f"/api/macros/{mid}/run")
    assert run_res.status_code == 200
    assert sent_texts == ["saygılar@sqnova.com"]

    run_builtin = client.post("/api/macros/snap_left/run")
    assert run_builtin.status_code == 200
    assert sent_combos == ["win+left"]

    deleted = client.delete(f"/api/macros/{mid}")
    assert deleted.status_code == 200
    assert all(m["id"] != mid for m in deleted.json()["macros"])


def test_deck_layout_templates_notes_todos(test_env):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    deck_res = client.get("/api/deck")
    assert deck_res.status_code == 200
    data = deck_res.json()
    assert len(data["catalog"]) >= 18
    assert len(data["deck"]["pages"]) == 3

    updated = client.put(
        "/api/deck",
        json={
            "active_page": "custom1",
            "pages": [{"id": "custom1", "name": "Özel", "widgets": [{"id": "w1", "type": "clock", "colSpan": 2}]}],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["deck"]["pages"][0]["widgets"][0]["colSpan"] == 2

    tpl = client.post("/api/deck/template", json={"template_id": "audio_studio"})
    assert tpl.status_code == 200
    assert tpl.json()["deck"]["pages"][0]["id"] == "audio-main"

    notes = client.put("/api/desk/notes", json={"notes": "Canlı yayın kontrol listesi"})
    assert notes.status_code == 200
    assert notes.json()["notes"] == "Canlı yayın kontrol listesi"

    todos = client.put("/api/desk/todos", json={"todos": [{"id": "t1", "text": "Mikrofonu test et", "done": True}]})
    assert todos.status_code == 200
    assert todos.json()["todos"][0]["done"] is True


def test_webhooks_incoming_secret_and_integrations_config_masking(test_env):
    _, client, cfg = test_env
    secret = cfg.integrations["webhook_secret"]

    # Unauthenticated and missing secret -> 401
    unauth = client.post("/api/webhooks/incoming", json={"title": "CI", "message": "Test"})
    assert unauth.status_code == 401

    # Valid secret -> 200 even without login session
    accepted = client.post(
        "/api/webhooks/incoming",
        headers={"X-Webhook-Secret": secret},
        json={"title": "Deploy", "message": "Render sunucu hazır", "level": "success", "source": "github", "value": "v2.0"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["event"]["title"] == "Deploy"

    client.post("/api/auth/login", json={"pin": cfg.pin})
    listed = client.get("/api/webhooks")
    assert listed.status_code == 200
    assert listed.json()["events"][0]["value"] == "v2.0"

    saved_cfg = client.put(
        "/api/integrations/config",
        json={
            "weather_city": "Ankara",
            "ping_host": "8.8.8.8",
            "obs": {"enabled": True, "host": "127.0.0.1", "port": 4455, "password": "obs-secret-password"},
            "home_assistant": {"enabled": True, "url": "http://ha.local:8123", "token": "ha-secret-token", "entities": ["light.desk"]},
        },
    )
    assert saved_cfg.status_code == 200
    body = saved_cfg.json()
    assert body["obs"]["has_password"] is True
    assert "password" not in body["obs"]
    assert body["home_assistant"]["has_token"] is True
    assert "token" not in body["home_assistant"]

    # Omitting password/token on subsequent PUT preserves existing secrets
    saved_cfg2 = client.put("/api/integrations/config", json={"weather_city": "İzmir", "obs": {"enabled": True, "password": ""}})
    assert saved_cfg2.status_code == 200
    assert cfg.integrations["obs"]["password"] == "obs-secret-password"


def test_voice_commands_phonebox_extensions(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    import modules.audio_power as ap

    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(ap, "panic_mute", lambda m: calls.append(("panic", m)) or {"muted": m})
    monkeypatch.setattr(ap, "set_mic_audio_state", lambda volume=None, muted=None: calls.append(("mic", muted)) or {"available": True, "muted": bool(muted)})
    monkeypatch.setattr(ap, "list_power_plans", lambda: [{"guid": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "name": "Yüksek performans", "active": False}])
    monkeypatch.setattr(ap, "set_power_plan", lambda g: calls.append(("plan", g)) or {"active_guid": g})

    r1 = client.post("/api/voice/command", json={"text": "Acil sessiz"})
    assert r1.status_code == 200 and r1.json()["action"] == "panic_mute"

    r2 = client.post("/api/voice/command", json={"text": "Mikrofonu kapat"})
    assert r2.status_code == 200 and r2.json()["action"] == "mic_mute"

    r3 = client.post("/api/voice/command", json={"text": "Yüksek performans moduna geç"})
    assert r3.status_code == 200 and r3.json()["action"] == "power_plan"

    assert ("panic", True) in calls
    assert ("mic", True) in calls
    assert ("plan", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c") in calls


def test_voice_compound_app_open_and_permission_approval(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    from modules import apps_commands, voice_commands, windows_mgr

    monkeypatch.setattr(voice_commands.time, "sleep", lambda _s: None)

    opened_apps: list[str] = []
    dialog_intents: list[str] = []

    def fake_open_or_focus(q: str, _cfg):
        cleaned = apps_commands._clean_app_query(q)
        opened_apps.append(cleaned)
        return {"launched": cleaned.title(), "mode": "startapp"}

    monkeypatch.setattr(apps_commands, "open_or_focus_app", fake_open_or_focus)
    monkeypatch.setattr(windows_mgr, "click_dialog_action", lambda intent="allow": dialog_intents.append(intent) or {"ok": True, "label": "Allow"})

    res1 = client.post("/api/voice/command", json={"text": "claude uygulamasını aç izin ver"})
    assert res1.status_code == 200
    assert res1.json()["ok"] is True
    assert res1.json()["steps"] == ["launch_app", "dialog_allow"]

    res2 = client.post("/api/voice/command", json={"text": "antigravity i aç izin ver"})
    assert res2.status_code == 200
    assert res2.json()["ok"] is True
    assert res2.json()["steps"] == ["launch_app", "dialog_allow"]

    res3 = client.post("/api/voice/command", json={"text": "reddet"})
    assert res3.status_code == 200 and res3.json()["action"] == "dialog_deny"

    assert opened_apps == ["claude", "antigravity"]
    assert dialog_intents == ["allow", "allow", "deny"]


def test_screen_roi_zoom_and_ws_pipelining(test_env, monkeypatch: pytest.MonkeyPatch):
    _, client, cfg = test_env
    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    token = login.json()["token"]

    import app as app_module
    from modules.screen_input import compute_zoom_roi

    l, t, r, b, roi = compute_zoom_roi(1920, 1080, zoom=2.0, cx=0.99, cy=0.01)
    assert (r - l, b - t) == (960, 540)
    assert l == 960 and t == 0
    assert roi["left"] == 0.5 and roi["top"] == 0.0 and roi["w"] == 0.5

    _mock_screen_pipeline(
        monkeypatch,
        app_module,
        b"\xff\xd8\xff\xe0zoomjpeg",
        {"left": 0.25, "top": 0.25, "w": 0.5, "h": 0.5, "zoom": 2.0, "cx": 0.5, "cy": 0.5},
    )

    with client.websocket_connect(f"/ws/screen?token={token}") as ws:
        ws.send_json({"active": True, "fps": 20, "quality": 55, "width": 900, "use_ack": True, "zoom": 2.0, "cx": 0.5, "cy": 0.5})
        roi_msg = ws.receive_json()
        assert roi_msg["type"] == "roi"
        assert roi_msg["zoom"] == 2.0
        frame1 = ws.receive_bytes()
        assert frame1.startswith(b"\xff\xd8")
        # Sliding-window pipeline allows more than 1 frame without stalling before ACK
        frame2 = ws.receive_bytes()
        assert frame2.startswith(b"\xff\xd8")
        ws.send_json({"type": "ack"})


def test_relay_binary_ws_frame_forwarding():
    import asyncio
    import json
    import socket
    import threading
    import time

    import uvicorn
    import websockets

    from relay.server import create_relay_app

    relay_app = create_relay_app("binsec", database_url="sqlite:///:memory:")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(uvicorn.Config(relay_app, host="127.0.0.1", port=port, log_level="warning"))
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()
    try:
        deadline = time.time() + 5.0
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started

        async def _exercise():
            ws_base = f"ws://127.0.0.1:{port}"
            async with websockets.connect(f"{ws_base}/relay/agent?secret=binsec") as agent_ws:
                assert json.loads(await agent_ws.recv())["t"] == "hello"
                async with websockets.connect(f"{ws_base}/ws/screen?token=abc") as client_ws:
                    open_msg = json.loads(await asyncio.wait_for(agent_ws.recv(), timeout=5.0))
                    assert open_msg["t"] == "ws_open"
                    sid_hdr = open_msg["id"].encode("ascii")[:24].ljust(24, b"\x00")
                    await agent_ws.send(b"\x01" + sid_hdr + b"\xff\xd8\xff\xe0fastframe")
                    got = await asyncio.wait_for(client_ws.recv(), timeout=5.0)
                    assert got == b"\xff\xd8\xff\xe0fastframe"

        asyncio.run(_exercise())
    finally:
        server.should_exit = True
        srv_thread.join(timeout=3.0)


def test_tray_app_helpers_and_icon_generation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import install_app
    import install_autostart as ia
    import tray_app

    out_ico = tmp_path / "sqnova.ico"
    generated = install_app.generate_app_icon(out_path=out_ico)
    assert generated.exists()
    assert generated.stat().st_size > 100

    img = tray_app.build_tray_icon_image()
    assert img.size == (64, 64)
    assert img.mode == "RGBA"

    from relay.ids import derive_pc_id

    cfg_relay = PanelConfig(port=8765, relay_url="https://sqnova-pc-relay.onrender.com/", relay_pc_secret="s" * 40)
    assert tray_app._best_share_url(cfg_relay) == f"https://sqnova-pc-relay.onrender.com/pc/{derive_pc_id('s' * 40)}"

    cfg_own = PanelConfig(port=8765, relay_url="https://my-relay.example.com", relay_secret="own")
    assert tray_app._best_share_url(cfg_own) == "https://my-relay.example.com"

    cfg_local = PanelConfig(port=8765, remote_access=False)
    assert tray_app._best_share_url(cfg_local) == "http://127.0.0.1:8765/qr"

    fake_startup = tmp_path / "Startup"
    fake_vbs = fake_startup / "PCKontrolPaneli.vbs"
    monkeypatch.setattr(ia, "STARTUP_DIR", fake_startup)
    monkeypatch.setattr(ia, "SHORTCUT_VBS", fake_vbs)
    assert ia.is_autostart_enabled() is False
    ia.install_autostart()
    assert ia.is_autostart_enabled() is True
    assert "tray_app.py" in fake_vbs.read_text(encoding="utf-16")


def test_grouped_processes_and_ai_sessions_endpoints(test_env, monkeypatch: pytest.MonkeyPatch):
    import app as app_module

    _, client, cfg = test_env
    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    assert login.status_code == 200

    monkeypatch.setattr(
        app_module,
        "list_grouped_processes",
        lambda limit=12: [
            {
                "exe": "chrome.exe",
                "name": "Chrome",
                "count": 2,
                "cpu": 12.4,
                "memory_mb": 420.5,
                "protected": False,
                "pids": [
                    {"pid": 101, "name": "chrome.exe", "cpu": 8.0, "memory_mb": 300.0, "protected": False},
                    {"pid": 102, "name": "chrome.exe", "cpu": 4.4, "memory_mb": 120.5, "protected": False},
                ],
            }
        ],
    )
    monkeypatch.setattr(
        app_module,
        "terminate_process_group",
        lambda pids: {"terminated": list(pids), "skipped": []},
    )
    monkeypatch.setattr(
        app_module,
        "list_local_ai_sessions",
        lambda: [{"id": "claude-1", "tool": "claude", "app": "Claude", "name": "demo", "status": "working", "elapsed_min": 1, "pid": 555}],
    )
    opened = []
    monkeypatch.setattr(app_module, "open_or_focus_app", lambda target, c: opened.append(target) or {"ok": True})
    monkeypatch.setattr(app_module, "click_dialog_action", lambda intent: {"ok": True, "method": "enter", "label": f"AI {intent}"})

    async def fake_markets():
        return {
            "available": True,
            "forex": [{"symbol": "USD/TRY", "price": 36.12, "change_pct": 0.25, "spark": [36.0, 36.12]}],
            "crypto": [{"symbol": "BTC", "price": 95000, "change_pct": 1.8}],
        }

    async def fake_news(limit=5):
        return {
            "available": True,
            "stories": [{"title": "SQNOVA Release", "url": "https://example.com", "score": 99, "comments": 12, "domain": "example.com"}],
        }

    monkeypatch.setattr(app_module, "get_markets_crypto", fake_markets)
    monkeypatch.setattr(app_module, "get_hacker_news", fake_news)

    r_proc = client.get("/api/processes/grouped?limit=12")
    assert r_proc.status_code == 200
    assert r_proc.json()["groups"][0]["name"] == "Chrome"

    r_kill = client.post("/api/processes/group-kill", json={"pids": [101, 102]})
    assert r_kill.status_code == 200
    assert r_kill.json()["terminated"] == [101, 102]

    r_ai = client.get("/api/desk/ai-sessions")
    assert r_ai.status_code == 200
    assert r_ai.json()["sessions"][0]["tool"] == "claude"

    r_act = client.post("/api/desk/ai-action", json={"intent": "allow", "app": "claude"})
    assert r_act.status_code == 200
    assert r_act.json()["ok"] is True
    assert opened == ["claude"]

    r_mkt = client.get("/api/desk/markets")
    assert r_mkt.status_code == 200
    assert r_mkt.json()["forex"][0]["symbol"] == "USD/TRY"

    r_news = client.get("/api/desk/news")
    assert r_news.status_code == 200
    assert r_news.json()["stories"][0]["title"] == "SQNOVA Release"


def test_phonebox_pro_template_and_m_cursor_ws(test_env, monkeypatch: pytest.MonkeyPatch):
    import app as app_module
    from PIL import Image
    import modules.screen_input as si

    _, client, cfg = test_env
    login = client.post("/api/auth/login", json={"pin": cfg.pin})
    assert login.status_code == 200
    token = login.json()["token"]

    r_tpl = client.post("/api/deck/template", json={"template_id": "phonebox_pro"})
    assert r_tpl.status_code == 200
    deck = r_tpl.json()["deck"]
    assert len(deck["pages"]) == 6
    all_types = {w["type"] for pg in deck["pages"] for w in pg.get("widgets", [])}
    for req in ("clock_hero", "system_gauges", "ai_sessions", "top_processes", "markets_crypto"):
        assert req in all_types

    moves = []
    monkeypatch.setattr(app_module, "move_mouse_relative", lambda dx, dy: moves.append((dx, dy)))
    with client.websocket_connect(f"/ws/control?token={token}") as ws:
        ws.send_json({"type": "m", "x": 12, "y": -8})
        _ = ws.receive_json()
    assert (12, -8) in moves

    img = Image.new("RGB", (100, 100), (10, 15, 25))
    si._draw_cursor_on_image(img, {"left": 0, "top": 0, "width": 1920, "height": 1080}, 0, 0, 1920, 1080)
    assert img.size == (100, 100)


def test_peripherals_scan_rgb_and_driver_binding(test_env, monkeypatch: pytest.MonkeyPatch):
    app, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    monkeypatch.setattr(app.state.peripheral_hub._chroma, "apply_color", lambda *a, **kw: {"ok": True, "endpoints": ["mouse"]})
    monkeypatch.setattr(app.state.peripheral_hub._openrgb, "is_available", lambda: False)
    monkeypatch.setattr("modules.peripherals._apply_windows_dynamic_lighting", lambda *a, **kw: True)

    scan_res = client.get("/api/peripherals")
    assert scan_res.status_code == 200
    body = scan_res.json()
    assert "devices" in body and "bridges" in body and "tuning" in body

    rgb_res = client.post(
        "/api/peripherals/rgb",
        json={"color_hex": "#ff0066", "mode": "static", "brightness": 85, "target": "all", "sync_ui": True},
    )
    assert rgb_res.status_code == 200
    assert rgb_res.json()["ok"] is True
    assert cfg.peripherals["color_hex"] == "#ff0066"

    drv_res = client.post(
        "/api/peripherals/driver/save",
        json={"role": "keyboard", "exe_path": r"C:\Drivers\MyKeyboard.exe"},
    )
    assert drv_res.status_code == 200
    assert cfg.peripherals["keyboard_driver_path"] == r"C:\Drivers\MyKeyboard.exe"





def test_global_pin_limit_blocks_ip_rotation():
    from auth import AuthManager

    auth = AuthManager(pin="123456", secret_key="k")
    auth.global_max_failures = 10
    # Rotating IPs never trips the per-IP limit, but the global ceiling kicks in.
    results = [auth.verify_pin(f"10.0.0.{i}", "000000") for i in range(10)]
    assert results[-1] == (False, auth.global_lockout_seconds)
    # Even the correct PIN from a fresh IP is refused during the global pause.
    ok, retry = auth.verify_pin("10.9.9.9", "123456")
    assert ok is False and retry > 0


def test_relay_client_ip_uses_rightmost_forwarded_entry():
    from relay.server import _CLIENT_IP_HEADERS, _client_ip_from_headers

    spoofed = {"x-forwarded-for": "1.2.3.4, 5.6.7.8, 203.0.113.9"}
    assert _client_ip_from_headers(spoofed, "10.0.0.1") == "203.0.113.9"
    assert _client_ip_from_headers({}, "10.0.0.1") == "10.0.0.1"
    for hdr in ("x-forwarded-for", "cf-connecting-ip", "x-real-ip", "true-client-ip", "forwarded"):
        assert hdr in _CLIENT_IP_HEADERS


def _orgb_v0_controller(dev_type: int, name: str, leds: int) -> bytes:
    import struct

    def s(txt: str) -> bytes:
        raw = txt.encode() + b"\x00"
        return struct.pack("<H", len(raw)) + raw

    body = struct.pack("<i", dev_type) + s(name)
    body += s("desc") + s("1.0") + s("SN") + s("HID: hid#vid_258a&pid_002a&mi_01")
    # 1 mode with 2 colours
    body += struct.pack("<H", 1) + struct.pack("<i", 0)
    body += s("Direct") + struct.pack("<9I", *range(9)) + struct.pack("<H", 2) + struct.pack("<2I", 1, 2)
    # 1 zone with a 2x2 matrix
    body += struct.pack("<H", 1) + s("Keys") + struct.pack("<4I", 1, leds, leds, leds)
    body += struct.pack("<H", 8 + 16) + struct.pack("<II", 2, 2) + struct.pack("<4I", 0, 1, 2, 3)
    body += struct.pack("<H", leds) + b"".join(s(f"L{i}") + struct.pack("<I", i) for i in range(leds))
    body += struct.pack("<H", leds) + struct.pack(f"<{leds}I", *([0] * leds))
    return struct.pack("<I", len(body) + 4) + body


def test_openrgb_parser_reads_real_led_count():
    from modules.peripherals import OpenRGBMiniClient

    info = OpenRGBMiniClient._parse_controller_summary(_orgb_v0_controller(5, "Test Keyboard", 87))
    assert info == {"type": 5, "name": "Test Keyboard", "leds": 87, "vid_pid": "258A:002A"}


def test_razer_module_not_found_reports_reason(monkeypatch: pytest.MonkeyPatch):
    from modules.peripherals import RazerChromaClient

    assert RazerChromaClient.BASE_URL.startswith("http://localhost:")
    client = RazerChromaClient()
    monkeypatch.setattr(client, "_ensure_session", lambda: "http://localhost:1/chromasdk")
    monkeypatch.setattr(client, "_put_endpoint", lambda uri, ep, payload: 126)
    monkeypatch.setattr(client, "_launch_synapse_once", lambda: False)
    monkeypatch.setattr(client, "synapse_running", lambda: True)
    res = client.apply_color(255, 0, 0)
    assert res["ok"] is False and "OpenRGB" in res["error"]


def test_openrgb_install_uses_valid_winget_id_and_tracks_result(monkeypatch: pytest.MonkeyPatch):
    import modules.peripherals as per

    hub = per.PeripheralHub()
    calls = {}
    installed = {"v": False}

    class FakeProc:
        returncode = 0

        def communicate(self):
            installed["v"] = True
            return b"Successfully installed", b""

    def fake_popen(cmd, **kw):
        calls["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(per, "_find_winget", lambda: "winget")
    monkeypatch.setattr(per, "_find_openrgb_exe", lambda: Path("C:/x/OpenRGB.exe") if installed["v"] else None)
    monkeypatch.setattr(per.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(hub, "start_openrgb_server", lambda: {"ok": True, "message": "ok"})
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: False)

    res = hub.install_openrgb_winget()
    assert res["ok"] is True
    assert calls["cmd"][calls["cmd"].index("--id") + 1] == "OpenRGB.OpenRGB"
    for t in list(per.threading.enumerate()):
        if t.name == "openrgb-install":
            t.join(timeout=2)
    st = hub.install_status()
    assert st["state"] == "done" and st["installed"] is True


def _mock_screen_pipeline(monkeypatch, app_module, jpeg: bytes, roi: dict | None = None) -> None:
    """Replace capture + encode of the /ws/screen pipeline with fakes (distinct signature per frame)."""
    import itertools
    import time as _time

    from modules.screen_input import RawGrab

    roi = roi or {"left": 0.0, "top": 0.0, "w": 1.0, "h": 1.0, "zoom": 1.0, "cx": 0.5, "cy": 0.5}
    counter = itertools.count()

    def fake_grab(**_kwargs):
        return RawGrab(bgra=b"", img=None, width=64, height=36, mon={}, left=0, top=0, crop_w=64, crop_h=36,
                       roi=dict(roi), ts=_time.monotonic())

    def fake_encode(_grab, *_args, **_kwargs):
        return jpeg, str(next(counter)).encode()

    monkeypatch.setattr(app_module, "grab_screen_raw", fake_grab)
    monkeypatch.setattr(app_module, "encode_screen_grab", fake_encode)


def test_encode_skips_unchanged_frames():
    from PIL import Image

    from modules.screen_input import RawGrab, encode_screen_grab

    img = Image.new("RGB", (320, 180), (10, 20, 30))
    grab = RawGrab(bgra=None, img=img, width=320, height=180, mon={"left": 0, "top": 0}, left=0, top=0,
                   crop_w=320, crop_h=180, roi={}, ts=0.0)
    first, sig = encode_screen_grab(grab, 50, 320, draw_cursor=False)
    assert first is not None and first[:2] == b"\xff\xd8"
    again, sig2 = encode_screen_grab(grab, 50, 320, draw_cursor=False, prev_signature=sig)
    assert again is None and sig2 == sig


def test_grab_falls_back_to_mss_when_dxgi_unavailable(monkeypatch: pytest.MonkeyPatch):
    import modules.screen_input as si

    class FakeShot:
        width, height = 4, 2
        bgra = bytes(4 * 2 * 4)

    class FakeMss:
        monitors = [{"left": 0, "top": 0, "width": 4, "height": 2}] * 2

        def grab(self, rect):
            return FakeShot()

    monkeypatch.setattr(si, "_get_mss", lambda reset=False: FakeMss())
    monkeypatch.setattr(si._DXGI, "grab", lambda mon, region: None)
    grab = si.grab_screen_raw(1)
    assert isinstance(grab.bgra, bytes) and (grab.width, grab.height) == (4, 2)


def test_steelseries_gamesense_binds_and_sends_color(tmp_path: Path):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from modules.peripherals import SteelSeriesGameSenseClient

    calls: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    props = tmp_path / "coreProps.json"
    props.write_text(json.dumps({"address": f"127.0.0.1:{server.server_port}"}), encoding="utf-8")
    try:
        client = SteelSeriesGameSenseClient(core_props=props)
        assert client.apply_color(255, 10, 0, target="keyboard") == {"ok": True}
        assert client.apply_color(0, 0, 255, target="keyboard") == {"ok": True}
        paths = [c[0] for c in calls]
        assert paths.count("/bind_game_event") == 1  # bound once, reused
        bind = next(b for pth, b in calls if pth == "/bind_game_event")
        assert bind["handlers"][0]["device-type"] == "rgb-per-key-zones"
        events = [b for pth, b in calls if pth == "/game_event"]
        assert events[0]["data"]["frame"]["sq-color"] == {"red": 255, "green": 10, "blue": 0}
        assert events[0]["data"]["value"] != events[1]["data"]["value"]
        client.close()
    finally:
        server.shutdown()

    missing = SteelSeriesGameSenseClient(core_props=tmp_path / "none.json")
    assert missing.apply_color(1, 2, 3) == {"ok": False, "skipped": True}


def test_logitech_led_sdk_uses_percentages(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    import modules.peripherals as per

    seen = {}

    class Fn:
        def __init__(self, name, ret=True):
            self.name, self.ret, self.restype = name, ret, None

        def __call__(self, *args):
            seen.setdefault(self.name, []).append(args)
            return self.ret

    class FakeDll:
        def __init__(self, path):
            for n in ("LogiLedInit", "LogiLedSetTargetDevice", "LogiLedSetLighting", "LogiLedShutdown"):
                setattr(self, n, Fn(n))

    dll = tmp_path / "sdk_legacy_led_x64.dll"
    dll.write_bytes(b"MZ")
    monkeypatch.setattr(per.ctypes, "CDLL", FakeDll)
    monkeypatch.setattr(per.time, "sleep", lambda s: None)
    client = per.LogitechLedClient(dll_finder=lambda: dll)
    assert client.apply_color(255, 128, 0) == {"ok": True}
    assert seen["LogiLedSetLighting"][-1] == (100, 50, 0)
    assert seen["LogiLedSetTargetDevice"][0] == (7,)
    client.close()
    assert "LogiLedShutdown" in seen

    absent = per.LogitechLedClient(dll_finder=lambda: None)
    assert absent.apply_color(1, 2, 3) == {"ok": False, "skipped": True}


def test_openrgb_non_usb_devices_listed_and_admin_start(monkeypatch: pytest.MonkeyPatch):
    import modules.peripherals as per

    hub = per.PeripheralHub()
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: True)
    monkeypatch.setattr(
        hub._openrgb,
        "list_controllers",
        lambda: [{"type": 2, "name": "MSI GeForce RTX 3060", "leds": 4, "vid_pid": ""},
                 {"type": 0, "name": "MSI MAG B550", "leds": 6, "vid_pid": "1462:7C56"}],
    )
    monkeypatch.setattr(hub._chroma, "is_listening", lambda: False)
    monkeypatch.setattr(hub._chroma, "is_installed_or_listening", lambda: False)
    monkeypatch.setattr(hub._steelseries, "is_installed", lambda: False)
    monkeypatch.setattr(hub._logitech, "is_installed", lambda: False)
    monkeypatch.setattr(per, "_has_msi_gpu", lambda: True)
    res = hub.scan(force=True)
    names = {d["model"]: d for d in res["devices"]}
    assert names["MSI GeForce RTX 3060"]["brand"] == "Ekran Kartı"
    assert names["MSI MAG B550"]["control"] == "openrgb"
    assert "Yönetici" in res["note"]

    monkeypatch.setattr(per, "_find_openrgb_exe", lambda: None)
    assert hub.start_openrgb_server(admin=True)["ok"] is False


def test_device_approval_flow_and_revocation(test_env):
    app, client, cfg = test_env
    store = app.state.device_store
    store._prompt = lambda *a, **k: None  # never pop a real dialog during tests
    store._close_prompt = lambda title: None
    remote = {"X-Forwarded-For": "203.0.113.7", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1"}

    # A device on the PC itself is approved immediately.
    local_tok = client.post("/api/auth/login", json={"pin": cfg.pin}).json()["token"]
    hdr = {"Authorization": f"Bearer {local_tok}"}

    # A remote device must wait for approval.
    from fastapi.testclient import TestClient
    phone = TestClient(app)
    res = phone.post("/api/auth/login", json={"pin": cfg.pin}, headers=remote)
    assert res.status_code == 202 and res.json()["pending"] is True
    rid = res.json()["request_id"]
    assert phone.get(f"/api/auth/pending/{rid}").json()["status"] == "pending"
    assert phone.get("/api/system").status_code == 401

    # The already paired device sees and approves it.
    pend = client.get("/api/devices", headers=hdr).json()["pending"]
    assert pend and pend[0]["name"].startswith("iPhone")
    assert client.post(f"/api/devices/pending/{rid}/approve", headers=hdr).json()["status"] == "approved"
    got = phone.get(f"/api/auth/pending/{rid}").json()
    assert got["status"] == "approved"
    phone_tok = got["token"]
    assert phone.get(f"/api/auth/pending/{rid}").status_code == 410  # token handed out once
    phone_hdr = {"Authorization": f"Bearer {phone_tok}"}
    assert phone.get("/api/system", headers=phone_hdr).status_code == 200

    # Revoking the phone logs it out.
    devices = client.get("/api/devices", headers=hdr).json()
    phone_dev = next(d for d in devices["devices"] if d["id"] != devices["current"])
    assert client.post(f"/api/devices/{phone_dev['id']}/revoke", headers=hdr).json()["ok"]
    phone.cookies.clear()
    assert phone.get("/api/system", headers=phone_hdr).status_code == 401


def test_device_denied_legacy_tokens_and_settings_guard(test_env):
    app, client, cfg = test_env
    store = app.state.device_store
    store._prompt = lambda *a, **k: None
    store._close_prompt = lambda title: None
    remote = {"X-Forwarded-For": "198.51.100.4"}

    rid = client.post("/api/auth/login", json={"pin": cfg.pin}, headers=remote).json()["request_id"]
    store.decide(rid, False)
    assert client.get(f"/api/auth/pending/{rid}").status_code == 403

    # Tokens from before device pairing still work until legacy sessions are revoked.
    legacy = app.state.auth.create_session_token()
    lh = {"Authorization": f"Bearer {legacy}"}
    assert client.get("/api/system", headers=lh).status_code == 200
    assert client.post("/api/devices/legacy/revoke", headers=lh).json()["ok"]
    client.cookies.clear()
    assert client.get("/api/system", headers=lh).status_code == 401

    tok = client.post("/api/auth/login", json={"pin": cfg.pin}).json()["token"]
    th = {"Authorization": f"Bearer {tok}", **remote}
    assert client.post("/api/devices/settings", json={"require_device_approval": False}, headers=th).status_code == 403
    assert cfg.require_device_approval is True


def test_shared_relay_keeps_multiple_pcs_apart():
    import asyncio
    import base64
    import json
    import socket
    import threading
    import time

    import httpx
    import uvicorn
    import websockets

    from relay.ids import derive_pc_id
    from relay.server import create_relay_app

    relay_app = create_relay_app("", database_url="sqlite:///:memory:")  # shared relay, no legacy secret
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(relay_app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    sec_home, sec_work = "h" * 43, "w" * 43
    id_home, id_work = derive_pc_id(sec_home), derive_pc_id(sec_work)
    try:
        deadline = time.time() + 5.0
        while not server.started and time.time() < deadline:
            time.sleep(0.05)

        async def answer(agent, body: bytes):
            msg = json.loads(await asyncio.wait_for(agent.recv(), timeout=5.0))
            assert msg["t"] == "http_req"
            await agent.send(json.dumps({"t": "http_res", "id": msg["id"], "status": 200,
                                         "headers": [["content-type", "text/plain"]],
                                         "body_b64": base64.b64encode(body).decode()}))

        async def run():
            base, ws_base = f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}"
            async with httpx.AsyncClient(timeout=5.0) as client:
                # Short secrets are refused on the shared relay.
                with pytest.raises(Exception):
                    async with websockets.connect(f"{ws_base}/relay/agent?secret=short") as ws:
                        await ws.recv()
                # No PC chosen yet -> PC list page.
                root = await client.get(f"{base}/")
                assert root.status_code == 302 and root.headers["location"] == "/pcs"
                assert "Bilgisayarlarım" in (await client.get(f"{base}/pcs")).text

                async with websockets.connect(f"{ws_base}/relay/agent?secret={sec_home}") as home, \
                        websockets.connect(f"{ws_base}/relay/agent?secret={sec_work}") as work:
                    assert json.loads(await home.recv()) == {"t": "hello", "pc_id": id_home, "owner": None}
                    assert json.loads(await work.recv()) == {"t": "hello", "pc_id": id_work, "owner": None}
                    st = (await client.get(f"{base}/relay/status", params={"ids": f"{id_home},{id_work},{'0' * 20}"})).json()
                    assert st["online"] == {id_home: True, id_work: True, "0" * 20: False}

                    # /pc/<id>/... selects the PC via cookie and continues at the same path.
                    sel = await client.get(f"{base}/pc/{id_work}/pair", params={"code": "abc"})
                    assert sel.status_code == 302 and sel.headers["location"] == "/pair?code=abc"
                    assert client.cookies.get("sq_pc") == id_work
                    t = asyncio.create_task(client.get(f"{base}/api/health"))
                    await answer(work, b"work-pc")
                    assert (await t).text == "work-pc"

                    await client.get(f"{base}/pc/{id_home}/")
                    t = asyncio.create_task(client.get(f"{base}/api/health"))
                    await answer(home, b"home-pc")
                    assert (await t).text == "home-pc"

        asyncio.run(run())
    finally:
        server.should_exit = True
        th.join(timeout=3.0)


def test_phone_apps_hub_and_direct_hid_rgb(test_env, monkeypatch: pytest.MonkeyPatch):
    app, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    pa = client.get("/api/phone-apps")
    assert pa.status_code == 200
    body = pa.json()
    assert "running" in body and "apps" in body
    assert len(body["apps"]) >= 5

    monkeypatch.setattr(
        app.state.peripheral_hub._direct_hid,
        "apply_color",
        lambda *a, **kw: {"ok": True, "count": 2, "devices": ["Razer Mamba Elite", "RGB Mekanik Klavye (258A:002A)"]},
    )
    rgb = client.post(
        "/api/peripherals/rgb",
        json={"color_hex": "#00f5a0", "mode": "static", "brightness": 100, "target": "all", "sync_ui": True},
    )
    assert rgb.status_code == 200
    assert rgb.json()["sync"]["changed"] is True
    assert rgb.json()["sync"]["direct_hid"]["count"] == 2


def test_gamepower_sense_tkl_packets_and_backend_dedup(monkeypatch: pytest.MonkeyPatch):
    import json
    import modules.peripherals as per

    # 1) 2.4G packet layout (33 bytes, checksum, static/off/spectrum, no double-dimming)
    pkt_static = per.DirectUsbHidRgbClient._build_gamepower_24g_packet(10, 200, 30, brightness=40, off=False, mode="static")
    assert len(pkt_static) == 33
    assert pkt_static[0:5] == bytes([0x00, 0x05, 0x10, 0x00, 0x01])
    assert pkt_static[5:8] == bytes([10, 200, 30])
    assert pkt_static[12] == 0 and pkt_static[13] == 5 and pkt_static[14] == 3
    assert pkt_static[18:20] == bytes([0xAA, 0x55])
    assert pkt_static[32] == (sum(pkt_static[:32]) & 0xFF)

    pkt_off = per.DirectUsbHidRgbClient._build_gamepower_24g_packet(255, 255, 255, brightness=100, off=True, mode="static")
    assert pkt_off[4] == 0 and pkt_off[18:20] == bytes([0xAA, 0x55])
    assert pkt_off[32] == (sum(pkt_off[:32]) & 0xFF)

    pkt_spec = per.DirectUsbHidRgbClient._build_gamepower_24g_packet(0, 0, 0, brightness=80, off=False, mode="spectrum")
    assert pkt_spec[4] == 8 and pkt_spec[12] == 1 and pkt_spec[13] == 4
    assert pkt_spec[32] == (sum(pkt_spec[:32]) & 0xFF)

    # 2) Backend deduplication: Chroma owning 1532 + Direct HID owning 05AC:024F => OpenRGB skips both
    hub = per.PeripheralHub()
    seen: dict[str, object] = {}
    monkeypatch.setattr(per, "_is_windows_lighting_blocking_razer", lambda: False)
    monkeypatch.setattr(per, "_is_razer_chroma_apps_enabled", lambda: True)
    monkeypatch.setattr(hub._chroma, "apply_color", lambda *a, **kw: {"ok": True, "endpoints": ["mouse"]})
    monkeypatch.setattr(
        hub._direct_hid,
        "apply_color",
        lambda *a, **kw: (
            seen.update({"hid_skip": kw.get("skip_vids")})
            or {"ok": True, "count": 1, "devices": ["GamePower Sense TKL"], "vid_pids": ["05AC:024F"]}
        ),
    )
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: True)
    monkeypatch.setattr(
        hub._openrgb,
        "apply_color",
        lambda *a, **kw: (
            seen.update({"orgb_skip_vp": kw.get("skip_vid_pids"), "orgb_skip_v": kw.get("skip_vids")})
            or {"ok": True, "count": 1, "devices": ["Corsair Vengeance RGB DDR5"]}
        ),
    )
    monkeypatch.setattr(hub._steelseries, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._logitech, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._msi_gpu, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(per, "_apply_windows_dynamic_lighting", lambda *a, **kw: True)

    try:
        res = hub.apply_sync("#00f5a0", mode="static", brightness=100, target="all")
        assert res["sync"]["changed"] is True
        assert seen["hid_skip"] == {"1532"}
        assert seen["orgb_skip_vp"] == {"05AC:024F"}
        assert seen["orgb_skip_v"] == {"1532"}
    finally:
        hub.shutdown()

    # 3) Scan classification: GamePower 2.4G keyboard, Razer Cobra Pro mouse, 0-LED OpenRGB pending
    fake_pnp = {
        "pnp": [
            {"Class": "Keyboard", "FriendlyName": "HID Keyboard Device", "InstanceId": r"HID\VID_1532&PID_00B0&MI_01\1"},
            {"Class": "Mouse", "FriendlyName": "Razer Cobra Pro", "InstanceId": r"HID\VID_1532&PID_00B0&MI_00\2"},
            {"Class": "Mouse", "FriendlyName": "HID uyumlu fare", "InstanceId": r"HID\VID_05AC&PID_024F&MI_01\3"},
            {"Class": "Keyboard", "FriendlyName": "HID Klavye Aygıtı", "InstanceId": r"HID\VID_05AC&PID_024F&MI_00\4"},
        ],
        "apps": [],
        "icue": True,
    }

    class FakeProc:
        stdout = json.dumps(fake_pnp).encode("utf-8")

    monkeypatch.setattr(per.os, "name", "nt")
    monkeypatch.setattr(per.subprocess, "run", lambda *a, **kw: FakeProc())
    monkeypatch.setattr(
        hub._direct_hid,
        "supported_vid_pids",
        lambda: {"05AC:024F": "gamepower_24g_hid", "1532:00B0": "razer_hid"},
    )
    monkeypatch.setattr(hub._chroma, "is_listening", lambda: True)
    monkeypatch.setattr(hub._chroma, "synapse_running", lambda: True)
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: True)
    monkeypatch.setattr(
        hub._openrgb,
        "list_controllers",
        lambda: [
            {"type": 5, "name": "Keychron Gaming Keyboard 1", "leds": 84, "vid_pid": "05AC:024F"},
            {"type": 0, "name": "MSI MYSTIC LIGHT", "leds": 0, "vid_pid": "0DB0:0076"},
            {"type": 1, "name": "Corsair Vengeance RGB DDR5", "leds": 10, "vid_pid": ""},
        ],
    )
    monkeypatch.setattr(hub._steelseries, "is_installed", lambda: False)
    monkeypatch.setattr(hub._logitech, "is_installed", lambda: False)
    monkeypatch.setattr(per, "_has_msi_gpu", lambda: False)

    scan = hub.scan(force=True)
    by_id = {d["id"]: d for d in scan["devices"]}
    assert by_id["05AC:024F"]["model"] == "GamePower Sense TKL"
    assert by_id["05AC:024F"]["category"] == "keyboard"
    assert by_id["05AC:024F"]["control"] == "direct_hid"
    assert by_id["1532:00B0"]["model"] == "Razer Cobra Pro (Kablosuz)"
    assert by_id["1532:00B0"]["category"] == "mouse"
    assert by_id["1532:00B0"]["control"] == "razer_chroma"
    assert by_id["0DB0:0076"]["control"] == "pending"
    assert "iCUE" in scan["note"]


def test_openrgb_resize_zero_led_zone_custom_mode_and_wdl_razer_routing(monkeypatch: pytest.MonkeyPatch):
    import socket
    import struct
    import threading
    import modules.peripherals as per

    def _s(txt: str) -> bytes:
        raw = txt.encode() + b"\x00"
        return struct.pack("<H", len(raw)) + raw

    def _build_ctrl(dev_type: int, name: str, vid_pid: str, zones: list[tuple[str, int, int, int]], leds: int, modes: list[tuple[str, int]], active_mode: int) -> bytes:
        body = struct.pack("<i", dev_type) + _s(name) + _s("desc") + _s("1.0") + _s("SN") + _s(f"HID: hid#{vid_pid}")
        body += struct.pack("<H", len(modes)) + struct.pack("<i", active_mode)
        for mname, cmode in modes:
            body += _s(mname) + struct.pack("<9I", 0, 0x20, 0, 0, 0, 0, 0, 0, cmode) + struct.pack("<H", 0)
        body += struct.pack("<H", len(zones))
        for zname, zmin, zmax, zcnt in zones:
            body += _s(zname) + struct.pack("<4I", 1, zmin, zmax, zcnt) + struct.pack("<H", 0)
        body += struct.pack("<H", leds) + b"".join(_s(f"L{i}") + struct.pack("<I", i) for i in range(leds))
        body += struct.pack("<H", leds) + struct.pack(f"<{leds}I", *([0] * leds))
        return struct.pack("<I", len(body) + 4) + body

    state = {"z_sizes": [0, 0]}
    pkts_seen: list[tuple[int, int, bytes]] = []

    def _msi_data() -> bytes:
        total = sum(state["z_sizes"])
        zones = [("JARGB 1", 0, 240, state["z_sizes"][0]), ("JARGB 2", 0, 240, state["z_sizes"][1])]
        return _build_ctrl(0, "MSI MYSTIC LIGHT", "vid_0db0&pid_0076", zones, total, [("Direct", 1)], 0)

    def _ram_data() -> bytes:
        return _build_ctrl(1, "Corsair Vengeance RGB DDR5", "", [("DRAM", 10, 10, 10)], 10, [("Direct", 1), ("Custom", 1)], 0)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def _serve() -> None:
        conn, _ = srv.accept()
        with conn:
            while True:
                hdr = conn.recv(16)
                if len(hdr) < 16:
                    break
                _, dev_idx, pkt_id, length = struct.unpack("<4sIII", hdr)
                payload = conn.recv(length) if length else b""
                pkts_seen.append((dev_idx, pkt_id, payload))
                if pkt_id == per._ORGB_REQ_CONTROLLER_COUNT:
                    conn.sendall(struct.pack("<4sIII", b"ORGB", 0, 0, 4) + struct.pack("<I", 2))
                elif pkt_id == per._ORGB_REQ_CONTROLLER_DATA:
                    cdata = _msi_data() if dev_idx == 0 else _ram_data()
                    conn.sendall(struct.pack("<4sIII", b"ORGB", dev_idx, 1, len(cdata)) + cdata)
                elif pkt_id == per._ORGB_RESIZE_ZONE and dev_idx == 0:
                    zidx, new_sz = struct.unpack("<ii", payload)
                    state["z_sizes"][zidx] = new_sz

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    try:
        cli = per.OpenRGBMiniClient(port=port)
        res = cli.apply_color(0, 245, 160, target="all", prefer_persistent_mode=True)
        assert res == {"ok": True, "count": 2, "devices": ["MSI MYSTIC LIGHT", "Corsair Vengeance RGB DDR5"]}
        assert state["z_sizes"] == [60, 60]
        assert any(dev == 0 and pid == per._ORGB_RESIZE_ZONE for dev, pid, _ in pkts_seen)
        assert any(dev == 0 and pid == per._ORGB_UPDATE_LEDS and struct.unpack_from("<H", pl, 4)[0] == 120 for dev, pid, pl in pkts_seen)
        assert any(dev == 1 and pid == per._ORGB_UPDATE_MODE for dev, pid, _ in pkts_seen)
    finally:
        srv.close()
        t.join(timeout=2)

    # WDL blocking Razer: Chroma ok=True must NOT suppress 1532 from OpenRGB when OpenRGB is available
    hub = per.PeripheralHub()
    calls: dict[str, object] = {}
    monkeypatch.setattr(per, "_is_windows_lighting_blocking_razer", lambda: True)
    monkeypatch.setattr(hub._chroma, "apply_color", lambda *a, **kw: {"ok": True, "endpoints": ["mouse"]})
    monkeypatch.setattr(
        hub._direct_hid,
        "apply_color",
        lambda *a, **kw: calls.update({"hid_skip": kw.get("skip_vids")}) or {"ok": False, "count": 0, "devices": [], "vid_pids": []},
    )
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: True)
    monkeypatch.setattr(
        hub._openrgb,
        "apply_color",
        lambda *a, **kw: calls.update({"orgb_skip": kw.get("skip_vids")}) or {"ok": True, "count": 1, "devices": ["Razer Cobra Pro"]},
    )
    monkeypatch.setattr(hub._steelseries, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._logitech, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._msi_gpu, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(per, "_apply_windows_dynamic_lighting", lambda *a, **kw: True)

    out = hub._push_single_rgb(0, 245, 160, 100, "mouse")
    assert out["razer_chroma"].get("blocked_by_windows_lighting") is True
    assert calls["hid_skip"] == {"1532"}
    assert calls["orgb_skip"] == set()

    # And when OpenRGB is NOT available, Direct HID receives 1532 (not skipped)
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: False)
    hub._push_single_rgb(0, 245, 160, 100, "mouse")
    assert calls["hid_skip"] == set()


def test_msi_800_packet_layout():
    from modules.peripherals import DirectUsbHidRgbClient

    pkt = DirectUsbHidRgbClient._build_msi_800_packet(0, 245, 160, brightness=100, off=False, mode="static", store=True)
    assert len(pkt) == 290
    assert pkt[0] == 0x50
    assert pkt[289] == 1
    for area in range(18):
        off = 1 + area * 16
        assert pkt[off] == 2  # Steady
        assert bytes(pkt[off + 1 : off + 4]) == bytes([0, 245, 160])
        assert bytes(pkt[off + 4 : off + 13]) == bytes([0, 245, 160] * 3)
        assert pkt[off + 13] == 0
        assert pkt[off + 14] == 0xB5  # SelectAll=1, ColorSelection=1 (User), Brightness=5, Speed=1
        assert pkt[off + 15] == 100

    wave = DirectUsbHidRgbClient._build_msi_800_packet(0, 0, 0, brightness=60, off=False, mode="spectrum", store=False)
    assert wave[1] == 1
    assert wave[15] == 0x8D
    assert wave[289] == 0

    turned_off = DirectUsbHidRgbClient._build_msi_800_packet(255, 255, 255, brightness=0, off=True, store=False)
    assert turned_off[1] == 0
    assert turned_off[15] == 0xA1
    assert bytes(turned_off[2:5]) == b"\x00\x00\x00"

    # Gen2 302-byte report (0x90..0x93)
    empty_g2 = bytes([0x90] + [0xFF] * 301)
    assert DirectUsbHidRgbClient._build_msi_800_gen2_packet(empty_g2, 0, 245, 160) is None

    cur = bytearray([0x91] + [0xFF] * 301)
    # Strip 0: fid=0x3C000000, mode=1, LED_Num=8
    cur[1:5] = b"\x00\x00\x00\x3c"
    cur[5] = 1
    cur[20] = 8
    g2 = DirectUsbHidRgbClient._build_msi_800_gen2_packet(bytes(cur), 0, 245, 160, brightness=100, store=True)
    assert g2 is not None and len(g2) == 302
    assert g2[1:5] == b"\x00\x00\x00\x3c"
    assert g2[5] == 2  # Steady
    assert g2[6:18] == bytes([0, 245, 160] * 4)
    assert g2[18] == 0
    assert g2[19] == 0xB5
    assert g2[20] == 8  # LED_Num preserved
    assert g2[21:25] == b"\xff\xff\xff\xff"  # unused strip untouched
    assert g2[301] == 1


def test_peripheral_scan_case_categories_gpu_and_conflicts(monkeypatch):
    import json
    import modules.peripherals as per

    hub = per.PeripheralHub()
    fake_ps = json.dumps(
        {
            "pnp": [
                {"Class": "HIDClass", "FriendlyName": "HID uyumlu aygıt", "InstanceId": r"HID\VID_0DB0&PID_0076\1"},
                {"Class": "Mouse", "FriendlyName": "Razer Cobra Pro", "InstanceId": r"HID\VID_1532&PID_00AF\2"},
            ],
            "gpus": [
                {"FriendlyName": "AMD Radeon(TM) Graphics", "InstanceId": r"PCI\VEN_1002&DEV_164E&SUBSYS_7E811462&REV_C3\1"},
                {"FriendlyName": "NVIDIA GeForce RTX 5060 Ti", "InstanceId": r"PCI\VEN_10DE&DEV_2D04&SUBSYS_53611462&REV_A1\1"},
            ],
            "apps": [],
            "icue": True,
            "ledkeeper": False,
        }
    ).encode("utf-8")

    class _Proc:
        stdout = fake_ps

    monkeypatch.setattr(per.subprocess, "run", lambda *a, **kw: _Proc())
    monkeypatch.setattr(per, "_is_windows_lighting_blocking_razer", lambda: True)
    monkeypatch.setattr(hub._direct_hid, "supported_vid_pids", lambda: {"0DB0:0076": "msi_800_hid"})
    monkeypatch.setattr(hub._chroma, "is_listening", lambda: True)
    monkeypatch.setattr(hub._chroma, "synapse_running", lambda: True)
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: True)
    monkeypatch.setattr(
        hub._openrgb,
        "list_controllers",
        lambda: [{"type": 1, "name": "Corsair Vengeance RGB DDR5", "leds": 20, "vid_pid": ""}],
    )
    monkeypatch.setattr(hub._msi_lk, "is_available", lambda: True)
    monkeypatch.setattr(hub._msi_lk, "find_ledkeeper_exe", lambda: Path(r"C:\Program Files (x86)\MSI\LEDKeeper2.exe"))
    monkeypatch.setattr(hub._msi_gpu, "detect_gpu", lambda force=False: None)
    monkeypatch.setattr(per, "_is_razer_chroma_apps_enabled", lambda: True)

    res = hub.scan(force=True)
    by_cat = {d["category"]: d for d in res["devices"]}
    assert by_cat["motherboard"]["control"] == "direct_hid"
    assert by_cat["ram"]["model"] == "Corsair Vengeance RGB DDR5"
    assert by_cat["gpu"]["model"] == "NVIDIA GeForce RTX 5060 Ti"
    assert not any("Radeon(TM) Graphics" in d["model"] for d in res["devices"])
    assert by_cat["gpu"]["control"] == "pending"

    conflict_ids = {c["id"] for c in res["conflicts"]}
    assert {"razer_wdl", "corsair_icue", "msi_ledkeeper"}.issubset(conflict_ids)
    assert "msi_mystic_light_override" not in conflict_ids


def test_msi_mystic_light_override_conflict_and_lightkeeper_skip(monkeypatch):
    import json
    import modules.peripherals as per

    hub = per.PeripheralHub()
    fake_ps = json.dumps(
        {
            "pnp": [{"Class": "HIDClass", "FriendlyName": "HID", "InstanceId": r"HID\VID_0DB0&PID_0076\1"}],
            "gpus": [],
            "apps": [],
            "icue": False,
            "ledkeeper": True,
            "msiml": True,
        }
    ).encode("utf-8")

    class _Proc:
        stdout = fake_ps
        returncode = 0

    monkeypatch.setattr(per.subprocess, "run", lambda *a, **kw: _Proc())
    monkeypatch.setattr(hub._direct_hid, "supported_vid_pids", lambda: {"0DB0:0076": "msi_800_hid"})
    monkeypatch.setattr(hub._chroma, "is_listening", lambda: False)
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: False)
    monkeypatch.setattr(hub._msi_lk, "is_available", lambda: True)
    monkeypatch.setattr(hub._msi_lk, "find_ledkeeper_exe", lambda: None)
    monkeypatch.setattr(hub._msi_gpu, "detect_gpu", lambda force=False: None)

    res = hub.scan(force=True)
    conflict = next(c for c in res["conflicts"] if c["id"] == "msi_mystic_light_override")
    assert conflict["action"] == "stop_msi_mystic_light"

    calls: list[list[str]] = []
    monkeypatch.setattr(per.subprocess, "run", lambda args, **kw: calls.append(list(args)) or _Proc())
    fixed = hub.fix_conflict("stop_msi_mystic_light")
    assert fixed["ok"] is True
    assert ["sc.exe", "stop", "Mystic_Light_Service"] in calls
    assert ["taskkill", "/F", "/IM", "LEDKeeper2.exe"] in calls

    # When board (HID) and GPU (I2C) are driven directly, LightKeeper must not be poked.
    lk_calls: list[int] = []
    monkeypatch.setattr(per, "_is_windows_lighting_blocking_razer", lambda: False)
    monkeypatch.setattr(per, "_is_razer_chroma_apps_enabled", lambda: True)
    monkeypatch.setattr(hub._chroma, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(
        hub._direct_hid, "apply_color", lambda *a, **kw: {"ok": True, "count": 1, "devices": ["MSI"], "vid_pids": ["0DB0:0076"]}
    )
    monkeypatch.setattr(hub._steelseries, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._logitech, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._msi_gpu, "apply_color", lambda *a, **kw: {"ok": True, "devices": ["RTX"]})
    monkeypatch.setattr(hub._msi_lk, "apply_color", lambda *a, **kw: lk_calls.append(1) or {"ok": True})
    out = hub._push_single_rgb(255, 255, 255, 100, "case", write_registry=False)
    assert lk_calls == []
    assert out["msi_lightkeeper"]["skipped"] is True


def test_api_peripherals_fix_conflict_and_case_target(test_env, monkeypatch):
    app, client, cfg = test_env
    client.post("/api/auth/login", json={"pin": cfg.pin})

    # Invalid action -> 400 ValueError
    bad = client.post("/api/peripherals/fix-conflict", json={"action": "unknown_fix"})
    assert bad.status_code == 400

    # Valid target='case' should be accepted cleanly without hitting live hardware
    monkeypatch.setattr(app.state.peripheral_hub._chroma, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(app.state.peripheral_hub._direct_hid, "apply_color", lambda *a, **kw: {"ok": True, "count": 1, "devices": ["MSI MYSTIC LIGHT"], "vid_pids": ["0DB0:0076"]})
    monkeypatch.setattr(app.state.peripheral_hub._msi_gpu, "apply_color", lambda *a, **kw: {"ok": True, "devices": ["NVIDIA GeForce RTX 5060 Ti"]})
    monkeypatch.setattr(app.state.peripheral_hub._openrgb, "is_available", lambda: False)
    monkeypatch.setattr("modules.peripherals._apply_windows_dynamic_lighting", lambda *a, **kw: True)

    rgb_res = client.post(
        "/api/peripherals/rgb",
        json={"color_hex": "#00f5a0", "mode": "static", "brightness": 100, "target": "case"},
    )
    assert rgb_res.status_code == 200
    assert rgb_res.json()["state"]["target"] == "case"

    # Valid conflict action dispatches cleanly
    monkeypatch.setattr(app.state.peripheral_hub, "fix_conflict", lambda action: {"ok": True, "message": f"fixed:{action}"})
    ok = client.post("/api/peripherals/fix-conflict", json={"action": "close_icue"})
    assert ok.status_code == 200
    assert ok.json() == {"ok": True, "message": "fixed:close_icue"}


def test_razer_chroma_connect_disabled_routing_and_msi_gpu_i2c_scan(monkeypatch):
    import json
    import modules.peripherals as per

    hub = per.PeripheralHub()
    calls: dict[str, object] = {}
    monkeypatch.setattr(per, "_is_windows_lighting_blocking_razer", lambda: False)
    monkeypatch.setattr(per, "_is_razer_chroma_apps_enabled", lambda: False)
    monkeypatch.setattr(hub._chroma, "apply_color", lambda *a, **kw: {"ok": True, "endpoints": ["mouse"]})
    monkeypatch.setattr(
        hub._direct_hid,
        "apply_color",
        lambda *a, **kw: calls.update({"hid_skip": kw.get("skip_vids")}) or {"ok": False, "count": 0, "devices": [], "vid_pids": []},
    )
    monkeypatch.setattr(hub._openrgb, "is_available", lambda: True)
    monkeypatch.setattr(
        hub._openrgb,
        "apply_color",
        lambda *a, **kw: calls.update({"orgb_skip": kw.get("skip_vids")}) or {"ok": True, "count": 1, "devices": ["Razer Cobra Pro"]},
    )
    monkeypatch.setattr(hub._steelseries, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._logitech, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._msi_gpu, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._msi_lk, "apply_color", lambda *a, **kw: {"ok": False, "skipped": True})
    monkeypatch.setattr(hub._msi_gpu, "apply_color", lambda *a, **kw: {"ok": True, "devices": ["NVIDIA GeForce RTX 5060 Ti"]})
    monkeypatch.setattr(per, "_apply_windows_dynamic_lighting", lambda *a, **kw: True)

    out = hub._push_single_rgb(0, 245, 160, 100, "all")
    assert out["razer_chroma"].get("chroma_connect_disabled") is True
    assert calls["hid_skip"] == {"1532"}
    assert calls["orgb_skip"] == set()
    assert out["msi_gpu_i2c"] == {"ok": True, "devices": ["NVIDIA GeForce RTX 5060 Ti"]}

    fake_ps = json.dumps(
        {
            "pnp": [{"Class": "Mouse", "FriendlyName": "Razer Cobra Pro", "InstanceId": r"HID\VID_1532&PID_00B0\1"}],
            "gpus": [{"FriendlyName": "NVIDIA GeForce RTX 5060 Ti", "InstanceId": r"PCI\VEN_10DE&DEV_2D04&SUBSYS_53611462&REV_A1\1"}],
            "apps": [],
            "icue": False,
            "ledkeeper": False,
        }
    ).encode("utf-8")

    class _Proc:
        stdout = fake_ps

    monkeypatch.setattr(per.subprocess, "run", lambda *a, **kw: _Proc())
    monkeypatch.setattr(hub._direct_hid, "supported_vid_pids", lambda: {"1532:00B0": "razer_hid"})
    monkeypatch.setattr(hub._chroma, "is_listening", lambda: True)
    monkeypatch.setattr(hub._chroma, "synapse_running", lambda: True)
    monkeypatch.setattr(hub._openrgb, "list_controllers", lambda: [{"type": 6, "name": "Razer Cobra Pro", "leds": 11, "vid_pid": "1532:00B0"}])
    monkeypatch.setattr(hub._msi_gpu, "detect_gpu", lambda force=False: {"name": "NVIDIA GeForce RTX 5060 Ti", "vid": "10DE", "pid": "2D04", "handle": 1})

    sc = hub.scan(force=True)
    by_cat = {d["category"]: d for d in sc["devices"]}
    assert by_cat["mouse"]["control"] == "openrgb"
    assert by_cat["gpu"]["control"] == "msi_gpu_i2c"
    c_ids = {c["id"] for c in sc["conflicts"]}
    assert "razer_chroma_disabled" in c_ids
    assert "msi_ledkeeper" not in c_ids



