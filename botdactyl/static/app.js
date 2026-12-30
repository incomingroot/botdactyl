(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let themeAnimTimer = null;
  let activeThemeVT = null;
  const state = { csrf: "", tab: "servers", hist: [], dbHist: [], range: 120, dbRange: "", procSort: "cpu", procQuery: "", svcFilter: "all", portScope: "all", portQuery: "", paused: false, sse: null, latest: null, toastTimer: null, charts: {}, chartHover: {}, role: "admin", version: "", theme: "dark", bgMode: "normal", density: "comfortable", tz: "UTC" };

  function updateGenClock() {
    const node = $("gen-clock");
    if (!node) return;
    try {
      node.textContent = new Date().toLocaleString("ru-RU", { timeZone: state.tz || "UTC", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch {
      node.textContent = new Date().toLocaleTimeString("ru-RU");
    }
  }
  setInterval(updateGenClock, 1000);

  function syncThemeUI() {
    const isLight = state.theme === "light";
    const icon = $("theme-icon"), lbl = $("theme-label"), bt = $("btn-theme");
    if (icon) icon.textContent = isLight ? "☾" : "☀";
    if (lbl) lbl.textContent = isLight ? "Тёмная (Ч/Б)" : "Светлая (Бело-голубая)";
    if (bt) bt.title = isLight ? "Переключить на тёмную Ч/Б тему (Alt+T)" : "Переключить на светлую бело-голубую тему (Alt+T)";
    const gi = $("gen-theme-icon"), gs = $("gen-theme-state");
    if (gi) gi.textContent = isLight ? "☾" : "☀";
    if (gs) gs.textContent = isLight ? "Тёмная (Ч/Б)" : "Светлая (Бело-голубая)";
  }

  function applyTheme(theme, animate = false, originEvt = null) {
    const next = theme === "light" ? "light" : "dark";
    const doSwap = () => {
      state.theme = next;
      if (next === "light") {
        document.documentElement.setAttribute("data-theme", "light");
        document.documentElement.setAttribute("data-accent", "ice");
      } else {
        document.documentElement.removeAttribute("data-theme");
        document.documentElement.setAttribute("data-accent", "mono");
      }
      try { localStorage.setItem("bd_theme", next); } catch {}
      syncThemeUI();
      if (state.tab === "vps") setTimeout(drawCharts, 25);
      if (window.BD && typeof window.BD.onThemeChange === "function") window.BD.onThemeChange(next);
    };

    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!animate || reduced) { doSwap(); return; }

    // Determine radial circle origin from click event or theme button center
    let ox = window.innerWidth / 2, oy = 40;
    const refEl = (originEvt && originEvt.currentTarget && originEvt.currentTarget.getBoundingClientRect) ? originEvt.currentTarget : $("btn-theme");
    if (originEvt && Number.isFinite(originEvt.clientX) && originEvt.clientX > 0) {
      ox = originEvt.clientX; oy = originEvt.clientY;
    } else if (refEl) {
      const r = refEl.getBoundingClientRect();
      ox = r.left + r.width / 2; oy = r.top + r.height / 2;
    }
    const endR = Math.hypot(Math.max(ox, window.innerWidth - ox), Math.max(oy, window.innerHeight - oy));

    if (typeof document.startViewTransition === "function") {
      try {
        if (activeThemeVT && typeof activeThemeVT.skipTransition === "function") {
          try { activeThemeVT.skipTransition(); } catch {}
        }
        const vt = document.startViewTransition(doSwap);
        activeThemeVT = vt;
        vt.ready.then(() => {
          document.documentElement.animate(
            { clipPath: [`circle(0px at ${ox}px ${oy}px)`, `circle(${endR}px at ${ox}px ${oy}px)`] },
            { duration: 680, easing: "cubic-bezier(0.16, 1, 0.3, 1)", pseudoElement: "::view-transition-new(root)" }
          );
        }).catch(() => {});
        if (vt.finished && vt.finished.finally) {
          vt.finished.finally(() => { if (activeThemeVT === vt) activeThemeVT = null; });
        }
        return;
      } catch {}
    }

    // Smooth expanding circle fallback for browsers without View Transitions API
    document.querySelectorAll(".theme-ripple").forEach((n) => n.remove());
    const rip = document.createElement("div");
    rip.className = "theme-ripple";
    rip.style.left = `${ox}px`;
    rip.style.top = `${oy}px`;
    rip.style.width = rip.style.height = `${endR * 2}px`;
    rip.style.background = next === "light" ? "#eff6fc" : "#0a0a0c";
    document.body.appendChild(rip);
    document.documentElement.classList.add("theme-anim");
    clearTimeout(themeAnimTimer);
    themeAnimTimer = setTimeout(() => document.documentElement.classList.remove("theme-anim"), 560);
    requestAnimationFrame(() => { rip.style.transform = "translate(-50%, -50%) scale(1)"; });
    setTimeout(() => { doSwap(); rip.style.opacity = "0"; }, 280);
    setTimeout(() => { rip.remove(); }, 700);
  }
  applyTheme((() => { try { return localStorage.getItem("bd_theme") || "dark"; } catch { return "dark"; } })(), false);

  function syncAppearanceUI() {
    document.querySelectorAll("#bg-mode-seg button").forEach((b) => b.classList.toggle("active", b.dataset.bg === state.bgMode));
    document.querySelectorAll("#density-seg button").forEach((b) => b.classList.toggle("active", b.dataset.density === state.density));
    syncThemeUI();
  }
  function applyAppearance(opts = {}, persistLocal = true) {
    const bgM = ["calm", "normal", "vivid"].includes(opts.bg_intensity || opts.bgMode) ? (opts.bg_intensity || opts.bgMode) : state.bgMode;
    const dens = ["comfortable", "compact"].includes(opts.ui_density || opts.density) ? (opts.ui_density || opts.density) : state.density;
    state.bgMode = bgM; state.density = dens;
    document.documentElement.setAttribute("data-bg", bgM);
    document.documentElement.setAttribute("data-density", dens);
    if (persistLocal) {
      try { localStorage.setItem("bd_bg", bgM); localStorage.setItem("bd_density", dens); } catch {}
    }
    syncAppearanceUI();
  }
  applyAppearance((() => {
    try {
      return {
        bg_intensity: localStorage.getItem("bd_bg") || "normal",
        ui_density: localStorage.getItem("bd_density") || "comfortable",
      };
    } catch { return {}; }
  })(), false);

  function el(tag, cls, txt) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt !== undefined && txt !== null) n.textContent = String(txt);
    return n;
  }
  function fmtBytes(b, d = 1) {
    if (!Number.isFinite(b) || b < 0) return "—";
    if (b === 0) return "0 Б";
    const u = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
    const i = Math.min(u.length - 1, Math.floor(Math.log(b) / Math.log(1024)));
    return `${(b / Math.pow(1024, i)).toFixed(i === 0 ? 0 : d)} ${u[i]}`;
  }
  function fmtRate(b) {
    if (!b || b < 1024) return `${(b || 0).toFixed(0)} B/s`;
    if (b < 1048576) return `${(b / 1024).toFixed(1)} KB/s`;
    return `${(b / 1048576).toFixed(2)} MB/s`;
  }
  function fmtUp(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "—";
    const s = Math.floor(sec), d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (d > 0) return `${d} д ${h} ч`;
    if (h > 0) return `${h} ч ${m} мин`;
    if (m > 0) return `${m} мин`;
    return `${s} с`;
  }
  function fmtT(ts) { return new Date(ts * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" }); }
  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  function toast(msg, err = false) {
    const t = $("toast"); t.textContent = msg;
    t.style.borderColor = err ? css("--err") : css("--border-strong");
    t.classList.remove("hidden");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => t.classList.add("hidden"), 2500);
  }
  async function api(url, opts = {}) {
    const o = { ...opts, headers: { ...(opts.headers || {}) } };
    const m = (o.method || "GET").toUpperCase();
    if (m !== "GET" && m !== "HEAD" && state.csrf) o.headers["X-CSRF-Token"] = state.csrf;
    if (o.json !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.json); delete o.json; }
    const r = await fetch(url, o);
    if (r.status === 401 && url !== "/api/auth/login" && url !== "/api/auth/me") { showLogin(); throw new Error("Сессия истекла"); }
    const d = (r.headers.get("Content-Type") || "").includes("application/json") ? await r.json() : {};
    if (!r.ok) {
      const err = new Error(d.error || `HTTP ${r.status}`);
      err.data = d;
      err.status = r.status;
      throw err;
    }
    return d;
  }

  window.BD = {
    $, el, fmtBytes, fmtRate, fmtUp, toast, api,
    switchTab: (tab) => switchTab(tab),
    openSettingsSub: (sub) => { switchTab("settings"); openSettingsSub(sub); },
    setSidebarActive: (selector) => {
      for (const b of document.querySelectorAll("#side-nav .nav-item")) b.classList.remove("active");
      const hit = document.querySelector(selector);
      if (hit) hit.classList.add("active");
    },
    getInstances: () => [],
    getRole: () => state.role,
    redrawVpsCharts: () => drawCharts(),
    openInstanceById: null,
    onThemeChange: null,
    onServers: null,
    onLeaveServers: null,
    onInstanceSub: null,
    onVpsTabOpen: null,
    openVpsFiles: null,
    openCreateModal: null,
  };

  function showLogin() {
    if (state.sse) { state.sse.close(); state.sse = null; }
    if (window.BD.onLeaveServers) window.BD.onLeaveServers();
    state.csrf = "";
    $("boot-screen").classList.add("hidden");
    $("app-shell").classList.add("hidden");
    $("login-view").classList.remove("hidden");
    $("login-pass").value = "";
  }

  function setVersion(ver) {
    if (!ver) return;
    state.version = String(ver).replace(/^v/, "");
    const sv = $("side-ver");
    if (sv) sv.textContent = `v${state.version}`;
    const cv = $("sys-cur-ver");
    if (cv) cv.textContent = `v${state.version}`;
    const uc = $("upd-cur");
    if (uc) uc.textContent = `v${state.version}`;
  }

  function showApp(user, csrf, meta = {}) {
    state.csrf = csrf;
    state.role = meta.role || "admin";
    state.totpEnabled = Boolean(meta.totp_enabled);
    state.mustChangePw = Boolean(meta.must_change_password);
    $("boot-screen").classList.add("hidden");
    $("login-view").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    $("side-user").textContent = user;
    if ($("side-avatar")) $("side-avatar").textContent = (String(user || "A")[0] || "A").toUpperCase();
    if ($("side-role")) $("side-role").textContent = state.role;
    setVersion(meta.version || "");
    $("set-user").value = user;
    if ($("users-rbac-box")) $("users-rbac-box").classList.toggle("hidden", state.role !== "admin");
    if ($("vps-tab-files-btn")) $("vps-tab-files-btn").classList.toggle("hidden", state.role !== "admin");
    if (state.role !== "admin" && window.BD.switchVpsSub) window.BD.switchVpsSub("telemetry");
    initCharts();
    api("/api/settings/general").then((g) => {
      const pn = g.panel_name || "BotDactyl";
      document.title = pn;
      if ($("side-brand")) $("side-brand").textContent = pn.toUpperCase();
      state.tz = g.timezone || "UTC";
      updateGenClock();
      applyAppearance(g, true);
    }).catch(() => {});
    if (state.mustChangePw) {
      switchTab("settings");
      openSettingsSub("security");
      $("must-change-banner").classList.remove("hidden");
    } else {
      $("must-change-banner").classList.add("hidden");
      switchTab("servers");
      fetchVps();
      startVpsSSE();
    }
  }

  function openSettingsSub(target) {
    for (const x of $("settings-subnav").querySelectorAll(".it-btn")) x.classList.toggle("active", x.dataset.setsub === target);
    for (const k of ["general", "security", "notifications", "backups", "system"]) {
      $(`setsub-${k}`).classList.toggle("hidden", k !== target);
    }
  }

  function switchTab(tab) {
    const prev = state.tab;
    state.tab = tab;
    document.querySelector(".sidebar").classList.remove("open");
    for (const p of ["servers", "vps", "settings"]) {
      const panel = $(`tab-${p}`);
      panel.classList.toggle("hidden", p !== tab);
      panel.classList.toggle("active", p === tab);
    }
    window.BD.setSidebarActive(`#side-nav .nav-item[data-tab="${tab}"]`);
    if (prev === "servers" && tab !== "servers" && window.BD.onLeaveServers) window.BD.onLeaveServers();
    if (tab === "servers" && window.BD.onServers) window.BD.onServers();
    if (tab === "vps") {
      if (window.BD.onVpsTabOpen) window.BD.onVpsTabOpen();
      setTimeout(drawCharts, 30);
    }
    if (tab === "settings") loadSettings();
  }

  async function loadSettings() {
    try {
      const s = await api("/api/settings/summary");
      $("inf-user").textContent = s.username;
      $("inf-sess").textContent = String(s.sessions_active);
      $("inf-dom").textContent = s.domain;
      $("inf-ip").textContent = s.ipv4;
      $("inf-disk").textContent = fmtBytes(s.summary.disk_bytes, 1);
      $("inf-dir").textContent = s.data_dir;
    } catch {}
    try {
      const g = await api("/api/settings/general");
      $("gen-name").value = g.panel_name || "BotDactyl";
      $("gen-lang").value = g.language || "ru";
      $("gen-tz").value = g.timezone || "UTC";
      state.tz = g.timezone || "UTC";
      applyAppearance(g, true);
      updateGenClock();
    } catch {}
    try {
      const sys = await api("/api/settings/system");
      $("sys-repo").textContent = sys.repo || "—";
      setVersion(sys.version || "0.0.0");
      $("sys-host").textContent = sys.hostname || "—";
      $("sys-os").textContent = sys.os || "—";
      $("sys-kernel").textContent = sys.kernel || "—";
      $("sys-arch").textContent = sys.arch || "—";
      $("sys-python").textContent = sys.python_version || "—";
      $("sys-domain").textContent = sys.domain || "—";
      renderUpdateState(sys.last_check || null);
      renderUpdateProgress(sys.update_status || null);
      if (sys.update_status && sys.update_status.state === "running") {
        startUpdatePolling();
      }
    } catch {}
    render2faState();
    loadSecurityLists();
    loadNotifications();
    loadBackups();
    measurePing();
  }

  async function measurePing() {
    const chip = $("sys-latency");
    if (!chip) return;
    const t0 = performance.now();
    try {
      const resp = await fetch("/api/health", { cache: "no-store" });
      if (!resp.ok) {
        chip.textContent = `Пинг: HTTP ${resp.status}`;
        return;
      }
      const ms = Math.max(1, Math.round(performance.now() - t0));
      chip.textContent = `Пинг: ${ms} мс`;
    } catch {
      chip.textContent = "Пинг: ошибка";
    }
  }

  async function loadNotifications() {
    if (state.role !== "admin") return;
    try {
      const c = await api("/api/settings/notifications");
      $("nt-tg-on").checked = Boolean(c.tg_enabled);
      $("nt-tg-chat").value = c.tg_chat_id || "";
      $("nt-tg-tok").value = "";
      $("nt-tg-tok").placeholder = c.tg_has_token ? "Сохранён (оставьте пустым чтобы не менять)" : "123456:ABC...";
      $("nt-dc-on").checked = Boolean(c.discord_enabled);
      $("nt-dc-url").value = "";
      $("nt-dc-url").placeholder = c.discord_has_webhook ? "Сохранён (оставьте пустым чтобы не менять)" : "https://discord.com/api/webhooks/...";
      if ($("nt-tg-dot")) {
        $("nt-tg-dot").className = `s-dot ${c.tg_enabled && c.tg_has_token && c.tg_chat_id ? "ok" : c.tg_enabled ? "warn" : ""}`;
        $("nt-tg-state").textContent = c.tg_enabled ? (c.tg_has_token && c.tg_chat_id ? "Активен" : "Не настроен") : "Выкл";
      }
      if ($("nt-dc-dot")) {
        $("nt-dc-dot").className = `s-dot ${c.discord_enabled && c.discord_has_webhook ? "ok" : c.discord_enabled ? "warn" : ""}`;
        $("nt-dc-state").textContent = c.discord_enabled ? (c.discord_has_webhook ? "Активен" : "Не настроен") : "Выкл";
      }
      $("nt-disk-thr").value = c.low_disk_threshold_pct || 90;
      $("nt-on-crash").checked = Boolean(c.notify_on_crash);
      $("nt-on-disk").checked = Boolean(c.notify_on_low_disk);
      $("nt-on-upd").checked = Boolean(c.notify_on_update);
    } catch {}
  }

  async function loadBackups() {
    if (state.role !== "admin") return;
    try {
      const c = await api("/api/settings/backups");
      $("bk-on").checked = Boolean(c.backup_enabled);
      if ($("bk-dot")) {
        $("bk-dot").className = `s-dot ${c.backup_enabled ? "ok" : ""}`;
        $("bk-state").textContent = c.backup_enabled ? `Авто · каждые ${c.backup_interval_hours || 24} ч` : "Вручную";
      }
      $("bk-interval").value = c.backup_interval_hours || 24;
      $("bk-keep").value = c.backup_retention_count || 7;
      $("s3-on").checked = Boolean(c.s3_enabled);
      $("s3-endpoint").value = c.s3_endpoint || "";
      $("s3-region").value = c.s3_region || "us-east-1";
      $("s3-bucket").value = c.s3_bucket || "";
      $("s3-prefix").value = c.s3_prefix || "botdactyl/";
      $("s3-ak").value = c.s3_access_key || "";
      $("s3-sk").value = "";
      $("s3-sk").placeholder = c.s3_has_secret ? "Сохранён (оставьте пустым)" : "Secret Key";
    } catch {}
    try {
      const r = await api("/api/backups");
      const tb = $("bk-tbody"); tb.textContent = "";
      const list = r.backups || [];
      if (!list.length) {
        const tr = el("tr"), td = el("td", "sub-note", "Копий пока нет."); td.colSpan = 5; tr.appendChild(td); tb.appendChild(tr); return;
      }
      for (const b of list) {
        const tr = el("tr");
        const actTd = el("td", "num");
        const acts = el("span", "inline-actions end");
        const rb = el("button", "outline-btn warn sm", "Восст."); rb.type = "button";
        rb.onclick = async () => {
          if (!confirm("Восстановить базу и файлы ботов из этой копии? Перед восстановлением создастся страховочная копия.")) return;
          try { const res = await api(`/api/backups/${b.id}/restore`, { method: "POST", json: {} }); toast(res.message || "Восстановлено"); loadBackups(); } catch (e) { toast(e.message, true); }
        };
        const del = el("button", "outline-btn danger sm", "✕"); del.type = "button";
        del.onclick = async () => {
          if (!confirm("Удалить резервную копию?")) return;
          try { await api(`/api/backups/${b.id}`, { method: "DELETE" }); loadBackups(); } catch (e) { toast(e.message, true); }
        };
        acts.append(rb, del); actTd.appendChild(acts);
        tr.append(
          el("td", "mono", new Date(b.ts * 1000).toLocaleString("ru-RU")),
          el("td", "mono", b.kind),
          el("td", "mono", fmtBytes(b.size_bytes, 1)),
          el("td", "mono", b.s3_key ? `S3: ${b.status}` : (b.error || b.status)),
          actTd
        );
        tb.appendChild(tr);
      }
    } catch {}
  }

  function render2faState() {
    const on = Boolean(state.totpEnabled);
    $("totp-dot").className = `s-dot ${on ? "ok" : ""}`;
    $("totp-state").textContent = on ? "Включена" : "Выключена";
    $("btn-2fa-setup").classList.toggle("hidden", on);
    $("totp-disable-box").classList.toggle("hidden", !on);
    if (on) $("totp-setup-box").classList.add("hidden");
  }

  async function loadSecurityLists() {
    try {
      const sr = await api("/api/auth/sessions");
      const stb = $("sessions-tbody"); stb.textContent = "";
      for (const s of sr.sessions || []) {
        const tr = el("tr");
        const actTd = el("td", "num");
        if (s.is_current) {
          actTd.appendChild(el("span", "sub-note", "Текущая"));
        } else {
          const btn = el("button", "outline-btn danger sm", "Выйти");
          btn.type = "button";
          btn.onclick = async () => {
            try { await api(`/api/auth/sessions/${s.id}`, { method: "DELETE" }); loadSecurityLists(); } catch (e) { toast(e.message, true); }
          };
          actTd.appendChild(btn);
        }
        tr.append(
          el("td", "mono", s.ip || "—"),
          el("td", "truncate", s.user_agent || "—"),
          el("td", "mono", new Date(s.created_at * 1000).toLocaleString("ru-RU")),
          actTd
        );
        stb.appendChild(tr);
      }
    } catch {}
    try {
      const ar = await api("/api/security/audit");
      const atb = $("audit-tbody"); atb.textContent = "";
      for (const a of (ar.entries || []).slice(0, 40)) {
        const tr = el("tr");
        tr.append(
          el("td", "mono", new Date(a.ts * 1000).toLocaleString("ru-RU")),
          el("td", "mono", a.username || "—"),
          el("td", "mono", a.action || ""),
          el("td", "mono", a.target || "—"),
          el("td", "mono", a.ip || "—")
        );
        atb.appendChild(tr);
      }
    } catch {}
    if (state.role === "admin") {
      try {
        const ur = await api("/api/users");
        const utb = $("users-tbody"); utb.textContent = "";
        for (const u of ur.users || []) {
          const tr = el("tr");
          const actTd = el("td", "num");
          const del = el("button", "outline-btn danger sm", "✕"); del.type = "button";
          del.onclick = async () => {
            if (!confirm(`Удалить пользователя ${u.username}?`)) return;
            try { await api(`/api/users/${u.id}`, { method: "DELETE" }); loadSecurityLists(); } catch (e) { toast(e.message, true); }
          };
          actTd.appendChild(del);
          tr.append(
            el("td", "mono", u.username),
            el("td", "mono", u.role),
            el("td", "mono", (u.allowed_instances || []).join(", ") || (u.role === "admin" ? "все" : "—")),
            actTd
          );
          utb.appendChild(tr);
        }
      } catch {}
    }
    try {
      const trResp = await api("/api/tokens");
      const ttb = $("tokens-tbody"); ttb.textContent = "";
      for (const t of trResp.tokens || []) {
        const tr = el("tr");
        const actTd = el("td", "num");
        const del = el("button", "outline-btn danger sm", "✕"); del.type = "button";
        del.onclick = async () => {
          try { await api(`/api/tokens/${t.id}`, { method: "DELETE" }); loadSecurityLists(); } catch (e) { toast(e.message, true); }
        };
        actTd.appendChild(del);
        tr.append(
          el("td", "", t.name),
          el("td", "mono", `${t.prefix}…`),
          el("td", "mono", (t.scopes || []).join(", ")),
          actTd
        );
        ttb.appendChild(tr);
      }
    } catch {}
  }

  function stripUiEmojis(s) {
    return String(s || "")
      .replace(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2300}-\u{23FF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu, "")
      .replace(/\s{2,}/g, " ")
      .replace(/^ +/, "");
  }

  function renderChangelog(container, text) {
    container.textContent = "";
    const lines = String(text || "").split(/\r?\n/);
    let curUl = null;
    const appendRich = (parent, raw) => {
      const parts = raw.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
      for (const part of parts) {
        if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
          parent.appendChild(el("strong", "", part.slice(2, -2)));
        } else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
          parent.appendChild(el("code", "", part.slice(1, -1)));
        } else if (part) {
          parent.appendChild(document.createTextNode(part));
        }
      }
    };
    for (const raw of lines) {
      const ln = stripUiEmojis(raw.trim());
      if (!ln) { curUl = null; continue; }
      if (/^#{1,4}\s+/.test(ln)) {
        curUl = null;
        container.appendChild(el("h4", "", ln.replace(/^#{1,4}\s+/, "")));
      } else if (/^[-*•]\s+/.test(ln)) {
        if (!curUl) {
          curUl = el("ul", "");
          container.appendChild(curUl);
        }
        const li = el("li", "");
        appendRich(li, ln.replace(/^[-*•]\s+/, ""));
        curUl.appendChild(li);
      } else {
        curUl = null;
        const p = el("div", "");
        appendRich(p, ln);
        container.appendChild(p);
      }
    }
    if (!container.childNodes.length) {
      container.textContent = "Описание релиза не указано.";
    }
  }

  let updPollTimer = null;
  function renderUpdateProgress(st) {
    const wrap = $("upd-progress-wrap");
    const title = $("upd-progress-title");
    const msgEl = $("upd-progress-msg");
    const dotEl = $("upd-progress-dot");
    const logEl = $("upd-log");
    const togBtn = $("upd-log-toggle");
    const helperHint = $("upd-helper-hint");
    if (!st || st.state === "idle") {
      wrap.classList.add("hidden");
      if (helperHint) helperHint.classList.add("hidden");
      return;
    }
    wrap.classList.remove("hidden");
    if (helperHint) helperHint.classList.toggle("hidden", st.state === "running");
    const labels = {
      running: ["Обновление выполняется…", "warn"],
      succeeded: ["Обновление завершено", "ok"],
      rolled_back: ["Выполнен автоматический откат", "warn"],
      failed: ["Ошибка обновления", "err"],
    };
    const [lbl, dotCls] = labels[st.state] || ["Статус обновления", ""];
    title.textContent = lbl;
    if (dotEl) dotEl.className = `s-dot ${dotCls}`;
    if (msgEl) msgEl.textContent = st.version ? `v${st.version}` : (st.message || "");
    logEl.textContent = Array.isArray(st.log) && st.log.length ? st.log.join("\n") : (st.message || "");
    // Keep log collapsed on success, open when running or failed
    if (st.state === "running" || st.state === "failed" || st.state === "rolled_back") {
      logEl.classList.remove("hidden");
      if (togBtn) togBtn.textContent = "Скрыть лог";
    } else if (togBtn && logEl.classList.contains("hidden")) {
      togBtn.textContent = "Показать лог";
    }
    logEl.scrollTop = logEl.scrollHeight;
  }

  function startUpdatePolling() {
    clearInterval(updPollTimer);
    updPollTimer = setInterval(async () => {
      try {
        const st = await api("/api/settings/system/update-status");
        renderUpdateProgress(st);
        if (st.current_version) setVersion(st.current_version);
        if (st.state && st.state !== "running") {
          clearInterval(updPollTimer);
          updPollTimer = null;
          if (st.state === "succeeded") {
            const verLbl = st.version ? ` v${st.version}` : "";
            toast(`Обновлено до${verLbl} — перезагружаю панель…`);
            setTimeout(() => { location.replace(`${location.pathname}?_v=${Date.now()}`); }, 1600);
          }
        }
      } catch {
        // Panel restarts briefly during symlink switch — keep polling
      }
    }, 2000);
  }

  function renderUpdateState(res) {
    const box = $("upd-status-box");
    const notesWrap = $("upd-notes-wrap");
    const notes = $("upd-notes");
    const notesTitle = $("upd-notes-title");
    const installBtn = $("btn-install-update");
    const dot = $("upd-dot");
    installBtn.classList.add("hidden");
    notesWrap.classList.add("hidden");

    if (!res) {
      $("upd-checked").textContent = "Ещё не выполнялась";
      box.classList.add("hidden");
      dot.className = "s-dot";
      return;
    }
    $("upd-checked").textContent = res.checked_at ? new Date(res.checked_at * 1000).toLocaleString("ru-RU") : "—";
    box.classList.remove("hidden");
    if (res.status === "update_available") {
      box.className = "alert alert-ok";
      box.textContent = res.message || `Доступна новая версия v${res.latest_version}`;
      dot.className = "s-dot warn";
      notesTitle.textContent = `ЧТО ИЗМЕНИЛОСЬ В V${res.latest_version}`;
      renderChangelog(notes, res.notes || "Описание релиза не указано.");
      notesWrap.classList.remove("hidden");
      installBtn.classList.remove("hidden");
      installBtn.dataset.version = res.latest_version || "";
    } else if (res.status === "up_to_date") {
      box.className = "alert alert-ok";
      box.textContent = res.message || "Установлена последняя версия";
      dot.className = "s-dot ok";
      if (res.notes) {
        notesTitle.textContent = `ИЗМЕНЕНИЯ В ТЕКУЩЕЙ ВЕРСИИ V${res.latest_version || state.version}`;
        renderChangelog(notes, res.notes);
        notesWrap.classList.remove("hidden");
      }
    } else if (res.status === "no_releases") {
      box.className = "alert";
      box.style.borderColor = css("--border-strong");
      box.style.color = "var(--text-2)";
      box.textContent = res.message || "Опубликованных релизов нет";
      dot.className = "s-dot";
    } else {
      box.className = "alert alert-err";
      box.style.borderColor = "";
      box.style.color = "";
      box.textContent = res.message || "Не удалось проверить обновления";
      dot.className = "s-dot err";
    }
  }

  function renderVps(d) {
    if (!d || !d.host) return;
    state.latest = d;
    $("side-host").textContent = d.host.hostname || "—";
    $("side-uptime").textContent = fmtUp(d.host.uptime_seconds);
    if (!state.paused) {
      $("conn-dot").className = "s-dot ok";
      $("conn-text").textContent = "Онлайн";
    }
    $("vps-updated").textContent = `Обновлено в ${fmtT(d.timestamp)} · аптайм ${fmtUp(d.host.uptime_seconds)}`;

    $("cpu-val").textContent = d.cpu.percent.toFixed(1);
    const cores = Math.max(1, Number(d.host.cpu_cores || 1));
    const la1 = Number(d.cpu.load_avg?.[0] || 0);
    const laPct = Math.round((la1 / cores) * 100);
    $("cpu-meta").textContent = `User ${d.cpu.user.toFixed(1)}% · Sys ${d.cpu.system.toFixed(1)}% · I/O ${d.cpu.iowait.toFixed(1)}%`;
    $("cpu-load-line").textContent = `Load avg (1/5/15 мин): ${d.cpu.load_avg.map((x) => x.toFixed(2)).join(" / ")} · нагрузка очереди ${laPct}% от ${cores} vCPU`;
    renderVpsVerdict(d, cores, la1, laPct);
    const setBar = (id, pct, baseCls) => {
      const b = $(id);
      if (!b) return;
      const clamped = Math.max(0, Math.min(100, pct || 0));
      b.style.width = `${clamped.toFixed(1)}%`;
      b.className = clamped >= 90 ? "err" : clamped >= 75 ? "warn" : baseCls;
    };
    setBar("cpu-bar", d.cpu.percent, "m-a");
    if ($("side-cpu-val")) $("side-cpu-val").textContent = `${Math.round(d.cpu.percent)}%`;
    setBar("side-cpu-bar", d.cpu.percent, "m-a");

    $("ram-val").textContent = d.memory.percent.toFixed(1);
    $("ram-meta").textContent = `${fmtBytes(d.memory.used, 1)} / ${fmtBytes(d.memory.total, 1)}`;
    $("ram-swap").textContent = d.memory.swap_total ? `${fmtBytes(d.memory.swap_used, 0)} / ${fmtBytes(d.memory.swap_total, 0)}` : "выключен";
    setBar("ram-bar", d.memory.percent, "m-b");
    if ($("side-ram-val")) $("side-ram-val").textContent = `${Math.round(d.memory.percent)}%`;
    setBar("side-ram-bar", d.memory.percent, "m-b");

    const dp = d.disk.primary;
    $("disk-val").textContent = dp.percent.toFixed(1);
    $("disk-meta").textContent = `${fmtBytes(dp.used, 1)} / ${fmtBytes(dp.total, 1)} (${dp.device})`;
    $("disk-io").textContent = `R ${fmtRate(d.disk.read_bps)} · W ${fmtRate(d.disk.write_bps)}`;
    setBar("disk-bar", dp.percent, "m-c");

    const n = d.network;
    $("net-if").textContent = n.iface;
    $("net-rx").textContent = `↓ ${fmtRate(n.rx_bps)}`;
    $("net-meta").textContent = `↑ ${fmtRate(n.tx_bps)} · Σ↓ ${fmtBytes(n.rx_bytes_total, 1)}`;
    $("net-err").textContent = `Err/Drop: ${n.rx_errors + n.tx_errors}/${n.rx_dropped + n.tx_dropped}`;
    const netLoadPct = Math.min(100, ((n.rx_bps + n.tx_bps) / (10 * 1024 * 1024)) * 100);
    setBar("net-bar", netLoadPct, "m-d");

    // Disk mounts breakdown
    const mountsWrap = $("vps-mounts");
    if (mountsWrap) {
      const mounts = d.disk.mounts || [];
      $("vps-mount-count").textContent = String(mounts.length);
      mountsWrap.textContent = "";
      for (const mnt of mounts) {
        const card = el("div", "mount-card");
        const top = el("div", "mount-top");
        top.append(el("strong", "mono", mnt.mount), el("span", "mono sub-note", `${mnt.percent.toFixed(1)}%`));
        const bar = el("div", "meter");
        const fill = el("i", mnt.percent >= 90 ? "err" : mnt.percent >= 75 ? "warn" : "m-c");
        fill.style.width = `${Math.max(0, Math.min(100, mnt.percent)).toFixed(1)}%`;
        bar.appendChild(fill);
        const sub = el("div", "sub-note mono", `${fmtBytes(mnt.used, 1)} / ${fmtBytes(mnt.total, 1)} · ${mnt.fstype}`);
        card.append(top, bar, sub);
        mountsWrap.appendChild(card);
      }
    }

    $("vps-failed").textContent = `${d.host.failed_units} сбоев`;
    renderServices();

    $("vps-ip").textContent = d.host.ipv4;
    $("sp-host").textContent = d.host.hostname;
    $("sp-os").textContent = d.host.os;
    $("sp-kern").textContent = d.host.kernel;
    $("sp-cpu").textContent = `${d.host.cpu_model} (${d.host.cpu_cores} vCPU)`;
    $("sp-virt").textContent = `${String(d.host.virtualization || "unknown").toUpperCase()} · ${d.host.cpu_cache || "—"}`;
    $("sp-procs").textContent = `${d.processes.counts.total} (${d.processes.counts.running} акт.)`;
    $("sp-time").textContent = new Date(d.timestamp * 1000).toISOString().replace("T", " ").slice(0, 19);

    renderProcs();
    renderPorts();
    if (state.tab === "vps") drawCharts();
  }

  function renderServices() {
    if (!state.latest) return;
    const sg = $("vps-svcs"); sg.textContent = "";
    const list = (state.latest.services || []).filter((s) => {
      if (state.svcFilter === "active") return s.active_state === "active";
      if (state.svcFilter === "failed") return s.active_state === "failed" || s.active_state === "inactive";
      return true;
    });
    if (!list.length) { sg.appendChild(el("p", "sub-note", "Нет служб по выбранному фильтру.")); return; }
    for (const s of list) {
      const row = el("div", "svc-row");
      const l = el("div"); l.append(el("strong", "mono", s.name), el("small", "", s.role));
      const r = el("span", "svc-state");
      r.append(el("i", `s-dot ${s.active_state === "active" ? "ok" : s.active_state === "failed" ? "err" : ""}`), document.createTextNode(s.active_state));
      row.append(l, r); sg.appendChild(row);
    }
  }

  function renderPorts() {
    if (!state.latest) return;
    const pt = $("vps-ports"); pt.textContent = "";
    const q = state.portQuery.trim().toLowerCase();
    const list = (state.latest.ports || []).filter((p) => {
      if (state.portScope !== "all" && p.scope !== state.portScope) return false;
      if (q && !`${p.proto} ${p.port} ${p.service} ${p.address}`.toLowerCase().includes(q)) return false;
      return true;
    });
    $("vps-pcount").textContent = String(list.length);
    for (const p of list) {
      const tr = el("tr");
      tr.append(el("td", "mono", `${p.proto} ${p.port}`), el("td", "", p.service), el("td", "", p.scope === "public" ? "Публ." : "Лок."), el("td", "mono", p.address));
      pt.appendChild(tr);
    }
  }

  function renderVpsVerdict(d, cores, la1, laPct) {
    const dot = $("vps-verdict-dot");
    const badge = $("vps-verdict-badge");
    const txt = $("vps-verdict-text");
    if (!dot || !badge || !txt) return;
    const cpu = d.cpu.percent || 0;
    const io = d.cpu.iowait || 0;
    const ram = d.memory.percent || 0;
    const ramFree = Math.max(0, (d.memory.total || 0) - (d.memory.used || 0));
    const disk = (d.disk.primary || {}).percent || 0;
    const issues = [];
    let sev = "ok";
    if (cpu >= 85) { sev = "err"; issues.push(`CPU загружен на ${cpu.toFixed(1)}% (почти предел — проверь Топ процессов)`); }
    else if (cpu >= 65) { sev = "warn"; issues.push(`повышенный CPU ${cpu.toFixed(1)}%`); }
    if (la1 > cores) { sev = "err"; issues.push(`очередь Load Avg ${la1.toFixed(2)} превышает ${cores} vCPU`); }
    if (io >= 15) { if (sev === "ok") sev = "warn"; issues.push(`высокий I/O Wait ${io.toFixed(1)}% (диск тормозит задачи)`); }
    if (ram >= 90) { sev = "err"; issues.push(`RAM почти заполнена (${ram.toFixed(1)}%)`); }
    else if (ram >= 78) { if (sev === "ok") sev = "warn"; issues.push(`RAM занята на ${ram.toFixed(1)}%`); }
    if (disk >= 90) { sev = "err"; issues.push(`критично мало места на диске (${disk.toFixed(1)}%)`); }
    else if (disk >= 80) { if (sev === "ok") sev = "warn"; issues.push(`диск заполнен на ${disk.toFixed(1)}%`); }
    dot.className = `s-dot ${sev}`;
    badge.textContent = sev === "err" ? "Перегрузка" : sev === "warn" ? "Внимание" : "Норма";
    if (issues.length) {
      txt.textContent = `${issues.join("; ")}. Свободно RAM: ${fmtBytes(ramFree, 1)}, очередь ${laPct}% от ${cores} vCPU.`;
    } else {
      txt.textContent = `Сервер работает спокойно: CPU ${cpu.toFixed(1)}% (запас ${(100 - cpu).toFixed(0)}%), I/O ожидание ${io.toFixed(1)}%, свободно ${fmtBytes(ramFree, 1)} RAM, Load Avg ${la1.toFixed(2)} на ${cores} vCPU (${laPct}%).`;
    }
  }

  function renderProcs() {
    if (!state.latest) return;
    const tb = $("vps-procs"); tb.textContent = "";
    const q = (state.procQuery || "").trim().toLowerCase();
    const base = state.procSort === "mem" ? state.latest.processes.top_mem : state.latest.processes.top_cpu;
    const list = base.filter((p) => !q || `${p.pid} ${p.name}`.toLowerCase().includes(q));
    if (!list.length) {
      const tr = el("tr"), td = el("td", "sub-note", "Процессы не найдены."); td.colSpan = 4; tr.appendChild(td); tb.appendChild(tr); return;
    }
    for (const p of list) {
      const tr = el("tr");
      tr.append(el("td", "mono", p.pid), el("td", "mono", p.name), el("td", "num mono", `${p.cpu_percent.toFixed(1)}%`), el("td", "num mono", fmtBytes(p.mem_bytes, 1)));
      tb.appendChild(tr);
    }
  }

  function initCharts() {
    const mk = (key, id, fixedMax, series, fmtY) => {
      const c = $(id);
      if (!c || !c.parentElement) return { key, c, fixedMax, series, fmtY, tt: null };
      let tt = c.parentElement.querySelector(".chart-tooltip");
      if (!tt) {
        tt = el("div", "chart-tooltip hidden");
        c.parentElement.appendChild(tt);
      }
      if (!c.dataset.hoverBound) {
        c.dataset.hoverBound = "1";
        c.addEventListener("mousemove", (e) => {
          const pts = state.dbRange ? state.dbHist : state.hist.slice(-state.range);
          if (!pts.length) return;
          const rect = c.getBoundingClientRect();
          const mx = e.clientX - rect.left;
          const pL = 76, pR = 14, pw = rect.width - pL - pR;
          if (pw <= 0 || mx < pL - 8 || mx > pL + pw + 8) {
            state.chartHover[key] = null;
            tt.classList.add("hidden");
            drawCharts();
            return;
          }
          const ratio = Math.max(0, Math.min(1, (mx - pL) / pw));
          const idx = pts.length === 1 ? 0 : Math.round(ratio * (pts.length - 1));
          state.chartHover[key] = idx;
          drawCharts();
        });
        c.addEventListener("mouseleave", () => {
          state.chartHover[key] = null;
          tt.classList.add("hidden");
          drawCharts();
        });
      }
      return { key, c, fixedMax, series, fmtY, tt };
    };
    state.charts = {
      cpu: mk("cpu", "ch-cpu", 100, [{ k: "cpu", label: "CPU", col: "--chart-a" }, { k: "ram", label: "RAM", col: "--chart-b" }], (v) => `${v.toFixed(1)}%`),
      net: mk("net", "ch-net", 0, [{ k: "rx_bps", label: "RX ↓", col: "--chart-a" }, { k: "tx_bps", label: "TX ↑", col: "--chart-c" }], (v) => fmtRate(v)),
      disk: mk("disk", "ch-disk", 0, [{ k: "disk_read_bps", label: "Read", col: "--chart-d" }, { k: "disk_write_bps", label: "Write", col: "--chart-b" }], (v) => fmtRate(v)),
    };
  }

  function drawCharts() {
    const pts = state.dbRange ? state.dbHist : state.hist.slice(-state.range);
    const gridCol = css("--chart-grid") || "rgba(255,255,255,0.075)";
    const monoFont = css("--font-mono") || "ui-monospace, monospace";
    for (const ch of Object.values(state.charts)) {
      const c = ch.c;
      if (!c || !c.parentElement) continue;
      const w = c.parentElement.clientWidth, h = c.parentElement.clientHeight;
      if (!w || !h) continue;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
      const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
      const pL = 76, pR = 14, pT = 12, pB = 22, pw = w - pL - pR, ph = h - pT - pB;
      let maxV = ch.fixedMax || 0;
      if (!maxV) { for (const p of pts) for (const s of ch.series) maxV = Math.max(maxV, p[s.k] || 0); maxV = Math.max(4096, maxV * 1.25); }
      ctx.font = `11px ${monoFont}`; ctx.textAlign = "right"; ctx.textBaseline = "middle";
      for (let i = 0; i <= 4; i++) {
        const y = pT + ph * (1 - i / 4);
        ctx.strokeStyle = gridCol;
        ctx.setLineDash(i === 0 ? [] : [3, 4]);
        ctx.beginPath(); ctx.moveTo(pL, y); ctx.lineTo(pL + pw, y); ctx.stroke();
        ctx.fillStyle = css("--text-3");
        const yLbl = ch.fixedMax ? `${Math.round(maxV * (i / 4))}%` : ch.fmtY(maxV * (i / 4));
        ctx.fillText(yLbl, pL - 8, y);
      }
      ctx.setLineDash([]);
      if (!pts.length) { if (ch.tt) ch.tt.classList.add("hidden"); continue; }
      const xAt = (i) => pts.length === 1 ? pL + pw : pL + (i / (pts.length - 1)) * pw;
      const yAt = (v) => pT + ph * (1 - Math.max(0, Math.min(maxV, v)) / maxV);
      for (const s of ch.series) {
        const col = css(s.col);
        const grad = ctx.createLinearGradient(0, pT, 0, pT + ph);
        grad.addColorStop(0, col + "2d"); grad.addColorStop(1, col + "00");
        ctx.beginPath(); ctx.moveTo(xAt(0), pT + ph);
        pts.forEach((p, i) => ctx.lineTo(xAt(i), yAt(p[s.k] || 0)));
        ctx.lineTo(xAt(pts.length - 1), pT + ph); ctx.closePath(); ctx.fillStyle = grad; ctx.fill();

        ctx.beginPath(); ctx.strokeStyle = col; ctx.lineWidth = 1.9; ctx.lineJoin = "round";
        pts.forEach((p, i) => i === 0 ? ctx.moveTo(xAt(i), yAt(p[s.k] || 0)) : ctx.lineTo(xAt(i), yAt(p[s.k] || 0)));
        ctx.stroke();
      }
      // Subtle X-axis timestamps (first / mid / last)
      ctx.font = `10.5px ${monoFont}`;
      ctx.fillStyle = css("--text-3");
      ctx.textBaseline = "top";
      const fmtX = (ts) => {
        const dt = new Date(ts * 1000);
        if (state.dbRange === "7d") return dt.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) + " " + dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
        return dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
      };
      const idxs = pts.length >= 3 ? [0, Math.floor((pts.length - 1) / 2), pts.length - 1] : [0, pts.length - 1];
      idxs.forEach((idx, pos) => {
        const p = pts[idx];
        if (!p || !p.ts) return;
        ctx.textAlign = pos === 0 ? "left" : (pos === idxs.length - 1 ? "right" : "center");
        ctx.fillText(fmtX(p.ts), xAt(idx), pT + ph + 5);
      });

      // Interactive hover crosshair + dots + floating tooltip
      const hIdx = state.chartHover[ch.key];
      if (ch.tt && hIdx !== null && hIdx !== undefined && pts[hIdx]) {
        const hp = pts[hIdx];
        const hx = xAt(hIdx);
        ctx.strokeStyle = css("--border-strong") || "rgba(255,255,255,0.35)";
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(hx, pT); ctx.lineTo(hx, pT + ph); ctx.stroke();
        ctx.setLineDash([]);
        ch.tt.textContent = "";
        const tsStr = hp.ts ? new Date(hp.ts * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
        ch.tt.appendChild(el("span", "tt-time mono", tsStr));
        for (const s of ch.series) {
          const val = hp[s.k] || 0;
          const hy = yAt(val);
          const col = css(s.col);
          ctx.fillStyle = col;
          ctx.beginPath(); ctx.arc(hx, hy, 4, 0, Math.PI * 2); ctx.fill();
          ctx.strokeStyle = css("--bg"); ctx.lineWidth = 1.5; ctx.stroke();
          const row = el("div", "tt-row mono");
          const dot = el("i", "tt-dot");
          dot.style.background = col;
          row.append(dot, el("span", "", `${s.label}: ${ch.fmtY(val)}`));
          ch.tt.appendChild(row);
        }
        // Plain-Russian explanation note inside hover tooltip
        let note = "";
        if (ch.key === "cpu") {
          const avgCpu = pts.reduce((a, p) => a + (p.cpu || 0), 0) / pts.length;
          const v = hp.cpu || 0;
          const diff = v - avgCpu;
          const lbl = v >= 85 ? "пиковая нагрузка" : v >= 60 ? "повышенная нагрузка" : v >= 30 ? "умеренная работа" : "спокойный режим";
          const cores = state.latest?.host?.cpu_cores;
          const cTxt = cores ? ` · ${cores} vCPU` : "";
          note = `CPU: ${lbl} (${diff >= 0 ? "+" : ""}${diff.toFixed(1)}% к среднему ${avgCpu.toFixed(1)}%${cTxt}). Нажмите «Как читать метрики?» выше для расшифровки User/Sys/I/O.`;
        } else if (ch.key === "net") {
          const tot = (hp.rx_bps || 0) + (hp.tx_bps || 0);
          note = `Сумма: ${fmtRate(tot)} · ${tot > 5 * 1048576 ? "высокий трафик" : tot > 512 * 1024 ? "активный обмен с API/пользователями" : "обычный фоновый трафик"}.`;
        } else if (ch.key === "disk") {
          const tot = (hp.disk_read_bps || 0) + (hp.disk_write_bps || 0);
          note = `Сумма I/O: ${fmtRate(tot)} · ${tot > 10 * 1048576 ? "интенсивное чтение/запись" : tot > 512 * 1024 ? "умеренная работа с файлами/БД" : "диск почти простаивает"}.`;
        }
        if (note) ch.tt.appendChild(el("div", "tt-note", note));
        ch.tt.classList.remove("hidden");
        const flipLeft = hx > w * 0.65;
        ch.tt.style.left = flipLeft ? `${Math.max(8, hx - 12)}px` : `${Math.min(w - 14, hx)}px`;
        ch.tt.style.transform = flipLeft ? "translate(-100%, -50%)" : "translate(12px, -50%)";
        ch.tt.style.top = `${pT + ph * 0.35}px`;
      } else if (ch.tt) {
        ch.tt.classList.add("hidden");
      }
    }
  }

  async function fetchVps() {
    try { const d = await api("/api/vps/metrics"); if (Array.isArray(d.history)) state.hist = d.history.slice(-120); renderVps(d); } catch {}
  }
  function startVpsSSE() {
    if (state.sse) state.sse.close();
    const es = new EventSource("/api/vps/stream"); state.sse = es;
    es.addEventListener("init", (e) => {
      if (state.paused) return;
      const d = JSON.parse(e.data);
      state.hist = (d.history || []).slice(-120);
      renderVps(d);
      $("conn-dot").className = "s-dot ok";
      $("conn-text").textContent = "Онлайн";
    });
    es.addEventListener("update", (e) => {
      if (state.paused) return;
      const d = JSON.parse(e.data);
      if (d.history_point) { state.hist.push(d.history_point); if (state.hist.length > 120) state.hist.shift(); }
      renderVps(d);
    });
    es.onerror = () => {
      if (state.latest) {
        $("conn-dot").className = "s-dot warn";
        $("conn-text").textContent = "Переподкл…";
      } else {
        $("conn-dot").className = "s-dot err";
        $("conn-text").textContent = "Нет связи";
      }
    };
  }

  // Events
  $("login-domain").textContent = location.host;

  $("login-form").onsubmit = async (e) => {
    e.preventDefault(); $("login-error").classList.add("hidden");
    try {
      const r = await api("/api/auth/login", {
        method: "POST",
        json: {
          username: $("login-user").value.trim(),
          password: $("login-pass").value,
          totp_code: $("login-totp").value.trim(),
        },
      });
      $("login-totp-wrap").classList.add("hidden");
      $("login-totp").value = "";
      showApp(r.username, r.csrf_token, r);
    } catch (err) {
      if (err.data && err.data.requires_2fa) {
        $("login-totp-wrap").classList.remove("hidden");
        setTimeout(() => $("login-totp").focus(), 40);
      }
      $("login-error").textContent = err.message;
      $("login-error").classList.remove("hidden");
    }
  };
  $("btn-logout").onclick = async () => { try { await api("/api/auth/logout", { method: "POST", json: {} }); } catch {} showLogin(); };
  $("mobile-menu-btn").onclick = () => document.querySelector(".sidebar").classList.toggle("open");
  const toggleTheme = (e) => applyTheme(state.theme === "light" ? "dark" : "light", true, e);
  if ($("btn-theme")) $("btn-theme").onclick = toggleTheme;
  if ($("mobile-theme-btn")) $("mobile-theme-btn").onclick = toggleTheme;
  if ($("gen-theme-btn")) $("gen-theme-btn").onclick = toggleTheme;
  if ($("bg-mode-seg")) $("bg-mode-seg").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    applyAppearance({ bg_intensity: b.dataset.bg }, true);
  };
  if ($("density-seg")) $("density-seg").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    applyAppearance({ ui_density: b.dataset.density }, true);
  };
  if ($("gen-reset-ui")) $("gen-reset-ui").onclick = () => {
    applyAppearance({ bg_intensity: "normal", ui_density: "comfortable" }, true);
    toast("Внешний вид сброшен к стандарту");
  };
  if ($("btn-sys-ping")) $("btn-sys-ping").onclick = () => measurePing();
  if ($("btn-sys-export-cfg")) $("btn-sys-export-cfg").onclick = () => {
    const cfg = {
      panel_name: $("gen-name")?.value || "BotDactyl",
      language: $("gen-lang")?.value || "ru",
      timezone: state.tz || "UTC",
      theme: state.theme,
      bg_intensity: state.bgMode,
      ui_density: state.density,
    };
    const blob = new Blob([JSON.stringify(cfg, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "botdactyl-settings.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    toast("Настройки экспортированы");
  };
  if ($("vps-guide-toggle")) $("vps-guide-toggle").onclick = () => {
    const g = $("vps-guide");
    const open = g.classList.contains("hidden");
    g.classList.toggle("hidden", !open);
    $("vps-guide-toggle").textContent = open ? "Скрыть пояснения" : "Как читать метрики?";
  };
  const openKeys = () => $("keys-modal") && $("keys-modal").classList.remove("hidden");
  const closeKeys = () => $("keys-modal") && $("keys-modal").classList.add("hidden");
  if ($("btn-keys")) $("btn-keys").onclick = openKeys;
  if ($("keys-close")) $("keys-close").onclick = closeKeys;
  if ($("keys-modal")) $("keys-modal").onclick = (e) => { if (e.target === $("keys-modal")) closeKeys(); };
  if ($("upd-log-toggle")) $("upd-log-toggle").onclick = () => {
    const logEl = $("upd-log");
    const hide = !logEl.classList.contains("hidden");
    logEl.classList.toggle("hidden", hide);
    $("upd-log-toggle").textContent = hide ? "Показать лог" : "Скрыть лог";
  };

  $("side-nav").addEventListener("click", (e) => {
    const b = e.target.closest(".nav-item");
    if (!b) return;
    if (b.dataset.tab) {
      if (b.dataset.tab === "servers" && window.BD.closeInstanceIfOpen) window.BD.closeInstanceIfOpen();
      switchTab(b.dataset.tab);
    }
    else if (b.dataset.sub && window.BD.onInstanceSub) {
      document.querySelector(".sidebar").classList.remove("open");
      window.BD.onInstanceSub(b.dataset.sub);
    }
  });

  $("vps-pause").onclick = () => {
    state.paused = !state.paused;
    $("vps-pause").textContent = state.paused ? "Продолжить" : "Пауза";
    if (state.paused) {
      $("conn-dot").className = "s-dot warn";
      $("conn-text").textContent = "Пауза";
    } else {
      $("conn-dot").className = "s-dot ok";
      $("conn-text").textContent = "Онлайн";
      fetchVps();
    }
  };
  $("vps-refresh").onclick = async () => {
    if (state.dbRange) {
      try { const res = await api(`/api/vps/history?range=${encodeURIComponent(state.dbRange)}`); state.dbHist = res.points || []; } catch {}
    }
    await fetchVps();
    toast("Метрики обновлены");
  };
  $("vps-range").onclick = async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    for (const x of $("vps-range").querySelectorAll("button")) x.classList.toggle("active", x === b);
    if (b.dataset.r) {
      state.dbRange = b.dataset.r;
      try {
        const res = await api(`/api/vps/history?range=${encodeURIComponent(state.dbRange)}`);
        state.dbHist = res.points || [];
      } catch { state.dbHist = []; }
    } else {
      state.dbRange = "";
      state.range = Number(b.dataset.n);
    }
    drawCharts();
  };
  $("proc-sort").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.procSort = b.dataset.s; for (const x of $("proc-sort").querySelectorAll("button")) x.classList.toggle("active", x === b); renderProcs(); };
  if ($("proc-search")) $("proc-search").oninput = (e) => { state.procQuery = e.target.value; renderProcs(); };
  $("svc-filter").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.svcFilter = b.dataset.s; for (const x of $("svc-filter").querySelectorAll("button")) x.classList.toggle("active", x === b); renderServices(); };
  $("port-scope").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.portScope = b.dataset.sc; for (const x of $("port-scope").querySelectorAll("button")) x.classList.toggle("active", x === b); renderPorts(); };
  $("port-search").oninput = (e) => { state.portQuery = e.target.value; renderPorts(); };
  $("side-ver").onclick = () => { switchTab("settings"); openSettingsSub("system"); };
  const copyTxt = async (txt) => {
    if (!txt || txt === "—") return;
    try { await navigator.clipboard.writeText(txt); toast(`Скопировано: ${txt}`); } catch { toast("Не удалось скопировать", true); }
  };
  $("vps-ip").onclick = () => copyTxt($("vps-ip").textContent);
  $("sp-host").onclick = () => copyTxt($("sp-host").textContent);
  $("vps-export").onclick = () => {
    if (!state.latest) { toast("Нет данных для экспорта", true); return; }
    const blob = new Blob([JSON.stringify(state.latest, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `botdactyl-vps-${(state.latest.host?.hostname || "server").replace(/[^A-Za-z0-9._-]/g, "_")}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    toast("Снимок VPS сохранён");
  };

  // Command Palette (Ctrl+K / Cmd+K)
  let cmdkIdx = 0;
  let cmdkItems = [];
  function buildCmdkItems() {
    const items = [
      { label: "Серверы и контейнеры", meta: "Раздел", run: () => switchTab("servers") },
      { label: "Состояние VPS", meta: "Телеметрия", run: () => switchTab("vps") },
      ...(state.role === "admin" ? [{ label: "Файловый менеджер VPS", meta: "/", run: () => window.BD.openVpsFiles ? window.BD.openVpsFiles("/") : switchTab("vps") }] : []),
      { label: "Настройки → Общие", meta: "Настройки", run: () => { switchTab("settings"); openSettingsSub("general"); } },
      { label: "Настройки → Безопасность", meta: "2FA / RBAC / API", run: () => { switchTab("settings"); openSettingsSub("security"); } },
      { label: "Настройки → Уведомления", meta: "Telegram / Discord", run: () => { switchTab("settings"); openSettingsSub("notifications"); } },
      { label: "Настройки → Бэкапы", meta: "Локально / S3", run: () => { switchTab("settings"); openSettingsSub("backups"); } },
      { label: "Настройки → Система и обновления", meta: `v${state.version || "—"}`, run: () => { switchTab("settings"); openSettingsSub("system"); } },
      { label: "Создать новый сервер / бот", meta: "Действие", run: () => window.BD.openCreateModal && window.BD.openCreateModal() },
      { label: "Проверить обновления из GitHub", meta: "Система", run: () => { switchTab("settings"); openSettingsSub("system"); $("btn-check-updates").click(); } },
      { label: "Переключить тему (Тёмная Ч/Б ↔ Светлая бело-голубая)", meta: "Alt+T", run: () => applyTheme(state.theme === "light" ? "dark" : "light", true) },
      { label: "Проверить пинг до панели", meta: "ms", run: () => { switchTab("settings"); openSettingsSub("system"); measurePing(); } },
      { label: "Горячие клавиши", meta: "?", run: () => openKeys() },
      { label: "Скачать диагностику VPS (без секретов)", meta: "JSON", run: () => { const a = document.createElement("a"); a.href = "/api/settings/system/diagnostics"; a.download = ""; a.click(); } },
      { label: "Обновить метрики VPS", meta: "VPS", run: () => { switchTab("vps"); $("vps-refresh").click(); } },
    ];
    for (const bot of (window.BD.getInstances ? window.BD.getInstances() : [])) {
      items.push({ label: `Бот: ${bot.name}`, meta: `${bot.status} · ${bot.id}`, run: () => { switchTab("servers"); window.BD.openInstanceById && window.BD.openInstanceById(bot.id, "console"); } });
      items.push({ label: `Файлы: ${bot.name}`, meta: `/app · ${bot.id}`, run: () => { switchTab("servers"); window.BD.openInstanceById && window.BD.openInstanceById(bot.id, "files"); } });
    }
    return items;
  }
  function renderCmdk() {
    const q = ($("cmdk-input").value || "").trim().toLowerCase();
    cmdkItems = buildCmdkItems().filter((x) => !q || `${x.label} ${x.meta}`.toLowerCase().includes(q));
    if (cmdkIdx >= cmdkItems.length) cmdkIdx = 0;
    const list = $("cmdk-list"); list.textContent = "";
    if (!cmdkItems.length) { list.appendChild(el("p", "sub-note", "Ничего не найдено.")); return; }
    cmdkItems.forEach((it, idx) => {
      const b = el("button", `cmdk-item${idx === cmdkIdx ? " active" : ""}`);
      b.type = "button";
      b.append(el("span", "", it.label), el("small", "mono", it.meta));
      b.onclick = () => { closeCmdk(); it.run(); };
      list.appendChild(b);
    });
  }
  const openCmdk = () => { if (!state.csrf) return; $("cmdk-modal").classList.remove("hidden"); $("cmdk-input").value = ""; cmdkIdx = 0; renderCmdk(); setTimeout(() => $("cmdk-input").focus(), 20); };
  const closeCmdk = () => $("cmdk-modal").classList.add("hidden");
  $("btn-cmdk").onclick = openCmdk;
  $("cmdk-close").onclick = closeCmdk;
  $("cmdk-modal").onclick = (e) => { if (e.target === $("cmdk-modal")) closeCmdk(); };
  $("cmdk-input").oninput = () => { cmdkIdx = 0; renderCmdk(); };
  $("cmdk-input").onkeydown = (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); cmdkIdx = Math.min(cmdkItems.length - 1, cmdkIdx + 1); renderCmdk(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); cmdkIdx = Math.max(0, cmdkIdx - 1); renderCmdk(); }
    else if (e.key === "Enter" && cmdkItems[cmdkIdx]) { e.preventDefault(); const fn = cmdkItems[cmdkIdx].run; closeCmdk(); fn(); }
    else if (e.key === "Escape") closeCmdk();
  };
  document.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName || "").toUpperCase();
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("cmdk-modal").classList.contains("hidden") ? openCmdk() : closeCmdk(); }
    else if (e.altKey && e.key.toLowerCase() === "t") { e.preventDefault(); applyTheme(state.theme === "light" ? "dark" : "light", true); }
    else if (e.altKey && e.key === "1") { e.preventDefault(); switchTab("servers"); }
    else if (e.altKey && e.key === "2") { e.preventDefault(); switchTab("vps"); }
    else if (e.altKey && e.key === "3") { e.preventDefault(); switchTab("settings"); }
    else if (!typing && e.key === "?" && state.csrf) { e.preventDefault(); openKeys(); }
    else if (e.key === "Escape") {
      if (!$("cmdk-modal").classList.contains("hidden")) closeCmdk();
      if ($("keys-modal") && !$("keys-modal").classList.contains("hidden")) closeKeys();
    }
  });
  $("pw-form").onsubmit = async (e) => {
    e.preventDefault(); const m = $("pw-msg"); m.classList.add("hidden");
    if ($("set-pw").value && $("set-pw").value !== $("set-pw2").value) { m.className = "alert alert-err"; m.textContent = "Пароли не совпадают"; m.classList.remove("hidden"); return; }
    try {
      const r = await api("/api/auth/password", { method: "POST", json: { current_password: $("set-cur").value, new_username: $("set-user").value.trim(), new_password: $("set-pw").value } });
      m.className = "alert alert-ok"; m.textContent = r.message; m.classList.remove("hidden");
      $("set-cur").value = $("set-pw").value = $("set-pw2").value = "";
      if (state.mustChangePw && r.must_change_password === false) {
        state.mustChangePw = false;
        $("must-change-banner").classList.add("hidden");
        fetchVps();
        startVpsSSE();
      }
      loadSettings();
    } catch (err) { m.className = "alert alert-err"; m.textContent = err.message; m.classList.remove("hidden"); }
  };

  $("btn-2fa-setup").onclick = async () => {
    try {
      const r = await api("/api/security/2fa/setup", { method: "POST", json: {} });
      $("totp-secret").value = r.secret;
      $("totp-uri").value = r.otpauth_uri;
      $("totp-setup-box").classList.remove("hidden");
      $("totp-backup-box").classList.add("hidden");
    } catch (e) { toast(e.message, true); }
  };
  $("btn-2fa-enable").onclick = async () => {
    const m = $("totp-msg"); m.classList.add("hidden");
    try {
      const r = await api("/api/security/2fa/enable", { method: "POST", json: { code: $("totp-code").value.trim() } });
      state.totpEnabled = true;
      render2faState();
      $("totp-backup-codes").textContent = (r.backup_codes || []).join("\n");
      $("totp-backup-box").classList.remove("hidden");
      $("totp-code").value = "";
      m.className = "alert alert-ok"; m.textContent = r.message; m.classList.remove("hidden");
    } catch (e) { m.className = "alert alert-err"; m.textContent = e.message; m.classList.remove("hidden"); }
  };
  $("btn-2fa-disable").onclick = async () => {
    const m = $("totp-msg"); m.classList.add("hidden");
    try {
      const r = await api("/api/security/2fa/disable", { method: "POST", json: { current_password: $("totp-dis-pw").value, code: $("totp-dis-code").value.trim() } });
      state.totpEnabled = false;
      render2faState();
      $("totp-dis-pw").value = $("totp-dis-code").value = "";
      m.className = "alert alert-ok"; m.textContent = r.message; m.classList.remove("hidden");
    } catch (e) { m.className = "alert alert-err"; m.textContent = e.message; m.classList.remove("hidden"); }
  };
  $("btn-revoke-others").onclick = async () => {
    try {
      const r = await api("/api/auth/sessions/revoke-others", { method: "POST", json: {} });
      toast(`Завершено сессий: ${r.revoked}`);
      loadSecurityLists();
    } catch (e) { toast(e.message, true); }
  };
  $("btn-usr-create").onclick = async () => {
    try {
      const bots = $("usr-bots").value.split(",").map((x) => x.trim()).filter(Boolean);
      await api("/api/users", { method: "POST", json: { username: $("usr-name").value.trim(), password: $("usr-pw").value, role: $("usr-role").value, allowed_instances: bots } });
      $("usr-name").value = $("usr-pw").value = $("usr-bots").value = "";
      toast("Пользователь создан"); loadSecurityLists();
    } catch (e) { toast(e.message, true); }
  };
  $("btn-tok-create").onclick = async () => {
    try {
      const scopes = Array.from($("tok-scopes").querySelectorAll("input:checked")).map((el) => el.value);
      const r = await api("/api/tokens", { method: "POST", json: { name: $("tok-name").value.trim(), scopes, ttl_days: Number($("tok-days").value || 0) } });
      const box = $("tok-created-box");
      box.textContent = `Токен (сохраните сейчас): ${r.token}`;
      box.classList.remove("hidden");
      $("tok-name").value = "";
      loadSecurityLists();
    } catch (e) { toast(e.message, true); }
  };
  $("btn-nt-save").onclick = async () => {
    const m = $("nt-msg"); m.classList.add("hidden");
    try {
      const tok = $("nt-tg-tok").value.trim();
      const wh = $("nt-dc-url").value.trim();
      await api("/api/settings/notifications", {
        method: "PUT",
        json: {
          tg_enabled: $("nt-tg-on").checked,
          tg_chat_id: $("nt-tg-chat").value.trim(),
          tg_bot_token: tok,
          keep_tg_token: !tok,
          discord_enabled: $("nt-dc-on").checked,
          discord_webhook: wh,
          keep_discord_webhook: !wh,
          low_disk_threshold_pct: Number($("nt-disk-thr").value || 90),
          notify_on_crash: $("nt-on-crash").checked,
          notify_on_low_disk: $("nt-on-disk").checked,
          notify_on_update: $("nt-on-upd").checked,
        },
      });
      m.className = "alert alert-ok"; m.textContent = "Уведомления сохранены"; m.classList.remove("hidden");
      loadNotifications();
    } catch (e) { m.className = "alert alert-err"; m.textContent = e.message; m.classList.remove("hidden"); }
  };
  $("btn-nt-test").onclick = async () => {
    const m = $("nt-msg"); m.classList.add("hidden");
    const btn = $("btn-nt-test"); btn.disabled = true;
    try {
      const r = await api("/api/settings/notifications/test", {
        method: "POST",
        json: {
          tg_enabled: $("nt-tg-on").checked,
          tg_bot_token: $("nt-tg-tok").value.trim(),
          tg_chat_id: $("nt-tg-chat").value.trim(),
          discord_enabled: $("nt-dc-on").checked,
          discord_webhook: $("nt-dc-url").value.trim(),
        },
      });
      const res = r.results || {};
      const lines = Object.entries(res).map(([ch, info]) => {
        const label = ch === "telegram" ? "Telegram" : ch === "discord" ? "Discord" : "Каналы";
        return `${label}: ${info.ok ? "✓ доставлено" : "✗ ошибка"} (${info.message || "—"})`;
      });
      const allOk = Object.values(res).length > 0 && Object.values(res).every((x) => x.ok);
      m.className = `alert ${allOk ? "alert-ok" : "alert-err"}`;
      m.textContent = lines.join(" · ") || "Нет активных каналов";
      m.classList.remove("hidden");
    } catch (e) { m.className = "alert alert-err"; m.textContent = e.message; m.classList.remove("hidden"); }
    finally { btn.disabled = false; }
  };
  $("btn-bk-save").onclick = async () => {
    const m = $("bk-msg"); m.classList.add("hidden");
    try {
      const sk = $("s3-sk").value.trim();
      await api("/api/settings/backups", {
        method: "PUT",
        json: {
          backup_enabled: $("bk-on").checked,
          backup_interval_hours: Number($("bk-interval").value || 24),
          backup_retention_count: Number($("bk-keep").value || 7),
          s3_enabled: $("s3-on").checked,
          s3_endpoint: $("s3-endpoint").value.trim(),
          s3_region: $("s3-region").value.trim() || "us-east-1",
          s3_bucket: $("s3-bucket").value.trim(),
          s3_prefix: $("s3-prefix").value.trim() || "botdactyl/",
          s3_access_key: $("s3-ak").value.trim(),
          s3_secret_key: sk,
          keep_s3_secret: !sk,
        },
      });
      m.className = "alert alert-ok"; m.textContent = "Параметры бэкапов сохранены"; m.classList.remove("hidden");
      loadBackups();
    } catch (e) { m.className = "alert alert-err"; m.textContent = e.message; m.classList.remove("hidden"); }
  };
  $("btn-bk-now").onclick = async () => {
    const btn = $("btn-bk-now"); btn.disabled = true;
    try { await api("/api/backups", { method: "POST", json: {} }); toast("Бэкап создан"); loadBackups(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
  };

  $("settings-subnav").addEventListener("click", (e) => {
    const b = e.target.closest(".it-btn");
    if (!b) return;
    openSettingsSub(b.dataset.setsub);
  });

  $("general-form").onsubmit = async (e) => {
    e.preventDefault();
    const m = $("gen-msg"); m.classList.add("hidden");
    try {
      const r = await api("/api/settings/general", {
        method: "PUT",
        json: {
          panel_name: $("gen-name").value.trim(),
          language: $("gen-lang").value,
          timezone: $("gen-tz").value,
          accent: state.theme === "light" ? "ice" : "mono",
          bg_intensity: state.bgMode,
          ui_density: state.density,
        },
      });
      document.title = r.panel_name || "BotDactyl";
      if ($("side-brand")) $("side-brand").textContent = (r.panel_name || "BotDactyl").toUpperCase();
      state.tz = r.timezone || "UTC";
      applyAppearance(r, true);
      updateGenClock();
      m.className = "alert alert-ok";
      m.textContent = "Общие настройки сохранены";
      m.classList.remove("hidden");
    } catch (err) {
      m.className = "alert alert-err";
      m.textContent = err.message;
      m.classList.remove("hidden");
    }
  };

  $("btn-check-updates").onclick = async () => {
    const btn = $("btn-check-updates");
    btn.disabled = true;
    const prevText = btn.textContent;
    btn.textContent = "Проверяю…";
    try {
      const res = await api("/api/settings/system/check-updates", { method: "POST", json: {} });
      renderUpdateState(res);
    } catch (err) {
      renderUpdateState({ status: "error", message: err.message, checked_at: Date.now() / 1000 });
    } finally {
      btn.disabled = false;
      btn.textContent = prevText;
    }
  };

  $("btn-install-update").onclick = async () => {
    const v = $("btn-install-update").dataset.version || "";
    if (!confirm(`Установить обновление v${v}? Будет создана резервная копия базы и произведён перезапуск панели.`)) return;
    const btn = $("btn-install-update");
    btn.disabled = true;
    try {
      const res = await api("/api/settings/system/install-update", { method: "POST", json: {} });
      renderUpdateProgress({ state: res.state, message: res.message, log: [res.message] });
      startUpdatePolling();
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  };
  window.addEventListener("resize", () => { if (state.tab === "vps") drawCharts(); });

  api("/api/auth/me").then((r) => r.authenticated ? showApp(r.username, r.csrf_token, r) : showLogin()).catch(() => showLogin());
})();
