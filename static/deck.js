(() => {
  const getP = () => window.sqnovaPanel;
  const $ = (id) => document.getElementById(id);

  const deckState = {
    initialized: false,
    editing: false,
    deck: { active_page: "desk", pages: [] },
    catalog: [],
    templates: [],
    notes: "",
    todos: [],
    macros: [],
    sessions: [],
    micState: { available: false, volume: 100, muted: false },
    nowPlaying: { available: false, title: "", artist: "", album: "", app: "", status: "Stopped" },
    powerPlans: [],
    weather: null,
    obs: null,
    webhooks: [],
    docker: null,
    ha: null,
    integrations: null,
    wakeLock: null,
    deskFullscreen: false,
    pomodoro: {
      durationSec: 25 * 60,
      remainingSec: 25 * 60,
      running: false,
      label: "Odak",
      timer: null,
    },
    clockInterval: null,
    notesSaveTimer: null,
    lastSlowRefresh: 0,
  };

  function esc(str) {
    const p = getP();
    return p ? p.escapeHtml(str) : String(str || "");
  }

  function toast(msg, isErr = false) {
    const p = getP();
    if (p) p.toast(msg, isErr);
  }

  async function api(url, opts) {
    const p = getP();
    if (!p) throw new Error("Panel hazır değil");
    return p.api(url, opts);
  }

  function isDeckTabActive() {
    const tab = $("tab-deck");
    return !!(tab && tab.classList.contains("active"));
  }

  function playChime() {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      [523.25, 659.25, 783.99].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = freq;
        const start = ctx.currentTime + idx * 0.14;
        gain.gain.setValueAtTime(0.08, start);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.35);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(start + 0.36);
      });
    } catch (_) {}
  }

  // ---- Modal Helpers ----
  function openModal(id) {
    const el = $(id);
    if (el) el.classList.remove("hidden");
  }

  function closeModal(id) {
    const el = $(id);
    if (el) el.classList.add("hidden");
  }

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
  });

  // ---- Desk Fullscreen + Screen Wake Lock ----
  async function setDeskFullscreen(active) {
    deckState.deskFullscreen = !!active;
    document.body.classList.toggle("desk-fullscreen", deckState.deskFullscreen);
    const fsBtn = $("deck-fs-btn");
    if (fsBtn) {
      fsBtn.textContent = deckState.deskFullscreen ? "✕ Çık" : "⛶ Desk";
      fsBtn.classList.toggle("btn-danger", deckState.deskFullscreen);
      fsBtn.classList.toggle("btn-primary", !deckState.deskFullscreen);
    }

    if (deckState.deskFullscreen) {
      if (document.documentElement.requestFullscreen) {
        document.documentElement.requestFullscreen().catch(() => {});
      }
      if ("wakeLock" in navigator) {
        try {
          deckState.wakeLock = await navigator.wakeLock.request("screen");
        } catch (_) {}
      }
      toast("Desk Modu aktif");
    } else {
      if (document.fullscreenElement && document.exitFullscreen) {
        document.exitFullscreen().catch(() => {});
      }
      if (deckState.wakeLock) {
        deckState.wakeLock.release().catch(() => {});
        deckState.wakeLock = null;
      }
    }
  }

  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState === "visible" && deckState.deskFullscreen && "wakeLock" in navigator) {
      try {
        deckState.wakeLock = await navigator.wakeLock.request("screen");
      } catch (_) {}
    }
  });

  // ---- Data Loaders ----
  async function loadDeckBundle() {
    try {
      const data = await api("/api/deck");
      deckState.deck = data.deck || deckState.deck;
      deckState.catalog = data.catalog || [];
      deckState.templates = data.templates || [];
      deckState.notes = data.notes || "";
      deckState.todos = Array.isArray(data.todos) ? data.todos : [];
      renderDeckPageTabs();
      renderDeckGrid();
    } catch (_) {}
  }

  async function loadMacros() {
    try {
      const res = await api("/api/macros");
      deckState.macros = res.macros || [];
      renderToolsMacros();
      updateMacroWidgets();
    } catch (_) {}
  }

  async function loadAudioSessions() {
    try {
      const res = await api("/api/audio/sessions");
      deckState.sessions = res.sessions || [];
      deckState.micState = res.mic || deckState.micState;
      renderAppMixerList($("app-mixer-list"));
      syncMicAndPanicButtons();
      updateMixerWidgets();
      updateMasterAudioWidgets();
    } catch (_) {}
  }

  async function loadNowPlaying() {
    try {
      const np = await api("/api/audio/now-playing");
      deckState.nowPlaying = np || deckState.nowPlaying;
      renderMediaNowPlaying();
      updateNowPlayingWidgets();
    } catch (_) {}
  }

  async function loadPowerPlans() {
    try {
      const res = await api("/api/system/power-plans");
      deckState.powerPlans = res.plans || [];
      renderPowerPlansList($("power-plans-list"));
      updatePowerPlanWidgets();
    } catch (_) {}
  }

  async function loadWeather(force = false) {
    if (!force && deckState.weather) return;
    try {
      deckState.weather = await api("/api/desk/weather");
      updateWeatherWidgets();
    } catch (_) {}
  }

  async function loadIntegrationsData() {
    const types = new Set(getActivePageWidgets().map((w) => w.type));
    const tasks = [];
    if (types.has("weather")) tasks.push(loadWeather());
    if (types.has("obs_deck")) {
      tasks.push(api("/api/integrations/obs/status").then((d) => { deckState.obs = d; updateObsWidgets(); }).catch(() => {}));
    }
    if (types.has("webhooks")) {
      tasks.push(api("/api/webhooks").then((d) => { deckState.webhooks = d.events || []; updateWebhookWidgets(); }).catch(() => {}));
    }
    if (types.has("docker")) {
      tasks.push(api("/api/integrations/docker").then((d) => { deckState.docker = d; updateDockerWidgets(); }).catch(() => {}));
    }
    if (types.has("home_assistant")) {
      tasks.push(api("/api/integrations/ha/states").then((d) => { deckState.ha = d; updateHaWidgets(); }).catch(() => {}));
    }
    if (types.has("now_playing")) tasks.push(loadNowPlaying());
    if (types.has("app_mixer") || types.has("master_audio")) tasks.push(loadAudioSessions());
    if (types.has("power_plan")) tasks.push(loadPowerPlans());
    if (types.has("macro_pad")) tasks.push(loadMacros());
    await Promise.all(tasks);
  }

  function getActivePage() {
    const pages = deckState.deck.pages || [];
    return pages.find((p) => p.id === deckState.deck.active_page) || pages[0] || null;
  }

  function getActivePageWidgets() {
    const page = getActivePage();
    return page && Array.isArray(page.widgets) ? page.widgets : [];
  }

  async function saveDeckLayout() {
    try {
      const res = await api("/api/deck", {
        method: "PUT",
        body: JSON.stringify(deckState.deck),
      });
      deckState.deck = res.deck || deckState.deck;
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ---- Shared Controls (Medya & Araçlar Tabs + Deck Widgets) ----
  function syncMicAndPanicButtons() {
    const p = getP();
    const sysMuted = !!(p && p.state && p.state.muted);
    const micMuted = !!deckState.micState.muted;
    const allMuted = sysMuted && (deckState.micState.available ? micMuted : true);

    const panicBtn = $("panic-mute-btn");
    if (panicBtn) {
      panicBtn.textContent = allMuted ? "🔊 Acil Sessiz (Aç)" : "🚨 Acil Sessiz";
      panicBtn.classList.toggle("btn-primary", allMuted);
      panicBtn.classList.toggle("btn-danger", !allMuted);
    }

    const hwMicBtn = $("hw-mic-mute-btn");
    if (hwMicBtn) {
      hwMicBtn.disabled = !deckState.micState.available;
      hwMicBtn.textContent = micMuted ? "🎙️ Mikrofonu Aç" : "🔇 Mikrofonu Sustur";
      hwMicBtn.classList.toggle("btn-danger", micMuted);
    }

    const badge = $("mic-hw-badge");
    if (badge) {
      badge.textContent = deckState.micState.available
        ? micMuted
          ? "Mikrofon Kapalı"
          : `Mikrofon Açık (%${deckState.micState.volume})`
        : "Mikrofon Algılanmadı";
    }
  }

  async function triggerPanicMute() {
    const p = getP();
    const sysMuted = !!(p && p.state && p.state.muted);
    const micMuted = !!deckState.micState.muted;
    const nextMute = !(sysMuted && (deckState.micState.available ? micMuted : true));
    try {
      const res = await api("/api/audio/panic-mute", {
        method: "POST",
        body: JSON.stringify({ muted: nextMute }),
      });
      if (p && p.state) p.state.muted = !!res.muted;
      if (res.mic) deckState.micState = res.mic;
      if (res.master && $("vol-label")) {
        $("vol-label").textContent = res.master.muted ? `${res.master.volume}% (Sessiz)` : `${res.master.volume}%`;
        $("mute-btn").textContent = res.master.muted ? "🔊 Sesi Aç" : "🔇 Sessiz";
      }
      syncMicAndPanicButtons();
      updateMasterAudioWidgets();
      toast(res.muted ? "Acil Sessiz: Hoparlör & Mikrofon kapatıldı" : "Ses & Mikrofon tekrar açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function toggleHardwareMic() {
    try {
      const next = !deckState.micState.muted;
      const res = await api("/api/audio/mic", {
        method: "POST",
        body: JSON.stringify({ muted: next }),
      });
      deckState.micState = res;
      syncMicAndPanicButtons();
      updateMasterAudioWidgets();
      toast(res.muted ? "PC mikrofonu susturuldu" : "PC mikrofonu açıldı");
    } catch (err) {
      toast(err.message, true);
    }
  }

  function renderAppMixerList(container) {
    if (!container) return;
    if (!deckState.sessions.length) {
      container.innerHTML = `<div class="muted" style="padding:6px 0;">Aktif ses çalan uygulama yok.</div>`;
      return;
    }
    container.innerHTML = deckState.sessions
      .map(
        (s) => `
      <div class="mixer-row" data-app-id="${esc(s.id)}">
        <div class="mixer-top">
          <span class="mixer-name">${s.active ? "🟢 " : ""}${esc(s.display_name)}</span>
          <span class="muted" data-mixer-val>${s.muted ? "Sessiz" : s.volume + "%"}</span>
          <button class="btn btn-sm mixer-mute-btn ${s.muted ? "btn-danger" : ""}" data-mixer-mute="${esc(s.id)}" data-muted="${s.muted ? "1" : "0"}" type="button">${s.muted ? "Aç" : "Sustur"}</button>
        </div>
        <input class="slider mixer-slider" type="range" min="0" max="100" value="${Number(s.volume) || 0}" data-mixer-slider="${esc(s.id)}" />
      </div>`
      )
      .join("");

    container.querySelectorAll(".mixer-slider").forEach((slider) => {
      let debounce = null;
      slider.addEventListener("input", () => {
        const row = slider.closest(".mixer-row");
        const valEl = row && row.querySelector("[data-mixer-val]");
        if (valEl) valEl.textContent = `${slider.value}%`;
        clearTimeout(debounce);
        debounce = setTimeout(async () => {
          const appId = slider.dataset.mixerSlider;
          try {
            const res = await api("/api/audio/sessions/set", {
              method: "POST",
              body: JSON.stringify({ app_id: appId, volume: Number(slider.value) }),
            });
            const found = deckState.sessions.find((x) => x.id === appId);
            if (found) found.volume = res.volume;
          } catch (err) {
            toast(err.message, true);
          }
        }, 120);
      });
    });

    container.querySelectorAll(".mixer-mute-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const appId = btn.dataset.mixerMute;
        const nextMuted = btn.dataset.muted !== "1";
        try {
          await api("/api/audio/sessions/set", {
            method: "POST",
            body: JSON.stringify({ app_id: appId, muted: nextMuted }),
          });
          await loadAudioSessions();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  function renderMediaNowPlaying() {
    const np = deckState.nowPlaying || {};
    const titleEl = $("np-title");
    const artistEl = $("np-artist");
    const badgeEl = $("np-status-badge");
    if (!titleEl || !artistEl || !badgeEl) return;
    if (np.available && (np.title || np.artist)) {
      titleEl.textContent = np.title || "Bilinmeyen Parça";
      artistEl.textContent = [np.artist, np.album].filter(Boolean).join(" • ") || np.app || "PC Medyası";
      badgeEl.textContent = np.status === "Playing" ? "▶️ Çalıyor" : "⏸️ Duraklatıldı";
    } else {
      titleEl.textContent = "Aktif medya algılanmadı";
      artistEl.textContent = "PC'de Spotify, YouTube veya tarayıcı medyası açın";
      badgeEl.textContent = "Bekleniyor";
    }
  }

  function renderPowerPlansList(container) {
    if (!container) return;
    if (!deckState.powerPlans.length) {
      container.innerHTML = `<div class="muted" style="padding:4px 0;">Güç planları okunamadı.</div>`;
      return;
    }
    container.innerHTML = deckState.powerPlans
      .map(
        (plan) => `
      <button class="btn btn-sm ${plan.active ? "btn-primary" : ""}" data-power-plan="${esc(plan.guid)}" type="button" style="justify-content:space-between; width:100%;">
        <span>${plan.active ? "⚡ " : ""}${esc(plan.name)}</span>
        <span class="muted" style="font-size:0.72rem;">${plan.active ? "Aktif" : "Seç"}</span>
      </button>`
      )
      .join("");

    container.querySelectorAll("[data-power-plan]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api("/api/system/power-plans", {
            method: "POST",
            body: JSON.stringify({ guid: btn.dataset.powerPlan }),
          });
          deckState.powerPlans = res.plans || [];
          renderPowerPlansList($("power-plans-list"));
          updatePowerPlanWidgets();
          toast("Güç planı değiştirildi");
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  async function runMacro(macro) {
    const p = getP();
    if (macro.confirm && p) {
      const ok = await p.confirmAction("Makro Onayı", `"${macro.name}" çalıştırılsın mı?`);
      if (!ok) return;
    }
    try {
      const res = await api(`/api/macros/${encodeURIComponent(macro.id)}/run`, { method: "POST" });
      toast(res.message || `${macro.name} çalıştırıldı`);
    } catch (err) {
      toast(err.message, true);
    }
  }

  function buildMacroGridHtml(macros, showEditIcons) {
    return macros
      .map(
        (m) => `
      <button class="macro-btn" data-run-macro="${esc(m.id)}" style="--macro-color:${esc(m.color || "#38bdf8")};" type="button">
        ${showEditIcons ? `<span class="macro-edit-tag" data-edit-macro="${esc(m.id)}">✏️</span>` : ""}
        <span class="macro-ico">${esc(m.icon || "⚡")}</span>
        <span class="macro-lbl">${esc(m.name)}</span>
      </button>`
      )
      .join("");
  }

  function bindMacroGrid(container, allowEdit = true) {
    if (!container) return;
    container.innerHTML = buildMacroGridHtml(deckState.macros, allowEdit);
    container.querySelectorAll("[data-edit-macro]").forEach((editTag) => {
      editTag.addEventListener("click", (e) => {
        e.stopPropagation();
        const found = deckState.macros.find((m) => m.id === editTag.dataset.editMacro);
        if (found) openMacroEditor(found);
      });
    });
    container.querySelectorAll("[data-run-macro]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const found = deckState.macros.find((m) => m.id === btn.dataset.runMacro);
        if (found) runMacro(found);
      });
    });
  }

  function renderToolsMacros() {
    bindMacroGrid($("tools-macro-grid"), true);
  }

  function openMacroEditor(macro = null) {
    $("macro-edit-id").value = macro ? macro.id : "";
    $("macro-edit-icon").value = macro ? macro.icon || "⚡" : "⚡";
    $("macro-edit-name").value = macro ? macro.name || "" : "";
    $("macro-edit-kind").value = macro ? macro.kind || "combo" : "combo";
    $("macro-edit-color").value = macro && /^#[0-9a-fA-F]{6}$/.test(macro.color || "") ? macro.color : "#38bdf8";
    $("macro-edit-value").value = macro ? macro.value || "" : "";
    $("macro-edit-confirm").checked = !!(macro && macro.confirm);
    $("macro-delete-btn").classList.toggle("hidden", !macro);
    openModal("macro-editor-modal");
  }

  // ---- Deck Page Tabs & Visual Layout Editor ----
  function renderDeckPageTabs() {
    const wrap = $("deck-page-tabs");
    if (!wrap) return;
    const pages = deckState.deck.pages || [];
    const activeId = deckState.deck.active_page;
    wrap.innerHTML = pages
      .map(
        (pg) =>
          `<button class="deck-page-tab ${pg.id === activeId ? "active" : ""}" data-deck-page="${esc(pg.id)}" type="button">${esc(pg.name)}</button>`
      )
      .join("");

    wrap.querySelectorAll("[data-deck-page]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        deckState.deck.active_page = btn.dataset.deckPage;
        renderDeckPageTabs();
        renderDeckGrid();
        await loadIntegrationsData();
        saveDeckLayout();
      });
    });

    const editBar = $("deck-edit-bar");
    if (editBar) editBar.classList.toggle("hidden", !deckState.editing);
    const editBtn = $("deck-edit-btn");
    if (editBtn) {
      editBtn.classList.toggle("btn-primary", deckState.editing);
      editBtn.textContent = deckState.editing ? "✓ Düzenleme Açık" : "✏️ Düzenle";
    }
  }

  function widgetBodyHtml(widget) {
    switch (widget.type) {
      case "clock":
        return `
          <div class="clock-time" data-clock-time>--:--:--</div>
          <div class="muted" data-clock-date style="font-size:0.78rem;">--</div>`;
      case "weather":
        return `<div data-weather-body class="muted">Yükleniyor...</div>`;
      case "pomodoro":
        return `
          <div class="pomodoro-wrap">
            <div class="pomodoro-time" data-pomo-time>25:00</div>
            <div class="progress-track" style="width:100%;"><div class="progress-fill" data-pomo-bar style="width:100%;"></div></div>
            <div class="row" style="width:100%; justify-content:center; gap:5px;">
              <button class="btn btn-primary btn-sm" data-pomo-toggle type="button">Başlat</button>
              <button class="btn btn-sm" data-pomo-reset type="button">Sıfırla</button>
            </div>
            <div class="row" style="width:100%; justify-content:center; gap:4px;">
              <button class="btn btn-sm" data-pomo-preset="25" type="button">25d</button>
              <button class="btn btn-sm" data-pomo-preset="5" type="button">5d</button>
              <button class="btn btn-sm" data-pomo-preset="15" type="button">15d</button>
            </div>
          </div>`;
      case "cpu_ram":
        return `<div data-cpu-ram-body class="muted">Telemetri bekleniyor...</div>`;
      case "gpu_ping":
        return `<div data-gpu-ping-body class="muted">GPU / Ping bekleniyor...</div>`;
      case "network":
        return `<div data-net-body class="muted">Ağ verisi bekleniyor...</div>`;
      case "now_playing":
        return `
          <div data-np-body class="now-playing-bar"></div>
          <div class="btn-grid-4" style="margin-top:8px;">
            <button class="btn btn-sm" data-deck-media="prev" type="button">⏮️</button>
            <button class="btn btn-primary btn-sm" data-deck-media="play_pause" type="button">⏯️</button>
            <button class="btn btn-sm" data-deck-media="next" type="button">⏭️</button>
            <button class="btn btn-sm" data-deck-media="stop" type="button">⏹️</button>
          </div>`;
      case "master_audio":
        return `<div data-master-audio-body></div>`;
      case "app_mixer":
        return `<div data-app-mixer-body class="list" style="max-height:230px;"></div>`;
      case "macro_pad":
        return `<div data-macro-pad-body class="macro-grid"></div>`;
      case "power_plan":
        return `<div data-power-plan-body class="list" style="max-height:200px;"></div>`;
      case "quick_power":
        return `
          <div class="btn-grid" style="gap:6px;">
            <button class="btn btn-sm" data-deck-power="lock" type="button">🔒 Kilitle</button>
            <button class="btn btn-sm" data-deck-power="monitor_off" type="button">🌑 Ekran Kapat</button>
            <button class="btn btn-sm" data-deck-power="monitor_on" type="button">☀️ Ekran Aç</button>
            <button class="btn btn-sm" data-deck-alert="Telefon kontrolünden uyarı!" type="button">📢 PC Uyarısı</button>
          </div>`;
      case "obs_deck":
        return `<div data-obs-body class="muted">OBS durumu kontrol ediliyor...</div>`;
      case "webhooks":
        return `<div data-webhooks-body class="muted">Webhook bekleniyor...</div>`;
      case "docker":
        return `<div data-docker-body class="muted">Docker kontrol ediliyor...</div>`;
      case "home_assistant":
        return `<div data-ha-body class="muted">Home Assistant kontrol ediliyor...</div>`;
      case "notes":
        return `<textarea class="textarea desk-notes-area" data-notes-area rows="4" placeholder="Masaüstü notlarınız otomatik kaydedilir...">${esc(deckState.notes)}</textarea>`;
      case "checklist":
        return `
          <div class="row" style="margin-bottom:8px;">
            <input class="input" data-todo-input type="text" placeholder="Yeni görev ekle..." />
            <button class="btn btn-primary btn-sm" data-todo-add type="button">Ekle</button>
          </div>
          <div data-todo-list class="list" style="max-height:210px;"></div>`;
      default:
        return `<div class="muted">Bilinmeyen widget</div>`;
    }
  }

  function widgetTitle(type) {
    const found = deckState.catalog.find((c) => c.type === type);
    return found ? `${found.icon} ${found.name}` : type;
  }

  function renderDeckGrid() {
    const grid = $("deck-grid");
    if (!grid) return;
    const widgets = getActivePageWidgets();
    if (!widgets.length) {
      grid.innerHTML = `<div class="card" style="grid-column:1 / -1; text-align:center;">
        <p class="muted" style="margin:0 0 10px;">Bu sayfada henüz widget yok.</p>
        <button id="deck-empty-add-btn" class="btn btn-primary btn-sm" type="button">+ Widget Ekle</button>
      </div>`;
      const btn = $("deck-empty-add-btn");
      if (btn) btn.addEventListener("click", openWidgetCatalogModal);
      return;
    }

    grid.innerHTML = widgets
      .map(
        (w, idx) => `
      <article class="card deck-widget ${w.colSpan >= 2 ? "span-2" : ""}" data-widget-id="${esc(w.id)}" data-widget-type="${esc(w.type)}">
        <div class="deck-widget-head">
          <span class="deck-widget-title">${esc(widgetTitle(w.type))}</span>
          ${
            deckState.editing
              ? `<div class="deck-edit-controls">
                  <button class="btn btn-sm btn-icon" data-w-move="-1" data-w-idx="${idx}" title="Öne Al" type="button">◀</button>
                  <button class="btn btn-sm btn-icon" data-w-move="1" data-w-idx="${idx}" title="Sona Al" type="button">▶</button>
                  <button class="btn btn-sm" data-w-span="${idx}" title="Genişlik" type="button">${w.colSpan >= 2 ? "1x" : "2x"}</button>
                  <button class="btn btn-danger btn-sm btn-icon" data-w-del="${idx}" title="Kaldır" type="button">✕</button>
                </div>`
              : ""
          }
        </div>
        <div class="deck-widget-body">${widgetBodyHtml(w)}</div>
      </article>`
      )
      .join("");

    // Bind editor controls
    grid.querySelectorAll("[data-w-move]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.wIdx);
        const delta = Number(btn.dataset.wMove);
        const target = idx + delta;
        const page = getActivePage();
        if (!page || target < 0 || target >= page.widgets.length) return;
        const [item] = page.widgets.splice(idx, 1);
        page.widgets.splice(target, 0, item);
        renderDeckGrid();
        saveDeckLayout();
      });
    });

    grid.querySelectorAll("[data-w-span]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.wSpan);
        const page = getActivePage();
        if (!page || !page.widgets[idx]) return;
        page.widgets[idx].colSpan = page.widgets[idx].colSpan >= 2 ? 1 : 2;
        renderDeckGrid();
        saveDeckLayout();
      });
    });

    grid.querySelectorAll("[data-w-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.wDel);
        const page = getActivePage();
        if (!page) return;
        page.widgets.splice(idx, 1);
        renderDeckGrid();
        saveDeckLayout();
      });
    });

    // Bind widget-specific interactive controls
    grid.querySelectorAll("[data-deck-media]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/media/${btn.dataset.deckMedia}`, { method: "POST" });
          setTimeout(loadNowPlaying, 300);
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    grid.querySelectorAll("[data-deck-power]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api("/api/power", {
            method: "POST",
            body: JSON.stringify({ action: btn.dataset.deckPower, delay_seconds: 0 }),
          });
          toast(res.message || "Komut gönderildi");
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    grid.querySelectorAll("[data-deck-alert]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api("/api/alert", {
            method: "POST",
            body: JSON.stringify({ title: "PhoneBox Deck", message: btn.dataset.deckAlert, mode: "both", level: "info", beep: true }),
          });
          toast("PC ekranına uyarı gönderildi");
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    // Bind Pomodoro
    grid.querySelectorAll("[data-pomo-toggle]").forEach((btn) => {
      btn.addEventListener("click", togglePomodoro);
    });
    grid.querySelectorAll("[data-pomo-reset]").forEach((btn) => {
      btn.addEventListener("click", () => resetPomodoro(Math.round(deckState.pomodoro.durationSec / 60)));
    });
    grid.querySelectorAll("[data-pomo-preset]").forEach((btn) => {
      btn.addEventListener("click", () => resetPomodoro(Number(btn.dataset.pomoPreset)));
    });

    // Bind Notes
    grid.querySelectorAll("[data-notes-area]").forEach((area) => {
      area.addEventListener("input", () => {
        deckState.notes = area.value;
        clearTimeout(deckState.notesSaveTimer);
        deckState.notesSaveTimer = setTimeout(async () => {
          try {
            await api("/api/desk/notes", {
              method: "PUT",
              body: JSON.stringify({ notes: deckState.notes }),
            });
          } catch (_) {}
        }, 450);
      });
    });

    // Bind Checklist
    grid.querySelectorAll("[data-todo-add]").forEach((btn) => {
      const box = btn.closest(".deck-widget-body");
      const inp = box && box.querySelector("[data-todo-input]");
      const addTodo = async () => {
        const text = inp ? inp.value.trim() : "";
        if (!text) return;
        deckState.todos.unshift({ id: `t-${Date.now()}`, text, done: false });
        if (inp) inp.value = "";
        updateChecklistWidgets();
        await saveTodos();
      };
      btn.addEventListener("click", addTodo);
      if (inp) inp.addEventListener("keydown", (e) => { if (e.key === "Enter") addTodo(); });
    });

    // Populate live sections right after DOM build
    updateClockWidgets();
    updatePomodoroWidgets();
    updateWeatherWidgets();
    updateTelemetryWidgets(getP() && getP().state ? getP().state.lastTelemetry : null);
    updateNowPlayingWidgets();
    updateMasterAudioWidgets();
    updateMixerWidgets();
    updateMacroWidgets();
    updatePowerPlanWidgets();
    updateObsWidgets();
    updateWebhookWidgets();
    updateDockerWidgets();
    updateHaWidgets();
    updateChecklistWidgets();
  }

  // ---- Widget Updaters ----
  function updateClockWidgets() {
    const now = new Date();
    const timeStr = now.toLocaleTimeString("tr-TR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const dateStr = now.toLocaleDateString("tr-TR", { weekday: "long", day: "numeric", month: "long" });
    document.querySelectorAll("[data-clock-time]").forEach((el) => { el.textContent = timeStr; });
    document.querySelectorAll("[data-clock-date]").forEach((el) => { el.textContent = dateStr; });
  }

  function updatePomodoroWidgets() {
    const pm = deckState.pomodoro;
    const mins = String(Math.floor(pm.remainingSec / 60)).padStart(2, "0");
    const secs = String(pm.remainingSec % 60).padStart(2, "0");
    const pct = pm.durationSec > 0 ? Math.max(0, Math.min(100, (pm.remainingSec / pm.durationSec) * 100)) : 0;
    document.querySelectorAll("[data-pomo-time]").forEach((el) => { el.textContent = `${mins}:${secs}`; });
    document.querySelectorAll("[data-pomo-bar]").forEach((el) => { el.style.width = `${pct}%`; });
    document.querySelectorAll("[data-pomo-toggle]").forEach((el) => { el.textContent = pm.running ? "Duraklat" : "Başlat"; });
  }

  function togglePomodoro() {
    const pm = deckState.pomodoro;
    if (pm.running) {
      clearInterval(pm.timer);
      pm.timer = null;
      pm.running = false;
      updatePomodoroWidgets();
      return;
    }
    pm.running = true;
    pm.timer = setInterval(() => {
      if (pm.remainingSec > 0) {
        pm.remainingSec -= 1;
        updatePomodoroWidgets();
      } else {
        clearInterval(pm.timer);
        pm.timer = null;
        pm.running = false;
        updatePomodoroWidgets();
        playChime();
        toast("Pomodoro süresi doldu!");
      }
    }, 1000);
    updatePomodoroWidgets();
  }

  function resetPomodoro(mins = 25) {
    const pm = deckState.pomodoro;
    clearInterval(pm.timer);
    pm.timer = null;
    pm.running = false;
    pm.durationSec = Math.max(1, mins) * 60;
    pm.remainingSec = pm.durationSec;
    updatePomodoroWidgets();
  }

  function updateWeatherWidgets() {
    const w = deckState.weather;
    document.querySelectorAll("[data-weather-body]").forEach((el) => {
      if (!w) {
        el.innerHTML = `<div class="muted">Yükleniyor...</div>`;
      } else if (!w.available) {
        el.innerHTML = `<div class="muted">${esc(w.error || "Hava durumu alınamadı")}</div>`;
      } else {
        el.innerHTML = `
          <div class="weather-hero">
            <span class="weather-ico">${esc(w.icon)}</span>
            <div>
              <div class="weather-temp">${esc(w.temp_c)}°C</div>
              <div class="muted" style="font-size:0.75rem;">${esc(w.city)} • ${esc(w.condition)}</div>
            </div>
          </div>
          <div class="muted" style="font-size:0.72rem; margin-top:6px;">Hissedilen ${esc(w.feels_c)}°C • Nem %${esc(w.humidity)}</div>`;
      }
    });
  }

  function updateTelemetryWidgets(t) {
    if (!t || !t.system) return;
    const sys = t.system;
    const p = getP();
    document.querySelectorAll("[data-cpu-ram-body]").forEach((el) => {
      const cpu = Number(sys.cpu && sys.cpu.percent) || 0;
      const ram = Number(sys.memory && sys.memory.percent) || 0;
      el.innerHTML = `
        <div class="deck-stat-pair">
          <div><span class="muted" style="font-size:0.72rem;">CPU</span><strong>${cpu}%</strong></div>
          <div><span class="muted" style="font-size:0.72rem;">RAM</span><strong>${ram}%</strong></div>
        </div>
        <div class="progress-track" style="margin-top:6px;"><div class="progress-fill" style="width:${cpu}%;"></div></div>
        <div class="progress-track" style="margin-top:5px;"><div class="progress-fill" style="width:${ram}%;"></div></div>
        <div class="muted" style="font-size:0.72rem; margin-top:5px;">${esc(sys.memory.used_gb)} / ${esc(sys.memory.total_gb)} GB</div>`;
    });

    document.querySelectorAll("[data-gpu-ping-body]").forEach((el) => {
      const g = sys.gpu;
      const pg = sys.ping;
      el.innerHTML = `
        <div class="deck-stat-pair">
          <div><span class="muted" style="font-size:0.72rem;">GPU</span><strong>${g && g.available ? `${g.util_percent}%` : "Yok"}</strong></div>
          <div><span class="muted" style="font-size:0.72rem;">Ping</span><strong>${pg && pg.ok && pg.ms !== null ? `${pg.ms} ms` : "--"}</strong></div>
        </div>
        <div class="muted" style="font-size:0.73rem; margin-top:6px;">
          ${g && g.available ? `${esc(g.temp_c)}°C • ${esc(g.mem_used_mb)}/${esc(g.mem_total_mb)} MB` : "NVIDIA GPU algılanmadı"}
        </div>`;
    });

    document.querySelectorAll("[data-net-body]").forEach((el) => {
      const rx = sys.network ? (p ? p.formatBytes(sys.network.bytes_recv) : `${sys.network.bytes_recv} B`) : "--";
      const tx = sys.network ? (p ? p.formatBytes(sys.network.bytes_sent) : `${sys.network.bytes_sent} B`) : "--";
      el.innerHTML = `
        <div class="deck-stat-pair">
          <div><span class="muted" style="font-size:0.72rem;">↓ İndirme</span><strong>${esc(t.downSpeed || "0 KB/s")}</strong></div>
          <div><span class="muted" style="font-size:0.72rem;">↑ Yükleme</span><strong>${esc(t.upSpeed || "0 KB/s")}</strong></div>
        </div>
        <div class="muted" style="font-size:0.72rem; margin-top:6px;">↓ ${esc(rx)} • ↑ ${esc(tx)}</div>`;
    });

    const latestWh = t.latestWebhook || t.latest_webhook;
    if (latestWh && (!deckState.webhooks.length || deckState.webhooks[0].id !== latestWh.id)) {
      deckState.webhooks = [latestWh, ...deckState.webhooks].slice(0, 30);
      updateWebhookWidgets();
    }
  }

  function updateNowPlayingWidgets() {
    const np = deckState.nowPlaying || {};
    document.querySelectorAll("[data-np-body]").forEach((el) => {
      if (np.available && (np.title || np.artist)) {
        el.innerHTML = `
          <div class="now-playing-info">
            <div class="now-playing-title">${esc(np.title || "Bilinmeyen Parça")}</div>
            <div class="muted" style="font-size:0.76rem;">${esc([np.artist, np.album].filter(Boolean).join(" • ") || np.app)}</div>
          </div>
          <span class="live-badge">${np.status === "Playing" ? "▶️ Çalıyor" : "⏸️ Duraklatıldı"}</span>`;
      } else {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">Aktif medya oynatımı bekleniyor...</div>`;
      }
    });
  }

  function updateMasterAudioWidgets() {
    const p = getP();
    const sysVol = $("vol-slider") ? Number($("vol-slider").value || 50) : 50;
    const sysMuted = !!(p && p.state && p.state.muted);
    const micMuted = !!deckState.micState.muted;
    const allMuted = sysMuted && (deckState.micState.available ? micMuted : true);
    document.querySelectorAll("[data-master-audio-body]").forEach((el) => {
      el.innerHTML = `
        <div class="row" style="justify-content:space-between; margin-bottom:6px;">
          <span style="font-weight:600; font-size:0.85rem;">Ses %${sysVol}${sysMuted ? " (Sessiz)" : ""}</span>
          <button class="btn btn-sm ${sysMuted ? "btn-danger" : ""}" data-da-mute type="button">${sysMuted ? "🔊 Aç" : "🔇 Sustur"}</button>
        </div>
        <input class="slider" data-da-slider type="range" min="0" max="100" value="${sysVol}" />
        <div class="btn-grid" style="margin-top:8px; gap:6px;">
          <button class="btn btn-sm ${allMuted ? "btn-primary" : "btn-danger"}" data-da-panic type="button">${allMuted ? "🔊 Acil Aç" : "🚨 Acil Sessiz"}</button>
          <button class="btn btn-sm ${micMuted ? "btn-danger" : ""}" data-da-mic ${deckState.micState.available ? "" : "disabled"} type="button">${micMuted ? "🎙️ Mic Aç" : "🔇 Mic Sustur"}</button>
        </div>`;

      const sl = el.querySelector("[data-da-slider]");
      if (sl) {
        let deb = null;
        sl.addEventListener("input", () => {
          clearTimeout(deb);
          deb = setTimeout(async () => {
            try {
              const res = await api("/api/audio/volume", { method: "POST", body: JSON.stringify({ level: Number(sl.value) }) });
              if ($("vol-slider")) $("vol-slider").value = res.volume;
              if ($("vol-label")) $("vol-label").textContent = `${res.volume}%`;
            } catch (_) {}
          }, 120);
        });
      }
      const mb = el.querySelector("[data-da-mute]");
      if (mb) mb.addEventListener("click", async () => {
        const res = await api("/api/audio/mute", { method: "POST", body: JSON.stringify({}) }).catch(() => null);
        if (res && p && p.state) p.state.muted = !!res.muted;
        updateMasterAudioWidgets();
        syncMicAndPanicButtons();
      });
      const pb = el.querySelector("[data-da-panic]");
      if (pb) pb.addEventListener("click", triggerPanicMute);
      const micb = el.querySelector("[data-da-mic]");
      if (micb) micb.addEventListener("click", toggleHardwareMic);
    });
  }

  function updateMixerWidgets() {
    document.querySelectorAll("[data-app-mixer-body]").forEach((el) => renderAppMixerList(el));
  }

  function updateMacroWidgets() {
    document.querySelectorAll("[data-macro-pad-body]").forEach((el) => bindMacroGrid(el, deckState.editing));
  }

  function updatePowerPlanWidgets() {
    document.querySelectorAll("[data-power-plan-body]").forEach((el) => renderPowerPlansList(el));
  }

  function updateObsWidgets() {
    const obs = deckState.obs;
    document.querySelectorAll("[data-obs-body]").forEach((el) => {
      if (!obs || !obs.connected) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">${esc((obs && obs.error) || "OBS bağlı değil")}</div>
          <button class="btn btn-sm" style="margin-top:8px;" data-obs-cfg type="button">⚙️ OBS Ayarla</button>`;
        const cb = el.querySelector("[data-obs-cfg]");
        if (cb) cb.addEventListener("click", openIntegrationsModal);
        return;
      }
      const scenesHtml = (obs.scenes || [])
        .map(
          (sc) =>
            `<button class="btn btn-sm ${sc === obs.current_scene ? "btn-primary" : ""}" data-obs-scene="${esc(sc)}" type="button">${esc(sc)}</button>`
        )
        .join("");
      el.innerHTML = `
        <div class="btn-grid-3" style="margin-bottom:8px;">
          <button class="btn btn-sm ${obs.streaming ? "btn-danger" : ""}" data-obs-act="toggle_stream" type="button">${obs.streaming ? "🔴 Yayını Bitir" : "📡 Yayın Başlat"}</button>
          <button class="btn btn-sm ${obs.recording ? "btn-danger" : ""}" data-obs-act="toggle_record" type="button">${obs.recording ? "⏹️ Kaydı Durdur" : "⏺️ Kayıt Al"}</button>
          <button class="btn btn-sm" data-obs-act="save_replay" type="button">💾 Tekrar Kaydet</button>
        </div>
        <div class="btn-grid">${scenesHtml || '<span class="muted">Sahne yok</span>'}</div>`;

      el.querySelectorAll("[data-obs-act]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            deckState.obs = await api("/api/integrations/obs/action", {
              method: "POST",
              body: JSON.stringify({ action: btn.dataset.obsAct }),
            });
            updateObsWidgets();
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
      el.querySelectorAll("[data-obs-scene]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            deckState.obs = await api("/api/integrations/obs/action", {
              method: "POST",
              body: JSON.stringify({ action: "set_scene", scene: btn.dataset.obsScene }),
            });
            updateObsWidgets();
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    });
  }

  function updateWebhookWidgets() {
    document.querySelectorAll("[data-webhooks-body]").forEach((el) => {
      if (!deckState.webhooks.length) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">Henüz webhook bildirimi yok. Sağ üstteki ⚙️ Bağlantılar menüsünden webhook adresini kopyalayabilirsiniz.</div>`;
        return;
      }
      el.innerHTML =
        `<div class="list" style="max-height:190px;">` +
        deckState.webhooks
          .slice(0, 12)
          .map(
            (ev) => `
          <div class="webhook-item level-${esc(ev.level)}">
            <div style="min-width:0; flex:1;">
              <div style="font-weight:600; font-size:0.82rem;">${esc(ev.title)}${ev.value ? ` — <span style="color:var(--accent);">${esc(ev.value)}</span>` : ""}</div>
              ${ev.message ? `<div class="muted" style="font-size:0.75rem;">${esc(ev.message)}</div>` : ""}
            </div>
            <span class="muted" style="font-size:0.68rem;">${esc(ev.source)}</span>
          </div>`
          )
          .join("") +
        `</div>`;
    });
  }

  function updateDockerWidgets() {
    const dk = deckState.docker;
    document.querySelectorAll("[data-docker-body]").forEach((el) => {
      if (!dk || !dk.available) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">${esc((dk && dk.error) || "Docker bulunamadı")}</div>`;
        return;
      }
      if (!dk.containers.length) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">Kayıtlı Docker konteyneri yok.</div>`;
        return;
      }
      el.innerHTML =
        `<div class="list" style="max-height:200px;">` +
        dk.containers
          .map(
            (c) => `
          <div class="list-item" style="padding:8px 10px;">
            <div class="list-item-main">
              <div class="list-item-title">${c.state === "running" ? "🟢" : "⚪"} ${esc(c.name)}</div>
              <div class="list-item-sub">${esc(c.status)}</div>
            </div>
            <div class="row" style="gap:4px;">
              ${
                c.state === "running"
                  ? `<button class="btn btn-sm" data-dk-act="restart" data-dk-id="${esc(c.name)}" type="button">↻</button>
                     <button class="btn btn-danger btn-sm" data-dk-act="stop" data-dk-id="${esc(c.name)}" type="button">■</button>`
                  : `<button class="btn btn-primary btn-sm" data-dk-act="start" data-dk-id="${esc(c.name)}" type="button">▶</button>`
              }
            </div>
          </div>`
          )
          .join("") +
        `</div>`;

      el.querySelectorAll("[data-dk-act]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/integrations/docker/${encodeURIComponent(btn.dataset.dkId)}/${btn.dataset.dkAct}`, { method: "POST" });
            deckState.docker = await api("/api/integrations/docker");
            updateDockerWidgets();
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    });
  }

  function updateHaWidgets() {
    const ha = deckState.ha;
    document.querySelectorAll("[data-ha-body]").forEach((el) => {
      if (!ha || !ha.connected) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">${esc((ha && ha.error) || "Home Assistant bağlı değil")}</div>
          <button class="btn btn-sm" style="margin-top:8px;" data-ha-cfg type="button">⚙️ Home Assistant Ayarla</button>`;
        const cb = el.querySelector("[data-ha-cfg]");
        if (cb) cb.addEventListener("click", openIntegrationsModal);
        return;
      }
      if (!ha.entities.length) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">Gösterilecek cihaz yok.</div>`;
        return;
      }
      el.innerHTML =
        `<div class="btn-grid">` +
        ha.entities
          .map(
            (ent) => `
          <button class="btn btn-sm ${ent.state === "on" ? "btn-primary" : ""}" data-ha-ent="${esc(ent.entity_id)}" type="button" style="justify-content:space-between;">
            <span style="overflow:hidden; text-overflow:ellipsis;">${esc(ent.name)}</span>
            <span class="muted" style="font-size:0.72rem;">${esc(ent.state)}</span>
          </button>`
          )
          .join("") +
        `</div>`;

      el.querySelectorAll("[data-ha-ent]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            deckState.ha = await api("/api/integrations/ha/toggle", {
              method: "POST",
              body: JSON.stringify({ entity_id: btn.dataset.haEnt }),
            });
            updateHaWidgets();
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    });
  }

  async function saveTodos() {
    try {
      const res = await api("/api/desk/todos", {
        method: "PUT",
        body: JSON.stringify({ todos: deckState.todos }),
      });
      deckState.todos = res.todos || deckState.todos;
    } catch (_) {}
  }

  function updateChecklistWidgets() {
    document.querySelectorAll("[data-todo-list]").forEach((el) => {
      if (!deckState.todos.length) {
        el.innerHTML = `<div class="muted" style="font-size:0.8rem;">Henüz görev eklenmedi.</div>`;
        return;
      }
      el.innerHTML = deckState.todos
        .map(
          (t, i) => `
        <div class="list-item" style="padding:7px 10px;">
          <label class="row" style="flex:1; min-width:0; cursor:pointer; gap:8px;">
            <input type="checkbox" data-todo-toggle="${i}" ${t.done ? "checked" : ""} />
            <span class="list-item-title" style="${t.done ? "text-decoration:line-through; color:var(--muted);" : ""}">${esc(t.text)}</span>
          </label>
          <button class="btn btn-danger btn-sm btn-icon" data-todo-del="${i}" type="button">✕</button>
        </div>`
        )
        .join("");

      el.querySelectorAll("[data-todo-toggle]").forEach((chk) => {
        chk.addEventListener("change", async () => {
          const idx = Number(chk.dataset.todoToggle);
          if (deckState.todos[idx]) deckState.todos[idx].done = chk.checked;
          updateChecklistWidgets();
          await saveTodos();
        });
      });
      el.querySelectorAll("[data-todo-del]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          deckState.todos.splice(Number(btn.dataset.todoDel), 1);
          updateChecklistWidgets();
          await saveTodos();
        });
      });
    });
  }

  // ---- Modals Actions ----
  function openWidgetCatalogModal() {
    const wrap = $("deck-catalog-list");
    if (!wrap) return;
    wrap.innerHTML = deckState.catalog
      .map(
        (c) => `
      <div class="list-item" style="margin-bottom:6px;">
        <div class="list-item-main">
          <div class="list-item-title">${esc(c.icon)} ${esc(c.name)} <span class="muted" style="font-size:0.7rem;">(${esc(c.category)})</span></div>
          <div class="list-item-sub">${esc(c.desc)}</div>
        </div>
        <button class="btn btn-primary btn-sm" data-add-widget="${esc(c.type)}" data-add-span="${Number(c.defaultSpan) || 1}" type="button">Ekle</button>
      </div>`
      )
      .join("");

    wrap.querySelectorAll("[data-add-widget]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const page = getActivePage();
        if (!page) return;
        page.widgets.push({
          id: `w-${btn.dataset.addWidget}-${Date.now().toString(36)}`,
          type: btn.dataset.addWidget,
          colSpan: Number(btn.dataset.addSpan) || 1,
        });
        closeModal("deck-widget-modal");
        renderDeckGrid();
        await saveDeckLayout();
        await loadIntegrationsData();
        toast("Widget eklendi");
      });
    });
    openModal("deck-widget-modal");
  }

  function openTemplatesModal() {
    const wrap = $("deck-template-list");
    if (!wrap) return;
    wrap.innerHTML = deckState.templates
      .map(
        (t) => `
      <div class="list-item" style="margin-bottom:8px;">
        <div class="list-item-main">
          <div class="list-item-title">${esc(t.name)} <span class="muted" style="font-size:0.72rem;">(${t.page_count} sayfa)</span></div>
          <div class="list-item-sub">${esc(t.description)}</div>
        </div>
        <button class="btn btn-primary btn-sm" data-apply-tpl="${esc(t.id)}" type="button">Uygula</button>
      </div>`
      )
      .join("");

    wrap.querySelectorAll("[data-apply-tpl]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api("/api/deck/template", {
            method: "POST",
            body: JSON.stringify({ template_id: btn.dataset.applyTpl }),
          });
          deckState.deck = res.deck;
          closeModal("deck-template-modal");
          renderDeckPageTabs();
          renderDeckGrid();
          await loadIntegrationsData();
          toast("Şablon uygulandı");
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
    openModal("deck-template-modal");
  }

  async function openIntegrationsModal() {
    try {
      const cfg = await api("/api/integrations/config");
      deckState.integrations = cfg;
      $("int-weather-city").value = cfg.weather_city || "Istanbul";
      $("int-ping-host").value = cfg.ping_host || "1.1.1.1";
      $("int-obs-enabled").checked = !!(cfg.obs && cfg.obs.enabled);
      $("int-obs-host").value = (cfg.obs && cfg.obs.host) || "127.0.0.1";
      $("int-obs-port").value = (cfg.obs && cfg.obs.port) || 4455;
      $("int-obs-password").value = "";
      $("int-ha-enabled").checked = !!(cfg.home_assistant && cfg.home_assistant.enabled);
      $("int-ha-url").value = (cfg.home_assistant && cfg.home_assistant.url) || "";
      $("int-ha-token").value = "";
      $("int-ha-entities").value = ((cfg.home_assistant && cfg.home_assistant.entities) || []).join(", ");
      $("int-docker-enabled").checked = cfg.docker_enabled !== false;
      $("int-webhook-url").value = `${location.origin}/api/webhooks/incoming?secret=${encodeURIComponent(cfg.webhook_secret || "")}`;
      openModal("deck-integrations-modal");
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ---- Wire Static Buttons ----
  function wireListeners() {
    $("panic-mute-btn")?.addEventListener("click", triggerPanicMute);
    $("hw-mic-mute-btn")?.addEventListener("click", toggleHardwareMic);
    $("mixer-refresh-btn")?.addEventListener("click", loadAudioSessions);
    $("np-refresh-btn")?.addEventListener("click", loadNowPlaying);
    $("power-plan-refresh-btn")?.addEventListener("click", loadPowerPlans);
    $("tools-macro-add-btn")?.addEventListener("click", () => openMacroEditor(null));

    $("deck-edit-btn")?.addEventListener("click", () => {
      deckState.editing = !deckState.editing;
      renderDeckPageTabs();
      renderDeckGrid();
    });
    $("deck-edit-done-btn")?.addEventListener("click", () => {
      deckState.editing = false;
      renderDeckPageTabs();
      renderDeckGrid();
    });
    $("deck-widget-add-btn")?.addEventListener("click", openWidgetCatalogModal);
    $("deck-templates-btn")?.addEventListener("click", openTemplatesModal);
    $("deck-integrations-btn")?.addEventListener("click", openIntegrationsModal);
    $("deck-fs-btn")?.addEventListener("click", () => setDeskFullscreen(!deckState.deskFullscreen));
    $("deck-exit-fs-btn")?.addEventListener("click", () => setDeskFullscreen(false));

    $("deck-page-add-btn")?.addEventListener("click", async () => {
      const name = prompt("Yeni sayfa adı:", `Sayfa ${(deckState.deck.pages || []).length + 1}`);
      if (!name || !name.trim()) return;
      const pid = `p-${Date.now().toString(36)}`;
      deckState.deck.pages.push({ id: pid, name: name.trim().slice(0, 28), widgets: [] });
      deckState.deck.active_page = pid;
      deckState.editing = true;
      renderDeckPageTabs();
      renderDeckGrid();
      await saveDeckLayout();
    });

    $("deck-page-rename-btn")?.addEventListener("click", async () => {
      const page = getActivePage();
      if (!page) return;
      const name = prompt("Sayfa adını düzenle:", page.name);
      if (!name || !name.trim()) return;
      page.name = name.trim().slice(0, 28);
      renderDeckPageTabs();
      await saveDeckLayout();
    });

    $("deck-page-del-btn")?.addEventListener("click", async () => {
      if ((deckState.deck.pages || []).length <= 1) {
        toast("En az 1 sayfa kalmalıdır", true);
        return;
      }
      const page = getActivePage();
      if (!page) return;
      deckState.deck.pages = deckState.deck.pages.filter((p) => p.id !== page.id);
      deckState.deck.active_page = deckState.deck.pages[0].id;
      renderDeckPageTabs();
      renderDeckGrid();
      await saveDeckLayout();
    });

    $("int-webhook-copy")?.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText($("int-webhook-url").value);
        toast("Webhook adresi kopyalandı");
      } catch (_) {
        toast("Kopyalanamadı", true);
      }
    });

    $("int-webhook-regen")?.addEventListener("click", async () => {
      try {
        const res = await api("/api/integrations/config", {
          method: "PUT",
          body: JSON.stringify({ regenerate_webhook_secret: true }),
        });
        $("int-webhook-url").value = `${location.origin}/api/webhooks/incoming?secret=${encodeURIComponent(res.webhook_secret || "")}`;
        toast("Webhook anahtarı yenilendi");
      } catch (err) {
        toast(err.message, true);
      }
    });

    $("int-save-btn")?.addEventListener("click", async () => {
      const entities = $("int-ha-entities")
        .value.split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const body = {
        weather_city: $("int-weather-city").value.trim() || "Istanbul",
        ping_host: $("int-ping-host").value.trim() || "1.1.1.1",
        docker_enabled: $("int-docker-enabled").checked,
        obs: {
          enabled: $("int-obs-enabled").checked,
          host: $("int-obs-host").value.trim() || "127.0.0.1",
          port: Number($("int-obs-port").value || 4455),
          password: $("int-obs-password").value,
        },
        home_assistant: {
          enabled: $("int-ha-enabled").checked,
          url: $("int-ha-url").value.trim(),
          token: $("int-ha-token").value,
          entities,
        },
      };
      try {
        await api("/api/integrations/config", { method: "PUT", body: JSON.stringify(body) });
        closeModal("deck-integrations-modal");
        deckState.weather = null;
        await loadIntegrationsData();
        toast("Bağlantı ayarları kaydedildi");
      } catch (err) {
        toast(err.message, true);
      }
    });

    $("macro-save-btn")?.addEventListener("click", async () => {
      const payload = {
        id: $("macro-edit-id").value,
        name: $("macro-edit-name").value.trim(),
        icon: $("macro-edit-icon").value.trim() || "⚡",
        color: $("macro-edit-color").value || "#38bdf8",
        kind: $("macro-edit-kind").value,
        value: $("macro-edit-value").value.trim(),
        confirm: $("macro-edit-confirm").checked,
      };
      try {
        const res = await api("/api/macros", { method: "POST", body: JSON.stringify(payload) });
        deckState.macros = res.macros || [];
        closeModal("macro-editor-modal");
        renderToolsMacros();
        updateMacroWidgets();
        toast("Makro kaydedildi");
      } catch (err) {
        toast(err.message, true);
      }
    });

    $("macro-delete-btn")?.addEventListener("click", async () => {
      const id = $("macro-edit-id").value;
      if (!id) return;
      try {
        const res = await api(`/api/macros/${encodeURIComponent(id)}`, { method: "DELETE" });
        deckState.macros = res.macros || [];
        closeModal("macro-editor-modal");
        renderToolsMacros();
        updateMacroWidgets();
        toast("Makro silindi");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  wireListeners();

  // ---- Event Hooks from app.js ----
  window.addEventListener("sqnova:init", async () => {
    await Promise.all([loadDeckBundle(), loadMacros(), loadAudioSessions(), loadNowPlaying(), loadPowerPlans()]);
    if (!deckState.clockInterval) {
      deckState.clockInterval = setInterval(updateClockWidgets, 1000);
    }
    if (isDeckTabActive()) {
      loadIntegrationsData();
    }
  });

  window.addEventListener("sqnova:telemetry", (ev) => {
    updateTelemetryWidgets(ev.detail);
    syncMicAndPanicButtons();
    if (isDeckTabActive()) {
      const now = Date.now();
      if (now - deckState.lastSlowRefresh > 8000) {
        deckState.lastSlowRefresh = now;
        loadIntegrationsData();
      }
    }
  });

  window.addEventListener("sqnova:tab-change", (ev) => {
    const tabId = ev.detail && ev.detail.tabId;
    if (tabId === "tab-deck") {
      loadIntegrationsData();
    } else if (tabId === "tab-media") {
      loadAudioSessions();
      loadNowPlaying();
      loadPowerPlans();
    } else if (tabId === "tab-apps") {
      loadMacros();
    }
  });
})();
