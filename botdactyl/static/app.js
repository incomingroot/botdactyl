(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const state = { csrf: "", tab: "servers", hist: [], range: 120, procSort: "cpu", paused: false, sse: null, latest: null, toastTimer: null, charts: {} };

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
    t.style.borderColor = err ? css("--err") : "rgba(255,255,255,0.22)";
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
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    return d;
  }

  // Smooth custom cursor with rAF lerp damping (desktop fine pointer only)
  function initCustomCursor() {
    const fine = window.matchMedia && window.matchMedia("(pointer: fine)").matches;
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!fine || reduced) return;
    const dot = $("cur-dot"), ring = $("cur-ring");
    if (!dot || !ring) return;
    document.body.classList.add("has-cursor");

    let tx = -100, ty = -100, rx = -100, ry = -100;
    let started = false;

    const interactSel = "a, button, label, select, summary, .srv-row, .nav-item, .pill-cta, .outline-btn, .pwr-btn";
    const textSel = "input[type=text], input[type=password], input[type=url], input[type=search], textarea";

    window.addEventListener("mousemove", (e) => {
      tx = e.clientX; ty = e.clientY;
      if (!started) { rx = tx; ry = ty; started = true; }
      dot.classList.add("visible");
      ring.classList.add("visible");
      dot.style.transform = `translate3d(${tx}px, ${ty}px, 0)`;

      const tgt = e.target;
      const isText = tgt && tgt.closest && tgt.closest(textSel);
      const isInt = tgt && tgt.closest && tgt.closest(interactSel);
      dot.classList.toggle("text", Boolean(isText));
      ring.classList.toggle("text", Boolean(isText));
      dot.classList.toggle("hover", !isText && Boolean(isInt));
      ring.classList.toggle("hover", !isText && Boolean(isInt));
    }, { passive: true });

    window.addEventListener("mousedown", () => ring.classList.add("down"));
    window.addEventListener("mouseup", () => ring.classList.remove("down"));
    document.addEventListener("mouseleave", () => { dot.classList.remove("visible"); ring.classList.remove("visible"); });

    function tick() {
      rx += (tx - rx) * 0.16;
      ry += (ty - ry) * 0.16;
      ring.style.transform = `translate3d(${rx.toFixed(1)}px, ${ry.toFixed(1)}px, 0)`;
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }

  window.BD = {
    $, el, fmtBytes, fmtRate, fmtUp, toast, api,
    switchTab: (tab) => switchTab(tab),
    setSidebarActive: (selector) => {
      for (const b of document.querySelectorAll("#side-nav .nav-item")) b.classList.remove("active");
      const hit = document.querySelector(selector);
      if (hit) hit.classList.add("active");
    },
    onServers: null,
    onLeaveServers: null,
    onInstanceSub: null,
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

  function showApp(user, csrf) {
    state.csrf = csrf;
    $("boot-screen").classList.add("hidden");
    $("login-view").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    $("side-user").textContent = user;
    $("set-user").value = user;
    initCharts();
    switchTab("servers");
    fetchVps();
    startVpsSSE();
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
    if (tab === "vps") setTimeout(drawCharts, 30);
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
    $("cpu-meta").textContent = `User ${d.cpu.user.toFixed(1)}% · Sys ${d.cpu.system.toFixed(1)}% · I/O ${d.cpu.iowait.toFixed(1)}%`;
    $("cpu-load-line").textContent = `Load avg (1 / 5 / 15 мин): ${d.cpu.load_avg.map((x) => x.toFixed(2)).join(" / ")}`;

    $("ram-val").textContent = d.memory.percent.toFixed(1);
    $("ram-meta").textContent = `${fmtBytes(d.memory.used, 1)} / ${fmtBytes(d.memory.total, 1)}`;
    $("ram-swap").textContent = d.memory.swap_total ? `${fmtBytes(d.memory.swap_used, 0)} / ${fmtBytes(d.memory.swap_total, 0)}` : "выключен";

    const dp = d.disk.primary;
    $("disk-val").textContent = dp.percent.toFixed(1);
    $("disk-meta").textContent = `${fmtBytes(dp.used, 1)} / ${fmtBytes(dp.total, 1)} (${dp.device})`;
    $("disk-io").textContent = `R ${fmtRate(d.disk.read_bps)} · W ${fmtRate(d.disk.write_bps)}`;

    const n = d.network;
    $("net-if").textContent = n.iface;
    $("net-rx").textContent = `↓ ${fmtRate(n.rx_bps)}`;
    $("net-meta").textContent = `↑ ${fmtRate(n.tx_bps)} · Σ↓ ${fmtBytes(n.rx_bytes_total, 1)}`;
    $("net-err").textContent = `Err/Drop: ${n.rx_errors + n.tx_errors}/${n.rx_dropped + n.tx_dropped}`;

    $("vps-failed").textContent = `${d.host.failed_units} сбоев`;
    const sg = $("vps-svcs"); sg.textContent = "";
    for (const s of d.services || []) {
      const row = el("div", "svc-row");
      const l = el("div"); l.append(el("strong", "mono", s.name), el("small", "", s.role));
      const r = el("span", "svc-state");
      r.append(el("i", `s-dot ${s.active_state === "active" ? "ok" : s.active_state === "failed" ? "err" : ""}`), document.createTextNode(s.active_state));
      row.append(l, r); sg.appendChild(row);
    }

    $("vps-ip").textContent = d.host.ipv4;
    $("sp-host").textContent = d.host.hostname;
    $("sp-os").textContent = d.host.os;
    $("sp-kern").textContent = d.host.kernel;
    $("sp-cpu").textContent = `${d.host.cpu_model} (${d.host.cpu_cores} vCPU)`;
    $("sp-virt").textContent = `${d.host.virtualization.toUpperCase()} · ${d.host.cpu_cache}`;
    $("sp-procs").textContent = `${d.processes.counts.total} (${d.processes.counts.running} акт.)`;
    $("sp-time").textContent = new Date(d.timestamp * 1000).toISOString().replace("T", " ").slice(0, 19);

    renderProcs();
    const pt = $("vps-ports"); pt.textContent = "";
    $("vps-pcount").textContent = String((d.ports || []).length);
    for (const p of d.ports || []) {
      const tr = el("tr");
      tr.append(el("td", "mono", `${p.proto} ${p.port}`), el("td", "", p.service), el("td", "", p.scope === "public" ? "Публичный" : "Локальный"), el("td", "mono", p.address));
      pt.appendChild(tr);
    }
    if (state.tab === "vps") drawCharts();
  }

  function renderProcs() {
    if (!state.latest) return;
    const tb = $("vps-procs"); tb.textContent = "";
    const list = state.procSort === "mem" ? state.latest.processes.top_mem : state.latest.processes.top_cpu;
    for (const p of list) {
      const tr = el("tr");
      tr.append(el("td", "mono", p.pid), el("td", "mono", p.name), el("td", "num mono", `${p.cpu_percent.toFixed(1)}%`), el("td", "num mono", fmtBytes(p.mem_bytes, 1)));
      tb.appendChild(tr);
    }
  }

  function initCharts() {
    const mk = (id, fixedMax, series, fmtY) => ({ c: $(id), fixedMax, series, fmtY });
    state.charts = {
      cpu: mk("ch-cpu", 100, [{ k: "cpu", col: "--chart-a" }, { k: "ram", col: "--chart-b" }], (v) => `${Math.round(v)}%`),
      net: mk("ch-net", 0, [{ k: "rx_bps", col: "--chart-a" }, { k: "tx_bps", col: "--chart-c" }], (v) => fmtRate(v)),
      disk: mk("ch-disk", 0, [{ k: "disk_read_bps", col: "--chart-d" }, { k: "disk_write_bps", col: "--chart-b" }], (v) => fmtRate(v)),
    };
  }

  function drawCharts() {
    const pts = state.hist.slice(-state.range);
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
      ctx.font = "11px ui-monospace, monospace"; ctx.textAlign = "right"; ctx.textBaseline = "middle";
      for (let i = 0; i <= 4; i++) {
        const y = pT + ph * (1 - i / 4);
        ctx.strokeStyle = "rgba(255,255,255,0.065)";
        ctx.setLineDash(i === 0 ? [] : [3, 4]);
        ctx.beginPath(); ctx.moveTo(pL, y); ctx.lineTo(pL + pw, y); ctx.stroke();
        ctx.fillStyle = css("--text-3"); ctx.fillText(ch.fmtY(maxV * (i / 4)), pL - 8, y);
      }
      ctx.setLineDash([]);
      if (!pts.length) continue;
      const xAt = (i) => pts.length === 1 ? pL + pw : pL + (i / (pts.length - 1)) * pw;
      const yAt = (v) => pT + ph * (1 - Math.max(0, Math.min(maxV, v)) / maxV);
      for (const s of ch.series) {
        const col = css(s.col);
        const grad = ctx.createLinearGradient(0, pT, 0, pT + ph);
        grad.addColorStop(0, col + "2a"); grad.addColorStop(1, col + "00");
        ctx.beginPath(); ctx.moveTo(xAt(0), pT + ph);
        pts.forEach((p, i) => ctx.lineTo(xAt(i), yAt(p[s.k] || 0)));
        ctx.lineTo(xAt(pts.length - 1), pT + ph); ctx.closePath(); ctx.fillStyle = grad; ctx.fill();

        ctx.beginPath(); ctx.strokeStyle = col; ctx.lineWidth = 1.8; ctx.lineJoin = "round";
        pts.forEach((p, i) => i === 0 ? ctx.moveTo(xAt(i), yAt(p[s.k] || 0)) : ctx.lineTo(xAt(i), yAt(p[s.k] || 0)));
        ctx.stroke();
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
  initCustomCursor();
  $("login-domain").textContent = location.host;

  $("login-form").onsubmit = async (e) => {
    e.preventDefault(); $("login-error").classList.add("hidden");
    try {
      const r = await api("/api/auth/login", { method: "POST", json: { username: $("login-user").value.trim(), password: $("login-pass").value } });
      showApp(r.username, r.csrf_token);
    } catch (err) { $("login-error").textContent = err.message; $("login-error").classList.remove("hidden"); }
  };
  $("btn-logout").onclick = async () => { try { await api("/api/auth/logout", { method: "POST", json: {} }); } catch {} showLogin(); };
  $("mobile-menu-btn").onclick = () => document.querySelector(".sidebar").classList.toggle("open");
  $("side-create-btn").onclick = () => { document.querySelector(".sidebar").classList.remove("open"); if (window.BD.openCreateModal) window.BD.openCreateModal(); };

  $("side-nav").addEventListener("click", (e) => {
    const b = e.target.closest(".nav-item");
    if (!b) return;
    if (b.dataset.tab) switchTab(b.dataset.tab);
    else if (b.dataset.sub && window.BD.onInstanceSub) {
      document.querySelector(".sidebar").classList.remove("open");
      window.BD.onInstanceSub(b.dataset.sub);
    }
  });

  $("vps-pause").onclick = () => { state.paused = !state.paused; $("vps-pause").textContent = state.paused ? "Продолжить" : "Пауза"; };
  $("vps-refresh").onclick = () => { fetchVps(); toast("Метрики обновлены"); };
  $("vps-range").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.range = Number(b.dataset.n); for (const x of $("vps-range").querySelectorAll("button")) x.classList.toggle("active", x === b); drawCharts(); };
  $("proc-sort").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.procSort = b.dataset.s; for (const x of $("proc-sort").querySelectorAll("button")) x.classList.toggle("active", x === b); renderProcs(); };
  $("pw-form").onsubmit = async (e) => {
    e.preventDefault(); const m = $("pw-msg"); m.classList.add("hidden");
    if ($("set-pw").value && $("set-pw").value !== $("set-pw2").value) { m.className = "alert alert-err"; m.textContent = "Пароли не совпадают"; m.classList.remove("hidden"); return; }
    try {
      const r = await api("/api/auth/password", { method: "POST", json: { current_password: $("set-cur").value, new_username: $("set-user").value.trim(), new_password: $("set-pw").value } });
      m.className = "alert alert-ok"; m.textContent = r.message; m.classList.remove("hidden");
      $("set-cur").value = $("set-pw").value = $("set-pw2").value = ""; loadSettings();
    } catch (err) { m.className = "alert alert-err"; m.textContent = err.message; m.classList.remove("hidden"); }
  };
  window.addEventListener("resize", () => { if (state.tab === "vps") drawCharts(); });

  api("/api/auth/me").then((r) => r.authenticated ? showApp(r.username, r.csrf_token) : showLogin()).catch(() => showLogin());
})();
