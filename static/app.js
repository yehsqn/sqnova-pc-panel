(() => {
  const $ = (id) => document.getElementById(id);

  const savedSens = Number(localStorage.getItem("pc_panel_touch_sens") || "4.5");
  const state = {
    controlWs: null,
    screenWs: null,
    micWs: null,
    audioCtx: null,
    micGainNode: null,
    micListening: false,
    nextAudioTime: 0,
    remoteLocked: false,
    pcInputLocked: false,
    isAdmin: false,
    streaming: false,
    userPausedStream: false,
    currentRoot: "downloads",
    currentPath: "",
    allowShell: false,
    muted: false,
    lastBlobUrl: null,
    remoteState: null,
    touchSensitivity: Number.isFinite(savedSens) ? Math.max(1.5, Math.min(8.0, savedSens)) : 4.5,
    dragLocked: false,
    screenTouchMode: "pad",
    activeAppWindow: null,
    historyCpu: [],
    historyRam: [],
    historyGpu: [],
    historyNetDown: [],
    historyNetUp: [],
    lastNetSample: null,
    downSpeedStr: "0 KB/s",
    upSpeedStr: "0 KB/s",
    lastTelemetry: null,
    webhooksCount: 0,
    latestWebhook: null,
    zoom: 1.0,
    zoomCx: 0.5,
    zoomCy: 0.5,
    followCursor: true,
    screenRoi: { left: 0, top: 0, w: 1, h: 1, zoom: 1.0 },
    fpsTimes: [],
  };

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  let toastTimer = null;
  function toast(msg, isError = false) {
    const el = $("toast");
    el.textContent = msg;
    el.style.borderColor = isError ? "#ef4444" : "#38bdf8";
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  // On the shared relay the active PC is chosen by the "sq_pc" cookie (set by /pc/<id>/).
  // Sign-in is stored per PC, so one home-screen app can hold several computers.
  const PC_ID = (() => {
    const m = document.cookie.match(/(?:^|;\s*)sq_pc=([0-9a-f]{20})/);
    return m ? m[1] : "";
  })();
  const PC_BASE = PC_ID ? `${location.origin}/pc/${PC_ID}` : location.origin;
  const TOKEN_KEY = PC_ID ? `pc_panel_token_${location.origin}_${PC_ID}` : `pc_panel_token_${location.origin}`;
  const SAVED_PCS_KEY = "pc_panel_saved_pcs";
  const isSamePc = (p) => (PC_ID ? p.pc_id === PC_ID : !p.pc_id && p.origin === location.origin);

  function getSavedToken() {
    try {
      return localStorage.getItem(TOKEN_KEY) || "";
    } catch (_) {
      return "";
    }
  }

  function saveToken(token) {
    if (!token) return;
    try {
      localStorage.setItem(TOKEN_KEY, token);
    } catch (_) {}
  }

  function clearSavedToken() {
    try {
      localStorage.removeItem(TOKEN_KEY);
    } catch (_) {}
  }

  function upsertSavedPcProfile(info) {
    try {
      const raw = localStorage.getItem(SAVED_PCS_KEY);
      const list = raw ? JSON.parse(raw) : [];
      const filtered = Array.isArray(list) ? list.filter((p) => !isSamePc(p)) : [];
      filtered.unshift({
        origin: location.origin,
        pc_id: PC_ID || undefined,
        hostname: info.hostname || "Bilgisayar",
        mac: info.mac || "",
        ip: info.ip || location.hostname,
        lastConnected: new Date().toLocaleString("tr-TR"),
      });
      localStorage.setItem(SAVED_PCS_KEY, JSON.stringify(filtered.slice(0, 20)));
    } catch (_) {}
  }

  function removeSavedPcProfile() {
    clearSavedToken();
    try {
      const raw = localStorage.getItem(SAVED_PCS_KEY);
      const list = raw ? JSON.parse(raw) : [];
      const filtered = Array.isArray(list) ? list.filter((p) => !isSamePc(p)) : [];
      localStorage.setItem(SAVED_PCS_KEY, JSON.stringify(filtered));
    } catch (_) {}
  }

  async function api(url, opts = {}) {
    const token = getSavedToken();
    const authHeaders = token ? { Authorization: `Bearer ${token}` } : {};
    const baseHeaders = opts.body instanceof FormData ? {} : { "Content-Type": "application/json" };
    const res = await fetch(url, {
      credentials: "same-origin",
      ...opts,
      headers: { ...baseHeaders, ...authHeaders, ...(opts.headers || {}) },
    });
    if (res.status === 401) {
      clearSavedToken();
      showAuth();
      throw new Error("Oturum süresi doldu.");
    }
    const ct = res.headers.get("content-type") || "";
    const data = ct.includes("application/json") ? await res.json() : await res.text();
    if (!res.ok) {
      throw new Error((data && data.detail) || "İstek başarısız");
    }
    return data;
  }

  function confirmAction(title, message) {
    return new Promise((resolve) => {
      $("modal-title").textContent = title;
      $("modal-msg").textContent = message;
      $("modal-backdrop").classList.remove("hidden");
      const cleanup = (ok) => {
        $("modal-backdrop").classList.add("hidden");
        $("modal-confirm").onclick = null;
        $("modal-cancel").onclick = null;
        resolve(ok);
      };
      $("modal-confirm").onclick = () => cleanup(true);
      $("modal-cancel").onclick = () => cleanup(false);
    });
  }

  function formatUptime(secs) {
    const d = Math.floor(secs / 86400);
    const h = Math.floor((secs % 86400) / 3600);
    const m = Math.floor((secs % 3600) / 60);
    return (d ? `${d}g ` : "") + `${h}s ${m}dk`;
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let i = 0;
    let val = bytes;
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i++;
    }
    return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function showAuth() {
    $("auth-view").classList.remove("hidden");
    $("app-view").classList.add("hidden");
    setPseudoFullscreen(false);
    document.body.classList.remove("desk-fullscreen");
    if ($("deck-fs-btn")) {
      $("deck-fs-btn").textContent = "⛶ Desk";
      $("deck-fs-btn").classList.remove("btn-danger");
      $("deck-fs-btn").classList.add("btn-primary");
    }
    if ($("voice-modal")) $("voice-modal").classList.add("hidden");
    stopScreenStream();
    stopMicStream();
    if (state.controlWs) state.controlWs.close();
    if (state.screenWs) state.screenWs.close();
  }

  function showApp() {
    $("auth-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    initAppData();
    suggestStableAddress();
  }

  // A phone that opened the panel through the home-network IP (http://192.168.x.x) loses it away from
  // home: the browser keeps sign-in and the home-screen app per address. When a permanent relay
  // address exists, offer to move this device there in one tap (same paired device, no new login).
  function isLanOrigin() {
    const h = (location.hostname || "").toLowerCase();
    return h.startsWith("192.168.") || h.startsWith("10.") || /^172\.(1[6-9]|2\d|3[0-1])\./.test(h);
  }

  async function moveToStableAddress(stableUrl) {
    try {
      const tok = await api("/api/auth/token");
      location.href = `${stableUrl}/#pair_token=${encodeURIComponent(tok.token)}`;
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function suggestStableAddress() {
    if (!isLanOrigin() || sessionStorage.getItem("sq_stable_dismissed")) return;
    let st;
    try {
      st = await api("/api/remote/status");
    } catch (_) {
      return;
    }
    const stable =
      (st && st.provider === "render_relay" && st.public_url) || (st && st.relay_configured && st.relay_url) || "";
    if (!stable || document.getElementById("stable-banner")) return;
    const bar = document.createElement("div");
    bar.id = "stable-banner";
    bar.className = "stable-banner";
    bar.setAttribute("role", "status");
    bar.innerHTML = `
      <div class="stable-banner-text"><strong>Bu adres yalnızca ev ağında çalışır.</strong>
        Telefonda her yerde açılsın diye kalıcı adrese geçin; ardından ana ekrana o adresten ekleyin.</div>
      <div class="stable-banner-btns">
        <button type="button" class="btn btn-sm btn-primary" data-act="go">Kalıcı adrese geç</button>
        <button type="button" class="btn btn-sm" data-act="close" aria-label="Kapat">Sonra</button>
      </div>`;
    bar.querySelector('[data-act="go"]').addEventListener("click", () => moveToStableAddress(stable.replace(/\/+$/, "")));
    bar.querySelector('[data-act="close"]').addEventListener("click", () => {
      sessionStorage.setItem("sq_stable_dismissed", "1");
      bar.remove();
    });
    document.body.appendChild(bar);
  }

  // Auth handlers
  let pendingLogin = null; // { id, timer, deadline }

  function showAuthError(msg) {
    $("auth-error").textContent = msg;
    $("auth-error").classList.remove("hidden");
  }

  function setAuthPending(on) {
    $("auth-pending")?.classList.toggle("hidden", !on);
    document.querySelector(".nx-auth-form")?.classList.toggle("hidden", on);
    if (!on && pendingLogin) {
      clearTimeout(pendingLogin.timer);
      pendingLogin = null;
    }
  }

  function finishLogin(res) {
    if (res.token) saveToken(res.token);
    state.allowShell = !!res.allow_shell;
    $("pin-input").value = "";
    setAuthPending(false);
    showApp();
  }

  async function pollPendingLogin() {
    if (!pendingLogin) return;
    const left = Math.max(0, Math.round((pendingLogin.deadline - Date.now()) / 1000));
    if ($("auth-pending-timer")) $("auth-pending-timer").textContent = `Kalan süre: ${left} sn`;
    try {
      const r = await fetch(`/api/auth/pending/${encodeURIComponent(pendingLogin.id)}`, { credentials: "same-origin" });
      const data = await r.json().catch(() => ({}));
      if (!pendingLogin) return;
      if (r.ok && data.status === "approved") return finishLogin(data);
      if (!r.ok) {
        setAuthPending(false);
        return showAuthError(data.detail || "Onay alınamadı. Tekrar deneyin.");
      }
    } catch (_) {
      /* network hiccup: keep waiting */
    }
    if (pendingLogin) pendingLogin.timer = setTimeout(pollPendingLogin, 1500);
  }

  async function handleLogin() {
    const pin = $("pin-input").value.trim();
    if (!pin) return;
    $("auth-error").classList.add("hidden");
    try {
      // Not via api(): a 401 here means a wrong PIN, not an expired session.
      const r = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      const res = await r.json().catch(() => ({}));
      if (!r.ok) return showAuthError(res.detail || "Giriş başarısız.");
      if (res.pending) {
        $("pin-input").value = "";
        pendingLogin = { id: res.request_id, timer: null, deadline: Date.now() + (res.expires_in || 90) * 1000 };
        setAuthPending(true);
        return pollPendingLogin();
      }
      finishLogin(res);
    } catch (err) {
      showAuthError(err.message || "Bağlantı hatası.");
    }
  }

  $("auth-pending-cancel")?.addEventListener("click", () => setAuthPending(false));

  // "My computers" entry points (shared relay only).
  if (PC_ID) {
    $("pcs-btn")?.classList.remove("hidden");
    $("auth-pcs-link")?.classList.remove("hidden");
  }
  $("pcs-btn")?.addEventListener("click", () => {
    location.href = "/pcs";
  });

  $("login-btn").addEventListener("click", handleLogin);
  $("pin-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") handleLogin();
  });

  $("logout-btn").addEventListener("click", async () => {
    clearSavedToken();
    if (state.account) {
      // Signed in with a sqnova account on the relay: sign out there and go back to the PC list.
      await fetch("/relay/account/logout", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }).catch(() => {});
      location.href = "/pcs";
      return;
    }
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    showAuth();
  });

  // Tabs
  function activateMainTab(target) {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === target));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === target));
    if (target === "tab-screen") {
      if (!state.userPausedStream) startScreenStream();
    } else if (state.streaming) {
      stopScreenStream();
    }
    if (target === "tab-phoneapps") loadPhoneApps(false);
    if (target === "tab-rgb") loadPeripherals(false);
    if (target === "tab-files") loadFiles();
    if (target === "tab-apps") {
      loadProcesses();
      loadWindows();
    }
    window.dispatchEvent(new CustomEvent("sqnova:tab-change", { detail: { tabId: target } }));
  }

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => activateMainTab(btn.dataset.tab));
  });

  // WebSockets
  function wsUrl(path) {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const token = getSavedToken();
    const suffix = token ? `?token=${encodeURIComponent(token)}` : "";
    return `${proto}//${location.host}${path}${suffix}`;
  }

  function connectControlWs() {
    if (state.controlWs && state.controlWs.readyState <= 1) return;
    const ws = new WebSocket(wsUrl("/ws/control"));
    state.controlWs = ws;

    ws.onopen = () => {
      $("ws-dot").className = "dot online";
      $("ws-status").textContent = "Bağlı";
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "telemetry") {
          state.webhooksCount = Number(msg.webhooks_count || 0);
          state.latestWebhook = msg.latest_webhook || null;
          renderTelemetry(msg.system, msg.audio);
          if (msg.control_lock) applyControlLockState(msg.control_lock);
          if (msg.remote) renderRemoteState(msg.remote);
        }
      } catch (_) {}
    };

    ws.onclose = (ev) => {
      $("ws-dot").className = "dot offline";
      $("ws-status").textContent = "Koptu";
      if (ev.code === 4401) {
        showAuth();
        return;
      }
      setTimeout(() => {
        if (!$("app-view").classList.contains("hidden")) connectControlWs();
      }, 2500);
    };
  }

  function sendControl(payload) {
    if (state.remoteLocked) {
      toast("Kontrol kilitli (İzleme Modu)", true);
      return true;
    }
    if (state.controlWs && state.controlWs.readyState === WebSocket.OPEN) {
      state.controlWs.send(JSON.stringify(payload));
      return true;
    }
    return false;
  }

  function applyControlLockState(lock) {
    if (!lock) return;
    state.remoteLocked = !!lock.remote_locked;
    state.pcInputLocked = !!lock.pc_input_locked;
    state.isAdmin = !!lock.is_admin;

    const rBtn = $("btn-remote-lock");
    rBtn.textContent = state.remoteLocked ? "🔓 Kontrolü Aç" : "🛡️ Kontrolü Kapat";
    rBtn.classList.toggle("btn-danger", state.remoteLocked);

    const sBtn = $("screen-lock-btn");
    sBtn.textContent = state.remoteLocked ? "Kilitli" : "Açık";
    sBtn.classList.toggle("btn-warn", state.remoteLocked);

    const pBtn = $("btn-pc-input-lock");
    pBtn.textContent = state.pcInputLocked ? "🔓 PC Fare/Klavye Aç" : "⌨️ PC Fare/Klavye Kilitle";
    pBtn.classList.toggle("btn-danger", state.pcInputLocked);

    const notes = [];
    if (state.remoteLocked) notes.push("Telefondan kontrol kilitli (Yalnızca İzleme Modu).");
    if (state.pcInputLocked) notes.push("PC başındaki fiziksel fare/klavye devre dışı (telefondan açabilirsiniz).");
    $("control-lock-note").textContent = notes.join(" ");
  }

  async function toggleRemoteLock() {
    try {
      const res = await api("/api/control-lock", {
        method: "POST",
        body: JSON.stringify({ remote_locked: !state.remoteLocked }),
      });
      applyControlLockState(res);
      toast(res.remote_locked ? "Kontrol devre dışı (İzleme Modu)" : "Kontrol tekrar açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function togglePcInputLock() {
    try {
      const res = await api("/api/control-lock", {
        method: "POST",
        body: JSON.stringify({ pc_input_locked: !state.pcInputLocked }),
      });
      applyControlLockState(res);
      toast(res.pc_input_locked ? "PC fare/klavye kilitlendi" : "PC fare/klavye açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("btn-remote-lock").addEventListener("click", toggleRemoteLock);
  $("screen-lock-btn").addEventListener("click", toggleRemoteLock);
  $("btn-pc-input-lock").addEventListener("click", togglePcInputLock);

  function applyBarLevel(el, pct) {
    if (!el) return;
    el.classList.toggle("warn", pct >= 65 && pct < 85);
    el.classList.toggle("danger", pct >= 85);
  }

  function formatSpeed(bytesPerSec) {
    if (!bytesPerSec || bytesPerSec < 0) return "0 KB/s";
    if (bytesPerSec < 1024 * 1024) return `${(bytesPerSec / 1024).toFixed(1)} KB/s`;
    return `${(bytesPerSec / (1024 * 1024)).toFixed(2)} MB/s`;
  }

  function renderSparkline(cpuArr, ramArr) {
    const cpuLine = $("cpu-line");
    const cpuArea = $("cpu-area");
    const ramLine = $("ram-line");
    const ramArea = $("ram-area");
    if (!cpuLine || !ramLine || !cpuArr.length) return;

    const buildCoords = (arr) => {
      const w = 300;
      const h = 90;
      const pad = 4;
      const n = arr.length;
      if (n === 1) {
        const y = h - pad - (Math.max(0, Math.min(100, arr[0])) / 100) * (h - pad * 2);
        return {
          points: `0,${y.toFixed(1)} ${w},${y.toFixed(1)}`,
          area: `M0,${h} L0,${y.toFixed(1)} L${w},${y.toFixed(1)} L${w},${h} Z`,
        };
      }
      const coords = arr.map((val, idx) => {
        const x = (idx / (n - 1)) * w;
        const clamped = Math.max(0, Math.min(100, Number(val) || 0));
        const y = h - pad - (clamped / 100) * (h - pad * 2);
        return [x.toFixed(1), y.toFixed(1)];
      });
      const points = coords.map(([x, y]) => `${x},${y}`).join(" ");
      const area = `M0,${h} L${coords.map(([x, y]) => `${x},${y}`).join(" L")} L${w},${h} Z`;
      return { points, area };
    };

    const c = buildCoords(cpuArr);
    const r = buildCoords(ramArr);
    cpuLine.setAttribute("points", c.points);
    cpuArea.setAttribute("d", c.area);
    ramLine.setAttribute("points", r.points);
    ramArea.setAttribute("d", r.area);
  }

  function renderCoreChips(perCore) {
    const grid = $("cpu-cores-grid");
    if (!grid) return;
    grid.innerHTML = "";
    (perCore || []).forEach((pct, idx) => {
      const val = Math.round(Number(pct) || 0);
      const chip = document.createElement("div");
      chip.className = "core-chip";
      const top = document.createElement("div");
      top.className = "core-top";
      const name = document.createElement("span");
      name.className = "core-name";
      name.textContent = `C${idx + 1}`;
      const num = document.createElement("span");
      num.className = "core-pct";
      num.textContent = `${val}%`;
      top.append(name, num);
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = "progress-fill";
      fill.style.width = `${Math.max(0, Math.min(100, val))}%`;
      applyBarLevel(fill, val);
      track.appendChild(fill);
      chip.append(top, track);
      grid.appendChild(chip);
    });
  }

  function renderDisks(disks) {
    const list = $("disks-list");
    if (!list) return;
    list.innerHTML = "";
    (disks || []).forEach((d) => {
      const row = document.createElement("div");
      row.className = "disk-row";
      const top = document.createElement("div");
      top.className = "disk-top";
      const title = document.createElement("strong");
      title.textContent = `${d.mountpoint} (${d.used_gb} / ${d.total_gb} GB)`;
      const right = document.createElement("span");
      right.className = "muted";
      right.textContent = `%${d.percent} • ${d.free_gb} GB boş`;
      top.append(title, right);
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = "progress-fill";
      fill.style.width = `${Math.max(0, Math.min(100, d.percent))}%`;
      applyBarLevel(fill, d.percent);
      track.appendChild(fill);
      row.append(top, track);
      list.appendChild(row);
    });
  }

  function renderTelemetry(sys, audio) {
    if (!sys) return;
    $("pc-name").textContent = sys.hostname || "Bilgisayar";
    if ($("sys-os-badge") && sys.os) $("sys-os-badge").textContent = `🖥️ ${sys.os}`;

    const cpuPct = Number(sys.cpu.percent) || 0;
    $("cpu-val").textContent = `${cpuPct}%`;
    $("cpu-bar").style.width = `${cpuPct}%`;
    applyBarLevel($("cpu-bar"), cpuPct);
    $("cpu-sub").textContent = `${sys.cpu.cores} çekirdek`;

    const ramPct = Number(sys.memory.percent) || 0;
    $("ram-val").textContent = `${ramPct}%`;
    $("ram-bar").style.width = `${ramPct}%`;
    applyBarLevel($("ram-bar"), ramPct);
    $("ram-sub").textContent = `${sys.memory.used_gb} / ${sys.memory.total_gb} GB`;

    if (sys.disks && sys.disks.length > 0) {
      const d = sys.disks[0];
      $("disk-val").textContent = `${d.percent}%`;
      $("disk-bar").style.width = `${d.percent}%`;
      applyBarLevel($("disk-bar"), Number(d.percent) || 0);
      $("disk-sub").textContent = `${d.mountpoint} ${d.free_gb} GB boş`;
    }

    if (sys.battery) {
      $("battery-val").textContent = `${sys.battery.percent}%`;
      $("battery-bar").style.width = `${sys.battery.percent}%`;
      $("battery-sub").textContent = sys.battery.plugged ? "Şarjda" : "Pilde";
    } else {
      $("battery-val").textContent = "AC";
      $("battery-bar").style.width = "100%";
      $("battery-sub").textContent = "Masaüstü / Priz";
    }

    $("uptime-val").textContent = `Açık kalma: ${formatUptime(sys.uptime_seconds)}`;

    // Sparkline history (max 30 samples)
    state.historyCpu.push(cpuPct);
    state.historyRam.push(ramPct);
    if (state.historyCpu.length > 30) state.historyCpu.shift();
    if (state.historyRam.length > 30) state.historyRam.shift();
    if ($("chart-cpu-now")) $("chart-cpu-now").textContent = `${cpuPct}%`;
    if ($("chart-ram-now")) $("chart-ram-now").textContent = `${ramPct}%`;
    renderSparkline(state.historyCpu, state.historyRam);

    // Live network speeds & totals
    if (sys.network) {
      const nowMs = performance.now();
      if (state.lastNetSample) {
        const dtSec = Math.max(0.2, (nowMs - state.lastNetSample.ts) / 1000);
        const downSpeed = (sys.network.bytes_recv - state.lastNetSample.recv) / dtSec;
        const upSpeed = (sys.network.bytes_sent - state.lastNetSample.sent) / dtSec;
        state.downSpeedStr = formatSpeed(downSpeed);
        state.upSpeedStr = formatSpeed(upSpeed);
        state.historyNetDown.push(Math.max(0, downSpeed / 1024));
        state.historyNetUp.push(Math.max(0, upSpeed / 1024));
        if (state.historyNetDown.length > 30) state.historyNetDown.shift();
        if (state.historyNetUp.length > 30) state.historyNetUp.shift();
        if ($("net-down-val")) $("net-down-val").textContent = state.downSpeedStr;
        if ($("net-up-val")) $("net-up-val").textContent = state.upSpeedStr;
      }
      state.lastNetSample = { recv: sys.network.bytes_recv, sent: sys.network.bytes_sent, ts: nowMs };
      const netTotals = $("net-totals");
      if (netTotals) {
        netTotals.innerHTML = `<span>Toplam Alınan: ${formatBytes(sys.network.bytes_recv)}</span><span>Toplam Gönderilen: ${formatBytes(sys.network.bytes_sent)}</span>`;
      }
    }

    const gpuPct = sys.gpu && sys.gpu.available ? Number(sys.gpu.util_percent) || 0 : 0;
    state.historyGpu.push(gpuPct);
    if (state.historyGpu.length > 30) state.historyGpu.shift();

    renderCoreChips(sys.cpu.per_core);
    renderDisks(sys.disks);

    const ipList = $("ip-list");
    ipList.innerHTML = "";
    (sys.addresses || []).forEach((addr) => {
      const item = document.createElement("div");
      item.className = "list-item";
      const main = document.createElement("div");
      main.className = "list-item-main";
      const title = document.createElement("div");
      title.className = "list-item-title";
      title.textContent = addr.ip;
      const sub = document.createElement("div");
      sub.className = "list-item-sub";
      sub.textContent = addr.interface;
      main.append(title, sub);
      const portSpan = document.createElement("span");
      portSpan.className = "muted";
      portSpan.textContent = `:${location.port || (location.protocol === "https:" ? 443 : 80)}`;
      item.append(main, portSpan);
      ipList.appendChild(item);
    });

    if (audio) {
      state.muted = !!audio.muted;
      $("vol-slider").value = audio.volume;
      $("vol-label").textContent = audio.muted ? `${audio.volume}% (Sessiz)` : `${audio.volume}%`;
      $("mute-btn").textContent = audio.muted ? "🔊 Sesi Aç" : "🔇 Sessiz";
      if ($("overview-vol-badge")) {
        $("overview-vol-badge").textContent = audio.muted ? "Sessiz" : `${audio.volume}%`;
      }
    }

    if ($("gpu-badge-val")) {
      const g = sys.gpu;
      $("gpu-badge-val").textContent = g && g.available ? `${g.util_percent}% • ${g.temp_c}°C` : "Yok";
    }
    if ($("ping-badge-val")) {
      const p = sys.ping;
      $("ping-badge-val").textContent = p && p.ok && p.ms !== null ? `${p.ms} ms` : "-- ms";
    }

    state.lastTelemetry = {
      system: sys,
      audio,
      downSpeed: state.downSpeedStr,
      upSpeed: state.upSpeedStr,
      webhooksCount: state.webhooksCount,
      latestWebhook: state.latestWebhook,
    };
    window.dispatchEvent(new CustomEvent("sqnova:telemetry", { detail: state.lastTelemetry }));
  }

  // Screen streaming (hardware canvas ImageBitmap + immediate pipelined ACK + ROI zoom)
  const QUALITY_PRESETS = {
    turbo: { quality: 34, width: 768 },
    fast: { quality: 42, width: 900 },
    balanced: { quality: 54, width: 1120 },
    hd: { quality: 68, width: 1366 },
    ultra: { quality: 82, width: 1600 },
  };

  function isRemoteOrigin() {
    const h = (location.hostname || "").toLowerCase();
    if (!h || h === "localhost" || h === "127.0.0.1" || h === "::1" || h === "[::1]") return false;
    if (h.startsWith("192.168.") || h.startsWith("10.")) return false;
    if (/^172\.(1[6-9]|2\d|3[0-1])\./.test(h)) return false;
    return true;
  }

  function getActiveStreamPreset() {
    const key = ($("quality-select") && $("quality-select").value) || "turbo";
    return QUALITY_PRESETS[key] || QUALITY_PRESETS.turbo;
  }

  if ($("quality-select")) {
    $("quality-select").value = isRemoteOrigin() ? "turbo" : "balanced";
  }
  if ($("fps-select")) {
    // Local Wi-Fi can carry 60 FPS; tunnels/relay are bandwidth-bound, so start at 30.
    $("fps-select").value = isRemoteOrigin() ? "30" : "60";
  }

  let screenWatchdogTimer = null;
  let httpFallbackActive = false;
  let httpFallbackTimer = null;
  let canvasDecodeBusy = false;
  let pendingCanvasBlob = null;

  function stopHttpScreenFallback() {
    clearTimeout(screenWatchdogTimer);
    screenWatchdogTimer = null;
    clearTimeout(httpFallbackTimer);
    httpFallbackTimer = null;
    httpFallbackActive = false;
  }

  function sendScreenAck() {
    if (state.screenWs && state.screenWs.readyState === WebSocket.OPEN && state.streaming) {
      try {
        state.screenWs.send(JSON.stringify({ type: "ack" }));
      } catch (_) {}
    }
  }

  function recordScreenFrameTick() {
    const now = performance.now();
    state.fpsTimes.push(now);
    const cutoff = now - 1000;
    while (state.fpsTimes.length && state.fpsTimes[0] < cutoff) {
      state.fpsTimes.shift();
    }
    const badge = $("live-fps-badge");
    if (badge && state.streaming) {
      badge.textContent = `${Math.max(1, state.fpsTimes.length)} FPS`;
    }
  }

  // The server skips frames that did not change, so "no frames" usually means a
  // still screen, not a slow stream. Say so instead of showing a low FPS number.
  setInterval(() => {
    const badge = $("live-fps-badge");
    if (!badge || !state.streaming) return;
    const cutoff = performance.now() - 1000;
    while (state.fpsTimes.length && state.fpsTimes[0] < cutoff) state.fpsTimes.shift();
    const wsOpen = state.screenWs && state.screenWs.readyState === WebSocket.OPEN;
    if (!state.fpsTimes.length && wsOpen) badge.textContent = "Sabit ekran";
    else if (state.fpsTimes.length) badge.textContent = `${state.fpsTimes.length} FPS`;
  }, 500);

  async function drawBlobOnCanvas(blob) {
    const canvas = $("screen-canvas");
    if (!canvas || typeof createImageBitmap !== "function") return false;
    if (canvasDecodeBusy) {
      pendingCanvasBlob = blob;
      return true;
    }
    canvasDecodeBusy = true;
    try {
      const bmp = await createImageBitmap(blob);
      if (canvas.width !== bmp.width || canvas.height !== bmp.height) {
        canvas.width = bmp.width;
        canvas.height = bmp.height;
      }
      const ctx = canvas.getContext("2d", { alpha: false });
      if (ctx) ctx.drawImage(bmp, 0, 0);
      bmp.close();
      canvas.classList.remove("hidden");
      if ($("screen-img")) $("screen-img").classList.add("hidden");
      if ($("screen-placeholder")) $("screen-placeholder").classList.add("hidden");
      recordScreenFrameTick();
      return true;
    } catch (_) {
      return false;
    } finally {
      canvasDecodeBusy = false;
      if (pendingCanvasBlob) {
        const next = pendingCanvasBlob;
        pendingCanvasBlob = null;
        drawBlobOnCanvas(next);
      }
    }
  }

  function renderScreenBlob(blob, fromWs = true) {
    if (fromWs) sendScreenAck();
    const canvas = $("screen-canvas");
    if (canvas && typeof createImageBitmap === "function") {
      drawBlobOnCanvas(blob).then((ok) => {
        if (ok) return;
        fallbackImgRender(blob);
      });
      return;
    }
    fallbackImgRender(blob);
  }

  function fallbackImgRender(blob) {
    const url = URL.createObjectURL(blob);
    const img = $("screen-img");
    const done = () => {
      if (state.lastBlobUrl && state.lastBlobUrl !== url) {
        URL.revokeObjectURL(state.lastBlobUrl);
      }
      state.lastBlobUrl = url;
      recordScreenFrameTick();
    };
    img.onload = done;
    img.onerror = done;
    img.src = url;
    img.classList.remove("hidden");
    if ($("screen-canvas")) $("screen-canvas").classList.add("hidden");
    $("screen-placeholder").classList.add("hidden");
  }

  async function runHttpFallbackLoop() {
    if (!state.streaming || !httpFallbackActive) return;
    const mon = Number($("monitor-select").value || 1);
    const fps = Math.max(1, Math.min(8, Number($("fps-select").value || 20)));
    const preset = getActiveStreamPreset();
    const token = getSavedToken();
    try {
      const res = await fetch(
        `/api/screen.jpg?monitor=${mon}&quality=${preset.quality}&width=${preset.width}&zoom=${state.zoom.toFixed(2)}&cx=${state.zoomCx.toFixed(3)}&cy=${state.zoomCy.toFixed(3)}&follow_cursor=${state.followCursor ? 1 : 0}&t=${Date.now()}`,
        {
          credentials: "same-origin",
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        }
      );
      if (res.ok && state.streaming && httpFallbackActive) {
        const rawBlob = await res.blob();
        const typedBlob = rawBlob.type ? rawBlob : new Blob([rawBlob], { type: "image/jpeg" });
        renderScreenBlob(typedBlob, false);
      } else if (res.status === 503) {
        const errData = await res.json().catch(() => null);
        if (errData && errData.detail) {
          $("screen-img").classList.add("hidden");
          if ($("screen-canvas")) $("screen-canvas").classList.add("hidden");
          $("screen-placeholder").textContent = errData.detail;
          $("screen-placeholder").classList.remove("hidden");
        }
      }
    } catch (_) {}

    if (state.streaming && httpFallbackActive) {
      httpFallbackTimer = setTimeout(runHttpFallbackLoop, Math.round(1000 / fps));
    }
  }

  function startHttpScreenFallback() {
    if (!state.streaming || httpFallbackActive) return;
    httpFallbackActive = true;
    runHttpFallbackLoop();
  }

  function armScreenWatchdog() {
    clearTimeout(screenWatchdogTimer);
    screenWatchdogTimer = setTimeout(() => {
      if (state.streaming) startHttpScreenFallback();
    }, 4000);
  }

  function connectScreenWs() {
    if (state.screenWs && state.screenWs.readyState <= 1) return;
    const ws = new WebSocket(wsUrl("/ws/screen"));
    ws.binaryType = "arraybuffer";
    state.screenWs = ws;

    ws.onopen = () => {
      if (state.streaming) pushScreenSettings(true);
    };

    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        stopHttpScreenFallback();
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "roi") {
            state.screenRoi = {
              left: Number(msg.left || 0),
              top: Number(msg.top || 0),
              w: Number(msg.w || 1),
              h: Number(msg.h || 1),
              zoom: Number(msg.zoom || 1),
            };
            placeRemoteCursor();
            return;
          }
          if (msg.type === "cursor") {
            syncCursorFromServer(msg);
            return;
          }
          if (msg.error) {
            $("screen-img").classList.add("hidden");
            if ($("screen-canvas")) $("screen-canvas").classList.add("hidden");
            $("screen-placeholder").textContent = msg.error;
            $("screen-placeholder").classList.remove("hidden");
          }
        } catch (_) {}
        return;
      }
      if (ev.data instanceof ArrayBuffer) {
        stopHttpScreenFallback();
        renderScreenBlob(new Blob([ev.data], { type: "image/jpeg" }));
      } else if (ev.data instanceof Blob) {
        stopHttpScreenFallback();
        const typed = ev.data.type ? ev.data : new Blob([ev.data], { type: "image/jpeg" });
        renderScreenBlob(typed);
      }
    };

    ws.onclose = (ev) => {
      state.screenWs = null;
      if (ev.code === 4401) {
        stopScreenStream();
        showAuth();
        return;
      }
      if (state.streaming && !$("app-view").classList.contains("hidden")) {
        startHttpScreenFallback();
        setTimeout(() => {
          if (state.streaming) connectScreenWs();
        }, 1500);
      }
    };
  }

  function pushScreenSettings(active) {
    const preset = getActiveStreamPreset();
    if (state.screenWs && state.screenWs.readyState === WebSocket.OPEN) {
      state.screenWs.send(
        JSON.stringify({
          active,
          monitor: Number($("monitor-select").value || 1),
          fps: Number($("fps-select").value || 20),
          quality: preset.quality,
          width: preset.width,
          use_ack: !isRemoteOrigin(),
          zoom: state.zoom,
          cx: state.zoomCx,
          cy: state.zoomCy,
          follow_cursor: state.followCursor,
          draw_cursor: false,
          cursor_sync: true,
          window_hwnd: state.activeAppWindow ? Number(state.activeAppWindow.hwnd || 0) : 0,
        })
      );
    }
  }

  function updateStreamBadge() {
    const badge = $("live-fps-badge");
    if (!badge) return;
    if (state.streaming) {
      const curFps = state.fpsTimes.length ? state.fpsTimes.length : Number($("fps-select").value || 20);
      badge.textContent = `${curFps} FPS`;
    } else {
      badge.textContent = "Duraklatıldı";
    }
  }

  function syncZoomControls() {
    document.querySelectorAll("[data-zoom]").forEach((btn) => {
      const z = Number(btn.dataset.zoom || 1);
      btn.classList.toggle("active", Math.abs(state.zoom - z) < 0.25);
    });
    if ($("follow-cursor-btn")) $("follow-cursor-btn").classList.toggle("active", state.followCursor);
    if ($("zoom-cycle-btn")) {
      $("zoom-cycle-btn").textContent = `${Number(state.zoom.toFixed(1))}x`;
      $("zoom-cycle-btn").classList.toggle("nx-sbtn-accent", state.zoom > 1.02);
    }
    if ($("fs-follow-btn")) $("fs-follow-btn").classList.toggle("active", state.followCursor);
    updateStreamBadge();
  }

  function setZoomLevel(z, cx = null, cy = null) {
    state.zoom = Math.max(1.0, Math.min(4.0, Number(z) || 1.0));
    if (state.zoom <= 1.02) {
      state.zoom = 1.0;
      state.zoomCx = 0.5;
      state.zoomCy = 0.5;
      state.screenRoi = { left: 0, top: 0, w: 1, h: 1, zoom: 1.0 };
    } else {
      if (cx !== null) state.zoomCx = Math.max(0, Math.min(1, cx));
      if (cy !== null) state.zoomCy = Math.max(0, Math.min(1, cy));
    }
    syncZoomControls();
    if (state.streaming) pushScreenSettings(true);
  }

  document.querySelectorAll("[data-zoom]").forEach((btn) => {
    btn.addEventListener("click", () => {
      setZoomLevel(Number(btn.dataset.zoom || 1));
    });
  });

  const ZOOM_STEPS = [1, 1.5, 2, 3];
  $("zoom-cycle-btn")?.addEventListener("click", () => {
    const idx = ZOOM_STEPS.findIndex((z) => Math.abs(z - state.zoom) < 0.25);
    setZoomLevel(ZOOM_STEPS[(idx + 1) % ZOOM_STEPS.length]);
  });

  function toggleFollowCursor() {
    state.followCursor = !state.followCursor;
    syncZoomControls();
    if (state.streaming) pushScreenSettings(true);
    toast(state.followCursor ? "İmleç takibi açık" : "İmleç takibi kapalı (el ile gez)");
  }

  $("follow-cursor-btn")?.addEventListener("click", toggleFollowCursor);
  $("fs-follow-btn")?.addEventListener("click", (e) => { e.stopPropagation(); toggleFollowCursor(); });
  $("fs-zoom-in")?.addEventListener("click", (e) => {
    e.stopPropagation();
    setZoomLevel(Math.min(4.0, state.zoom + 0.7));
  });
  $("fs-zoom-out")?.addEventListener("click", (e) => {
    e.stopPropagation();
    setZoomLevel(Math.max(1.0, state.zoom - 0.7));
  });

  function startScreenStream() {
    state.streaming = true;
    $("stream-toggle").textContent = "Durdur";
    $("stream-toggle").classList.remove("nx-sbtn-accent");
    updateStreamBadge();
    armScreenWatchdog();
    connectScreenWs();
    pushScreenSettings(true);
  }

  function stopScreenStream() {
    state.streaming = false;
    stopHttpScreenFallback();
    $("stream-toggle").textContent = "Başlat";
    $("stream-toggle").classList.add("nx-sbtn-accent");
    updateStreamBadge();
    pushScreenSettings(false);
  }

  if ($("screen-settings-toggle")) {
    $("screen-settings-toggle").addEventListener("click", () => {
      const panel = $("screen-settings-panel");
      if (!panel) return;
      const isHidden = panel.classList.toggle("hidden");
      $("screen-settings-toggle").classList.toggle("btn-primary", !isHidden);
    });
  }

  document.querySelectorAll("[data-live-panel]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.dataset.livePanel;
      document.querySelectorAll("[data-live-panel]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ["live-panel-pad", "live-panel-kbd", "live-panel-quick"].forEach((id) => {
        const el = $(id);
        if (el) el.classList.toggle("active", id === targetId);
      });
    });
  });

  document.querySelectorAll("[data-detail-panel]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.dataset.detailPanel;
      document.querySelectorAll("[data-detail-panel]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ["detail-chart", "detail-cores", "detail-disks", "detail-net"].forEach((id) => {
        const el = $(id);
        if (el) el.classList.toggle("active", id === targetId);
      });
    });
  });

  function bindSubTabs(attr, panels, onSelect) {
    document.querySelectorAll(`[${attr}]`).forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.getAttribute(attr);
        document.querySelectorAll(`[${attr}]`).forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        panels.forEach((id) => {
          const el = $(id);
          if (el) el.classList.toggle("active", id === targetId);
        });
        if (onSelect) onSelect(targetId);
      });
    });
  }

  bindSubTabs("data-media-panel", ["media-panel-remote", "media-panel-audio", "media-panel-power"]);
  bindSubTabs("data-files-panel", ["files-panel-mgr", "files-panel-clip"]);
  bindSubTabs("data-apps-panel", ["apps-panel-telemetry", "apps-panel-apps", "apps-panel-wins", "apps-panel-procs", "apps-panel-shell", "apps-panel-devices"], (id) => {
    if (id === "apps-panel-wins") loadWindows();
    if (id === "apps-panel-procs") loadProcesses();
    if (id === "apps-panel-devices") loadDevices();
  });

  // ---- Paired devices & sessions ----
  function relTime(sec) {
    if (!sec) return "—";
    const d = Math.max(0, Date.now() / 1000 - sec);
    if (d < 90) return "şimdi";
    if (d < 3600) return `${Math.round(d / 60)} dk önce`;
    if (d < 86400) return `${Math.round(d / 3600)} saat önce`;
    return `${Math.round(d / 86400)} gün önce`;
  }

  const VIA_LABEL = { qr: "QR kod", "pin-local": "Bu PC'den", pin: "PIN", "pin+pc": "PIN + PC onayı", "pin+device": "PIN + telefon onayı" };

  function deviceRow(title, sub, actions) {
    const row = document.createElement("div");
    row.className = "device-row";
    row.innerHTML = `<div class="device-meta"><div class="device-title"></div><div class="device-sub"></div></div><div class="device-btns"></div>`;
    row.querySelector(".device-title").textContent = title;
    row.querySelector(".device-sub").textContent = sub;
    actions.forEach((a) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `btn btn-sm ${a.cls || ""}`;
      b.textContent = a.label;
      b.addEventListener("click", a.onClick);
      row.querySelector(".device-btns").appendChild(b);
    });
    return row;
  }

  async function loadDevices() {
    let data;
    try {
      data = await api("/api/devices");
    } catch (_) {
      return;
    }
    const list = $("devices-list");
    const pend = $("devices-pending-list");
    if (!list || !pend) return;
    list.innerHTML = "";
    pend.innerHTML = "";

    $("devices-pending-card").classList.toggle("hidden", !data.pending.length);
    $("devices-pending-dot")?.classList.toggle("hidden", !data.pending.length);
    data.pending.forEach((p) => {
      pend.appendChild(
        deviceRow(p.name, `IP ${p.ip} • ${p.expires_in} sn içinde düşer`, [
          { label: "İzin ver", cls: "btn-primary", onClick: () => decideDevice(p.id, "approve") },
          { label: "Reddet", cls: "btn-danger", onClick: () => decideDevice(p.id, "deny") },
        ])
      );
    });

    data.devices.forEach((d) => {
      const isMe = d.id === data.current;
      const sub = `${isMe ? "Bu cihaz • " : ""}Son görülme: ${relTime(d.last_seen)} • ${VIA_LABEL[d.via] || d.via || ""} • IP ${d.ip || "—"}`;
      list.appendChild(
        deviceRow(d.name, sub, [
          { label: "Adlandır", onClick: () => renameDevice(d) },
          { label: isMe ? "Çıkış yap" : "Çıkar", cls: "btn-danger", onClick: () => revokeDevice(d, isMe) },
        ])
      );
    });
    if (data.legacy_sessions_allowed) {
      list.appendChild(
        deviceRow("Eski oturumlar", "Cihaz onayı gelmeden önce açılmış tüm oturumlar (cihaz bilgisi yok)", [
          { label: "Hepsini kapat", cls: "btn-danger", onClick: () => revokeDevice({ id: "legacy", name: "Eski oturumlar" }, !data.current) },
        ])
      );
    }
    if (!list.children.length) list.innerHTML = `<div class="muted small">Kayıtlı cihaz yok.</div>`;

    const tog = $("devices-approval-toggle");
    if (tog) tog.checked = !!data.require_device_approval;
    const badge = $("devices-approval-badge");
    if (badge) {
      badge.textContent = data.require_device_approval ? "Açık" : "Kapalı";
      badge.classList.toggle("badge-ok", !!data.require_device_approval);
    }
  }

  async function decideDevice(id, decision) {
    try {
      await api(`/api/devices/pending/${encodeURIComponent(id)}/${decision}`, { method: "POST" });
      toast(decision === "approve" ? "Cihaza izin verildi" : "Cihaz reddedildi");
    } catch (err) {
      toast(err.message, true);
    }
    loadDevices();
  }

  async function renameDevice(d) {
    const name = (window.prompt("Cihaz adı", d.name) || "").trim();
    if (!name || name === d.name) return;
    try {
      await api(`/api/devices/${encodeURIComponent(d.id)}/rename`, { method: "POST", body: JSON.stringify({ name }) });
    } catch (err) {
      toast(err.message, true);
    }
    loadDevices();
  }

  async function revokeDevice(d, isMe) {
    const ok = await confirmAction(
      isMe ? "Çıkış yapılsın mı?" : "Cihaz çıkarılsın mı?",
      isMe
        ? "Bu cihazın oturumu kapanır. Tekrar bağlanmak için PIN ve onay gerekir."
        : `"${d.name}" bu bilgisayarı artık kontrol edemez; açık bağlantıları hemen kapanır.`
    );
    if (!ok) return;
    try {
      await api(`/api/devices/${encodeURIComponent(d.id)}/revoke`, { method: "POST" });
      toast("Cihaz çıkarıldı");
    } catch (err) {
      toast(err.message, true);
    }
    if (isMe) {
      clearSavedToken();
      showAuth();
      return;
    }
    loadDevices();
  }

  $("devices-refresh-btn")?.addEventListener("click", loadDevices);
  $("devices-revoke-others-btn")?.addEventListener("click", async () => {
    const ok = await confirmAction("Diğer cihazlar çıkarılsın mı?", "Bu cihaz dışındaki tüm cihazların ve eski oturumların erişimi hemen kapanır.");
    if (!ok) return;
    try {
      const r = await api("/api/devices/revoke-others", { method: "POST" });
      toast(`${r.revoked} cihaz çıkarıldı`);
    } catch (err) {
      toast(err.message, true);
    }
    loadDevices();
  });
  $("devices-approval-toggle")?.addEventListener("change", async (e) => {
    try {
      await api("/api/devices/settings", { method: "POST", body: JSON.stringify({ require_device_approval: e.target.checked }) });
      toast(e.target.checked ? "Yeni cihaz onayı açık" : "Yeni cihaz onayı kapatıldı");
    } catch (err) {
      e.target.checked = !e.target.checked;
      toast(err.message, true);
    }
    loadDevices();
  });
  // Surface approval requests from other devices while the panel is open.
  setInterval(() => {
    if (!$("app-view").classList.contains("hidden")) loadDevices();
  }, 6000);

  $("stream-toggle").addEventListener("click", () => {
    if (state.streaming) {
      state.userPausedStream = true;
      stopScreenStream();
    } else {
      state.userPausedStream = false;
      startScreenStream();
    }
  });

  let fsToolbarTimer = null;

  function setFsToolbarOpen(open) {
    $("fs-toolbar").classList.toggle("hidden", !open);
    $("fs-fab").classList.toggle("open", open);
    clearTimeout(fsToolbarTimer);
    if (open) {
      fsToolbarTimer = setTimeout(() => {
        if ($("fs-kbd-bar").classList.contains("hidden")) {
          $("fs-toolbar").classList.add("hidden");
          $("fs-fab").classList.remove("open");
        }
      }, 6500);
    }
  }

  function setPseudoFullscreen(enabled) {
    $("screen-box").classList.toggle("pseudo-fullscreen", enabled);
    $("fs-fab").classList.toggle("hidden", !enabled);
    setFsToolbarOpen(enabled);
    if (!enabled) {
      $("fs-kbd-bar").classList.add("hidden");
    }
  }

  $("fs-fab").addEventListener("click", (e) => {
    e.stopPropagation();
    const isHidden = $("fs-toolbar").classList.contains("hidden");
    setFsToolbarOpen(isHidden);
  });

  $("fs-fab").addEventListener("touchstart", (e) => e.stopPropagation());
  $("fs-toolbar").addEventListener("touchstart", (e) => e.stopPropagation());
  $("fs-toolbar").addEventListener("click", (e) => e.stopPropagation());

  function syncTapModeButtons(mode) {
    const valid = ["pad", "left", "double", "right", "cursor", "drag"].includes(mode) ? mode : "pad";
    state.screenTouchMode = valid;
    if ($("tap-mode-select")) $("tap-mode-select").value = valid;
    if ($("fs-mode-pad")) $("fs-mode-pad").classList.toggle("active", valid === "pad");
    if ($("fs-mode-left")) $("fs-mode-left").classList.toggle("active", valid === "left");
    if ($("fs-mode-double")) $("fs-mode-double").classList.toggle("active", valid === "double");
    if ($("fs-mode-right")) $("fs-mode-right").classList.toggle("active", valid === "right");
    if ($("fs-mode-cursor")) $("fs-mode-cursor").classList.toggle("active", valid === "cursor");
    if ($("fs-mode-drag")) $("fs-mode-drag").classList.toggle("active", valid === "drag");
    document.querySelectorAll("[data-screen-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.screenMode === valid);
    });
  }

  $("tap-mode-select").addEventListener("change", (e) => syncTapModeButtons(e.target.value));
  document.querySelectorAll("[data-screen-mode]").forEach((btn) => {
    btn.addEventListener("click", () => syncTapModeButtons(btn.dataset.screenMode));
  });
  $("fs-mode-pad")?.addEventListener("click", (e) => { e.stopPropagation(); syncTapModeButtons("pad"); setFsToolbarOpen(true); });
  $("fs-mode-left").addEventListener("click", (e) => { e.stopPropagation(); syncTapModeButtons("left"); setFsToolbarOpen(true); });
  $("fs-mode-double").addEventListener("click", (e) => { e.stopPropagation(); syncTapModeButtons("double"); setFsToolbarOpen(true); });
  $("fs-mode-right").addEventListener("click", (e) => { e.stopPropagation(); syncTapModeButtons("right"); setFsToolbarOpen(true); });
  if ($("fs-mode-cursor")) {
    $("fs-mode-cursor").addEventListener("click", (e) => { e.stopPropagation(); syncTapModeButtons("cursor"); setFsToolbarOpen(true); });
  }
  if ($("fs-mode-drag")) {
    $("fs-mode-drag").addEventListener("click", (e) => { e.stopPropagation(); syncTapModeButtons("drag"); setFsToolbarOpen(true); });
  }
  syncTapModeButtons(state.screenTouchMode);

  function bindLiveTypeInput(inputEl, onEnterSubmit = null) {
    if (!inputEl) return { reset: () => {} };
    let prev = "";
    let composing = false;

    const sendKey = (key) => {
      if (!sendControl({ type: "key_press", key })) {
        api("/api/input/key", { method: "POST", body: JSON.stringify({ key }) }).catch(() => {});
      }
    };

    const sendTxt = (text) => {
      if (!text) return;
      if (!sendControl({ type: "type_text", text })) {
        api("/api/input/key", { method: "POST", body: JSON.stringify({ text }) }).catch(() => {});
      }
    };

    const syncDiff = (nextVal) => {
      if (nextVal === prev) return;
      let prefix = 0;
      const limit = Math.min(prev.length, nextVal.length);
      while (prefix < limit && prev[prefix] === nextVal[prefix]) prefix++;
      const delCount = prev.length - prefix;
      const added = nextVal.slice(prefix);
      for (let i = 0; i < delCount; i++) sendKey("backspace");
      if (added) sendTxt(added);
      prev = nextVal;
      if (prev.length > 48) {
        inputEl.value = prev.slice(-12);
        prev = inputEl.value;
      }
    };

    inputEl.addEventListener("compositionstart", () => { composing = true; });
    inputEl.addEventListener("compositionend", () => {
      composing = false;
      syncDiff(inputEl.value);
    });
    inputEl.addEventListener("input", () => {
      if (!composing) syncDiff(inputEl.value);
    });
    inputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        if (onEnterSubmit && !inputEl.value) {
          onEnterSubmit();
        } else {
          sendKey("enter");
          inputEl.value = "";
          prev = "";
        }
      } else if (e.key === "Backspace" && inputEl.value === "" && prev === "") {
        e.preventDefault();
        sendKey("backspace");
      } else if (e.key === "Escape") {
        sendKey("esc");
      } else if (e.key === "Tab") {
        e.preventDefault();
        sendKey("tab");
      }
    });

    return {
      reset: () => {
        inputEl.value = "";
        prev = "";
      },
    };
  }

  $("fs-kbd-toggle").addEventListener("click", (e) => {
    e.stopPropagation();
    $("fs-kbd-bar").classList.toggle("hidden");
    if (!$("fs-kbd-bar").classList.contains("hidden")) {
      setFsToolbarOpen(true);
      $("fs-type-input").focus();
    }
  });

  const fsLiveCtl = bindLiveTypeInput($("fs-type-input"));

  async function sendFsTypedText() {
    const text = $("fs-type-input").value;
    if (text) {
      fsLiveCtl.reset();
    }
    if (!sendControl({ type: "key_press", key: "enter" })) {
      await api("/api/input/key", { method: "POST", body: JSON.stringify({ key: "enter" }) }).catch((e) => toast(e.message, true));
    }
  }

  $("fs-type-send").addEventListener("click", (e) => { e.stopPropagation(); sendFsTypedText(); });
  $("fs-kbd-bar").addEventListener("click", (e) => e.stopPropagation());
  $("fs-kbd-bar").addEventListener("touchstart", (e) => e.stopPropagation());

  $("fullscreen-btn").addEventListener("click", () => {
    setPseudoFullscreen(true);
  });

  $("fs-exit-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    setPseudoFullscreen(false);
  });

  document.addEventListener("visibilitychange", () => {
    if ($("app-view").classList.contains("hidden")) return;
    const onScreenTab = $("tab-screen").classList.contains("active");
    if (document.hidden && state.streaming) {
      stopScreenStream();
    } else if (!document.hidden && onScreenTab && !state.userPausedStream) {
      startScreenStream();
    }
  });

  $("monitor-select").addEventListener("change", () => {
    if (state.streaming) pushScreenSettings(true);
  });
  $("fps-select").addEventListener("change", () => {
    updateStreamBadge();
    if (state.streaming) pushScreenSettings(true);
  });
  if ($("quality-select")) {
    $("quality-select").addEventListener("change", () => {
      if (state.streaming) pushScreenSettings(true);
    });
  }

  async function captureSingleShot() {
    const mon = Number($("monitor-select").value || 1);
    const token = getSavedToken();
    const res = await fetch(`/api/screen.jpg?monitor=${mon}&quality=75&width=1280&t=${Date.now()}`, {
      credentials: "same-origin",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) {
      toast("Ekran görüntüsü alınamadı", true);
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const img = $("screen-img");
    img.onload = () => {
      if (state.lastBlobUrl) URL.revokeObjectURL(state.lastBlobUrl);
      state.lastBlobUrl = url;
    };
    img.src = url;
    img.classList.remove("hidden");
    $("screen-placeholder").classList.add("hidden");
  }

  $("single-shot-btn").addEventListener("click", captureSingleShot);
  $("download-shot-btn").addEventListener("click", async () => {
    const mon = Number($("monitor-select").value || 1);
    const token = getSavedToken();
    try {
      const res = await fetch(`/api/screen.jpg?monitor=${mon}&quality=90&width=1920&t=${Date.now()}`, {
        credentials: "same-origin",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!res.ok) throw new Error("Görüntü alınamadı");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `pc-ekran-${Date.now()}.jpg`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast("Ekran görüntüsü indirildi");
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("btn-quick-shot").addEventListener("click", () => {
    document.querySelector('.nav-btn[data-tab="tab-screen"]').click();
    captureSingleShot();
  });

  // Tap, long-press, pinch-zoom, and 2-finger scroll directly on live screen (canvas + img)
  const screenImg = $("screen-img");
  const screenCanvas = $("screen-canvas");
  let screenTouchStart = null;
  let screenTwoFingerY = null;
  let screenTwoFingerTap = false;
  let screenLongPressTimer = null;
  let screenLongPressed = false;
  let lastScreenTouchAt = 0;

  function activeScreenSurface() {
    if (screenCanvas && !screenCanvas.classList.contains("hidden")) return screenCanvas;
    return screenImg;
  }

  function showTapRipple(clientX, clientY) {
    const box = $("screen-box");
    const boxRect = box.getBoundingClientRect();
    const dot = document.createElement("div");
    dot.className = "tap-ripple";
    dot.style.left = `${clientX - boxRect.left}px`;
    dot.style.top = `${clientY - boxRect.top}px`;
    box.appendChild(dot);
    setTimeout(() => dot.remove(), 460);
  }

  function clientToScreenNorm(surface, clientX, clientY) {
    const rect = surface ? surface.getBoundingClientRect() : null;
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    const relX = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const relY = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    const roi = state.screenRoi || { left: 0, top: 0, w: 1, h: 1 };
    return {
      nx: Math.max(0, Math.min(1, roi.left + relX * roi.w)),
      ny: Math.max(0, Math.min(1, roi.top + relY * roi.h)),
      rect,
      roi,
    };
  }

  // ---- Instant client-side remote cursor (independent from video FPS) ----
  const remoteCursor = { nx: 0.5, ny: 0.5, mw: 1920, mh: 1080, lastLocalAt: 0, touching: 0 };
  const remoteCursorEl = $("remote-cursor");

  function placeRemoteCursor() {
    const el = remoteCursorEl;
    if (!el) return;
    const surface = activeScreenSurface();
    if (!surface || surface.classList.contains("hidden") || httpFallbackActive) {
      el.classList.add("hidden");
      return;
    }
    const rect = surface.getBoundingClientRect();
    const box = $("screen-box").getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const roi = state.screenRoi || { left: 0, top: 0, w: 1, h: 1 };
    const rx = (remoteCursor.nx - roi.left) / Math.max(0.001, roi.w);
    const ry = (remoteCursor.ny - roi.top) / Math.max(0.001, roi.h);
    if (rx < -0.02 || rx > 1.02 || ry < -0.02 || ry > 1.02) {
      el.classList.add("hidden");
      return;
    }
    el.classList.remove("hidden");
    const px = rect.left - box.left + rx * rect.width;
    const py = rect.top - box.top + ry * rect.height;
    el.style.transform = `translate3d(${px.toFixed(1)}px, ${py.toFixed(1)}px, 0)`;
  }

  function moveRemoteCursorBy(dxPx, dyPx) {
    remoteCursor.nx = Math.max(0, Math.min(1, remoteCursor.nx + dxPx / Math.max(1, remoteCursor.mw)));
    remoteCursor.ny = Math.max(0, Math.min(1, remoteCursor.ny + dyPx / Math.max(1, remoteCursor.mh)));
    remoteCursor.lastLocalAt = performance.now();
    placeRemoteCursor();
  }

  function setRemoteCursorNorm(nx, ny) {
    remoteCursor.nx = Math.max(0, Math.min(1, nx));
    remoteCursor.ny = Math.max(0, Math.min(1, ny));
    remoteCursor.lastLocalAt = performance.now();
    placeRemoteCursor();
  }

  function syncCursorFromServer(msg) {
    if (msg.mw) remoteCursor.mw = Number(msg.mw) || remoteCursor.mw;
    if (msg.mh) remoteCursor.mh = Number(msg.mh) || remoteCursor.mh;
    // Do not fight the finger: accept server truth only after local input settled.
    if (performance.now() - remoteCursor.lastLocalAt < 350) return;
    remoteCursor.nx = Math.max(0, Math.min(1, Number(msg.nx)));
    remoteCursor.ny = Math.max(0, Math.min(1, Number(msg.ny)));
    placeRemoteCursor();
  }

  window.addEventListener("resize", placeRemoteCursor);

  function triggerScreenTap(clientX, clientY, overrideButton = null, overrideDouble = null) {
    if (state.remoteLocked) {
      toast("Kontrol devre dışı (İzleme Modu)", true);
      return;
    }
    const surface = activeScreenSurface();
    const pos = clientToScreenNorm(surface, clientX, clientY);
    if (!pos) return;
    setRemoteCursorNorm(pos.nx, pos.ny);
    const mode = state.screenTouchMode || $("tap-mode-select").value;
    const button = overrideButton || (mode === "right" ? "right" : "left");
    const double = overrideDouble !== null ? overrideDouble : mode === "double";
    const monitor = Number($("monitor-select").value || 1);

    showTapRipple(clientX, clientY);
    if (!sendControl({ type: "tap_screen", nx: pos.nx, ny: pos.ny, monitor, button, double })) {
      api("/api/input/mouse", {
        method: "POST",
        body: JSON.stringify({ action: "tap", nx: pos.nx, ny: pos.ny, monitor, button, double }),
      }).catch((err) => toast(err.message, true));
    }
  }

  let pinchStartDist = null;
  let pinchStartZoom = 1.0;
  let panLastPushAt = 0;
  let screenMoveRaf = null;
  let screenMovePending = null;
  let screenDraggingMouse = false;

  function queueScreenMoveAbs(surface, clientX, clientY) {
    const pos = clientToScreenNorm(surface, clientX, clientY);
    if (!pos || state.remoteLocked) return;
    setRemoteCursorNorm(pos.nx, pos.ny);
    screenMovePending = {
      type: "move_abs",
      nx: pos.nx,
      ny: pos.ny,
      monitor: Number($("monitor-select").value || 1),
    };
    if (screenMoveRaf === null) {
      screenMoveRaf = requestAnimationFrame(() => {
        screenMoveRaf = null;
        if (screenMovePending) {
          sendControl(screenMovePending);
          screenMovePending = null;
        }
      });
    }
  }

  [screenImg, screenCanvas].filter(Boolean).forEach((surface) => {
    surface.addEventListener("touchstart", (e) => {
      e.preventDefault();
      lastScreenTouchAt = Date.now();
      clearTimeout(screenLongPressTimer);
      screenLongPressed = false;
      const mode = state.screenTouchMode || $("tap-mode-select").value;

      if (e.touches.length === 1) {
        const t = e.touches[0];
        screenTouchStart = {
          x: t.clientX,
          y: t.clientY,
          lastX: t.clientX,
          lastY: t.clientY,
          moved: false,
          mode,
          dragActive: false,
        };
        screenTwoFingerTap = false;
        pinchStartDist = null;

        if (mode === "drag" && !state.remoteLocked) {
          const pos = clientToScreenNorm(surface, t.clientX, t.clientY);
          const monitor = Number($("monitor-select").value || 1);
          if (pos) {
            sendControl({ type: "move_abs", nx: pos.nx, ny: pos.ny, monitor });
            sendControl({ type: "mouse_down", button: "left" });
            screenTouchStart.dragActive = true;
          }
        } else if (mode === "cursor" && !state.remoteLocked) {
          queueScreenMoveAbs(surface, t.clientX, t.clientY);
        } else if (mode === "pad") {
          screenTouchStart.padT = performance.now();
          screenTouchStart.lastT = screenTouchStart.padT;
          screenTouchStart.hold = screenTouchStart.padT - lastPadTapAt < 260;
          screenLongPressTimer = setTimeout(() => {
            if (screenTouchStart && !screenTouchStart.moved && !state.remoteLocked) {
              screenLongPressed = true;
              sendControl({ type: "mouse_click", button: "right", double: false });
              if (navigator.vibrate) navigator.vibrate(14);
            }
          }, 520);
        } else {
          screenLongPressTimer = setTimeout(() => {
            if (screenTouchStart && !screenTouchStart.moved) {
              screenLongPressed = true;
              triggerScreenTap(t.clientX, t.clientY, "right", false);
            }
          }, 450);
        }
      } else if (e.touches.length === 2) {
        if (screenTouchStart && screenTouchStart.dragActive) {
          sendControl({ type: "mouse_up", button: "left" });
        }
        screenTouchStart = null;
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        pinchStartDist = Math.hypot(dx, dy);
        pinchStartZoom = state.zoom;
        screenTwoFingerY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
        screenTwoFingerTap = true;
      } else if (e.touches.length === 3 && $("screen-box").classList.contains("pseudo-fullscreen")) {
        if (screenTouchStart && screenTouchStart.dragActive) {
          sendControl({ type: "mouse_up", button: "left" });
        }
        screenTouchStart = null;
        screenTwoFingerTap = false;
        setPseudoFullscreen(false);
      }
    }, { passive: false });

    surface.addEventListener("touchmove", (e) => {
      e.preventDefault();
      if (e.touches.length === 1 && screenTouchStart) {
        const t = e.touches[0];
        const totalDx = t.clientX - screenTouchStart.x;
        const totalDy = t.clientY - screenTouchStart.y;
        const mode = screenTouchStart.mode;
        if (Math.hypot(totalDx, totalDy) > 8) {
          screenTouchStart.moved = true;
          clearTimeout(screenLongPressTimer);
        }
        if (mode === "pad") {
          if (state.remoteLocked) return;
          const nowp = performance.now();
          const rawDx = t.clientX - screenTouchStart.lastX;
          const rawDy = t.clientY - screenTouchStart.lastY;
          const dtp = nowp - (screenTouchStart.lastT || screenTouchStart.padT || nowp);
          screenTouchStart.lastX = t.clientX;
          screenTouchStart.lastY = t.clientY;
          screenTouchStart.lastT = nowp;
          if (rawDx !== 0 || rawDy !== 0) {
            if (screenTouchStart.hold && !screenTouchStart.dragActive && !state.dragLocked) {
              sendControl({ type: "mouse_down", button: "left" });
              screenTouchStart.dragActive = true;
            }
            applyPadDelta(rawDx, rawDy, dtp);
          }
          return;
        }
        if (mode === "cursor" || mode === "drag") {
          queueScreenMoveAbs(surface, t.clientX, t.clientY);
          return;
        }
        if (screenTouchStart.moved && state.zoom > 1.05) {
          const rect = surface.getBoundingClientRect();
          if (rect.width > 0 && rect.height > 0) {
            const stepDx = t.clientX - screenTouchStart.lastX;
            const stepDy = t.clientY - screenTouchStart.lastY;
            screenTouchStart.lastX = t.clientX;
            screenTouchStart.lastY = t.clientY;
            if (state.followCursor) {
              state.followCursor = false;
              syncZoomControls();
            }
            const roi = state.screenRoi || { w: 1, h: 1 };
            state.zoomCx = Math.max(0, Math.min(1, state.zoomCx - (stepDx / rect.width) * roi.w));
            state.zoomCy = Math.max(0, Math.min(1, state.zoomCy - (stepDy / rect.height) * roi.h));
            const now = Date.now();
            if (now - panLastPushAt > 75 && state.streaming) {
              panLastPushAt = now;
              pushScreenSettings(true);
            }
          }
        }
      } else if (e.touches.length === 2) {
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        const dist = Math.hypot(dx, dy);
        if (pinchStartDist && Math.abs(dist - pinchStartDist) > 16) {
          screenTwoFingerTap = false;
          const ratio = dist / pinchStartDist;
          const nextZoom = Math.max(1.0, Math.min(4.0, pinchStartZoom * ratio));
          const now = Date.now();
          if (now - panLastPushAt > 90) {
            panLastPushAt = now;
            setZoomLevel(nextZoom);
          }
          return;
        }
        if (screenTwoFingerY !== null) {
          const curY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
          const sdy = curY - screenTwoFingerY;
          if (Math.abs(sdy) > 8) {
            screenTwoFingerTap = false;
            sendControl({ type: "mouse_scroll", delta: Math.round(sdy * -5) });
            screenTwoFingerY = curY;
          }
        }
      }
    }, { passive: false });

    surface.addEventListener("touchend", (e) => {
      e.preventDefault();
      lastScreenTouchAt = Date.now();
      clearTimeout(screenLongPressTimer);

      if (screenTouchStart && screenTouchStart.dragActive && e.touches.length === 0) {
        if (screenMovePending) {
          sendControl(screenMovePending);
          screenMovePending = null;
        }
        sendControl({ type: "mouse_up", button: "left" });
        screenTouchStart.dragActive = false;
        showTapRipple(e.changedTouches[0].clientX, e.changedTouches[0].clientY);
      } else if (screenTwoFingerTap && e.touches.length === 0) {
        const t = e.changedTouches[0];
        if ((state.screenTouchMode || "pad") === "pad") {
          sendControl({ type: "mouse_click", button: "right", double: false });
        } else {
          triggerScreenTap(t.clientX, t.clientY, "right", false);
        }
        screenTwoFingerTap = false;
      } else if (
        screenTouchStart &&
        screenTouchStart.mode === "pad" &&
        !screenTouchStart.moved &&
        !screenLongPressed &&
        e.changedTouches.length === 1
      ) {
        const t = e.changedTouches[0];
        if (!state.remoteLocked) {
          if (state.dragLocked) {
            setDragLocked(false);
          } else {
            sendControl({ type: "mouse_click", button: "left", double: false });
          }
          lastPadTapAt = performance.now();
          if (navigator.vibrate) navigator.vibrate(6);
        }
        showTapRipple(t.clientX, t.clientY);
      } else if (screenTouchStart && !screenTouchStart.moved && !screenLongPressed && e.changedTouches.length === 1) {
        const t = e.changedTouches[0];
        triggerScreenTap(t.clientX, t.clientY, screenTouchStart.mode === "cursor" ? "left" : null);
      }
      if (e.touches.length === 0) {
        screenTouchStart = null;
        screenTwoFingerY = null;
        pinchStartDist = null;
      }
    }, { passive: false });

    surface.addEventListener("mousedown", (e) => {
      if (Date.now() - lastScreenTouchAt < 500 || e.button !== 0) return;
      const mode = state.screenTouchMode || $("tap-mode-select").value;
      if (mode === "drag" && !state.remoteLocked) {
        screenDraggingMouse = "drag";
        const pos = clientToScreenNorm(surface, e.clientX, e.clientY);
        const monitor = Number($("monitor-select").value || 1);
        if (pos) {
          sendControl({ type: "move_abs", nx: pos.nx, ny: pos.ny, monitor });
          sendControl({ type: "mouse_down", button: "left" });
        }
      } else if (mode === "cursor" && !state.remoteLocked) {
        screenDraggingMouse = "cursor";
        queueScreenMoveAbs(surface, e.clientX, e.clientY);
      }
    });

    surface.addEventListener("mousemove", (e) => {
      if (!screenDraggingMouse || Date.now() - lastScreenTouchAt < 500) return;
      queueScreenMoveAbs(surface, e.clientX, e.clientY);
    });

    surface.addEventListener("click", (e) => {
      if (Date.now() - lastScreenTouchAt < 500) return;
      if (screenDraggingMouse) {
        screenDraggingMouse = false;
        return;
      }
      triggerScreenTap(e.clientX, e.clientY);
    });
  });

  window.addEventListener("mouseup", () => {
    if (screenDraggingMouse === "drag") {
      sendControl({ type: "mouse_up", button: "left" });
    }
    if (screenDraggingMouse) {
      setTimeout(() => { screenDraggingMouse = false; }, 0);
    }
  });

  // Zero-lag HTML5 Canvas Trackpad + RAF coalescing + velocity ergonomics + Scroll Rail
  const sensRange = $("touch-sens-range");
  const sensValEl = $("touch-sens-val");
  const dragLockBtn = $("drag-lock-btn");
  const pad = $("touchpad");
  const padFx = $("touchpad-fx");

  function setTouchSensitivity(rawVal) {
    const val = Math.max(1.5, Math.min(8.0, Number(rawVal) || 4.5));
    state.touchSensitivity = val;
    if (sensRange) sensRange.value = String(val);
    if (sensValEl) sensValEl.textContent = `${val.toFixed(val % 1 === 0 ? 1 : 2).replace(/\.00$/, ".0")}x`;
    try {
      localStorage.setItem("pc_panel_touch_sens", String(val));
    } catch (_) {}

    const btns = document.querySelectorAll("[data-sens]");
    let bestBtn = null;
    let bestDiff = Infinity;
    btns.forEach((btn) => {
      btn.classList.remove("active");
      const diff = Math.abs(Number(btn.dataset.sens) - val);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestBtn = btn;
      }
    });
    if (bestBtn && bestDiff <= 1.25) bestBtn.classList.add("active");
  }

  if ($("speed-pop-toggle") && $("speed-popover")) {
    $("speed-pop-toggle").addEventListener("click", () => {
      $("speed-popover").classList.toggle("hidden");
    });
  }

  if (sensRange) {
    sensRange.addEventListener("input", (e) => setTouchSensitivity(e.target.value));
  }
  document.querySelectorAll("[data-sens]").forEach((btn) => {
    btn.addEventListener("click", () => setTouchSensitivity(btn.dataset.sens));
  });
  setTouchSensitivity(state.touchSensitivity);

  function setDragLocked(locked) {
    const next = Boolean(locked);
    if (next === state.dragLocked) return;
    state.dragLocked = next;
    document.querySelectorAll(".js-drag-lock").forEach((b) => b.classList.toggle("active", next));
    if (remoteCursorEl) remoteCursorEl.classList.toggle("dragging", next);
    if (pad) pad.classList.toggle("drag-locked", next);
    sendControl({ type: next ? "mouse_down" : "mouse_up", button: "left" });
  }

  document.querySelectorAll(".js-drag-lock").forEach((b) => {
    b.addEventListener("click", () => {
      if (state.remoteLocked) {
        toast("Kontrol devre dışı (İzleme Modu)", true);
        return;
      }
      setDragLocked(!state.dragLocked);
    });
  });
  $("hud-kbd")?.addEventListener("click", (e) => {
    e.stopPropagation();
    $("fs-kbd-toggle").click();
  });

  // HTML5 <canvas> visual trail & tap ripple feedback
  const fxTrail = [];
  const fxRipples = [];
  let fxRafId = null;

  function syncPadCanvasSize() {
    if (!pad || !padFx) return null;
    const rect = pad.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(rect.width * dpr);
    const h = Math.round(rect.height * dpr);
    if (padFx.width !== w || padFx.height !== h) {
      padFx.width = w;
      padFx.height = h;
    }
    return { rect, dpr };
  }

  function renderPadFx() {
    fxRafId = null;
    if (!padFx) return;
    const ctx = padFx.getContext("2d");
    if (!ctx) return;
    const now = performance.now();
    ctx.clearRect(0, 0, padFx.width, padFx.height);

    for (let i = fxTrail.length - 1; i >= 0; i--) {
      if (now - fxTrail[i].t > 320) fxTrail.splice(i, 1);
    }
    for (let i = fxRipples.length - 1; i >= 0; i--) {
      if (now - fxRipples[i].t > 420) fxRipples.splice(i, 1);
    }

    if (fxTrail.length > 1) {
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      for (let i = 1; i < fxTrail.length; i++) {
        const a = fxTrail[i - 1];
        const b = fxTrail[i];
        if (b.break) continue;
        const life = 1 - (now - b.t) / 320;
        if (life <= 0) continue;
        ctx.strokeStyle = state.dragLocked
          ? `rgba(245, 158, 11, ${(life * 0.72).toFixed(3)})`
          : `rgba(56, 189, 248, ${(life * 0.72).toFixed(3)})`;
        ctx.lineWidth = Math.max(2, life * 7);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
      }
    }

    const head = fxTrail[fxTrail.length - 1];
    if (head && now - head.t < 150) {
      ctx.fillStyle = state.dragLocked ? "rgba(251, 191, 36, 0.35)" : "rgba(56, 189, 248, 0.35)";
      ctx.beginPath();
      ctx.arc(head.x, head.y, 14, 0, Math.PI * 2);
      ctx.fill();
    }

    fxRipples.forEach((rp) => {
      const p = (now - rp.t) / 420;
      const radius = 8 + p * 34;
      ctx.strokeStyle = `rgba(56, 189, 248, ${((1 - p) * 0.85).toFixed(3)})`;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.arc(rp.x, rp.y, radius, 0, Math.PI * 2);
      ctx.stroke();
    });

    if (fxTrail.length || fxRipples.length) {
      fxRafId = requestAnimationFrame(renderPadFx);
    }
  }

  function pushPadFx(clientX, clientY, isTap = false, isBreak = false) {
    const info = syncPadCanvasSize();
    if (!info) return;
    const x = (clientX - info.rect.left) * info.dpr;
    const y = (clientY - info.rect.top) * info.dpr;
    if (isTap) {
      fxRipples.push({ x, y, t: performance.now() });
    } else {
      fxTrail.push({ x, y, t: performance.now(), break: isBreak });
      if (fxTrail.length > 42) fxTrail.shift();
    }
    if (fxRafId === null) {
      fxRafId = requestAnimationFrame(renderPadFx);
    }
  }

  let lastTouch = null;
  let touchStartPos = null;
  let totalDist = 0;
  let touchMoved = false;
  let lastTwoFingerY = null;
  let twoFingerTap = false;
  let remX = 0;
  let remY = 0;
  let pendingScroll = 0;
  let padRafId = null;
  let lastPadTapAt = 0;
  let holdDragActive = false;
  let lastPadTouchAt = 0;

  function flushPadMotion(force = false) {
    padRafId = null;
    if (!force && state.controlWs && state.controlWs.bufferedAmount > 65536) {
      padRafId = requestAnimationFrame(() => flushPadMotion(false));
      return;
    }

    const sendDx = Math.trunc(remX);
    const sendDy = Math.trunc(remY);
    if (sendDx !== 0 || sendDy !== 0) {
      remX -= sendDx;
      remY -= sendDy;
      sendControl({ type: "m", x: sendDx, y: sendDy });
    }

    const sendScroll = Math.trunc(pendingScroll);
    if (Math.abs(sendScroll) >= 20) {
      pendingScroll -= sendScroll;
      sendControl({ type: "mouse_scroll", delta: sendScroll });
    }
  }

  function schedulePadFlush() {
    if (padRafId === null) {
      padRafId = requestAnimationFrame(() => flushPadMotion(false));
    }
  }

  function applyPadDelta(rawDx, rawDy, dt) {
    const dist = Math.hypot(rawDx, rawDy);
    if (dist <= 0) return;
    const speed = dist / Math.max(4, Math.min(64, dt));
    const curve = 0.95 + Math.min(3.4, Math.pow(speed, 1.15) * 1.65);
    const gain = state.touchSensitivity * curve;
    remX += rawDx * gain * 1.12;
    remY += rawDy * gain;
    moveRemoteCursorBy(rawDx * gain * 1.12, rawDy * gain);
    schedulePadFlush();
  }

  pad.addEventListener("touchstart", (e) => {
    e.preventDefault();
    lastPadTouchAt = Date.now();
    pad.classList.add("touching");
    const now = performance.now();
    if (e.touches.length === 1) {
      const t = e.touches[0];
      lastTouch = { x: t.clientX, y: t.clientY, t: now };
      touchStartPos = { x: t.clientX, y: t.clientY, t: now };
      totalDist = 0;
      touchMoved = false;
      twoFingerTap = false;
      holdDragActive = now - lastPadTapAt < 250;
      pushPadFx(t.clientX, t.clientY, false, true);
    } else if (e.touches.length === 2) {
      lastTwoFingerY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
      twoFingerTap = true;
      touchMoved = true;
      lastTouch = null;
    }
  }, { passive: false });

  pad.addEventListener("touchmove", (e) => {
    e.preventDefault();
    const now = performance.now();
    if (e.touches.length === 1 && lastTouch) {
      const t = e.touches[0];
      const rawDx = t.clientX - lastTouch.x;
      const rawDy = t.clientY - lastTouch.y;
      const dt = now - lastTouch.t;
      const dist = Math.hypot(rawDx, rawDy);
      if (dist > 0) {
        if (holdDragActive && !touchMoved && !state.dragLocked) {
          sendControl({ type: "mouse_down", button: "left" });
        }
        applyPadDelta(rawDx, rawDy, dt);
        pushPadFx(t.clientX, t.clientY, false, false);
        totalDist += dist;
        if (totalDist > 7) touchMoved = true;
        lastTouch = { x: t.clientX, y: t.clientY, t: now };
      }
    } else if (e.touches.length === 2 && lastTwoFingerY !== null) {
      const curY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
      const dy = curY - lastTwoFingerY;
      if (Math.abs(dy) > 2) {
        if (Math.abs(dy) > 6) twoFingerTap = false;
        pendingScroll += dy * -7;
        lastTwoFingerY = curY;
        schedulePadFlush();
      }
    }
  }, { passive: false });

  function finishPadTouch(e) {
    lastPadTouchAt = Date.now();
    const now = performance.now();
    if (padRafId !== null) {
      cancelAnimationFrame(padRafId);
      padRafId = null;
    }
    flushPadMotion(true);

    if (e.type === "touchend") {
      e.preventDefault();
      const elapsed = touchStartPos ? now - touchStartPos.t : 999;
      if (holdDragActive && touchMoved && !state.dragLocked) {
        sendControl({ type: "mouse_up", button: "left" });
        holdDragActive = false;
      } else if (!touchMoved && e.changedTouches.length === 1 && elapsed < 280) {
        if (state.dragLocked) {
          setDragLocked(false);
        } else {
          sendControl({ type: "mouse_click", button: "left", double: false });
        }
        if (touchStartPos) pushPadFx(touchStartPos.x, touchStartPos.y, true, true);
        lastPadTapAt = now;
      } else if (twoFingerTap && e.touches.length === 0) {
        sendControl({ type: "mouse_click", button: "right", double: false });
        twoFingerTap = false;
      }
    } else if (holdDragActive && !state.dragLocked) {
      sendControl({ type: "mouse_up", button: "left" });
      holdDragActive = false;
    }

    if (e.touches.length === 0) {
      pad.classList.remove("touching");
      lastTouch = null;
      touchStartPos = null;
      lastTwoFingerY = null;
      remX = 0;
      remY = 0;
      pendingScroll = 0;
      holdDragActive = false;
    }
  }

  pad.addEventListener("touchend", finishPadTouch, { passive: false });
  pad.addEventListener("touchcancel", finishPadTouch);

  // Desktop mouse drag support on trackpad
  let mousePadLast = null;
  let mousePadMoved = false;
  pad.addEventListener("mousedown", (e) => {
    if (Date.now() - lastPadTouchAt < 500 || e.button !== 0) return;
    pad.classList.add("touching");
    mousePadLast = { x: e.clientX, y: e.clientY, startX: e.clientX, startY: e.clientY, t: performance.now() };
    mousePadMoved = false;
    pushPadFx(e.clientX, e.clientY, false, true);
  });

  window.addEventListener("mousemove", (e) => {
    if (!mousePadLast) return;
    const now = performance.now();
    const rawDx = e.clientX - mousePadLast.x;
    const rawDy = e.clientY - mousePadLast.y;
    applyPadDelta(rawDx, rawDy, now - mousePadLast.t);
    pushPadFx(e.clientX, e.clientY, false, false);
    if (Math.hypot(e.clientX - mousePadLast.startX, e.clientY - mousePadLast.startY) > 6) {
      mousePadMoved = true;
    }
    mousePadLast.x = e.clientX;
    mousePadLast.y = e.clientY;
    mousePadLast.t = now;
  });

  window.addEventListener("mouseup", () => {
    if (!mousePadLast) return;
    pad.classList.remove("touching");
    flushPadMotion(true);
    if (!mousePadMoved) {
      if (state.dragLocked) setDragLocked(false);
      else sendControl({ type: "mouse_click", button: "left", double: false });
      pushPadFx(mousePadLast.startX, mousePadLast.startY, true, true);
    }
    mousePadLast = null;
    remX = 0;
    remY = 0;
  });

  // Dedicated 1-finger vertical Scroll Rail
  const scrollRail = $("scroll-rail");
  const scrollThumb = $("scroll-thumb");
  if (scrollRail) {
    let railLastY = null;
    let railOffset = 0;
    let railAccum = 0;
    let railRaf = null;
    let lastRailTouchAt = 0;

    const flushRail = () => {
      railRaf = null;
      if (railAccum !== 0) {
        const d = railAccum;
        railAccum = 0;
        sendControl({ type: "mouse_scroll", delta: d });
      }
      if (scrollThumb) {
        scrollThumb.style.transform = `translateY(${Math.max(-52, Math.min(52, railOffset))}px)`;
      }
    };

    const stepRail = (clientY) => {
      if (railLastY === null) return;
      const dy = clientY - railLastY;
      railLastY = clientY;
      railOffset = Math.max(-52, Math.min(52, railOffset + dy * 0.7));
      railAccum += Math.round(dy * -7.5);
      if (railRaf === null) railRaf = requestAnimationFrame(flushRail);
    };

    const endRail = () => {
      railLastY = null;
      railOffset = 0;
      scrollRail.classList.remove("active");
      flushRail();
      if (scrollThumb) scrollThumb.style.transform = "translateY(0)";
    };

    scrollRail.addEventListener("touchstart", (e) => {
      e.preventDefault();
      lastRailTouchAt = Date.now();
      railLastY = e.touches[0].clientY;
      scrollRail.classList.add("active");
    }, { passive: false });
    scrollRail.addEventListener("touchmove", (e) => {
      e.preventDefault();
      stepRail(e.touches[0].clientY);
    }, { passive: false });
    scrollRail.addEventListener("touchend", endRail);
    scrollRail.addEventListener("touchcancel", endRail);

    scrollRail.addEventListener("mousedown", (e) => {
      if (Date.now() - lastRailTouchAt < 500 || e.button !== 0) return;
      railLastY = e.clientY;
      scrollRail.classList.add("active");
    });
    window.addEventListener("mousemove", (e) => {
      if (railLastY !== null && scrollRail.classList.contains("active") && Date.now() - lastRailTouchAt >= 500) {
        stepRail(e.clientY);
      }
    });
    window.addEventListener("mouseup", () => {
      if (scrollRail.classList.contains("active") && Date.now() - lastRailTouchAt >= 500) {
        endRail();
      }
    });
  }

  if ($("pad-dblclick-btn")) {
    $("pad-dblclick-btn").addEventListener("click", () => {
      if (!sendControl({ type: "mouse_click", button: "left", double: true })) {
        api("/api/input/mouse", { method: "POST", body: JSON.stringify({ action: "click", button: "left", double: true }) });
      }
    });
  }

  const instantTypeCtl = bindLiveTypeInput($("live-type-instant"));
  if ($("live-instant-clear")) {
    $("live-instant-clear").addEventListener("click", () => {
      instantTypeCtl.reset();
      $("live-type-instant").focus();
    });
  }

  document.querySelectorAll("[data-click]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const button = btn.dataset.click;
      if (state.dragLocked) setDragLocked(false);
      if (!sendControl({ type: "mouse_click", button, double: false })) {
        api("/api/input/mouse", { method: "POST", body: JSON.stringify({ action: "click", button }) });
      }
    });
  });

  document.querySelectorAll("[data-scroll]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const delta = Number(btn.dataset.scroll);
      if (!sendControl({ type: "mouse_scroll", delta })) {
        api("/api/input/mouse", { method: "POST", body: JSON.stringify({ action: "scroll", delta }) });
      }
    });
  });

  // Keyboard
  async function sendTypedText() {
    const text = $("type-input").value;
    if (!text) return;
    if (!sendControl({ type: "type_text", text })) {
      await api("/api/input/key", { method: "POST", body: JSON.stringify({ text }) });
    }
    $("type-input").value = "";
    toast("Metin gönderildi");
  }

  $("type-send-btn").addEventListener("click", sendTypedText);
  $("type-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendTypedText();
  });

  document.querySelectorAll("[data-key]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const key = btn.dataset.key;
      if (!sendControl({ type: "key_press", key })) {
        await api("/api/input/key", { method: "POST", body: JSON.stringify({ key }) }).catch((e) => toast(e.message, true));
      }
    });
  });

  document.querySelectorAll("[data-combo]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const combo = btn.dataset.combo;
      if (!sendControl({ type: "key_combo", combo })) {
        await api("/api/input/key", { method: "POST", body: JSON.stringify({ combo }) }).catch((e) => toast(e.message, true));
      }
    });
  });

  // Audio & Media
  let volDebounce = null;
  $("vol-slider").addEventListener("input", (e) => {
    const level = Number(e.target.value);
    $("vol-label").textContent = `${level}%`;
    clearTimeout(volDebounce);
    volDebounce = setTimeout(() => {
      api("/api/audio/volume", { method: "POST", body: JSON.stringify({ level }) }).catch((err) => toast(err.message, true));
    }, 80);
  });

  async function toggleMuteNow() {
    try {
      const res = await api("/api/audio/mute", { method: "POST", body: JSON.stringify({ muted: null }) });
      state.muted = res.muted;
      $("vol-label").textContent = res.muted ? `${res.volume}% (Sessiz)` : `${res.volume}%`;
      $("mute-btn").textContent = res.muted ? "🔊 Sesi Aç" : "🔇 Sessiz";
      toast(res.muted ? "Ses kapatıldı" : "Ses açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("mute-btn").addEventListener("click", toggleMuteNow);
  $("btn-quick-mute").addEventListener("click", toggleMuteNow);

  // Live Microphone Audio Streaming (Web Audio API PCM16 16kHz)
  function updateMicButtons() {
    const active = state.micListening;
    $("mic-toggle-btn").textContent = active ? "Durdur" : "Dinle";
    $("mic-toggle-btn").classList.toggle("btn-danger", active);
    $("mic-toggle-btn").classList.toggle("btn-primary", !active);
    $("screen-mic-btn").title = active ? "PC Ortam Sesi Dinleniyor (Durdur)" : "PC Ortam Sesini Dinle";
    $("screen-mic-btn").classList.toggle("btn-danger", active);
    $("mic-status").textContent = active ? "Canlı Dinleniyor" : "Kapalı";
    if (!active) $("mic-vu-bar").style.width = "0%";
  }

  function stopMicStream() {
    state.micListening = false;
    if (state.micWs) {
      try { state.micWs.close(); } catch (_) {}
      state.micWs = null;
    }
    if (state.audioCtx) {
      try { state.audioCtx.close(); } catch (_) {}
      state.audioCtx = null;
    }
    state.micGainNode = null;
    state.nextAudioTime = 0;
    updateMicButtons();
  }

  async function startMicStream() {
    stopMicStream();
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      toast("Bu tarayıcı canlı ses çalmayı desteklemiyor", true);
      return;
    }

    const ctx = new AudioCtx();
    if (ctx.state === "suspended") await ctx.resume();
    const gainNode = ctx.createGain();
    gainNode.gain.value = Number($("mic-gain-slider").value || 1.5);
    gainNode.connect(ctx.destination);

    state.audioCtx = ctx;
    state.micGainNode = gainNode;
    state.nextAudioTime = ctx.currentTime + 0.06;
    state.micListening = true;
    updateMicButtons();

    let srcRate = 16000;
    const devVal = $("mic-select").value;
    const base = wsUrl("/ws/audio-in");
    const sep = base.includes("?") ? "&" : "?";
    const url = devVal !== "" ? `${base}${sep}device=${encodeURIComponent(devVal)}` : base;

    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    state.micWs = ws;

    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "audio_format" && msg.samplerate) {
            srcRate = Number(msg.samplerate);
          } else if (msg.type === "error") {
            toast(msg.error || "Mikrofon hatası", true);
            stopMicStream();
          }
        } catch (_) {}
        return;
      }
      if (!(ev.data instanceof ArrayBuffer) || !state.audioCtx || !state.micGainNode) return;
      const int16 = new Int16Array(ev.data);
      if (!int16.length) return;

      const float32 = new Float32Array(int16.length);
      let peak = 0;
      for (let i = 0; i < int16.length; i++) {
        const s = int16[i] / 32768.0;
        float32[i] = s;
        const abs = s < 0 ? -s : s;
        if (abs > peak) peak = abs;
      }
      $("mic-vu-bar").style.width = `${Math.min(100, Math.round(peak * 180))}%`;

      const audioBuf = state.audioCtx.createBuffer(1, float32.length, srcRate);
      audioBuf.getChannelData(0).set(float32);
      const source = state.audioCtx.createBufferSource();
      source.buffer = audioBuf;
      source.connect(state.micGainNode);

      const now = state.audioCtx.currentTime;
      if (state.nextAudioTime < now || state.nextAudioTime - now > 0.5) {
        state.nextAudioTime = now + 0.05;
      }
      source.start(state.nextAudioTime);
      state.nextAudioTime += audioBuf.duration;
    };

    ws.onclose = () => {
      if (state.micListening) {
        stopMicStream();
      }
    };
  }

  async function toggleMicStream() {
    if (state.micListening) stopMicStream();
    else await startMicStream();
  }

  $("mic-toggle-btn").addEventListener("click", toggleMicStream);
  $("screen-mic-btn").addEventListener("click", toggleMicStream);
  $("mic-gain-slider").addEventListener("input", (e) => {
    const val = Number(e.target.value);
    $("mic-gain-label").textContent = `${val}x`;
    if (state.micGainNode) state.micGainNode.gain.value = val;
  });

  async function loadAudioInputs() {
    try {
      const res = await api("/api/audio/inputs");
      const sel = $("mic-select");
      sel.innerHTML = "";
      if (!res.devices || !res.devices.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "Mikrofon bulunamadı";
        sel.appendChild(opt);
        return;
      }
      res.devices.forEach((d) => {
        const opt = document.createElement("option");
        opt.value = d.index;
        opt.textContent = d.name;
        sel.appendChild(opt);
      });
      if (res.default_index !== null && res.default_index !== undefined) {
        sel.value = String(res.default_index);
      }
    } catch (_) {}
  }

  // Screen Brightness (if supported)
  let brightDebounce = null;
  $("brightness-slider").addEventListener("input", (e) => {
    const level = Number(e.target.value);
    $("brightness-label").textContent = `${level}%`;
    clearTimeout(brightDebounce);
    brightDebounce = setTimeout(() => {
      api("/api/brightness", { method: "POST", body: JSON.stringify({ level }) }).catch((err) => toast(err.message, true));
    }, 100);
  });

  async function loadBrightness() {
    try {
      const res = await api("/api/brightness");
      if (res.supported) {
        $("brightness-card").classList.remove("hidden");
        $("brightness-slider").value = res.brightness;
        $("brightness-label").textContent = `${res.brightness}%`;
      }
    } catch (_) {}
  }

  // On-Screen Alerts & TTS
  async function dispatchAlert(messageText) {
    const message = (messageText || $("alert-message").value).trim();
    if (!message) {
      toast("Lütfen bir mesaj yazın", true);
      return;
    }
    const title = $("alert-title").value.trim() || "Telefon Mesajı";
    const mode = $("alert-mode").value;
    const level = $("alert-level").value;
    const beep = $("alert-beep").checked;
    const speak = $("alert-speak").checked;
    try {
      await api("/api/alert", {
        method: "POST",
        body: JSON.stringify({ message, title, mode, level, beep, speak }),
      });
      if (!messageText) $("alert-message").value = "";
      toast("Mesaj PC ekranına gönderildi");
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("alert-send-btn").addEventListener("click", () => dispatchAlert(""));
  document.querySelectorAll("[data-quick-alert]").forEach((btn) => {
    btn.addEventListener("click", () => dispatchAlert(btn.dataset.quickAlert));
  });

  document.querySelectorAll("[data-media]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/media/${btn.dataset.media}`, { method: "POST" });
      } catch (err) {
        toast(err.message, true);
      }
    });
  });

  // YouTube Search & Media Quick Launchers
  async function searchYoutubeNow() {
    const query = $("yt-search-input").value.trim();
    if (!query) return;
    try {
      await api("/api/youtube/search", { method: "POST", body: JSON.stringify({ query }) });
      $("yt-search-input").value = "";
      toast("YouTube'da arandı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("yt-search-btn").addEventListener("click", searchYoutubeNow);
  $("yt-search-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") searchYoutubeNow();
  });

  document.querySelectorAll("[data-launch-app]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/apps/${encodeURIComponent(btn.dataset.launchApp)}/launch`, { method: "POST" });
        toast(`${res.launched} açıldı`);
      } catch (err) {
        toast(err.message, true);
      }
    });
  });

  async function loadWolInfo() {
    try {
      const res = await api("/api/wol-info");
      if (res.fast_startup_enabled === true) {
        $("wol-fast-startup").textContent = "Hızlı Başlatma: Açık (WoL için kapatılması önerilir)";
      } else if (res.fast_startup_enabled === false) {
        $("wol-fast-startup").textContent = "Hızlı Başlatma: Kapalı (WoL uyumlu)";
      } else {
        $("wol-fast-startup").textContent = "Hazır";
      }

      const list = $("wol-adapters");
      list.innerHTML = "";
      (res.adapters || []).forEach((ad) => {
        const row = document.createElement("div");
        row.className = "list-item";
        const main = document.createElement("div");
        main.className = "list-item-main";
        const title = document.createElement("div");
        title.className = "list-item-title";
        title.textContent = ad.mac;
        const sub = document.createElement("div");
        sub.className = "list-item-sub";
        sub.textContent = `${ad.interface} • ${ad.ip}`;
        main.append(title, sub);
        const copyBtn = document.createElement("button");
        copyBtn.className = "btn btn-sm";
        copyBtn.textContent = "Kopyala";
        copyBtn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(ad.mac);
            toast("MAC adresi kopyalandı");
          } catch (_) {
            toast(ad.mac);
          }
        });
        row.append(main, copyBtn);
        list.appendChild(row);
      });
      return res;
    } catch (_) {
      return null;
    }
  }

  // Power actions
  document.querySelectorAll("[data-power]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.dataset.power;
      const delay = Number(btn.dataset.delay || 0);
      const confirmMsg = btn.dataset.confirm;
      if (confirmMsg) {
        const ok = await confirmAction("Güç İşlemi", confirmMsg);
        if (!ok) return;
      }
      try {
        const res = await api("/api/power", {
          method: "POST",
          body: JSON.stringify({ action, delay_seconds: delay }),
        });
        toast(res.message || "İşlem uygulandı");
      } catch (err) {
        toast(err.message, true);
      }
    });
  });

  // Clipboard
  $("clip-pull-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/clipboard");
      $("clip-text").value = res.text || "";
      toast("PC panosu alındı");
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("clip-push-btn").addEventListener("click", async () => {
    try {
      await api("/api/clipboard", {
        method: "POST",
        body: JSON.stringify({ text: $("clip-text").value }),
      });
      toast("PC panosuna kopyalandı");
    } catch (err) {
      toast(err.message, true);
    }
  });

  // File Manager
  async function loadRoots() {
    const res = await api("/api/files/roots");
    const sel = $("root-select");
    sel.innerHTML = "";
    res.roots.forEach((r) => {
      const opt = document.createElement("option");
      opt.value = r.key;
      opt.textContent = r.label;
      sel.appendChild(opt);
    });
    if (res.roots.some((r) => r.key === "downloads")) sel.value = "downloads";
    state.currentRoot = sel.value;
    state.currentPath = "";
  }

  let cachedFileEntries = [];

  function renderFileEntries(entries) {
    const q = ($("file-search-input") ? $("file-search-input").value : "").trim().toLowerCase();
    const filtered = q ? entries.filter((e) => e.name.toLowerCase().includes(q)) : entries;
    const list = $("file-list");
    list.innerHTML = "";
    if (!filtered.length) {
      list.innerHTML = `<div class="muted" style="padding:12px;">${entries.length ? "Eşleşen dosya yok." : "Klasör boş."}</div>`;
      return;
    }
    filtered.forEach((entry) => {
      const row = document.createElement("div");
      row.className = "list-item";
      const icon = entry.is_dir ? "📁" : "📄";
      const subText = entry.is_dir ? "Klasör" : formatBytes(entry.size);
      const main = document.createElement("div");
      main.className = "list-item-main";
      const title = document.createElement("div");
      title.className = "list-item-title";
      title.textContent = `${icon} ${entry.name}`;
      const sub = document.createElement("div");
      sub.className = "list-item-sub";
      sub.textContent = subText;
      main.append(title, sub);

      const actions = document.createElement("div");
      actions.className = "list-actions";

      const openBtn = document.createElement("button");
      openBtn.className = "btn btn-sm";
      openBtn.textContent = entry.is_dir ? "Aç" : "İndir";
      openBtn.addEventListener("click", async () => {
        if (entry.is_dir) {
          state.currentPath = entry.rel_path;
          if ($("file-search-input")) $("file-search-input").value = "";
          loadFiles();
        } else {
          const token = getSavedToken();
          const dlRes = await fetch(
            `/api/files/download?root=${encodeURIComponent(state.currentRoot)}&path=${encodeURIComponent(entry.rel_path)}`,
            { credentials: "same-origin", headers: token ? { Authorization: `Bearer ${token}` } : {} }
          );
          if (!dlRes.ok) {
            toast("Dosya indirilemedi", true);
            return;
          }
          const blob = await dlRes.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = entry.name;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        }
      });

      const pcBtn = document.createElement("button");
      pcBtn.className = "btn btn-sm btn-icon";
      pcBtn.title = "PC'de Aç";
      pcBtn.textContent = "🖥️";
      pcBtn.addEventListener("click", async () => {
        try {
          await api("/api/files/open", {
            method: "POST",
            body: JSON.stringify({ root: state.currentRoot, path: entry.rel_path }),
          });
          toast(`PC'de açıldı: ${entry.name}`);
        } catch (err) {
          toast(err.message, true);
        }
      });

      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-sm btn-icon";
      delBtn.title = "Sil";
      delBtn.textContent = "🗑️";
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction("Dosyayı Sil", `"${entry.name}" kalıcı olarak silinsin mi?`);
        if (!ok) return;
        try {
          await api("/api/files/delete", {
            method: "POST",
            body: JSON.stringify({ root: state.currentRoot, path: entry.rel_path }),
          });
          toast(`Silindi: ${entry.name}`);
          loadFiles();
        } catch (err) {
          toast(err.message, true);
        }
      });

      actions.append(openBtn, pcBtn, delBtn);
      row.append(main, actions);
      list.appendChild(row);
    });
  }

  async function loadFiles() {
    try {
      const res = await api(
        `/api/files/list?root=${encodeURIComponent(state.currentRoot)}&path=${encodeURIComponent(state.currentPath)}`
      );
      $("path-breadcrumb").textContent = `/${res.current_path}`;
      cachedFileEntries = res.entries || [];
      renderFileEntries(cachedFileEntries);
    } catch (err) {
      toast(err.message, true);
    }
  }

  if ($("file-search-input")) {
    $("file-search-input").addEventListener("input", () => renderFileEntries(cachedFileEntries));
  }

  $("root-select").addEventListener("change", (e) => {
    state.currentRoot = e.target.value;
    state.currentPath = "";
    loadFiles();
  });

  $("file-up-btn").addEventListener("click", () => {
    if (!state.currentPath) return;
    const parts = state.currentPath.split("/").filter(Boolean);
    parts.pop();
    state.currentPath = parts.join("/");
    loadFiles();
  });

  $("file-refresh-btn").addEventListener("click", loadFiles);

  $("file-mkdir-toggle").addEventListener("click", () => {
    $("mkdir-row").classList.toggle("hidden");
    if (!$("mkdir-row").classList.contains("hidden")) $("mkdir-input").focus();
  });

  $("mkdir-create-btn").addEventListener("click", async () => {
    const name = $("mkdir-input").value.trim();
    if (!name) return;
    try {
      await api("/api/files/mkdir", {
        method: "POST",
        body: JSON.stringify({ root: state.currentRoot, path: state.currentPath, name }),
      });
      $("mkdir-input").value = "";
      $("mkdir-row").classList.add("hidden");
      toast(`Klasör oluşturuldu: ${name}`);
      loadFiles();
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("file-upload-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("root", state.currentRoot);
    fd.append("path", state.currentPath);
    try {
      const res = await api("/api/files/upload", { method: "POST", body: fd });
      toast(`Yüklendi: ${res.filename}`);
      loadFiles();
    } catch (err) {
      toast(err.message, true);
    } finally {
      e.target.value = "";
    }
  });

  // Open Windows, Apps, URL & Processes
  async function loadWindows() {
    try {
      const res = await api("/api/windows");
      const list = $("windows-list");
      list.innerHTML = "";
      if (!res.windows || !res.windows.length) {
        list.innerHTML = `<div class="muted" style="padding:10px;">Açık masaüstü penceresi yok.</div>`;
        return;
      }
      res.windows.forEach((w) => {
        const row = document.createElement("div");
        row.className = "list-item";
        const main = document.createElement("div");
        main.className = "list-item-main";
        const title = document.createElement("div");
        title.className = "list-item-title";
        title.textContent = w.title;
        const sub = document.createElement("div");
        sub.className = "list-item-sub";
        sub.textContent = `PID ${w.pid}${w.minimized ? " • Küçültülmüş" : ""}`;
        main.append(title, sub);

        const actions = document.createElement("div");
        actions.className = "list-actions";

        const focusBtn = document.createElement("button");
        focusBtn.className = "btn btn-sm";
        focusBtn.textContent = "Öne";
        focusBtn.addEventListener("click", async () => {
          await api(`/api/windows/${w.hwnd}/focus`, { method: "POST" }).catch((e) => toast(e.message, true));
          loadWindows();
        });

        const minBtn = document.createElement("button");
        minBtn.className = "btn btn-sm btn-icon";
        minBtn.textContent = "—";
        minBtn.title = "Küçült";
        minBtn.addEventListener("click", async () => {
          await api(`/api/windows/${w.hwnd}/minimize`, { method: "POST" }).catch((e) => toast(e.message, true));
          loadWindows();
        });

        const closeBtn = document.createElement("button");
        closeBtn.className = "btn btn-danger btn-sm btn-icon";
        closeBtn.textContent = "✕";
        closeBtn.title = "Pencereyi Kapat";
        closeBtn.addEventListener("click", async () => {
          await api(`/api/windows/${w.hwnd}/close`, { method: "POST" }).catch((e) => toast(e.message, true));
          setTimeout(loadWindows, 300);
        });

        actions.append(focusBtn, minBtn, closeBtn);
        row.append(main, actions);
        list.appendChild(row);
      });
    } catch (_) {}
  }

  $("win-refresh-btn").addEventListener("click", loadWindows);

  let appEditMode = false;

  async function loadAppsAndShell() {
    const res = await api("/api/apps");
    state.allowShell = !!res.allow_shell;
    const grid = $("apps-grid");
    grid.innerHTML = "";
    (res.apps || []).forEach((app) => {
      const btn = document.createElement("button");
      btn.className = appEditMode ? "btn btn-danger" : "btn";
      btn.textContent = appEditMode ? `🗑️ ${app.name}` : `🚀 ${app.name}`;
      btn.addEventListener("click", async () => {
        if (appEditMode) {
          const ok = await confirmAction("Uygulamayı Sil", `"${app.name}" hızlı uygulamalardan kaldırılsın mı?`);
          if (!ok) return;
          try {
            await api(`/api/apps/${encodeURIComponent(app.id)}`, { method: "DELETE" });
            toast(`${app.name} kaldırıldı`);
            loadAppsAndShell();
          } catch (err) {
            toast(err.message, true);
          }
          return;
        }
        try {
          await api(`/api/apps/${encodeURIComponent(app.id)}/launch`, { method: "POST" });
          toast(`${app.name} başlatıldı`);
        } catch (err) {
          toast(err.message, true);
        }
      });
      grid.appendChild(btn);
    });

    if (state.allowShell) {
      $("shell-badge").textContent = "Aktif";
      $("shell-controls").classList.remove("hidden");
      $("shell-disabled-msg").classList.add("hidden");
    } else {
      $("shell-badge").textContent = "Kapalı";
      $("shell-controls").classList.add("hidden");
      $("shell-disabled-msg").classList.remove("hidden");
    }
  }

  $("app-add-toggle").addEventListener("click", () => {
    $("app-add-form").classList.toggle("hidden");
  });

  $("app-edit-toggle").addEventListener("click", () => {
    appEditMode = !appEditMode;
    $("app-edit-toggle").textContent = appEditMode ? "Bitti" : "Düzenle";
    loadAppsAndShell();
  });

  $("new-app-save-btn").addEventListener("click", async () => {
    const name = $("new-app-name").value.trim();
    const command = $("new-app-cmd").value.trim();
    if (!name || !command) return;
    try {
      await api("/api/apps", { method: "POST", body: JSON.stringify({ name, command }) });
      $("new-app-name").value = "";
      $("new-app-cmd").value = "";
      $("app-add-form").classList.add("hidden");
      toast(`${name} eklendi`);
      loadAppsAndShell();
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("url-open-btn").addEventListener("click", async () => {
    const url = $("url-input").value.trim();
    if (!url) return;
    try {
      await api("/api/open-url", { method: "POST", body: JSON.stringify({ url }) });
      $("url-input").value = "";
      toast("Bağlantı PC'de açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  });

  async function loadProcesses() {
    const q = $("proc-search").value.trim();
    try {
      const res = await api(`/api/processes?q=${encodeURIComponent(q)}&limit=40`);
      const list = $("proc-list");
      list.innerHTML = "";
      res.processes.forEach((p) => {
        const row = document.createElement("div");
        row.className = "list-item";
        const main = document.createElement("div");
        main.className = "list-item-main";
        const title = document.createElement("div");
        title.className = "list-item-title";
        title.textContent = p.name;
        const sub = document.createElement("div");
        sub.className = "list-item-sub";
        sub.textContent = `PID ${p.pid} • ${p.memory_mb} MB RAM`;
        main.append(title, sub);
        row.appendChild(main);

        if (p.protected) {
          const badge = document.createElement("span");
          badge.className = "muted";
          badge.textContent = "Korumalı";
          row.appendChild(badge);
        } else {
          const killBtn = document.createElement("button");
          killBtn.className = "btn btn-danger btn-sm";
          killBtn.textContent = "Sonlandır";
          killBtn.addEventListener("click", async () => {
            const ok = await confirmAction("İşlemi Sonlandır", `${p.name} (PID ${p.pid}) kapatılsın mı?`);
            if (!ok) return;
            try {
              await api(`/api/processes/${p.pid}/kill`, { method: "POST" });
              toast(`${p.name} sonlandırıldı`);
              loadProcesses();
            } catch (err) {
              toast(err.message, true);
            }
          });
          row.appendChild(killBtn);
        }
        list.appendChild(row);
      });
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("proc-refresh-btn").addEventListener("click", loadProcesses);
  let procSearchTimer = null;
  $("proc-search").addEventListener("input", () => {
    clearTimeout(procSearchTimer);
    procSearchTimer = setTimeout(loadProcesses, 250);
  });

  $("shell-run-btn").addEventListener("click", async () => {
    const command = $("shell-input").value.trim();
    if (!command) return;
    try {
      const res = await api("/api/shell", { method: "POST", body: JSON.stringify({ command }) });
      const out = $("shell-output");
      out.textContent = (res.stdout || "") + (res.stderr ? `\n[HATA]\n${res.stderr}` : "") || `(Çıkış kodu: ${res.returncode})`;
      out.classList.remove("hidden");
    } catch (err) {
      toast(err.message, true);
    }
  });

  function renderRemoteState(remote) {
    if (!remote) return;
    state.remoteState = remote;
    const badge = $("remote-status-badge");
    const box = $("remote-url-box");
    const copyBtn = $("remote-copy-link-btn");
    const toggleBtn = $("remote-toggle-btn");
    const note = $("remote-help-note");

    const enabled = !!remote.enabled;
    toggleBtn.textContent = enabled ? "⏸️ Uzaktan Erişimi Kapat" : "▶️ Uzaktan Erişimi Aç";
    toggleBtn.classList.toggle("btn-danger", enabled);
    toggleBtn.classList.toggle("btn-primary", !enabled);

    if (!enabled || remote.status === "disabled") {
      badge.textContent = "Kapalı";
      box.textContent = "Uzaktan erişim devre dışı (yalnızca aynı Wi-Fi üzerinden çalışır).";
      copyBtn.disabled = true;
    } else if (remote.status === "downloading") {
      const pct = remote.download_progress != null ? ` (%${remote.download_progress})` : "";
      badge.textContent = `İndiriliyor${pct}`;
      box.textContent = `Cloudflare tünel aracı indiriliyor${pct}...`;
      copyBtn.disabled = true;
    } else if (remote.status === "verifying") {
      badge.textContent = "🟡 Doğrulanıyor";
      box.textContent = "Tünel bağlantısı ve DNS doğrulanıyor (5-15 sn)...";
      copyBtn.disabled = true;
    } else if (remote.status === "connected" && remote.public_url) {
      if (remote.provider === "render_relay") {
        badge.textContent = "🟢 Aktif (Kalıcı Render)";
      } else if (remote.provider === "localhost_run") {
        badge.textContent = "🟢 Aktif (Yedek)";
      } else {
        badge.textContent = "🟢 Aktif";
      }
      box.textContent = remote.public_url;
      copyBtn.disabled = false;
    } else if (remote.status === "error") {
      badge.textContent = "⚠️ Hata";
      if (remote.error && (remote.error.includes("429") || remote.error.includes("Tunnelstore"))) {
        box.textContent = "Cloudflare yoğun — yedek tünele geçiliyor...";
      } else {
        box.textContent = remote.error || "Tünel bağlantısı kurulamadı, yeniden deneniyor...";
      }
      copyBtn.disabled = true;
    } else {
      badge.textContent = "🟡 Bağlanıyor";
      box.textContent = "Farklı internet bağlantısı hazırlanıyor...";
      copyBtn.disabled = true;
    }

    if ($("relay-url-input") && !$("relay-url-input").value && remote.relay_url) {
      $("relay-url-input").value = remote.relay_url;
    }

    if (note && (remote.provider === "cloudflare_quick" || remote.provider === "localhost_run" || remote.provider === "render_relay")) {
      note.textContent =
        remote.provider === "render_relay"
          ? "Kalıcı Render sunucusu bağlı! Adres hiç değişmeden 7/24 aynı kalır."
          : "Telefon mobil veride (4G/5G) veya başka bir Wi-Fi ağındayken de bu adres üzerinden PC'nize bağlanabilirsiniz.";
    }
  }

  $("remote-copy-link-btn").addEventListener("click", async () => {
    const remoteUrl = state.remoteState && state.remoteState.public_url;
    if (!remoteUrl) {
      toast("Uzaktan bağlantı adresi henüz hazır değil", true);
      return;
    }
    let token = getSavedToken();
    if (!token) {
      try {
        const res = await api("/api/auth/token");
        token = res.token;
        saveToken(token);
      } catch (err) {
        toast(err.message, true);
        return;
      }
    }
    const link = `${remoteUrl}/#pair_token=${encodeURIComponent(token)}`;
    try {
      await navigator.clipboard.writeText(link);
      toast("Farklı ağ kalıcı linki kopyalandı");
    } catch (_) {
      toast(remoteUrl);
    }
  });

  $("remote-restart-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/remote/restart", { method: "POST" });
      renderRemoteState(res);
      toast("Uzaktan erişim tüneli yenileniyor");
    } catch (err) {
      toast(err.message, true);
    }
  });

  if ($("remote-switch-btn")) {
    $("remote-switch-btn").addEventListener("click", async () => {
      try {
        const res = await api("/api/remote/switch", { method: "POST" });
        renderRemoteState(res);
        toast("Tünel sağlayıcısı değiştiriliyor...");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  $("remote-toggle-btn").addEventListener("click", async () => {
    const currentlyEnabled = !!(state.remoteState && state.remoteState.enabled);
    if (currentlyEnabled) {
      const ok = await confirmAction(
        "Uzaktan Erişimi Kapat",
        "Farklı internetlerden erişim kapatılsın mı? Şu anda tünel üzerinden bağlıysanız bağlantınız kesilir."
      );
      if (!ok) return;
    }
    try {
      const res = await api("/api/remote/toggle", {
        method: "POST",
        body: JSON.stringify({ enabled: !currentlyEnabled }),
      });
      renderRemoteState(res);
      toast(res.enabled ? "Uzaktan erişim açıldı" : "Uzaktan erişim kapatıldı");
    } catch (err) {
      toast(err.message, true);
    }
  });

  if ($("relay-config-toggle")) {
    $("relay-config-toggle").addEventListener("click", () => {
      const panel = $("relay-config-panel");
      if (panel) panel.classList.toggle("hidden");
    });
  }

  if ($("relay-save-btn")) {
    $("relay-save-btn").addEventListener("click", async () => {
      const relay_url = ($("relay-url-input").value || "").trim().replace(/\/+$/, "");
      const relay_secret = ($("relay-secret-input").value || "").trim();
      try {
        let tok = getSavedToken();
        if (!tok && relay_url) {
          const tRes = await api("/api/auth/token").catch(() => null);
          if (tRes && tRes.token) tok = tRes.token;
        }
        const res = await api("/api/remote/relay-config", {
          method: "POST",
          body: JSON.stringify({ relay_url, relay_secret }),
        });
        renderRemoteState(res);
        if (relay_url) {
          let targetOrigin = "";
          try { targetOrigin = new URL(relay_url).origin; } catch (_) {}
          if (targetOrigin && targetOrigin !== location.origin) {
            toast("Render kalıcı sunucusuna yönlendiriliyor...");
            const nextUrl = tok ? `${relay_url}/#pair_token=${encodeURIComponent(tok)}` : `${relay_url}/`;
            setTimeout(() => { location.href = nextUrl; }, 1800);
            return;
          }
        }
        toast(relay_url ? "Render rölesi kaydedildi, bağlanılıyor..." : "Render rölesi kapatıldı");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  // Voice Control Modal (Web Speech API tr-TR + text fallback)
  let speechRec = null;
  let speechListening = false;

  function setVoiceListening(active) {
    speechListening = active;
    const micBtn = $("voice-mic-btn");
    const statusEl = $("voice-status-text");
    if (micBtn) micBtn.classList.toggle("listening", active);
    if (statusEl) {
      statusEl.textContent = active ? "Dinleniyor... Türkçe komutunuzu söyleyin" : "Mikrofona dokunup Türkçe komut söyleyin";
    }
  }

  function stopVoiceRecognition() {
    if (speechRec) {
      try { speechRec.stop(); } catch (_) {}
      speechRec = null;
    }
    setVoiceListening(false);
  }

  async function runVoiceCommand(text, confirmed = false) {
    const cmd = (text || "").trim();
    if (!cmd) return;
    const transcriptEl = $("voice-transcript");
    const resultEl = $("voice-result");
    if (transcriptEl) {
      transcriptEl.textContent = cmd;
      transcriptEl.classList.remove("muted");
    }
    try {
      const res = await api("/api/voice/command", {
        method: "POST",
        body: JSON.stringify({ text: cmd, confirmed }),
      });
      if (res.requires_confirm) {
        const ok = await confirmAction("Sesli Komut Onayı", res.confirm_prompt || "Bu işlem uygulansın mı?");
        if (ok) {
          await runVoiceCommand(cmd, true);
        } else if (resultEl) {
          resultEl.textContent = "İşlem iptal edildi.";
          resultEl.className = "voice-reply error";
          resultEl.classList.remove("hidden");
        }
        return;
      }
      if (resultEl) {
        resultEl.textContent = res.reply || (res.ok ? "Komut uygulandı." : "Komut anlaşılamadı.");
        resultEl.className = res.ok ? "voice-reply" : "voice-reply error";
        resultEl.classList.remove("hidden");
      }
      if (res.ok) toast(res.reply || "Komut uygulandı");
    } catch (err) {
      if (resultEl) {
        resultEl.textContent = err.message;
        resultEl.className = "voice-reply error";
        resultEl.classList.remove("hidden");
      }
      toast(err.message, true);
    }
  }

  function startVoiceRecognition() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      const msg = location.protocol !== "https:" && location.hostname !== "127.0.0.1" && location.hostname !== "localhost"
        ? "Tarayıcı mikrofonu için HTTPS (Render/Tünel) gerekir; aşağıdan yazarak veya hazır tuşlarla çalıştırabilirsiniz."
        : "Bu tarayıcı ses tanımayı desteklemiyor; aşağıdan yazarak çalıştırabilirsiniz.";
      if ($("voice-status-text")) $("voice-status-text").textContent = msg;
      toast("Ses tanıma bu bağlantıda desteklenmiyor", true);
      return;
    }

    stopVoiceRecognition();
    const rec = new SpeechRec();
    rec.lang = "tr-TR";
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    speechRec = rec;
    setVoiceListening(true);

    let finalText = "";
    rec.onresult = (ev) => {
      let interim = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const txt = ev.results[i][0].transcript;
        if (ev.results[i].isFinal) finalText += txt + " ";
        else interim += txt;
      }
      const preview = (finalText + interim).trim();
      if (preview && $("voice-transcript")) {
        $("voice-transcript").textContent = preview;
        $("voice-transcript").classList.remove("muted");
      }
    };
    rec.onerror = (ev) => {
      setVoiceListening(false);
      if (ev.error === "not-allowed") {
        if ($("voice-status-text")) $("voice-status-text").textContent = "Mikrofon izni reddedildi.";
      } else if (ev.error !== "aborted") {
        if ($("voice-status-text")) $("voice-status-text").textContent = `Ses hatası (${ev.error}). Tekrar deneyin veya yazın.`;
      }
    };
    rec.onend = () => {
      const spoken = finalText.trim();
      setVoiceListening(false);
      speechRec = null;
      if (spoken) runVoiceCommand(spoken, false);
    };
    try {
      rec.start();
    } catch (_) {
      setVoiceListening(false);
    }
  }

  function openVoiceModal() {
    const modal = $("voice-modal");
    if (!modal) return;
    modal.classList.remove("hidden");
  }

  function closeVoiceModal() {
    stopVoiceRecognition();
    const modal = $("voice-modal");
    if (modal) modal.classList.add("hidden");
  }

  if ($("voice-open-btn")) $("voice-open-btn").addEventListener("click", openVoiceModal);
  if ($("pad-voice-btn")) $("pad-voice-btn").addEventListener("click", openVoiceModal);
  if ($("live-voice-btn")) $("live-voice-btn").addEventListener("click", openVoiceModal);
  if ($("voice-close-btn")) $("voice-close-btn").addEventListener("click", closeVoiceModal);
  if ($("voice-modal")) {
    $("voice-modal").addEventListener("click", (e) => {
      if (e.target === $("voice-modal")) closeVoiceModal();
    });
  }
  if ($("voice-mic-btn")) {
    $("voice-mic-btn").addEventListener("click", () => {
      if (speechListening) stopVoiceRecognition();
      else startVoiceRecognition();
    });
  }
  if ($("voice-send-btn")) {
    $("voice-send-btn").addEventListener("click", () => {
      const txt = $("voice-text-input").value;
      $("voice-text-input").value = "";
      runVoiceCommand(txt, false);
    });
  }
  if ($("voice-text-input")) {
    $("voice-text-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        const txt = $("voice-text-input").value;
        $("voice-text-input").value = "";
        runVoiceCommand(txt, false);
      }
    });
  }
  document.querySelectorAll("[data-voice-sample]").forEach((chip) => {
    chip.addEventListener("click", () => runVoiceCommand(chip.dataset.voiceSample, false));
  });

  function renderSavedPcCard(sys, wol) {
    const hasToken = !!getSavedToken();
    $("saved-pc-badge").textContent = hasToken ? "✅ Telefona Kayıtlı" : "Oturum Aktif";
    const firstAdapter = (wol && wol.adapters && wol.adapters[0]) || (sys && sys.addresses && sys.addresses[0]) || {};
    const host = (sys && sys.hostname) || "Bilgisayar";
    const mac = firstAdapter.mac || "-";
    const ip = firstAdapter.ip || location.hostname;
    $("saved-pc-info").textContent = `${host} • ${PC_BASE} • MAC: ${mac}`;
    upsertSavedPcProfile({ hostname: host, mac, ip });
  }

  $("copy-pair-link-btn").addEventListener("click", async () => {
    let token = getSavedToken();
    if (!token) {
      try {
        const res = await api("/api/auth/token");
        token = res.token;
        saveToken(token);
      } catch (err) {
        toast(err.message, true);
        return;
      }
    }
    const link = `${PC_BASE}/#pair_token=${encodeURIComponent(token)}`;
    try {
      await navigator.clipboard.writeText(link);
      toast("Kalıcı bağlantı kopyalandı");
    } catch (_) {
      toast("Bağlantı hazır: adres çubuğundan yer imi ekleyin");
    }
  });

  $("forget-pc-btn").addEventListener("click", async () => {
    const ok = await confirmAction("PC Kaydını Sil", "Bu bilgisayara ait kayıtlı oturum telefondan silinsin mi?");
    if (!ok) return;
    removeSavedPcProfile();
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    showAuth();
    toast("PC kaydı silindi");
  });

  // =========================================================================
  // PERIPHERALS, DRIVERS & UNIFIED CROSS-BRAND RGB SYNC STUDIO (tab-rgb)
  // =========================================================================
  const rgbStudio = {
    color_hex: "#00f5a0",
    secondary_hex: "#00d9f5",
    mode: "static",
    brightness: 100,
    target: "all",
    sync_ui: true,
    animTimer: null,
  };

  function hexToRgbTriplet(hex) {
    const clean = String(hex || "#00f5a0").trim().replace(/^#/, "");
    const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean.padEnd(6, "0");
    const n = parseInt(full.slice(0, 6), 16);
    if (Number.isNaN(n)) return [0, 245, 160];
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function applyUiAccentColor(hex) {
    const [r, g, b] = hexToRgbTriplet(hex);
    const root = document.documentElement;
    root.style.setProperty("--accent", hex);
    root.style.setProperty("--accent-rgb", `${r}, ${g}, ${b}`);
  }

  function refreshRgbPreviewVars(displayHex = null) {
    const activeColor = rgbStudio.mode === "off" ? "#27272a" : (displayHex || rgbStudio.color_hex);
    const root = document.documentElement;
    if (rgbStudio.target === "all" || rgbStudio.target === "keyboard") {
      root.style.setProperty("--rgb-kb-preview", activeColor);
    }
    if (rgbStudio.target === "all" || rgbStudio.target === "mouse") {
      root.style.setProperty("--rgb-ms-preview", activeColor);
    }
    if (rgbStudio.target === "all" || rgbStudio.target === "case") {
      root.style.setProperty("--rgb-case-preview", activeColor);
    }
    if ($("rgb-hex-readout")) {
      $("rgb-hex-readout").textContent = String(displayHex || rgbStudio.color_hex).toUpperCase();
    }
    if (rgbStudio.sync_ui && rgbStudio.mode !== "off") {
      applyUiAccentColor(displayHex || rgbStudio.color_hex);
    }
  }

  function syncRgbControlsUi() {
    document.querySelectorAll("[data-rgb-target]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.rgbTarget === rgbStudio.target);
    });
    document.querySelectorAll("[data-rgb-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.rgbMode === rgbStudio.mode);
    });
    document.querySelectorAll("[data-swatch]").forEach((sw) => {
      sw.classList.toggle("active", sw.dataset.swatch.toLowerCase() === rgbStudio.color_hex.toLowerCase());
    });
    if ($("rgb-primary-picker")) $("rgb-primary-picker").value = rgbStudio.color_hex;
    if ($("rgb-secondary-picker")) $("rgb-secondary-picker").value = rgbStudio.secondary_hex;
    if ($("rgb-bri-slider")) $("rgb-bri-slider").value = String(rgbStudio.brightness);
    if ($("rgb-bri-val")) $("rgb-bri-val").textContent = `${rgbStudio.brightness}%`;
    if ($("rgb-sync-ui-chk")) $("rgb-sync-ui-chk").checked = !!rgbStudio.sync_ui;
    refreshRgbPreviewVars();

    clearInterval(rgbStudio.animTimer);
    rgbStudio.animTimer = null;
    if (rgbStudio.mode === "spectrum") {
      let hue = 0;
      rgbStudio.animTimer = setInterval(() => {
        hue = (hue + 14) % 360;
        refreshRgbPreviewVars(`hsl(${hue}, 95%, 56%)`);
      }, 180);
    }
  }

  let rgbPushDebounce = null;
  async function pushRgbSyncNow(silent = false) {
    clearTimeout(rgbPushDebounce);
    try {
      const res = await api("/api/peripherals/rgb", {
        method: "POST",
        body: JSON.stringify({
          color_hex: rgbStudio.color_hex,
          secondary_hex: rgbStudio.secondary_hex,
          mode: rgbStudio.mode,
          brightness: rgbStudio.brightness,
          target: rgbStudio.target,
          sync_ui: rgbStudio.sync_ui,
        }),
      });
      const sync = res.sync || {};
      const activeEngines = [];
      if (sync.direct_hid && sync.direct_hid.ok) {
        activeEngines.push(`Doğrudan USB HID (${(sync.direct_hid.devices || []).join(" + ")})`);
      }
      if (sync.razer_chroma && sync.razer_chroma.ok) {
        activeEngines.push(`Razer Chroma (${(sync.razer_chroma.endpoints || []).join("+")})`);
      }
      if (sync.openrgb && sync.openrgb.ok && sync.openrgb.count > 0) {
        const orgbDevs = Array.isArray(sync.openrgb.devices) ? sync.openrgb.devices.filter(Boolean) : [];
        const uniqueDevs = [...new Set(orgbDevs)];
        const label = uniqueDevs.length && uniqueDevs.length <= 3
          ? uniqueDevs.join(" + ")
          : `${sync.openrgb.count} cihaz`;
        activeEngines.push(`OpenRGB (${label})`);
      }
      if (sync.steelseries && sync.steelseries.ok) activeEngines.push("SteelSeries GG");
      if (sync.logitech && sync.logitech.ok) activeEngines.push("Logitech G HUB");
      if (sync.msi_gpu_i2c && sync.msi_gpu_i2c.ok) {
        activeEngines.push(`MSI GPU I2C (${(sync.msi_gpu_i2c.devices || []).join(" + ")})`);
      }
      if (sync.msi_lightkeeper && sync.msi_lightkeeper.ok) activeEngines.push("MSI Mystic Light (GPU)");
      const changed = sync.changed ?? activeEngines.length > 0;
      const hints = Array.isArray(sync.hints) ? sync.hints : [];
      const badge = $("rgb-sync-badge");
      if (badge) {
        badge.textContent = !changed ? "Uygulanamadı" : rgbStudio.mode === "off" ? "Kapalı" : "Eşitlendi";
      }
      if ($("rgb-sync-detail")) {
        $("rgb-sync-detail").textContent = changed
          ? `Aktif Köprüler: ${activeEngines.join(" • ")}`
          : `Renk hiçbir cihaza ulaşmadı. ${hints.join(" ") || "Razer Synapse veya OpenRGB açık olmalıdır."}`;
      }
      if (!silent) {
        if (changed) toast("Ekipman rengi eşitlendi");
        else toast(hints[0] || "Renk hiçbir cihaza uygulanamadı", true);
      }
    } catch (err) {
      if (!silent) toast(err.message, true);
    }
  }

  function scheduleRgbSync() {
    clearTimeout(rgbPushDebounce);
    rgbPushDebounce = setTimeout(() => pushRgbSyncNow(true), 120);
  }

  function renderPeripheralsData(data) {
    if (!data) return;
    const devs = data.devices || [];

    const conflictsBox = $("periph-conflicts-box");
    if (conflictsBox) {
      const conflicts = Array.isArray(data.conflicts) ? data.conflicts : [];
      conflictsBox.innerHTML = "";
      conflictsBox.classList.toggle("hidden", conflicts.length === 0);
      conflicts.forEach((c) => {
        const row = document.createElement("div");
        row.className = `nx-conflict-row ${c.severity === "info" ? "info" : "warn"}`;
        const meta = document.createElement("div");
        meta.className = "nx-conflict-meta";
        meta.innerHTML = `
          <div class="nx-conflict-title">${escapeHtml(c.title || "Sürücü Çakışması")}</div>
          <div class="nx-conflict-desc">${escapeHtml(c.description || "")}</div>
        `;
        row.appendChild(meta);
        if (c.action) {
          const btn = document.createElement("button");
          btn.className = "btn btn-sm btn-primary";
          btn.type = "button";
          btn.textContent = c.button_label || "Düzelt";
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              const res = await api("/api/peripherals/fix-conflict", {
                method: "POST",
                body: JSON.stringify({ action: c.action }),
              });
              toast(res.message || "Çakışma düzeltildi", !res.ok);
              await loadPeripherals(true);
              if (res.ok) {
                setTimeout(() => pushRgbSyncNow(true), 250);
              }
            } catch (err) {
              toast(err.message || "İşlem başarısız", true);
            } finally {
              btn.disabled = false;
            }
          });
          row.appendChild(btn);
        }
        conflictsBox.appendChild(row);
      });
    }

    const catMap = {
      keyboard: "KLAVYE",
      mouse: "MOUSE",
      headset: "KULAKLIK",
      mousepad: "MOUSEPAD",
      motherboard: "KASA & ANAKART",
      ram: "RAM",
      gpu: "EKRAN KARTI",
      cooler: "SOĞUTUCU",
      led_strip: "LED ŞERİT",
      case: "KASA",
    };

    const devBox = $("periph-devices-list");
    if (devBox) {
      let noteEl = $("periph-note");
      if (!noteEl) {
        noteEl = document.createElement("div");
        noteEl.id = "periph-note";
        noteEl.className = "nx-periph-note";
        devBox.parentNode.insertBefore(noteEl, devBox);
      }
      noteEl.textContent = data.note || "";
      noteEl.classList.toggle("hidden", !data.note);
      devBox.innerHTML = "";
      if (!devs.length) {
        devBox.innerHTML = `<div class="muted small">Takılı RGB donanım bulunamadı.</div>`;
      } else {
        devs.forEach((d) => {
          const catLabel =
            catMap[d.category] ||
            (d.vid ? "EKİPMAN" : String(d.brand || "EKİPMAN").toLocaleUpperCase("tr-TR"));
          const subParts = [d.brand, d.id].filter((x) => x && String(x).trim() && x !== d.model);
          const okCtrl = ["direct_hid", "openrgb", "razer_chroma", "msi_lightkeeper", "msi_gpu_i2c", "steelseries", "logitech"].includes(d.control);
          const row = document.createElement("div");
          row.className = "nx-dev-item";
          row.innerHTML = `
            <div class="nx-dev-meta">
              <div class="nx-dev-title">${escapeHtml(d.model)}</div>
              ${subParts.length ? `<div class="nx-dev-sub">${subParts.map((x) => escapeHtml(String(x))).join(" • ")}</div>` : ""}
              ${d.control_note ? `<div class="nx-dev-sub" style="color:${okCtrl ? "var(--ok, #00f5a0)" : "var(--warn, #fbbf24)"}">${escapeHtml(d.control_note)}</div>` : ""}
            </div>
            <span class="badge nx-dev-badge">${escapeHtml(catLabel)}</span>
          `;
          devBox.appendChild(row);
        });
      }
    }

    const kbDevs = devs.filter((d) => d.category === "keyboard");
    const msDevs = devs.filter((d) => d.category === "mouse");
    const hsDevs = devs.filter((d) => d.category === "headset");
    const mpDevs = devs.filter((d) => d.category === "mousepad");
    const fanMbDevs = devs.filter((d) => d.category === "motherboard" || d.category === "case");
    const ramDevs = devs.filter((d) => d.category === "ram");
    const gpuDevs = devs.filter((d) => d.category === "gpu");
    const coolerDevs = devs.filter((d) => d.category === "cooler");
    const stripDevs = devs.filter((d) => d.category === "led_strip");

    const toggleVizSlot = (slotId, labelId, items) => {
      const slot = $(slotId);
      const lbl = $(labelId);
      if (!slot) return;
      slot.classList.toggle("hidden", items.length === 0);
      if (lbl && items.length > 0) {
        const counts = new Map();
        items.forEach((d) => {
          const name = String(d.model || "").trim();
          if (name) counts.set(name, (counts.get(name) || 0) + 1);
        });
        lbl.textContent = Array.from(counts.entries())
          .map(([name, cnt]) => (cnt > 1 ? `${name} (×${cnt})` : name))
          .join(" + ");
      }
    };

    toggleVizSlot("viz-slot-keyboard", "viz-kb-label", kbDevs);
    toggleVizSlot("viz-slot-mouse", "viz-ms-label", msDevs);
    toggleVizSlot("viz-slot-headset", "viz-headset-label", hsDevs);
    toggleVizSlot("viz-slot-mousepad", "viz-mousepad-label", mpDevs);
    toggleVizSlot("viz-slot-fans", "viz-fans-label", fanMbDevs);
    toggleVizSlot("viz-slot-ram", "viz-ram-label", ramDevs);
    toggleVizSlot("viz-slot-gpu", "viz-gpu-label", gpuDevs);
    toggleVizSlot("viz-slot-cooler", "viz-cooler-label", coolerDevs);
    toggleVizSlot("viz-slot-strip", "viz-strip-label", stripDevs);

    const hasCase = fanMbDevs.length + ramDevs.length + gpuDevs.length + coolerDevs.length + stripDevs.length > 0;
    const hasPeriph = kbDevs.length + msDevs.length + hsDevs.length + mpDevs.length > 0;
    if ($("viz-case-card")) $("viz-case-card").classList.toggle("hidden", !hasCase);
    if ($("viz-periph-row")) $("viz-periph-row").classList.toggle("hidden", !hasPeriph);
    if ($("viz-empty-hint")) $("viz-empty-hint").classList.toggle("hidden", devs.length > 0);

    // Target buttons: hide undetected groups
    const kbBtn = document.querySelector('[data-rgb-target="keyboard"]');
    const msBtn = document.querySelector('[data-rgb-target="mouse"]');
    const caseBtn = document.querySelector('[data-rgb-target="case"]');
    if (kbBtn) kbBtn.classList.toggle("hidden", kbDevs.length === 0);
    if (msBtn) msBtn.classList.toggle("hidden", msDevs.length === 0);
    if (caseBtn) caseBtn.classList.toggle("hidden", !hasCase);
    if (
      (rgbStudio.target === "keyboard" && kbDevs.length === 0) ||
      (rgbStudio.target === "mouse" && msDevs.length === 0) ||
      (rgbStudio.target === "case" && !hasCase)
    ) {
      rgbStudio.target = "all";
      syncRgbControlsUi();
    }

    // Ecosystem SDK bridges
    const bridgesBox = $("periph-bridges-list");
    if (bridgesBox && data.bridges) {
      bridgesBox.innerHTML = "";
      Object.values(data.bridges).forEach((b) => {
        const row = document.createElement("div");
        row.className = "nx-dev-item";
        row.innerHTML = `
          <div class="nx-dev-meta">
            <div class="nx-dev-title">${escapeHtml(b.name)}</div>
            <div class="nx-dev-sub">${escapeHtml(b.status || "")}</div>
          </div>
          <span class="badge ${b.available ? "badge-ok" : ""}">${b.available ? "AKTİF" : "PASİF"}</span>
        `;
        bridgesBox.appendChild(row);
      });
    }

    // Auto-discovered installed drivers
    const drvBox = $("periph-drivers-list");
    if (drvBox) {
      drvBox.innerHTML = "";
      (data.drivers || []).forEach((drv) => {
        const row = document.createElement("div");
        row.className = "nx-dev-item";
        const meta = document.createElement("div");
        meta.className = "nx-dev-meta";
        meta.innerHTML = `<div class="nx-dev-title">${escapeHtml(drv.name)}</div><div class="nx-dev-sub">${escapeHtml(drv.exe_path || "Sistemde kurulu")}</div>`;
        row.appendChild(meta);
        if (drv.exe_path) {
          const openBtn = document.createElement("button");
          openBtn.className = "btn btn-sm";
          openBtn.type = "button";
          openBtn.textContent = "PC'de Aç";
          openBtn.addEventListener("click", () => {
            api("/api/peripherals/driver/launch", {
              method: "POST",
              body: JSON.stringify({ exe_path: drv.exe_path }),
            })
              .then(() => toast(`${drv.name} açıldı`))
              .catch((e) => toast(e.message, true));
          });
          row.appendChild(openBtn);
        }
        drvBox.appendChild(row);
      });
    }

    if ($("kb-driver-input") && data.custom_keyboard_driver && !$("kb-driver-input").value) {
      $("kb-driver-input").value = data.custom_keyboard_driver;
    }
    if ($("ms-driver-input") && data.custom_mouse_driver && !$("ms-driver-input").value) {
      $("ms-driver-input").value = data.custom_mouse_driver;
    }

    if (data.tuning) {
      if ($("tune-mspeed")) $("tune-mspeed").value = String(data.tuning.mouse_speed);
      if ($("tune-mspeed-val")) $("tune-mspeed-val").textContent = String(data.tuning.mouse_speed);
      if ($("tune-wheel")) $("tune-wheel").value = String(data.tuning.wheel_lines);
      if ($("tune-wheel-val")) $("tune-wheel-val").textContent = String(data.tuning.wheel_lines);
      if ($("tune-kspeed")) $("tune-kspeed").value = String(data.tuning.keyboard_speed);
      if ($("tune-kspeed-val")) $("tune-kspeed-val").textContent = String(data.tuning.keyboard_speed);
      if ($("tune-precision-chk")) $("tune-precision-chk").checked = !!data.tuning.pointer_precision;
    }

    if (data.active_rgb && data.active_rgb.color_hex) {
      rgbStudio.color_hex = data.active_rgb.color_hex;
      if (data.active_rgb.secondary_hex) rgbStudio.secondary_hex = data.active_rgb.secondary_hex;
      if (data.active_rgb.mode) rgbStudio.mode = data.active_rgb.mode;
      if (typeof data.active_rgb.brightness === "number") rgbStudio.brightness = data.active_rgb.brightness;
      if (data.active_rgb.target) rgbStudio.target = data.active_rgb.target;
      if (typeof data.active_rgb.sync_ui === "boolean") rgbStudio.sync_ui = data.active_rgb.sync_ui;
      syncRgbControlsUi();
    }
  }

  async function loadPeripherals(force = false) {
    try {
      const data = await api(`/api/peripherals?refresh=${force ? 1 : 0}`);
      renderPeripheralsData(data);
    } catch (_) {}
  }

  document.querySelectorAll("[data-rgb-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      rgbStudio.target = btn.dataset.rgbTarget;
      syncRgbControlsUi();
      scheduleRgbSync();
    });
  });

  document.querySelectorAll("[data-rgb-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      rgbStudio.mode = btn.dataset.rgbMode;
      syncRgbControlsUi();
      pushRgbSyncNow(false);
    });
  });

  document.querySelectorAll("[data-swatch]").forEach((sw) => {
    sw.addEventListener("click", () => {
      rgbStudio.color_hex = sw.dataset.swatch;
      if (rgbStudio.mode === "off") rgbStudio.mode = "static";
      syncRgbControlsUi();
      pushRgbSyncNow(false);
    });
  });

  $("rgb-primary-picker")?.addEventListener("input", (e) => {
    rgbStudio.color_hex = e.target.value;
    if (rgbStudio.mode === "off") rgbStudio.mode = "static";
    syncRgbControlsUi();
    scheduleRgbSync();
  });

  $("rgb-secondary-picker")?.addEventListener("input", (e) => {
    rgbStudio.secondary_hex = e.target.value;
    syncRgbControlsUi();
    scheduleRgbSync();
  });

  $("rgb-bri-slider")?.addEventListener("input", (e) => {
    rgbStudio.brightness = Number(e.target.value);
    if ($("rgb-bri-val")) $("rgb-bri-val").textContent = `${rgbStudio.brightness}%`;
    scheduleRgbSync();
  });

  $("rgb-sync-ui-chk")?.addEventListener("change", (e) => {
    rgbStudio.sync_ui = e.target.checked;
    if (rgbStudio.sync_ui) applyUiAccentColor(rgbStudio.color_hex);
    else applyUiAccentColor("#00f5a0");
    scheduleRgbSync();
  });

  $("rgb-apply-btn")?.addEventListener("click", () => pushRgbSyncNow(false));
  $("periph-rescan-btn")?.addEventListener("click", () => {
    toast("Donanım ve sürücüler taranıyor...");
    loadPeripherals(true);
  });

  $("openrgb-admin-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/peripherals/openrgb/start?admin=1", { method: "POST" });
      toast(res.message || "OpenRGB yönetici olarak başlatılıyor", !res.ok);
      loadPeripherals(true);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("openrgb-start-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/peripherals/openrgb/start", { method: "POST" });
      toast(res.message || "OpenRGB kontrol edildi", !res.ok);
      loadPeripherals(true);
    } catch (err) {
      toast(err.message, true);
    }
  });

  let openrgbInstallPoll = null;
  function watchOpenrgbInstall() {
    clearInterval(openrgbInstallPoll);
    const btn = $("openrgb-install-btn");
    const startedAt = Date.now();
    if (btn) btn.disabled = true;
    const stop = () => {
      clearInterval(openrgbInstallPoll);
      openrgbInstallPoll = null;
      if (btn) btn.disabled = false;
    };
    openrgbInstallPoll = setInterval(async () => {
      try {
        const st = await api("/api/peripherals/openrgb/install-status");
        if (st.state === "running" && Date.now() - startedAt < 10 * 60 * 1000) return;
        stop();
        toast(st.message || (st.installed ? "OpenRGB kuruldu" : "OpenRGB kurulamadı"), st.state !== "done");
        loadPeripherals(true);
      } catch (_) {
        /* panel restarting or offline: keep polling until timeout */
        if (Date.now() - startedAt > 10 * 60 * 1000) stop();
      }
    }, 3000);
  }

  $("openrgb-install-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/peripherals/openrgb/install", { method: "POST" });
      toast(res.message || "Kurulum başlatıldı", !res.ok);
      if (res.state === "running") watchOpenrgbInstall();
      else loadPeripherals(true);
    } catch (err) {
      toast(err.message, true);
    }
  });

  async function saveCustomDriver(role, inputId) {
    const val = $(inputId)?.value.trim() || "";
    try {
      await api("/api/peripherals/driver/save", {
        method: "POST",
        body: JSON.stringify({ role, exe_path: val }),
      });
      toast("Sürücü yolu kaydedildi");
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function openCustomDriver(inputId) {
    const val = $(inputId)?.value.trim() || "";
    if (!val) {
      toast("Önce sürücü .exe dosya yolunu girin", true);
      return;
    }
    try {
      await api("/api/peripherals/driver/launch", {
        method: "POST",
        body: JSON.stringify({ exe_path: val }),
      });
      toast("Sürücü yazılımı PC'de açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("kb-driver-save-btn")?.addEventListener("click", () => saveCustomDriver("keyboard", "kb-driver-input"));
  $("kb-driver-open-btn")?.addEventListener("click", () => openCustomDriver("kb-driver-input"));
  $("ms-driver-save-btn")?.addEventListener("click", () => saveCustomDriver("mouse", "ms-driver-input"));
  $("ms-driver-open-btn")?.addEventListener("click", () => openCustomDriver("ms-driver-input"));

  let tuneDebounce = null;
  function pushInputTuning() {
    clearTimeout(tuneDebounce);
    tuneDebounce = setTimeout(() => {
      api("/api/peripherals/tuning", {
        method: "POST",
        body: JSON.stringify({
          mouse_speed: Number($("tune-mspeed")?.value || 10),
          wheel_lines: Number($("tune-wheel")?.value || 3),
          keyboard_speed: Number($("tune-kspeed")?.value || 31),
          pointer_precision: !!$("tune-precision-chk")?.checked,
        }),
      }).catch((e) => toast(e.message, true));
    }, 100);
  }

  $("tune-mspeed")?.addEventListener("input", (e) => {
    if ($("tune-mspeed-val")) $("tune-mspeed-val").textContent = e.target.value;
    pushInputTuning();
  });
  $("tune-wheel")?.addEventListener("input", (e) => {
    if ($("tune-wheel-val")) $("tune-wheel-val").textContent = e.target.value;
    pushInputTuning();
  });
  $("tune-kspeed")?.addEventListener("input", (e) => {
    if ($("tune-kspeed-val")) $("tune-kspeed-val").textContent = e.target.value;
    pushInputTuning();
  });
  $("tune-precision-chk")?.addEventListener("change", pushInputTuning);

  // =========================================================================
  // PHONE APP MODE — PC APPS AS NATIVE MOBILE APPS (tab-phoneapps)
  // =========================================================================
  let phoneAppsCache = { running: [], apps: [] };
  const previewBlobUrls = [];

  function clearPreviewBlobs() {
    while (previewBlobUrls.length) {
      try { URL.revokeObjectURL(previewBlobUrls.pop()); } catch (_) {}
    }
  }

  async function loadWindowPreviewImg(hwnd, imgEl, placeholderEl) {
    const token = getSavedToken();
    try {
      const res = await fetch(`/api/windows/${hwnd}/preview.jpg?width=380&t=${Date.now()}`, {
        credentials: "same-origin",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!res.ok) return;
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      previewBlobUrls.push(url);
      imgEl.onload = () => {
        imgEl.classList.remove("hidden");
        if (placeholderEl) placeholderEl.classList.add("hidden");
      };
      imgEl.src = url;
    } catch (_) {}
  }

  function syncAppModeChrome() {
    const active = !!(state.activeAppWindow && state.activeAppWindow.hwnd > 0);
    $("app-mode-banner")?.classList.toggle("hidden", !active);
    $("app-mode-navbar")?.classList.toggle("hidden", !active);
    if (active && $("app-mode-title")) {
      $("app-mode-title").textContent = state.activeAppWindow.app_name || state.activeAppWindow.title || "Uygulama";
    }
  }

  function enterPhoneAppMode(hwnd, title, appName = "") {
    const cleanHwnd = Number(hwnd || 0);
    if (cleanHwnd <= 0) {
      activateMainTab("tab-screen");
      return;
    }
    state.activeAppWindow = { hwnd: cleanHwnd, title: title || "Uygulama", app_name: appName || title || "Uygulama" };
    state.zoom = 1.0;
    syncZoomControls();
    syncTapModeButtons("left");
    syncAppModeChrome();
    activateMainTab("tab-screen");
    if (state.streaming) pushScreenSettings(true);
    toast(`${state.activeAppWindow.app_name} mobil uygulama modunda açıldı`);
  }

  function exitPhoneAppMode(goToLauncher = false) {
    state.activeAppWindow = null;
    state.screenRoi = { left: 0, top: 0, w: 1, h: 1, zoom: 1.0 };
    syncAppModeChrome();
    syncTapModeButtons("pad");
    if (goToLauncher) {
      activateMainTab("tab-phoneapps");
    } else if (state.streaming) {
      pushScreenSettings(true);
    }
  }

  $("app-mode-back-btn")?.addEventListener("click", () => exitPhoneAppMode(true));
  $("app-mode-exit-btn")?.addEventListener("click", () => {
    exitPhoneAppMode(false);
    toast("Tam masaüstü görünümüne dönüldü");
  });
  $("app-mode-max-btn")?.addEventListener("click", async () => {
    if (!state.activeAppWindow) return;
    await api(`/api/windows/${state.activeAppWindow.hwnd}/maximize`, { method: "POST" }).catch((e) => toast(e.message, true));
    if (state.streaming) setTimeout(() => pushScreenSettings(true), 180);
  });
  $("app-mode-close-btn")?.addEventListener("click", async () => {
    if (!state.activeAppWindow) return;
    const h = state.activeAppWindow.hwnd;
    await api(`/api/windows/${h}/close`, { method: "POST" }).catch((e) => toast(e.message, true));
    toast("Uygulama kapatıldı");
    exitPhoneAppMode(true);
  });
  $("app-nav-home-btn")?.addEventListener("click", () => exitPhoneAppMode(true));
  $("app-nav-recents-btn")?.addEventListener("click", () => activateMainTab("tab-phoneapps"));

  function makeAppMonogram(name) {
    const words = String(name || "U").trim().split(/\s+/).filter(Boolean);
    if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
    return String(words[0] || "U").slice(0, 2).toUpperCase();
  }

  function renderPhoneAppsLauncher() {
    const q = ($("phoneapps-search")?.value || "").trim().toLocaleLowerCase("tr-TR");
    const grid = $("phoneapps-launcher-grid");
    if (!grid) return;
    grid.innerHTML = "";
    const filtered = (phoneAppsCache.apps || []).filter((a) => !q || String(a.name || "").toLocaleLowerCase("tr-TR").includes(q));
    if (!filtered.length) {
      grid.innerHTML = `<div class="muted small" style="grid-column:1/-1;">Eşleşen uygulama bulunamadı.</div>`;
      return;
    }
    filtered.forEach((app) => {
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = `nx-app-tile${app.running_hwnd ? " running" : ""}`;
      tile.innerHTML = `
        ${app.running_hwnd ? `<span class="nx-app-live-dot" title="Şu an açık"></span>` : ""}
        <div class="nx-app-monogram">${escapeHtml(makeAppMonogram(app.name))}</div>
        <span class="nx-app-lbl">${escapeHtml(app.name)}</span>
      `;
      tile.addEventListener("click", async () => {
        toast(`${app.name} açılıyor...`);
        try {
          const res = await api("/api/phone-apps/launch", {
            method: "POST",
            body: JSON.stringify({
              kind: app.kind,
              target: app.target,
              name: app.name,
              hwnd: Number(app.running_hwnd || 0),
            }),
          });
          if (res.hwnd && Number(res.hwnd) > 0) {
            enterPhoneAppMode(res.hwnd, res.title, res.app_name || app.name);
          } else {
            exitPhoneAppMode(false);
            activateMainTab("tab-screen");
          }
        } catch (err) {
          toast(err.message, true);
        }
      });
      grid.appendChild(tile);
    });
  }

  function renderPhoneAppsRunning() {
    clearPreviewBlobs();
    const grid = $("phoneapps-running-grid");
    if (!grid) return;
    grid.innerHTML = "";
    const running = phoneAppsCache.running || [];
    if (!running.length) {
      grid.innerHTML = `<div class="muted small">Şu an açık masaüstü penceresi yok. Aşağıdaki simgelerden bir uygulama başlatabilirsiniz.</div>`;
      return;
    }
    running.forEach((w) => {
      const card = document.createElement("div");
      card.className = `nx-recent-card${w.foreground ? " is-fg" : ""}`;

      const thumb = document.createElement("div");
      thumb.className = "nx-recent-thumb";
      const img = document.createElement("img");
      img.className = "hidden";
      img.alt = w.app_name || w.title;
      const ph = document.createElement("span");
      ph.className = "nx-recent-placeholder";
      ph.textContent = w.minimized ? "Simge Durumunda" : (w.app_name || "Önizleme");
      const badge = document.createElement("span");
      badge.className = "nx-recent-badge";
      badge.textContent = w.foreground ? "AKTİF" : (w.minimized ? "KÜÇÜLTÜLDÜ" : "AÇIK");
      thumb.append(img, ph, badge);
      thumb.addEventListener("click", async () => {
        await api(`/api/windows/${w.hwnd}/focus`, { method: "POST" }).catch(() => {});
        enterPhoneAppMode(w.hwnd, w.title, w.app_name);
      });
      if (!w.minimized) {
        loadWindowPreviewImg(w.hwnd, img, ph);
      }

      const body = document.createElement("div");
      body.className = "nx-recent-body";
      body.innerHTML = `
        <div class="nx-recent-app">${escapeHtml(w.app_name || w.title)}</div>
        <div class="nx-recent-win">${escapeHtml(w.title)}</div>
      `;

      const btns = document.createElement("div");
      btns.className = "nx-recent-btns";

      const openAppBtn = document.createElement("button");
      openAppBtn.type = "button";
      openAppBtn.className = "btn btn-primary btn-sm";
      openAppBtn.textContent = "Uygulama Gibi Aç";
      openAppBtn.addEventListener("click", async () => {
        await api(`/api/windows/${w.hwnd}/focus`, { method: "POST" }).catch(() => {});
        enterPhoneAppMode(w.hwnd, w.title, w.app_name);
      });

      const maxBtn = document.createElement("button");
      maxBtn.type = "button";
      maxBtn.className = "btn btn-sm";
      maxBtn.title = "Tam Ekran Yap";
      maxBtn.textContent = "⛶";
      maxBtn.addEventListener("click", async () => {
        await api(`/api/windows/${w.hwnd}/maximize`, { method: "POST" }).catch((e) => toast(e.message, true));
        loadPhoneApps(false);
      });

      const minBtn = document.createElement("button");
      minBtn.type = "button";
      minBtn.className = "btn btn-sm";
      minBtn.title = "Küçült";
      minBtn.textContent = "—";
      minBtn.addEventListener("click", async () => {
        await api(`/api/windows/${w.hwnd}/minimize`, { method: "POST" }).catch((e) => toast(e.message, true));
        loadPhoneApps(false);
      });

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "btn btn-danger btn-sm";
      closeBtn.title = "Kapat";
      closeBtn.textContent = "✕";
      closeBtn.addEventListener("click", async () => {
        await api(`/api/windows/${w.hwnd}/close`, { method: "POST" }).catch((e) => toast(e.message, true));
        if (state.activeAppWindow && state.activeAppWindow.hwnd === w.hwnd) {
          state.activeAppWindow = null;
          syncAppModeChrome();
        }
        setTimeout(() => loadPhoneApps(false), 250);
      });

      btns.append(openAppBtn, maxBtn, minBtn, closeBtn);
      body.appendChild(btns);
      card.append(thumb, body);
      grid.appendChild(card);
    });
  }

  async function loadPhoneApps(force = false) {
    try {
      const res = await api(`/api/phone-apps?refresh=${force ? 1 : 0}`);
      phoneAppsCache = res || { running: [], apps: [] };
      renderPhoneAppsRunning();
      renderPhoneAppsLauncher();
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("phoneapps-refresh-btn")?.addEventListener("click", () => loadPhoneApps(true));
  $("phoneapps-desk-btn")?.addEventListener("click", () => {
    exitPhoneAppMode(false);
    activateMainTab("tab-screen");
  });
  $("phoneapps-search")?.addEventListener("input", renderPhoneAppsLauncher);
  $("phoneapps-add-toggle")?.addEventListener("click", () => {
    $("phoneapps-add-drawer")?.classList.toggle("hidden");
  });
  $("phoneapps-new-save")?.addEventListener("click", async () => {
    const name = $("phoneapps-new-name")?.value.trim() || "";
    const command = $("phoneapps-new-cmd")?.value.trim() || "";
    if (!name || !command) {
      toast("Uygulama adı ve komut girin", true);
      return;
    }
    try {
      await api("/api/apps", { method: "POST", body: JSON.stringify({ name, command }) });
      $("phoneapps-new-name").value = "";
      $("phoneapps-new-cmd").value = "";
      $("phoneapps-add-drawer")?.classList.add("hidden");
      toast("Uygulama başlangıç ekranına eklendi");
      loadPhoneApps(false);
      loadAppsAndShell();
    } catch (err) {
      toast(err.message, true);
    }
  });

  async function initAppData() {
    connectControlWs();
    if ($("tab-screen").classList.contains("active") && !state.userPausedStream) {
      startScreenStream();
    }
    try {
      const [sys, audio, mons] = await Promise.all([
        api("/api/system"),
        api("/api/audio"),
        api("/api/monitors"),
      ]);
      renderTelemetry(sys, audio);
      const monSel = $("monitor-select");
      monSel.innerHTML = "";
      (mons.monitors || []).forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m.index;
        opt.textContent = `${m.label} (${m.width}x${m.height})`;
        monSel.appendChild(opt);
      });
      if (mons.monitors && mons.monitors.length > 1) monSel.value = "1";
      const [_, __, wol, ___, lockState, _audio, remoteState] = await Promise.all([
        loadRoots(),
        loadAppsAndShell(),
        loadWolInfo(),
        loadBrightness(),
        api("/api/control-lock").catch(() => null),
        loadAudioInputs(),
        api("/api/remote/status").catch(() => null),
      ]);
      if (lockState) applyControlLockState(lockState);
      if (remoteState) renderRemoteState(remoteState);
      renderSavedPcCard(sys, wol);
      await loadFiles();
      loadPeripherals(false);
      window.dispatchEvent(new CustomEvent("sqnova:init", { detail: { sys, audio } }));
    } catch (err) {
      toast(err.message, true);
    }
  }

  window.sqnovaPanel = {
    api,
    toast,
    confirmAction,
    escapeHtml,
    state,
    formatBytes,
    renderTelemetry,
  };

  // Bootstrap
  (async () => {
    if (location.hash && location.hash.includes("pair_token=")) {
      const params = new URLSearchParams(location.hash.slice(1));
      const pairedToken = params.get("pair_token");
      if (pairedToken) {
        saveToken(pairedToken);
      }
      history.replaceState(null, "", "/");
    }
    try {
      const status = await api("/api/auth/status");
      state.allowShell = !!status.allow_shell;
      state.account = status.account || null;
      if (status.authenticated) {
        if (!state.account && !getSavedToken()) {
          const tok = await api("/api/auth/token").catch(() => null);
          if (tok && tok.token) saveToken(tok.token);
        }
        showApp();
      } else {
        showAuth();
      }
    } catch (_) {
      showAuth();
    }
  })();
})();
