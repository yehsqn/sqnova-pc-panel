(() => {
  const getP = () => window.sqnovaPanel;
  const $ = (id) => document.getElementById(id);

  const deckState = {
    initialized: false,
    editing: false,
    viewAllPlugins: false,
    categoryFilter: "all",
    deck: { active_page: "kokpit", pages: [] },
    catalog: [],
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
    groupedProcesses: null,
    aiSessions: null,
    markets: null,
    news: null,
    lastMarketsAt: 0,
    lastNewsAt: 0,
    wakeLock: null,
    deskFullscreen: false,
    pomodoro: {
      durationSec: 25 * 60,
      remainingSec: 25 * 60,
      running: false,
      label: "Odak",
      timer: null,
    },
    quickTimer: {
      durationSec: 10 * 60,
      remainingSec: 10 * 60,
      running: false,
      timer: null,
    },
    stopwatch: {
      running: false,
      elapsedMs: 0,
      lastTick: 0,
      count: 0,
      timer: null,
    },
    breathing: {
      active: false,
      stepIdx: 0,
      secLeft: 4,
      timer: null,
    },
    onAir: {
      active: false,
      mode: "YAYINDA",
    },
    quoteOffset: 0,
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
  const ALL_PHONEBOX_PAGES = [
    {
      id: "kokpit",
      name: "🏠 Kokpit",
      widgets: [
        { id: "pb-clock-hero", type: "clock_hero", colSpan: 2 },
        { id: "pb-weather", type: "weather", colSpan: 1 },
        { id: "pb-cpu-ram", type: "cpu_ram", colSpan: 1 },
        { id: "pb-sys-gauges", type: "system_gauges", colSpan: 2 },
        { id: "pb-now-playing", type: "now_playing", colSpan: 2 },
        { id: "pb-vol-knob", type: "volume_knob", colSpan: 1 },
        { id: "pb-master-audio", type: "master_audio", colSpan: 1 },
        { id: "pb-macro-pad", type: "macro_pad", colSpan: 2 },
        { id: "pb-quick-power", type: "quick_power", colSpan: 1 },
        { id: "pb-power-plan", type: "power_plan", colSpan: 1 },
      ],
    },
    {
      id: "saat_hava",
      name: "🕒 Saat & Hava",
      widgets: [
        { id: "pb-clock", type: "clock", colSpan: 1 },
        { id: "pb-analog", type: "analog_clock", colSpan: 1 },
        { id: "pb-word-clock", type: "word_clock", colSpan: 1 },
        { id: "pb-world-clocks", type: "world_clocks", colSpan: 2 },
        { id: "pb-calendar", type: "calendar_month", colSpan: 2 },
        { id: "pb-forecast", type: "forecast_weather", colSpan: 2 },
      ],
    },
    {
      id: "sistem_ai",
      name: "💻 Sistem & AI",
      widgets: [
        { id: "pb-sys-charts", type: "system_charts", colSpan: 2 },
        { id: "pb-gpu-ping", type: "gpu_ping", colSpan: 1 },
        { id: "pb-network", type: "network", colSpan: 1 },
        { id: "pb-top-procs", type: "top_processes", colSpan: 2 },
        { id: "pb-ai-sessions", type: "ai_sessions", colSpan: 2 },
        { id: "pb-markets", type: "markets_crypto", colSpan: 2 },
        { id: "pb-hacker-news", type: "hacker_news", colSpan: 2 },
      ],
    },
    {
      id: "odak_not",
      name: "🎯 Odak & Not",
      widgets: [
        { id: "pb-pomodoro", type: "pomodoro", colSpan: 1 },
        { id: "pb-quick-timer", type: "quick_timer", colSpan: 1 },
        { id: "pb-stopwatch", type: "stopwatch_counter", colSpan: 1 },
        { id: "pb-daily-prog", type: "daily_progress", colSpan: 1 },
        { id: "pb-breathing", type: "breathing_calm", colSpan: 1 },
        { id: "pb-quote", type: "daily_quote", colSpan: 1 },
        { id: "pb-notes", type: "notes", colSpan: 2 },
        { id: "pb-checklist", type: "checklist", colSpan: 2 },
      ],
    },
    {
      id: "ses_yayin",
      name: "🎛️ Ses & Yayın",
      widgets: [
        { id: "pb-app-mixer", type: "app_mixer", colSpan: 2 },
        { id: "pb-on-air", type: "on_air_banner", colSpan: 2 },
        { id: "pb-obs-deck", type: "obs_deck", colSpan: 2 },
        { id: "pb-webhooks", type: "webhooks", colSpan: 2 },
        { id: "pb-docker", type: "docker", colSpan: 2 },
        { id: "pb-home-ast", type: "home_assistant", colSpan: 2 },
      ],
    },
  ];

  function countInstalledPluginTypes() {
    const installed = new Set();
    (deckState.deck.pages || []).forEach((pg) => {
      (pg.widgets || []).forEach((w) => installed.add(w.type));
    });
    return installed;
  }

  function ensureAllPhoneBoxPlugins() {
    const manualEdit = (() => {
      try {
        return localStorage.getItem("sqnova_pb_manual_v2") === "1";
      } catch (_) {
        return false;
      }
    })();
    const catalogTypes = deckState.catalog.map((c) => c.type);
    const installed = countInstalledPluginTypes();
    const missing = catalogTypes.filter((t) => !installed.has(t));
    if (!manualEdit && (missing.length > 0 || !(deckState.deck.pages || []).length)) {
      deckState.deck = {
        active_page: "kokpit",
        pages: ALL_PHONEBOX_PAGES.map((pg) => ({
          id: pg.id,
          name: pg.name,
          widgets: pg.widgets.map((w) => ({ ...w })),
        })),
      };
      saveDeckLayout();
    }
    const badge = $("deck-plugin-count");
    if (badge) {
      const total = catalogTypes.length || 37;
      badge.textContent = `${total} PhoneBox Eklentisi Entegre`;
    }
  }

  async function loadDeckBundle() {
    try {
      const data = await api("/api/deck");
      deckState.deck = data.deck || deckState.deck;
      deckState.catalog = data.catalog || [];
      deckState.notes = data.notes || "";
      deckState.todos = Array.isArray(data.todos) ? data.todos : [];
      ensureAllPhoneBoxPlugins();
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
      updateVolumeKnobWidgets();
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

  // Automatic weather: share the phone's GPS once per session (needs HTTPS, e.g. the relay address).
  let phoneLocationAsked = false;
  function reportPhoneLocationOnce() {
    if (phoneLocationAsked || !window.isSecureContext || !navigator.geolocation) return Promise.resolve();
    phoneLocationAsked = true;
    return new Promise((resolve) => {
      const done = () => resolve();
      setTimeout(done, 8000);
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          api("/api/desk/location", {
            method: "POST",
            body: JSON.stringify({ lat: pos.coords.latitude, lon: pos.coords.longitude }),
          }).then(done, done);
        },
        done,
        { enableHighAccuracy: false, timeout: 7000, maximumAge: 6 * 3600 * 1000 }
      );
    });
  }

  async function loadWeather(force = false) {
    if (!force && deckState.weather) return;
    try {
      await reportPhoneLocationOnce();
      deckState.weather = await api("/api/desk/weather");
      updateWeatherWidgets();
    } catch (_) {}
  }

  async function loadGroupedProcesses() {
    try {
      const res = await api("/api/processes/grouped?limit=12");
      deckState.groupedProcesses = res.groups || [];
      updateTopProcessesWidgets();
    } catch (_) {}
  }

  async function loadAiSessions() {
    try {
      const res = await api("/api/desk/ai-sessions");
      deckState.aiSessions = res.sessions || [];
      updateAiSessionsWidgets();
    } catch (_) {}
  }

  async function loadMarkets(force = false) {
    const now = Date.now();
    if (!force && deckState.markets && now - deckState.lastMarketsAt < 45000) return;
    try {
      deckState.markets = await api("/api/desk/markets");
      deckState.lastMarketsAt = Date.now();
      updateMarketsWidgets();
    } catch (_) {}
  }

  async function loadNews(force = false) {
    const now = Date.now();
    if (!force && deckState.news && now - deckState.lastNewsAt < 90000) return;
    try {
      deckState.news = await api("/api/desk/news");
      deckState.lastNewsAt = Date.now();
      updateNewsWidgets();
    } catch (_) {}
  }

  async function loadIntegrationsData() {
    const types = new Set(getActivePageWidgets().map((w) => w.type));
    const tasks = [];
    if (types.has("weather") || types.has("forecast_weather") || types.has("clock_hero")) tasks.push(loadWeather());
    if (types.has("top_processes")) tasks.push(loadGroupedProcesses());
    if (types.has("ai_sessions")) tasks.push(loadAiSessions());
    if (types.has("markets_crypto")) tasks.push(loadMarkets());
    if (types.has("hacker_news")) tasks.push(loadNews());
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
    if (types.has("app_mixer") || types.has("master_audio") || types.has("volume_knob")) tasks.push(loadAudioSessions());
    if (types.has("power_plan")) tasks.push(loadPowerPlans());
    if (types.has("macro_pad")) tasks.push(loadMacros());
    await Promise.all(tasks);
  }

  function getActivePage() {
    const pages = deckState.deck.pages || [];
    return pages.find((p) => p.id === deckState.deck.active_page) || pages[0] || null;
  }

  function getAllCatalogWidgets(category = "all") {
    const fallbackAll = ALL_PHONEBOX_PAGES.flatMap((pg) => pg.widgets);
    const items = (deckState.catalog && deckState.catalog.length)
      ? deckState.catalog.map((c) => ({
          id: `pb-all-${c.type}`,
          type: c.type,
          colSpan: Number(c.defaultSpan) || 1,
          category: c.category || "",
        }))
      : fallbackAll.map((w) => ({ ...w, category: "" }));
    if (!category || category === "all") return items;
    return items.filter((it) => it.category === category);
  }

  function getActivePageWidgets() {
    if (deckState.viewAllPlugins) {
      return getAllCatalogWidgets(deckState.categoryFilter);
    }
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
      const volLbl = $("vol-label") || $("vol-pct");
      if (res.master && volLbl) {
        volLbl.textContent = res.master.muted ? `${res.master.volume}% (Sessiz)` : `${res.master.volume}%`;
        if ($("mute-btn")) $("mute-btn").textContent = res.master.muted ? "🔊 Sesi Aç" : "🔇 Sessiz";
      }
      syncMicAndPanicButtons();
      updateMasterAudioWidgets();
      updateVolumeKnobWidgets();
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

  // ---- Deck Page Tabs, Dots, Overview & Visual Layout Editor ----
  async function switchDeckPage(pageId) {
    if (!pageId) return;
    deckState.viewAllPlugins = false;
    if (pageId === deckState.deck.active_page) {
      renderDeckPageTabs();
      renderDeckGrid();
      return;
    }
    deckState.deck.active_page = pageId;
    renderDeckPageTabs();
    renderDeckGrid();
    await loadIntegrationsData();
    saveDeckLayout();
  }

  function renderDeckPageTabs() {
    const wrap = $("deck-page-tabs");
    const pages = deckState.deck.pages || [];
    const activeId = deckState.deck.active_page;
    if (wrap) {
      wrap.innerHTML = pages
        .map(
          (pg) =>
            `<button class="deck-page-tab ${!deckState.viewAllPlugins && pg.id === activeId ? "active" : ""}" data-deck-page="${esc(pg.id)}" type="button">${esc(pg.name)}</button>`
        )
        .join("");

      wrap.querySelectorAll("[data-deck-page]").forEach((btn) => {
        btn.addEventListener("click", () => switchDeckPage(btn.dataset.deckPage));
      });
    }

    const allBtn = $("deck-all-btn");
    if (allBtn) {
      allBtn.classList.toggle("btn-primary", deckState.viewAllPlugins);
    }
    const catBar = $("deck-cat-bar");
    if (catBar) {
      catBar.classList.toggle("hidden", !deckState.viewAllPlugins);
    }

    const dotsWrap = $("deck-page-dots");
    if (dotsWrap) {
      dotsWrap.innerHTML = pages
        .map(
          (pg) =>
            `<button class="deck-dot ${!deckState.viewAllPlugins && pg.id === activeId ? "active" : ""}" data-deck-dot="${esc(pg.id)}" title="${esc(pg.name)}" type="button"></button>`
        )
        .join("");
      dotsWrap.querySelectorAll("[data-deck-dot]").forEach((dot) => {
        dot.addEventListener("click", () => switchDeckPage(dot.dataset.deckDot));
      });
    }

    const editBar = $("deck-edit-bar");
    if (editBar) editBar.classList.toggle("hidden", !deckState.editing || deckState.viewAllPlugins);
    const editBtn = $("deck-edit-btn");
    if (editBtn) {
      editBtn.classList.toggle("btn-primary", deckState.editing);
      editBtn.textContent = deckState.editing ? "✓ Düzenleme Açık" : "✏️ Düzenle";
    }
  }

  function openDeckOverviewModal() {
    const grid = $("deck-overview-grid");
    if (!grid) return;
    const pages = deckState.deck.pages || [];
    const activeId = deckState.deck.active_page;
    grid.innerHTML = pages
      .map((pg) => {
        const badges = (pg.widgets || [])
          .slice(0, 6)
          .map((w) => {
            const cat = deckState.catalog.find((c) => c.type === w.type);
            return `<span class="deck-overview-pill">${esc(cat ? `${cat.icon} ${cat.name}` : w.type)}</span>`;
          })
          .join("");
        return `
          <button class="deck-overview-card ${pg.id === activeId ? "active" : ""}" data-overview-page="${esc(pg.id)}" type="button">
            <div class="deck-overview-head">
              <strong>${esc(pg.name)}</strong>
              <span class="muted" style="font-size:0.72rem;">${(pg.widgets || []).length} widget</span>
            </div>
            <div class="deck-overview-pills">${badges || '<span class="muted">Boş sayfa</span>'}</div>
          </button>`;
      })
      .join("");

    grid.querySelectorAll("[data-overview-page]").forEach((card) => {
      card.addEventListener("click", async () => {
        closeModal("deck-overview-modal");
        await switchDeckPage(card.dataset.overviewPage);
      });
    });
    openModal("deck-overview-modal");
  }

  function widgetBodyHtml(widget) {
    switch (widget.type) {
      case "clock":
        return `
          <div class="clock-time" data-clock-time>--:--:--</div>
          <div class="muted" data-clock-date style="font-size:0.78rem;">--</div>`;
      case "clock_hero":
        return `
          <div class="pb-clock-hero">
            <div class="pb-clock-digits"><span data-clock-hero-hhmm>--:--</span><span class="pb-clock-sec" data-clock-hero-sec>:--</span></div>
            <div class="muted" data-clock-date style="font-size:0.84rem; margin-top:4px;">--</div>
            <div class="pb-clock-badges" data-clock-hero-badges></div>
          </div>`;
      case "analog_clock":
        return `
          <div class="pb-analog-wrap">
            <svg viewBox="0 0 120 120" class="pb-analog-svg">
              <circle cx="60" cy="60" r="54" fill="rgba(255,255,255,0.02)" stroke="rgba(255,255,255,0.16)" stroke-width="2" />
              <line x1="60" y1="10" x2="60" y2="16" stroke="#38bdf8" stroke-width="2" stroke-linecap="round"/>
              <line x1="110" y1="60" x2="104" y2="60" stroke="rgba(255,255,255,0.4)" stroke-width="2" stroke-linecap="round"/>
              <line x1="60" y1="110" x2="60" y2="104" stroke="rgba(255,255,255,0.4)" stroke-width="2" stroke-linecap="round"/>
              <line x1="10" y1="60" x2="16" y2="60" stroke="rgba(255,255,255,0.4)" stroke-width="2" stroke-linecap="round"/>
              <line data-ac-h x1="60" y1="60" x2="60" y2="32" stroke="#f8fafc" stroke-width="4" stroke-linecap="round"/>
              <line data-ac-m x1="60" y1="60" x2="60" y2="20" stroke="#38bdf8" stroke-width="2.6" stroke-linecap="round"/>
              <line data-ac-s x1="60" y1="66" x2="60" y2="16" stroke="#f43f5e" stroke-width="1.4" stroke-linecap="round"/>
              <circle cx="60" cy="60" r="3.5" fill="#f43f5e"/>
            </svg>
            <div class="muted" data-clock-date style="font-size:0.74rem;">--</div>
          </div>`;
      case "word_clock":
        return `
          <div class="pb-word-clock">
            <div class="pb-word-main" data-word-clock-text>Saat okunuyor...</div>
            <div class="muted" data-word-clock-sub style="font-size:0.75rem; margin-top:6px;">--</div>
          </div>`;
      case "world_clocks":
        return `<div class="pb-world-row" data-world-clocks></div>`;
      case "calendar_month":
        return `<div data-calendar-month></div>`;
      case "weather":
        return `<div data-weather-body class="muted">Yükleniyor...</div>`;
      case "forecast_weather":
        return `<div data-forecast-weather-body class="muted">Hava tahmini yükleniyor...</div>`;
      case "system_gauges":
        return `<div data-system-gauges-body class="pb-gauge-grid"><div class="muted">Telemetri bekleniyor...</div></div>`;
      case "system_charts":
        return `<div data-system-charts-body class="pb-chart-stack"><div class="muted">Grafikler bekleniyor...</div></div>`;
      case "top_processes":
        return `<div data-top-processes-body class="muted">Süreçler yükleniyor...</div>`;
      case "ai_sessions":
        return `<div data-ai-sessions-body class="muted">AI oturumları taranıyor...</div>`;
      case "markets_crypto":
        return `<div data-markets-body class="muted">Piyasalar yükleniyor...</div>`;
      case "hacker_news":
        return `<div data-news-body class="muted">Haberler yükleniyor...</div>`;
      case "daily_progress":
        return `<div data-daily-progress-body></div>`;
      case "quick_timer":
        return `
          <div class="pomodoro-wrap">
            <div class="pomodoro-time" data-qt-time>10:00</div>
            <div class="row" style="width:100%; justify-content:center; gap:4px;">
              <button class="btn btn-sm" data-qt-preset="5" type="button">5d</button>
              <button class="btn btn-sm" data-qt-preset="10" type="button">10d</button>
              <button class="btn btn-sm" data-qt-preset="15" type="button">15d</button>
              <button class="btn btn-sm" data-qt-preset="25" type="button">25d</button>
            </div>
            <div class="row" style="width:100%; justify-content:center; gap:5px;">
              <button class="btn btn-primary btn-sm" data-qt-toggle type="button">Başlat</button>
              <button class="btn btn-sm" data-qt-reset type="button">Sıfırla</button>
            </div>
          </div>`;
      case "stopwatch_counter":
        return `
          <div class="pb-sw-wrap">
            <div class="pb-sw-time" data-sw-time>00:00.0</div>
            <div class="row" style="gap:5px; justify-content:center;">
              <button class="btn btn-primary btn-sm" data-sw-toggle type="button">Başlat</button>
              <button class="btn btn-sm" data-sw-reset type="button">Sıfırla</button>
            </div>
            <div class="pb-counter-row">
              <button class="btn btn-sm btn-icon" data-cnt-delta="-1" type="button">−</button>
              <span class="pb-counter-val" data-cnt-val>0</span>
              <button class="btn btn-sm btn-icon" data-cnt-delta="1" type="button">+</button>
              <button class="btn btn-sm" data-cnt-reset type="button">0</button>
            </div>
          </div>`;
      case "breathing_calm":
        return `
          <div class="pb-breath-wrap">
            <div class="pb-breath-circle" data-breath-circle>
              <span data-breath-label>4-4-4</span>
            </div>
            <button class="btn btn-sm btn-primary" data-breath-toggle type="button" style="margin-top:8px;">Başlat</button>
          </div>`;
      case "daily_quote":
        return `
          <div class="pb-quote-box">
            <div class="pb-quote-text" data-quote-text></div>
            <div class="row" style="justify-content:space-between; margin-top:8px;">
              <span class="muted" style="font-size:0.74rem;" data-quote-author></span>
              <button class="btn btn-sm" data-quote-next type="button">↻ Değiştir</button>
            </div>
          </div>`;
      case "on_air_banner":
        return `
          <div class="pb-onair-wrap">
            <button class="pb-onair-pill" data-onair-pill type="button">
              <span class="pb-onair-dot"></span>
              <span data-onair-text>YAYIN KAPALI</span>
            </button>
            <div class="row" style="justify-content:center; gap:5px; margin-top:8px;">
              <button class="btn btn-sm" data-onair-mode="YAYINDA" type="button">🔴 Yayın</button>
              <button class="btn btn-sm" data-onair-mode="TOPLANTIDA" type="button">🎙️ Toplantı</button>
              <button class="btn btn-sm" data-onair-mode="ODAK" type="button">🎧 Odak</button>
            </div>
          </div>`;
      case "volume_knob":
        return `<div data-vknob-body></div>`;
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
        try { localStorage.setItem("sqnova_pb_manual_v2", "1"); } catch (_) {}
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

    // Bind Quick Timer
    grid.querySelectorAll("[data-qt-toggle]").forEach((btn) => {
      btn.addEventListener("click", toggleQuickTimer);
    });
    grid.querySelectorAll("[data-qt-reset]").forEach((btn) => {
      btn.addEventListener("click", () => resetQuickTimer(Math.round(deckState.quickTimer.durationSec / 60)));
    });
    grid.querySelectorAll("[data-qt-preset]").forEach((btn) => {
      btn.addEventListener("click", () => resetQuickTimer(Number(btn.dataset.qtPreset)));
    });

    // Bind Stopwatch & Counter
    grid.querySelectorAll("[data-sw-toggle]").forEach((btn) => {
      btn.addEventListener("click", toggleStopwatch);
    });
    grid.querySelectorAll("[data-sw-reset]").forEach((btn) => {
      btn.addEventListener("click", resetStopwatch);
    });
    grid.querySelectorAll("[data-cnt-delta]").forEach((btn) => {
      btn.addEventListener("click", () => {
        deckState.stopwatch.count += Number(btn.dataset.cntDelta || 0);
        updateStopwatchWidgets();
      });
    });
    grid.querySelectorAll("[data-cnt-reset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        deckState.stopwatch.count = 0;
        updateStopwatchWidgets();
      });
    });

    // Bind Breathing Calm
    grid.querySelectorAll("[data-breath-toggle]").forEach((btn) => {
      btn.addEventListener("click", toggleBreathing);
    });

    // Bind Daily Quote
    grid.querySelectorAll("[data-quote-next]").forEach((btn) => {
      btn.addEventListener("click", () => {
        deckState.quoteOffset += 1;
        updateQuoteWidgets();
      });
    });

    // Bind On-Air Banner
    grid.querySelectorAll("[data-onair-pill]").forEach((btn) => {
      btn.addEventListener("click", () => {
        deckState.onAir.active = !deckState.onAir.active;
        updateOnAirWidgets();
      });
    });
    grid.querySelectorAll("[data-onair-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        deckState.onAir.mode = btn.dataset.onairMode || "YAYINDA";
        deckState.onAir.active = true;
        updateOnAirWidgets();
      });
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
    updateQuickTimerWidgets();
    updateStopwatchWidgets();
    updateBreathingWidgets();
    updateQuoteWidgets();
    updateOnAirWidgets();
    updateWeatherWidgets();
    updateTelemetryWidgets(getP() && getP().state ? getP().state.lastTelemetry : null);
    updateTopProcessesWidgets();
    updateAiSessionsWidgets();
    updateMarketsWidgets();
    updateNewsWidgets();
    updateNowPlayingWidgets();
    updateMasterAudioWidgets();
    updateVolumeKnobWidgets();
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
  const TR_HOURS = ["sıfır", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz", "on", "on bir", "on iki", "on üç", "on dört", "on beş", "on altı", "on yedi", "on sekiz", "on dokuz", "yirmi", "yirmi bir", "yirmi iki", "yirmi üç"];
  const TR_MINS_TENS = ["", "on", "yirmi", "otuz", "kırk", "elli"];
  const TR_MINS_ONES = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"];

  function turkishWordTime(now) {
    const h = TR_HOURS[now.getHours()] || String(now.getHours());
    const m = now.getMinutes();
    if (m === 0) return `Saat tam ${h}`;
    if (m === 30) return `Saat ${h} buçuk`;
    const mStr = `${TR_MINS_TENS[Math.floor(m / 10)]} ${TR_MINS_ONES[m % 10]}`.trim();
    return `Saat ${h} ${mStr}`;
  }

  function buildSparkSvg(values, color, fixedMax = null) {
    const pts = (values || []).filter((n) => typeof n === "number" && !Number.isNaN(n));
    const arr = pts.length >= 2 ? pts : [0, pts[0] || 0];
    const maxV = fixedMax !== null ? fixedMax : Math.max(10, ...arr);
    const minV = 0;
    const w = 220;
    const h = 44;
    const coords = arr.map((v, idx) => {
      const x = (idx / Math.max(1, arr.length - 1)) * w;
      const y = h - 4 - ((Math.max(minV, Math.min(maxV, v)) - minV) / Math.max(1, maxV - minV)) * (h - 8);
      return [x.toFixed(1), y.toFixed(1)];
    });
    const linePath = coords.map((c, i) => `${i === 0 ? "M" : "L"}${c[0]},${c[1]}`).join(" ");
    const areaPath = `${linePath} L${w},${h} L0,${h} Z`;
    return `
      <svg viewBox="0 0 ${w} ${h}" class="pb-spark-svg" preserveAspectRatio="none">
        <path d="${areaPath}" fill="${color}" fill-opacity="0.18"></path>
        <path d="${linePath}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></path>
      </svg>`;
  }

  function updateClockWidgets() {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    const timeStr = `${hh}:${mm}:${ss}`;
    const dateStr = now.toLocaleDateString("tr-TR", { weekday: "long", day: "numeric", month: "long" });

    document.querySelectorAll("[data-clock-time]").forEach((el) => { el.textContent = timeStr; });
    document.querySelectorAll("[data-clock-date]").forEach((el) => { el.textContent = dateStr; });
    document.querySelectorAll("[data-clock-hero-hhmm]").forEach((el) => { el.textContent = `${hh}:${mm}`; });
    document.querySelectorAll("[data-clock-hero-sec]").forEach((el) => { el.textContent = `:${ss}`; });

    // Clock hero badges (day progress + weather temp pill)
    const dayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const dayPct = Math.round(((now.getTime() - dayStart) / 86400000) * 100);
    const w = deckState.weather;
    const weatherChip = w && w.available ? `<span class="pb-mini-badge">${esc(w.icon)} ${esc(w.temp_c)}°C</span>` : "";
    document.querySelectorAll("[data-clock-hero-badges]").forEach((el) => {
      el.innerHTML = `<span class="pb-mini-badge">Gün %${dayPct}</span>${weatherChip}`;
    });

    // Analog clock hands
    const sDeg = now.getSeconds() * 6;
    const mDeg = now.getMinutes() * 6 + now.getSeconds() * 0.1;
    const hDeg = (now.getHours() % 12) * 30 + now.getMinutes() * 0.5;
    document.querySelectorAll("[data-ac-h]").forEach((el) => { el.setAttribute("transform", `rotate(${hDeg} 60 60)`); });
    document.querySelectorAll("[data-ac-m]").forEach((el) => { el.setAttribute("transform", `rotate(${mDeg} 60 60)`); });
    document.querySelectorAll("[data-ac-s]").forEach((el) => { el.setAttribute("transform", `rotate(${sDeg} 60 60)`); });

    // Word clock
    document.querySelectorAll("[data-word-clock-text]").forEach((el) => { el.textContent = turkishWordTime(now); });
    document.querySelectorAll("[data-word-clock-sub]").forEach((el) => { el.textContent = `${hh}:${mm} • ${dateStr}`; });

    // World clocks
    document.querySelectorAll("[data-world-clocks]").forEach((el) => {
      const cities = [
        { name: "İstanbul", tz: "Europe/Istanbul" },
        { name: "Londra", tz: "Europe/London" },
        { name: "New York", tz: "America/New_York" },
        { name: "Tokyo", tz: "Asia/Tokyo" },
      ];
      el.innerHTML = cities
        .map((c) => {
          let tStr = "--:--";
          try {
            tStr = now.toLocaleTimeString("tr-TR", { timeZone: c.tz, hour: "2-digit", minute: "2-digit" });
          } catch (_) {}
          return `<div class="pb-world-cell"><span class="muted">${esc(c.name)}</span><strong>${esc(tStr)}</strong></div>`;
        })
        .join("");
    });

    // Month calendar
    document.querySelectorAll("[data-calendar-month]").forEach((el) => {
      const year = now.getFullYear();
      const month = now.getMonth();
      const today = now.getDate();
      const monthTitle = now.toLocaleDateString("tr-TR", { month: "long", year: "numeric" });
      const firstDay = new Date(year, month, 1).getDay();
      const padStart = (firstDay + 6) % 7; // Monday first
      const daysInMonth = new Date(year, month + 1, 0).getDate();
      const hdrs = ["Pt", "Sa", "Ça", "Pe", "Cu", "Ct", "Pa"]
        .map((d) => `<div class="pb-cal-hdr">${d}</div>`)
        .join("");
      let cells = "";
      for (let i = 0; i < padStart; i++) cells += `<div class="pb-cal-day muted"></div>`;
      for (let d = 1; d <= daysInMonth; d++) {
        cells += `<div class="pb-cal-day ${d === today ? "pb-cal-today" : ""}">${d}</div>`;
      }
      el.innerHTML = `<div class="pb-cal-title">${esc(monthTitle)}</div><div class="pb-cal-grid">${hdrs}${cells}</div>`;
    });

    // Daily / Week / Month / Year Progress
    document.querySelectorAll("[data-daily-progress-body]").forEach((el) => {
      const yearStart = new Date(now.getFullYear(), 0, 1).getTime();
      const yearEnd = new Date(now.getFullYear() + 1, 0, 1).getTime();
      const monthStart = new Date(now.getFullYear(), now.getMonth(), 1).getTime();
      const monthEnd = new Date(now.getFullYear(), now.getMonth() + 1, 1).getTime();
      const wd = (now.getDay() + 6) % 7;
      const weekPct = Math.round(((wd + (now.getHours() / 24)) / 7) * 100);
      const monthPct = Math.round(((now.getTime() - monthStart) / (monthEnd - monthStart)) * 100);
      const yearPct = Math.round(((now.getTime() - yearStart) / (yearEnd - yearStart)) * 100);
      const bars = [
        { label: "Gün", pct: dayPct, color: "#38bdf8" },
        { label: "Hafta", pct: weekPct, color: "#818cf8" },
        { label: "Ay", pct: monthPct, color: "#22c55e" },
        { label: "Yıl", pct: yearPct, color: "#f59e0b" },
      ];
      el.innerHTML = bars
        .map(
          (b) => `
          <div class="pb-prog-item">
            <div class="row" style="justify-content:space-between; font-size:0.75rem;">
              <span class="muted">${b.label}</span>
              <strong>%${b.pct}</strong>
            </div>
            <div class="progress-track" style="margin-top:3px;"><div class="progress-fill" style="width:${b.pct}%; background:${b.color};"></div></div>
          </div>`
        )
        .join("");
    });
  }

  function updateQuickTimerWidgets() {
    const qt = deckState.quickTimer;
    const mins = String(Math.floor(qt.remainingSec / 60)).padStart(2, "0");
    const secs = String(qt.remainingSec % 60).padStart(2, "0");
    document.querySelectorAll("[data-qt-time]").forEach((el) => { el.textContent = `${mins}:${secs}`; });
    document.querySelectorAll("[data-qt-toggle]").forEach((el) => { el.textContent = qt.running ? "Duraklat" : "Başlat"; });
  }

  function toggleQuickTimer() {
    const qt = deckState.quickTimer;
    if (qt.running) {
      clearInterval(qt.timer);
      qt.timer = null;
      qt.running = false;
      updateQuickTimerWidgets();
      return;
    }
    qt.running = true;
    qt.timer = setInterval(() => {
      if (qt.remainingSec > 0) {
        qt.remainingSec -= 1;
        updateQuickTimerWidgets();
      } else {
        clearInterval(qt.timer);
        qt.timer = null;
        qt.running = false;
        updateQuickTimerWidgets();
        playChime();
        toast("Hızlı zamanlayıcı tamamlandı!");
      }
    }, 1000);
    updateQuickTimerWidgets();
  }

  function resetQuickTimer(mins = 10) {
    const qt = deckState.quickTimer;
    clearInterval(qt.timer);
    qt.timer = null;
    qt.running = false;
    qt.durationSec = Math.max(1, mins) * 60;
    qt.remainingSec = qt.durationSec;
    updateQuickTimerWidgets();
  }

  function updateStopwatchWidgets() {
    const sw = deckState.stopwatch;
    const totalTenths = Math.floor(sw.elapsedMs / 100);
    const tenths = totalTenths % 10;
    const totalSec = Math.floor(totalTenths / 10);
    const secs = String(totalSec % 60).padStart(2, "0");
    const mins = String(Math.floor(totalSec / 60)).padStart(2, "0");
    document.querySelectorAll("[data-sw-time]").forEach((el) => { el.textContent = `${mins}:${secs}.${tenths}`; });
    document.querySelectorAll("[data-sw-toggle]").forEach((el) => { el.textContent = sw.running ? "Duraklat" : "Başlat"; });
    document.querySelectorAll("[data-cnt-val]").forEach((el) => { el.textContent = String(sw.count); });
  }

  function toggleStopwatch() {
    const sw = deckState.stopwatch;
    if (sw.running) {
      clearInterval(sw.timer);
      sw.timer = null;
      sw.running = false;
      updateStopwatchWidgets();
      return;
    }
    sw.running = true;
    sw.lastTick = performance.now();
    sw.timer = setInterval(() => {
      const now = performance.now();
      sw.elapsedMs += now - sw.lastTick;
      sw.lastTick = now;
      updateStopwatchWidgets();
    }, 100);
    updateStopwatchWidgets();
  }

  function resetStopwatch() {
    const sw = deckState.stopwatch;
    clearInterval(sw.timer);
    sw.timer = null;
    sw.running = false;
    sw.elapsedMs = 0;
    updateStopwatchWidgets();
  }

  const BREATH_PHASES = [
    { label: "Nefes Al", inhale: true, sec: 4 },
    { label: "Tut", inhale: true, sec: 4 },
    { label: "Nefes Ver", inhale: false, sec: 4 },
  ];

  function updateBreathingWidgets() {
    const br = deckState.breathing;
    const ph = BREATH_PHASES[br.stepIdx % BREATH_PHASES.length];
    document.querySelectorAll("[data-breath-circle]").forEach((el) => {
      el.classList.toggle("inhale", br.active && ph.inhale);
    });
    document.querySelectorAll("[data-breath-label]").forEach((el) => {
      el.textContent = br.active ? `${ph.label} (${br.secLeft})` : "4-4-4";
    });
    document.querySelectorAll("[data-breath-toggle]").forEach((el) => {
      el.textContent = br.active ? "Durdur" : "Başlat";
    });
  }

  function toggleBreathing() {
    const br = deckState.breathing;
    if (br.active) {
      clearInterval(br.timer);
      br.timer = null;
      br.active = false;
      updateBreathingWidgets();
      return;
    }
    br.active = true;
    br.stepIdx = 0;
    br.secLeft = BREATH_PHASES[0].sec;
    br.timer = setInterval(() => {
      if (br.secLeft > 1) {
        br.secLeft -= 1;
      } else {
        br.stepIdx = (br.stepIdx + 1) % BREATH_PHASES.length;
        br.secLeft = BREATH_PHASES[br.stepIdx].sec;
      }
      updateBreathingWidgets();
    }, 1000);
    updateBreathingWidgets();
  }

  const DAILY_QUOTES = [
    { q: "Odaklanmak, yüz iyi fikre hayır diyebilmektir.", a: "Steve Jobs" },
    { q: "Ölçemediğin şeyi iyileştiremezsin.", a: "Peter Drucker" },
    { q: "Karmaşıklık düşmandır; basit olan hızlanır.", a: "SQNOVA İlkesi" },
    { q: "Bugün yaptığın küçük adım, yarının büyük otomasyonudur.", a: "Üretkenlik Notu" },
    { q: "Derin çalışma nadir bulunan bir süper güçtür.", a: "Cal Newport" },
  ];

  function updateQuoteWidgets() {
    const dayIdx = Math.floor(Date.now() / 86400000);
    const item = DAILY_QUOTES[(dayIdx + deckState.quoteOffset) % DAILY_QUOTES.length];
    document.querySelectorAll("[data-quote-text]").forEach((el) => { el.textContent = `“${item.q}”`; });
    document.querySelectorAll("[data-quote-author]").forEach((el) => { el.textContent = `— ${item.a}`; });
  }

  function updateOnAirWidgets() {
    const oa = deckState.onAir;
    document.querySelectorAll("[data-onair-pill]").forEach((el) => {
      el.classList.toggle("live", oa.active);
    });
    document.querySelectorAll("[data-onair-text]").forEach((el) => {
      el.textContent = oa.active ? `${oa.mode} • CANLI` : "YAYIN KAPALI";
    });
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
        const aqiHtml = w.aqi && w.aqi.available
          ? `<span class="pb-mini-badge">AQI ${esc(w.aqi.score)} • ${esc(w.aqi.label)}</span>`
          : "";
        const moonHtml = w.moon ? `<span class="pb-mini-badge">🌙 ${esc(w.moon.phase_name)} %${esc(w.moon.illum_pct)}</span>` : "";
        el.innerHTML = `
          <div class="weather-hero">
            <span class="weather-ico">${esc(w.icon)}</span>
            <div>
              <div class="weather-temp">${esc(w.temp_c)}°C</div>
              <div class="muted" style="font-size:0.75rem;">${esc(w.city)} • ${esc(w.condition)}</div>
            </div>
          </div>
          <div class="muted" style="font-size:0.72rem; margin-top:6px;">Hissedilen ${esc(w.feels_c)}°C • Nem %${esc(w.humidity)}${w.sunrise ? ` • 🌅 ${esc(w.sunrise)} 🌇 ${esc(w.sunset)}` : ""}</div>
          ${aqiHtml || moonHtml ? `<div class="pb-clock-badges" style="margin-top:6px;">${aqiHtml}${moonHtml}</div>` : ""}`;
      }
    });

    document.querySelectorAll("[data-forecast-weather-body]").forEach((el) => {
      if (!w) {
        el.innerHTML = `<div class="muted">Yükleniyor...</div>`;
      } else if (!w.available) {
        el.innerHTML = `<div class="muted">${esc(w.error || "Hava tahmini alınamadı")}</div>`;
      } else {
        const hourlyHtml = (w.hourly || [])
          .slice(0, 6)
          .map(
            (h) => `
            <div class="pb-hourly-cell">
              <span class="muted">${esc(h.hour)}</span>
              <span>${esc(h.icon)}</span>
              <strong>${esc(h.temp)}°</strong>
            </div>`
          )
          .join("");
        const dailyHtml = (w.daily || [])
          .slice(0, 5)
          .map(
            (d) => `
            <div class="pb-daily-cell">
              <span class="muted">${esc((d.date || "").slice(5))}</span>
              <span>${esc(d.icon)}</span>
              <strong>${esc(d.max)}°</strong>
              <span class="muted">${esc(d.min)}°</span>
            </div>`
          )
          .join("");
        el.innerHTML = `
          <div class="weather-hero" style="margin-bottom:8px;">
            <span class="weather-ico">${esc(w.icon)}</span>
            <div style="flex:1;">
              <div class="weather-temp">${esc(w.temp_c)}°C <span class="muted" style="font-size:0.8rem;">${esc(w.city)}</span></div>
              <div class="muted" style="font-size:0.74rem;">${esc(w.condition)} • UV ${esc(w.uv_max ?? "-")} • 🌅 ${esc(w.sunrise || "--")} 🌇 ${esc(w.sunset || "--")}</div>
            </div>
            ${w.aqi && w.aqi.available ? `<span class="pb-mini-badge">AQI ${esc(w.aqi.score)}</span>` : ""}
          </div>
          ${hourlyHtml ? `<div class="pb-hourly-row">${hourlyHtml}</div>` : ""}
          ${dailyHtml ? `<div class="pb-daily-row">${dailyHtml}</div>` : ""}`;
      }
    });
    // Also refresh clock_hero temperature pill
    updateClockWidgets();
  }

  function buildGaugeCard(label, pct, sub, color) {
    const val = Math.max(0, Math.min(100, Number(pct) || 0));
    const r = 24;
    const circ = 2 * Math.PI * r;
    const offset = circ - (val / 100) * circ;
    return `
      <div class="pb-gauge-card">
        <div class="pb-gauge-ring-wrap">
          <svg viewBox="0 0 64 64" class="pb-gauge-svg">
            <circle cx="32" cy="32" r="${r}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="5" />
            <circle cx="32" cy="32" r="${r}" fill="none" stroke="${color}" stroke-width="5" stroke-linecap="round"
              stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" transform="rotate(-90 32 32)" />
          </svg>
          <span class="pb-gauge-center">${Math.round(val)}%</span>
        </div>
        <div class="pb-gauge-lbl">${esc(label)}</div>
        <div class="muted" style="font-size:0.68rem;">${esc(sub)}</div>
      </div>`;
  }

  function updateTelemetryWidgets(t) {
    if (!t || !t.system) return;
    const sys = t.system;
    const p = getP();
    const cpu = Number(sys.cpu && sys.cpu.percent) || 0;
    const ram = Number(sys.memory && sys.memory.percent) || 0;
    const g = sys.gpu;
    const pg = sys.ping;

    document.querySelectorAll("[data-system-gauges-body]").forEach((el) => {
      const gpuPct = g && g.available ? Number(g.util_percent) || 0 : 0;
      const diskPct = sys.disks && sys.disks[0] ? Number(sys.disks[0].percent) || 0 : 0;
      el.innerHTML = [
        buildGaugeCard("CPU", cpu, `${sys.cpu.cores || sys.cpu.count_logical || "?"} çekirdek`, "#38bdf8"),
        buildGaugeCard("RAM", ram, `${sys.memory.used_gb}/${sys.memory.total_gb} GB`, "#818cf8"),
        buildGaugeCard("GPU", gpuPct, g && g.available ? `${g.temp_c}°C • ${g.power_w ?? "-"}W` : "Yok", "#22c55e"),
        buildGaugeCard(sys.disks && sys.disks[0] ? "Disk" : "Ping", sys.disks && sys.disks[0] ? diskPct : Math.min(100, (pg && pg.ms) || 0), pg && pg.ok && pg.ms !== null ? `Ping ${pg.ms} ms` : `${diskPct}% dolu`, "#f59e0b"),
      ].join("");
    });

    document.querySelectorAll("[data-system-charts-body]").forEach((el) => {
      const hCpu = (p && p.state && p.state.historyCpu) || [cpu];
      const hRam = (p && p.state && p.state.historyRam) || [ram];
      const hGpu = (p && p.state && p.state.historyGpu) || [g && g.available ? g.util_percent : 0];
      const hNet = (p && p.state && p.state.historyNetDown) || [0];
      el.innerHTML = `
        <div class="pb-chart-card">
          <div class="pb-chart-head"><span>⚡ CPU</span><strong>%${cpu}</strong></div>
          ${buildSparkSvg(hCpu, "#38bdf8", 100)}
        </div>
        <div class="pb-chart-card">
          <div class="pb-chart-head"><span>🧠 RAM</span><strong>%${ram} (${esc(sys.memory.used_gb)} GB)</strong></div>
          ${buildSparkSvg(hRam, "#818cf8", 100)}
        </div>
        <div class="pb-chart-card">
          <div class="pb-chart-head"><span>${g && g.available ? "🎮 GPU" : "🌐 İndirme"}</span><strong>${g && g.available ? `%${g.util_percent} • ${g.temp_c}°C` : esc(t.downSpeed || "0 KB/s")}</strong></div>
          ${g && g.available ? buildSparkSvg(hGpu, "#22c55e", 100) : buildSparkSvg(hNet, "#f59e0b", null)}
        </div>`;
    });

    document.querySelectorAll("[data-cpu-ram-body]").forEach((el) => {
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
      el.innerHTML = `
        <div class="deck-stat-pair">
          <div><span class="muted" style="font-size:0.72rem;">GPU</span><strong>${g && g.available ? `${g.util_percent}%` : "Yok"}</strong></div>
          <div><span class="muted" style="font-size:0.72rem;">Ping</span><strong>${pg && pg.ok && pg.ms !== null ? `${pg.ms} ms` : "--"}</strong></div>
        </div>
        <div class="muted" style="font-size:0.73rem; margin-top:6px;">
          ${g && g.available ? `${esc(g.temp_c)}°C • ${esc(g.mem_used_mb)}/${esc(g.mem_total_mb)} MB${g.power_w != null ? ` • ${esc(g.power_w)}W` : ""}` : "NVIDIA GPU algılanmadı"}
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

  function openProcGroupModal(group) {
    if (!group) return;
    $("proc-group-title").textContent = `${group.name} (${group.count} süreç)`;
    $("proc-group-sub").textContent = `Toplam CPU %${group.cpu} • RAM ${group.memory_mb} MB`;
    const killAllBtn = $("proc-group-killall");
    if (killAllBtn) {
      killAllBtn.disabled = !!group.protected;
      killAllBtn.onclick = async () => {
        const pids = (group.pids || []).filter((x) => !x.protected).map((x) => x.pid);
        if (!pids.length) return;
        try {
          const res = await api("/api/processes/group-kill", {
            method: "POST",
            body: JSON.stringify({ pids }),
          });
          toast(`${(res.terminated || []).length} süreç sonlandırıldı`);
          closeModal("proc-group-modal");
          await loadGroupedProcesses();
        } catch (err) {
          toast(err.message, true);
        }
      };
    }

    const listEl = $("proc-group-pids");
    if (listEl) {
      listEl.innerHTML = (group.pids || [])
        .map(
          (pr) => `
          <div class="list-item" style="padding:8px 10px;">
            <div class="list-item-main">
              <div class="list-item-title">PID ${esc(pr.pid)} — ${esc(pr.name)}</div>
              <div class="list-item-sub">CPU %${esc(pr.cpu)} • RAM ${esc(pr.memory_mb)} MB</div>
            </div>
            <button class="btn btn-danger btn-sm" data-single-kill="${esc(pr.pid)}" ${pr.protected ? "disabled" : ""} type="button">Kapat</button>
          </div>`
        )
        .join("");
      listEl.querySelectorAll("[data-single-kill]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/processes/${encodeURIComponent(btn.dataset.singleKill)}/kill`, { method: "POST" });
            toast("Süreç sonlandırıldı");
            await loadGroupedProcesses();
            const updated = (deckState.groupedProcesses || []).find((g) => g.exe === group.exe);
            if (updated) openProcGroupModal(updated);
            else closeModal("proc-group-modal");
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    }
    openModal("proc-group-modal");
  }

  function updateTopProcessesWidgets() {
    const groups = deckState.groupedProcesses;
    document.querySelectorAll("[data-top-processes-body]").forEach((el) => {
      if (!groups) {
        el.innerHTML = `<div class="muted">Süreçler taranıyor...</div>`;
        return;
      }
      if (!groups.length) {
        el.innerHTML = `<div class="muted">Listelenecek süreç bulunamadı.</div>`;
        return;
      }
      el.innerHTML = groups
        .slice(0, 8)
        .map(
          (g, idx) => `
          <button class="pb-proc-row" data-proc-idx="${idx}" type="button">
            <span class="pb-proc-name">${esc(g.name)}</span>
            ${g.count > 1 ? `<span class="pb-proc-badge">x${g.count}</span>` : ""}
            <span class="muted" style="font-size:0.74rem; margin-left:auto;">${esc(g.memory_mb)} MB • %${esc(g.cpu)}</span>
          </button>`
        )
        .join("");

      el.querySelectorAll("[data-proc-idx]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const g = groups[Number(btn.dataset.procIdx)];
          if (g) openProcGroupModal(g);
        });
      });
    });
  }

  function updateAiSessionsWidgets() {
    const list = deckState.aiSessions;
    document.querySelectorAll("[data-ai-sessions-body]").forEach((el) => {
      const rows = (list || [])
        .map(
          (s) => `
          <div class="pb-ai-row">
            <span class="pb-ai-dot ${s.status === "working" ? "working" : "idle"}"></span>
            <div style="flex:1; min-width:0;">
              <div style="font-size:0.82rem; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(s.app)} — ${esc(s.name)}</div>
              <div class="muted" style="font-size:0.7rem;">${s.status === "working" ? "Aktif Çalışıyor" : `Son görülme ${s.elapsed_min} dk önce`}</div>
            </div>
            <button class="btn btn-sm" data-ai-open="${esc(s.tool)}" type="button">Aç</button>
          </div>`
        )
        .join("");

      el.innerHTML = `
        <div class="pb-ai-actions">
          <button class="btn btn-primary btn-sm" data-ai-act="allow" data-ai-app="" type="button">✓ İzin Ver</button>
          <button class="btn btn-danger btn-sm" data-ai-act="deny" data-ai-app="" type="button">✕ Reddet</button>
          <button class="btn btn-sm" data-ai-act="allow" data-ai-app="claude" type="button">Claude İzin</button>
          <button class="btn btn-sm" data-ai-act="allow" data-ai-app="antigravity" type="button">AGY İzin</button>
        </div>
        <div class="list" style="max-height:170px; margin-top:8px;">
          ${rows || '<div class="muted" style="font-size:0.78rem;">Aktif Claude / Antigravity / Cursor oturumu bekleniyor.</div>'}
        </div>`;

      el.querySelectorAll("[data-ai-act]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const res = await api("/api/desk/ai-action", {
              method: "POST",
              body: JSON.stringify({ intent: btn.dataset.aiAct, app: btn.dataset.aiApp || "" }),
            });
            toast(res.label || "AI eylemi gönderildi");
          } catch (err) {
            toast(err.message, true);
          }
        });
      });

      el.querySelectorAll("[data-ai-open]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api("/api/apps/launch", { method: "POST", body: JSON.stringify({ target: btn.dataset.aiOpen }) });
            toast("Uygulama öne getirildi");
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    });
  }

  function updateMarketsWidgets() {
    const m = deckState.markets;
    document.querySelectorAll("[data-markets-body]").forEach((el) => {
      if (!m) {
        el.innerHTML = `<div class="muted">Piyasa verisi bekleniyor...</div>`;
        return;
      }
      if (!m.available) {
        el.innerHTML = `<div class="muted">Piyasa akışı geçici olarak alınamadı.</div>`;
        return;
      }
      const forexHtml = (m.forex || [])
        .map((fx) => {
          const up = Number(fx.change_pct) >= 0;
          return `
            <div class="pb-mkt-row">
              <div>
                <strong>${esc(fx.symbol)}</strong>
                <div class="${up ? "pb-up" : "pb-down"}" style="font-size:0.72rem;">${up ? "▲" : "▼"} ${esc(fx.change_pct)}%</div>
              </div>
              <div style="width:68px; height:24px;">${buildSparkSvg(fx.spark || [], up ? "#22c55e" : "#f43f5e", null)}</div>
              <strong>₺${esc(fx.price)}</strong>
            </div>`;
        })
        .join("");

      const cryptoHtml = (m.crypto || [])
        .map((cr) => {
          const up = Number(cr.change_pct) >= 0;
          return `
            <div class="pb-mkt-chip">
              <span class="muted">${esc(cr.symbol)}</span>
              <strong>\$${Number(cr.price).toLocaleString("en-US")}</strong>
              <span class="${up ? "pb-up" : "pb-down"}">${up ? "+" : ""}${esc(cr.change_pct)}%</span>
            </div>`;
        })
        .join("");

      el.innerHTML = `<div class="pb-mkt-grid">${forexHtml}</div>${cryptoHtml ? `<div class="pb-mkt-crypto-row">${cryptoHtml}</div>` : ""}`;
    });
  }

  function updateNewsWidgets() {
    const n = deckState.news;
    document.querySelectorAll("[data-news-body]").forEach((el) => {
      if (!n) {
        el.innerHTML = `<div class="muted">Haberler yükleniyor...</div>`;
        return;
      }
      if (!n.available || !(n.stories || []).length) {
        el.innerHTML = `<div class="muted">Güncel teknoloji haberi alınamadı.</div>`;
        return;
      }
      el.innerHTML =
        `<div class="list" style="max-height:210px;">` +
        n.stories
          .slice(0, 5)
          .map(
            (st) => `
            <div class="list-item" style="padding:7px 10px;">
              <div class="list-item-main">
                <div class="list-item-title" style="font-size:0.8rem;">${esc(st.title)}</div>
                <div class="list-item-sub">${esc(st.domain || "news.ycombinator.com")} • ▲ ${esc(st.score)} • 💬 ${esc(st.comments)}</div>
              </div>
              <button class="btn btn-sm" data-news-open="${esc(st.url)}" type="button">PC Aç</button>
            </div>`
          )
          .join("") +
        `</div>`;

      el.querySelectorAll("[data-news-open]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api("/api/url", { method: "POST", body: JSON.stringify({ url: btn.dataset.newsOpen }) });
            toast("Haber PC tarayıcısında açıldı");
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    });
  }

  function updateVolumeKnobWidgets() {
    const p = getP();
    const sysVol = $("vol-slider") ? Number($("vol-slider").value || 50) : 50;
    const sysMuted = !!(p && p.state && p.state.muted);
    document.querySelectorAll("[data-vknob-body]").forEach((el) => {
      el.innerHTML = `
        <div class="pb-vknob-wrap">
          <div class="pb-vknob-pill">
            <div class="pb-vknob-fill" style="height:${sysMuted ? 0 : sysVol}%;"></div>
            <span class="pb-vknob-val">${sysMuted ? "SESSİZ" : `%${sysVol}`}</span>
          </div>
          <input class="slider" data-vk-slider type="range" min="0" max="100" value="${sysVol}" style="margin:8px 0;" />
          <div class="row" style="justify-content:space-between; gap:6px;">
            <button class="btn btn-sm" data-vk-step="-5" type="button">−5%</button>
            <button class="btn btn-sm ${sysMuted ? "btn-danger" : ""}" data-vk-mute type="button">${sysMuted ? "🔊 Aç" : "🔇 Sustur"}</button>
            <button class="btn btn-sm" data-vk-step="5" type="button">+5%</button>
          </div>
        </div>`;

      const sl = el.querySelector("[data-vk-slider]");
      const setVol = async (lvl) => {
        const clamped = Math.max(0, Math.min(100, lvl));
        try {
          const res = await api("/api/audio/volume", { method: "POST", body: JSON.stringify({ level: clamped }) });
          if ($("vol-slider")) $("vol-slider").value = res.volume;
          if ($("vol-label")) $("vol-label").textContent = `${res.volume}%`;
          updateVolumeKnobWidgets();
          updateMasterAudioWidgets();
        } catch (_) {}
      };
      if (sl) {
        let deb = null;
        sl.addEventListener("input", () => {
          clearTimeout(deb);
          deb = setTimeout(() => setVol(Number(sl.value)), 90);
        });
      }
      el.querySelectorAll("[data-vk-step]").forEach((btn) => {
        btn.addEventListener("click", () => setVol(sysVol + Number(btn.dataset.vkStep)));
      });
      const mb = el.querySelector("[data-vk-mute]");
      if (mb) mb.addEventListener("click", async () => {
        const res = await api("/api/audio/mute", { method: "POST", body: JSON.stringify({}) }).catch(() => null);
        if (res && p && p.state) p.state.muted = !!res.muted;
        updateVolumeKnobWidgets();
        updateMasterAudioWidgets();
        syncMicAndPanicButtons();
      });
    });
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
        try { localStorage.setItem("sqnova_pb_manual_v2", "1"); } catch (_) {}
        page.widgets.push({
          id: `w-${btn.dataset.addWidget}-${Date.now().toString(36)}`,
          type: btn.dataset.addWidget,
          colSpan: Number(btn.dataset.addSpan) || 1,
        });
        closeModal("deck-widget-modal");
        renderDeckGrid();
        await saveDeckLayout();
        await loadIntegrationsData();
        toast("Eklenti sayfaya eklendi");
      });
    });
    openModal("deck-widget-modal");
  }

  async function openIntegrationsModal() {
    try {
      const cfg = await api("/api/integrations/config");
      deckState.integrations = cfg;
      $("int-weather-city").value = cfg.weather_city || "";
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
      deckState.viewAllPlugins = false;
      deckState.editing = !deckState.editing;
      renderDeckPageTabs();
      renderDeckGrid();
    });
    $("deck-edit-done-btn")?.addEventListener("click", () => {
      deckState.editing = false;
      renderDeckPageTabs();
      renderDeckGrid();
    });
    $("deck-all-btn")?.addEventListener("click", async () => {
      deckState.viewAllPlugins = !deckState.viewAllPlugins;
      if (deckState.viewAllPlugins) deckState.editing = false;
      renderDeckPageTabs();
      renderDeckGrid();
      await loadIntegrationsData();
    });
    document.querySelectorAll("[data-deck-cat]").forEach((chip) => {
      chip.addEventListener("click", async () => {
        deckState.categoryFilter = chip.dataset.deckCat || "all";
        deckState.viewAllPlugins = true;
        deckState.editing = false;
        document.querySelectorAll("[data-deck-cat]").forEach((c) => c.classList.toggle("active", c === chip));
        renderDeckPageTabs();
        renderDeckGrid();
        await loadIntegrationsData();
      });
    });
    $("deck-widget-add-btn")?.addEventListener("click", openWidgetCatalogModal);
    $("deck-integrations-btn")?.addEventListener("click", openIntegrationsModal);
    $("deck-overview-btn")?.addEventListener("click", openDeckOverviewModal);

    // Horizontal swipe on Deck Grid to switch PhoneBox pages
    const deckGrid = $("deck-grid");
    if (deckGrid) {
      let sx = 0;
      let sy = 0;
      let swiping = false;
      deckGrid.addEventListener("touchstart", (e) => {
        if (deckState.editing || e.touches.length !== 1) return;
        if (e.target && e.target.closest("input, textarea, .slider, button")) return;
        sx = e.touches[0].clientX;
        sy = e.touches[0].clientY;
        swiping = true;
      }, { passive: true });
      deckGrid.addEventListener("touchend", (e) => {
        if (!swiping || !e.changedTouches.length) return;
        swiping = false;
        const dx = e.changedTouches[0].clientX - sx;
        const dy = e.changedTouches[0].clientY - sy;
        if (Math.abs(dx) < 65 || Math.abs(dx) < Math.abs(dy) * 1.4) return;
        const pages = deckState.deck.pages || [];
        if (pages.length < 2) return;
        const idx = pages.findIndex((p) => p.id === deckState.deck.active_page);
        const cur = idx >= 0 ? idx : 0;
        const nextIdx = dx < 0 ? (cur + 1) % pages.length : (cur - 1 + pages.length) % pages.length;
        switchDeckPage(pages[nextIdx].id);
      }, { passive: true });
    }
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
      try { localStorage.setItem("sqnova_pb_manual_v2", "1"); } catch (_) {}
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
        weather_city: $("int-weather-city").value.trim(),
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
