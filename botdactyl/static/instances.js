(() => {
  "use strict";
  const B = window.BD;
  const $ = B.$;
  const el = B.el;

  const S = { list: [], id: null, cur: null, sub: "console", poll: null, logSSE: null, lines: [], filter: "", level: "ALL", cwd: "", editPath: null, env: [], pythons: ["/usr/bin/python3"], templates: [], instRange: "24h", reqSeq: 0 };

  const editor = new window.BDCodeEditor({
    textarea: $("ed-area"),
    highlight: $("ed-highlight"),
    gutter: $("ed-gutter"),
    activeLine: $("ed-active-line"),
    langBadge: $("ed-lang"),
    cursorInfo: $("ed-cursor"),
    sizeInfo: $("ed-size"),
    dirtyDot: $("ed-dirty"),
    onSave: () => saveFile(),
  });

  function confirmDiscardEditor() {
    if (!S.editPath || !editor.dirty) return true;
    return confirm("Есть несохранённые изменения в файле. Покинуть редактор?");
  }

  async function loadInstHistory() {
    const reqId = S.id;
    if (!reqId) return;
    const c = $("ch-inst");
    if (!c || !c.parentElement) return;
    let pts = [];
    try {
      const r = await B.api(`/api/instances/${reqId}/history?range=${encodeURIComponent(S.instRange)}`);
      if (S.id !== reqId) return;
      pts = r.points || [];
    } catch { return; }
    const w = c.parentElement.clientWidth, h = c.parentElement.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
    const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
    const cs = getComputedStyle(document.documentElement);
    const monoFont = cs.getPropertyValue("--font-mono").trim() || "ui-monospace, monospace";
    const text3 = cs.getPropertyValue("--text-3").trim();
    const pL = 56, pR = 56, pT = 12, pB = 22, pw = w - pL - pR, ph = h - pT - pB;
    let maxCpu = 100;
    let maxMem = 64 * 1024 * 1024;
    for (const p of pts) {
      maxCpu = Math.max(maxCpu, p.cpu || 0);
      maxMem = Math.max(maxMem, (p.mem_bytes || 0) * 1.2);
    }
    ctx.font = `10.5px ${monoFont}`; ctx.textBaseline = "middle";
    for (let i = 0; i <= 2; i++) {
      const y = pT + ph * (1 - i / 2);
      ctx.strokeStyle = "rgba(255,255,255,0.065)";
      ctx.beginPath(); ctx.moveTo(pL, y); ctx.lineTo(pL + pw, y); ctx.stroke();
      ctx.fillStyle = text3;
      ctx.textAlign = "right";
      ctx.fillText(`${Math.round(maxCpu * (i / 2))}%`, pL - 6, y);
      ctx.textAlign = "left";
      ctx.fillText(B.fmtBytes(maxMem * (i / 2), 0), pL + pw + 6, y);
    }
    if (!pts.length) {
      ctx.fillStyle = text3;
      ctx.textAlign = "center";
      ctx.fillText("История появится через 1 минуту работы панели", pL + pw / 2, pT + ph / 2);
      return;
    }
    const xAt = (i) => pts.length === 1 ? pL + pw : pL + (i / (pts.length - 1)) * pw;
    const drawSeries = (vals, maxV, colVar) => {
      const col = cs.getPropertyValue(colVar).trim();
      const yAt = (v) => pT + ph * (1 - Math.max(0, Math.min(maxV, v)) / maxV);
      ctx.beginPath(); ctx.strokeStyle = col; ctx.lineWidth = 1.8; ctx.lineJoin = "round";
      vals.forEach((v, i) => i === 0 ? ctx.moveTo(xAt(i), yAt(v)) : ctx.lineTo(xAt(i), yAt(v)));
      ctx.stroke();
    };
    drawSeries(pts.map((p) => p.cpu || 0), maxCpu, "--chart-a");
    drawSeries(pts.map((p) => p.mem_bytes || 0), maxMem, "--chart-b");
    ctx.fillStyle = text3; ctx.textBaseline = "top";
    const fmtX = (ts) => {
      const dt = new Date(ts * 1000);
      if (S.instRange === "7d") return dt.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) + " " + dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
      return dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    };
    const idxs = pts.length >= 2 ? [0, pts.length - 1] : [0];
    idxs.forEach((idx, pos) => {
      ctx.textAlign = pos === 0 ? "left" : "right";
      ctx.fillText(fmtX(pts[idx].ts), xAt(idx), pT + ph + 5);
    });
  }

  const LEVEL_RX = {
    DEBUG: /\bDEBUG\b/i,
    INFO: /\bINFO\b/i,
    WARN: /\bWARN(?:ING)?\b/i,
    ERROR: /\b(?:ERROR|CRITICAL|FATAL|TRACEBACK|EXCEPTION)\b/i,
  };

  async function loadMetaOptions() {
    try {
      const [tp, py] = await Promise.all([B.api("/api/templates"), B.api("/api/pythons")]);
      S.templates = tp.templates || [];
      S.pythons = py.pythons || ["/usr/bin/python3"];
    } catch {}
    const tplSel = $("cm-tpl");
    if (tplSel && S.templates.length) {
      tplSel.textContent = "";
      for (const t of S.templates) {
        const o = el("option", "", t.title);
        o.value = t.id || "";
        tplSel.appendChild(o);
      }
    }
    for (const selId of ["cm-python", "su-python"]) {
      const sel = $(selId);
      if (!sel) continue;
      const prev = sel.value;
      sel.textContent = "";
      for (const p of S.pythons) {
        const o = el("option", "", p);
        o.value = p;
        sel.appendChild(o);
      }
      if (prev && S.pythons.includes(prev)) sel.value = prev;
    }
  }

  function stInfo(st) {
    return ({
      running: ["Online", "ok"],
      starting: ["Starting", "warn"],
      stopping: ["Stopping", "warn"],
      installing: ["Installing", "warn"],
      crashed: ["Crashed", "err"],
      offline: ["Offline", ""],
    })[st] || [st, ""];
  }

  async function refresh() {
    try {
      const r = await B.api("/api/instances");
      S.list = r.instances || [];
      const sum = r.summary || { total: 0, running: 0, crashed: 0, ram_bytes: 0, disk_bytes: 0 };
      $("srv-meta-line").textContent = `Всего: ${sum.total} · Запущено: ${sum.running} · Сбоев: ${sum.crashed} · ${B.fmtBytes(sum.ram_bytes, 1)} RAM / ${B.fmtBytes(sum.disk_bytes, 1)} диск`;
      renderList();
      renderSidebarQuick();
      if (S.id) {
        const fresh = await B.api(`/api/instances/${S.id}`);
        S.cur = fresh;
        renderHeader(fresh);
        updateLiveStats(fresh);
      }
    } catch {}
  }

  function renderSidebarQuick() {
    const w = $("nav-quick-list"); w.textContent = "";
    if (!S.list.length || S.id) return;
    w.appendChild(el("div", "nav-group-label", "КОНТЕЙНЕРЫ"));
    S.list.forEach((s, idx) => {
      const b = el("button", "nav-item");
      b.type = "button";
      const num = String(idx + 4).padStart(2, "0");
      b.append(el("span", "nav-num", num), el("span", "nav-title truncate", s.name));
      b.onclick = () => openInstance(s.id);
      w.appendChild(b);
    });
  }

  function renderList() {
    const wrap = $("srv-list"), empty = $("srv-empty");
    wrap.textContent = "";
    if (!S.list.length) { wrap.classList.add("hidden"); empty.classList.remove("hidden"); return; }
    empty.classList.add("hidden"); wrap.classList.remove("hidden");
    for (const s of S.list) {
      const [lbl, dotCls] = stInfo(s.status);
      const row = el("div", "srv-row");
      row.appendChild(el("i", `s-dot ${dotCls}`));
      const t = el("div");
      t.append(el("div", "srv-title", s.name), el("div", "srv-sub mono", `${s.id} · ${s.startup_cmd}`));
      const c1 = el("div", "srv-stat srv-hide-md"); c1.append(el("small", "", "CPU"), el("span", "mono", `${s.cpu_percent.toFixed(1)}%`));
      const c2 = el("div", "srv-stat srv-hide-md"); c2.append(el("small", "", "RAM"), el("span", "mono", B.fmtBytes(s.mem_bytes, 1)));
      const c3 = el("div", "srv-stat srv-hide-md"); c3.append(el("small", "", "Диск"), el("span", "mono", B.fmtBytes(s.disk_bytes, 1)));
      row.append(t, c1, c2, c3, el("span", "srv-stat", lbl));
      row.onclick = () => openInstance(s.id);
      wrap.appendChild(row);
    }
  }

  async function openInstance(id) {
    if (!confirmDiscardEditor()) return;
    const seq = ++S.reqSeq;
    stopLog();
    S.id = id; S.cwd = ""; S.editPath = null; editor.setDirty(false);
    try {
      const inst = await B.api(`/api/instances/${id}`);
      if (seq !== S.reqSeq || S.id !== id) return;
      S.cur = inst;
      $("srv-list-view").classList.add("hidden");
      $("srv-detail-view").classList.remove("hidden");
      $("nav-inst-section").classList.remove("hidden");
      $("nav-inst-label").textContent = inst.name.toUpperCase();
      $("nav-quick-list").textContent = "";
      renderHeader(inst);
      updateLiveStats(inst);
      await loadMetaOptions();
      if (seq !== S.reqSeq || S.id !== id) return;
      $("su-cmd").value = inst.startup_cmd;
      $("su-python").value = inst.python_bin || S.pythons[0] || "/usr/bin/python3";
      $("su-cpu").value = inst.cpu_quota_pct || 50;
      $("su-mem").value = inst.mem_limit_mb || 256;
      $("su-tasks").value = inst.tasks_max || 64;
      $("su-disk").value = inst.disk_limit_mb || 1024;
      $("su-autorestart").checked = Boolean(inst.auto_restart);
      $("git-url").value = inst.git_url || "";
      $("git-branch").value = inst.git_branch || "main";
      $("git-wh-url").value = `${location.origin}/api/webhooks/git/${inst.id}`;
      $("git-commit").textContent = inst.curr_commit ? `commit: ${inst.curr_commit.slice(0, 8)}` : "commit: —";
      $("git-rollback").disabled = !inst.prev_commit;
      $("git-wh-secret-box").classList.add("hidden");
      $("is-name").value = inst.name;
      $("is-desc").value = inst.description || "";
      switchSub("console");
    } catch (e) { B.toast(e.message, true); }
  }

  function closeInstance() {
    if (!confirmDiscardEditor()) return;
    S.reqSeq++;
    stopLog(); S.id = null; S.cur = null; S.editPath = null; editor.setDirty(false);
    $("srv-detail-view").classList.add("hidden");
    $("srv-list-view").classList.remove("hidden");
    $("nav-inst-section").classList.add("hidden");
    B.setSidebarActive('#side-nav .nav-item[data-tab="servers"]');
    refresh();
  }

  function renderHeader(inst) {
    $("sd-name").textContent = inst.name;
    $("sd-id").textContent = `${inst.id} · ${inst.startup_cmd}`;
    const [lbl, dotCls] = stInfo(inst.status);
    const chip = $("sd-status");
    chip.textContent = "";
    chip.append(el("i", `s-dot ${dotCls}`), el("span", "", lbl));
    const busy = inst.status === "installing";
    const run = inst.status === "running" || inst.status === "starting";
    $("pwr-start").disabled = run || busy;
    $("pwr-restart").disabled = busy;
    $("pwr-stop").disabled = !run;
    $("pwr-kill").disabled = !run;
    const eb = $("sd-err");
    if (inst.last_error) { eb.textContent = inst.last_error; eb.classList.remove("hidden"); } else eb.classList.add("hidden");
  }

  function updateLiveStats(inst) {
    $("cn-uptime").textContent = inst.pid ? `${B.fmtUp(inst.uptime_seconds)} · #${inst.pid}` : "Offline";
    $("cn-cpu").textContent = `${(inst.cpu_percent || 0).toFixed(1)}%`;
    $("cn-ram").textContent = B.fmtBytes(inst.mem_bytes || 0, 1);
    $("cn-disk").textContent = B.fmtBytes(inst.disk_bytes || 0, 1);
    $("su-venv").textContent = inst.has_venv ? "Изолированный venv" : "Системный Python 3";
  }

  async function power(act) {
    const reqId = S.id;
    if (!reqId) return;
    try {
      const r = await B.api(`/api/instances/${reqId}/${act}`, { method: "POST", json: {} });
      if (S.id !== reqId) return;
      S.cur = r; renderHeader(r); updateLiveStats(r); refresh();
    } catch (e) { B.toast(e.message, true); }
  }

  function switchSub(sub) {
    if (S.sub === "files" && sub !== "files" && !confirmDiscardEditor()) return;
    if (S.sub === "files" && sub !== "files") { S.editPath = null; editor.setDirty(false); }
    S.sub = sub;
    $("sd-subhead").textContent = ({ console: "console", files: "files", startup: "startup", env: "env", settings: "settings" })[sub] || sub;
    for (const b of $("srv-subnav").querySelectorAll(".it-btn")) b.classList.toggle("active", b.dataset.sub === sub);
    for (const k of ["console", "files", "startup", "env", "settings"]) $(`sub-${k}`).classList.toggle("hidden", k !== sub);
    if (S.id) B.setSidebarActive(`#nav-inst-section .nav-item[data-sub="${sub}"]`);
    if (sub !== "console") stopLog();
    if (sub === "console") { startLog(); setTimeout(loadInstHistory, 40); }
    else if (sub === "files") { $("fm-editor").classList.add("hidden"); $("fm-browser").classList.remove("hidden"); loadDir(S.cwd); }
    else if (sub === "startup") { loadStartupReqs(); loadTasks(); }
    else if (sub === "env") loadEnv();
  }

  // Console SSE with safe DOM level highlighting
  function renderConsole() {
    const pre = $("console-out");
    const q = S.filter.trim().toLowerCase();
    const rx = LEVEL_RX[S.level] || null;
    const out = S.lines.filter((l) => (!rx || rx.test(l)) && (!q || l.toLowerCase().includes(q)));
    pre.textContent = "";
    if (!out.length) {
      pre.textContent = "Консоль пуста. Нажми Start для запуска контейнера.";
      return;
    }
    const frag = document.createDocumentFragment();
    for (const line of out) {
      let cls = "log-line";
      if (line.startsWith("[BotDactyl ")) cls += " log-sys";
      else if (LEVEL_RX.ERROR.test(line)) cls += " log-err";
      else if (LEVEL_RX.WARN.test(line)) cls += " log-warn";
      else if (LEVEL_RX.INFO.test(line)) cls += " log-info";
      else if (LEVEL_RX.DEBUG.test(line)) cls += " log-debug";
      frag.appendChild(el("span", cls, line));
    }
    pre.appendChild(frag);
    if ($("log-auto").checked) pre.scrollTop = pre.scrollHeight;
  }
  function stopLog() { if (S.logSSE) { S.logSSE.close(); S.logSSE = null; } }
  function startLog() {
    stopLog(); if (!S.id) return;
    $("log-dl").href = `/api/instances/${S.id}/logs/download`;
    $("log-dot").className = "s-dot warn"; $("log-state").textContent = "Подкл…";
    const es = new EventSource(`/api/instances/${S.id}/logs/stream`); S.logSSE = es;
    es.addEventListener("init", (e) => { const d = JSON.parse(e.data); S.lines = d.lines || []; renderConsole(); $("log-dot").className = "s-dot ok"; $("log-state").textContent = "LIVE"; });
    es.addEventListener("lines", (e) => { const d = JSON.parse(e.data); S.lines.push(...(d.lines || [])); if (S.lines.length > 600) S.lines.splice(0, S.lines.length - 600); renderConsole(); });
    es.onerror = () => { $("log-dot").className = "s-dot err"; $("log-state").textContent = "Разрыв"; };
  }

  // File Manager
  async function loadDir(dir = "") {
    if (!S.id) return;
    try {
      const r = await B.api(`/api/instances/${S.id}/files?dir=${encodeURIComponent(dir)}`);
      S.cwd = r.cwd || "";
      const cb = $("fm-crumbs"); cb.textContent = "";
      const rootBtn = el("button", "crumb", "/app"); rootBtn.type = "button"; rootBtn.onclick = () => loadDir(""); cb.appendChild(rootBtn);
      if (S.cwd) {
        let acc = "";
        for (const seg of S.cwd.split("/")) {
          acc = acc ? `${acc}/${seg}` : seg;
          cb.appendChild(el("span", "", "/"));
          const target = acc;
          const b = el("button", "crumb", seg); b.type = "button"; b.onclick = () => loadDir(target); cb.appendChild(b);
        }
      }
      const tb = $("fm-tbody"); tb.textContent = "";
      if (S.cwd) {
        const up = S.cwd.includes("/") ? S.cwd.slice(0, S.cwd.lastIndexOf("/")) : "";
        const tr = el("tr"), td = el("td"), btn = el("button", "fm-link mono", "..");
        btn.type = "button"; btn.onclick = () => loadDir(up); td.colSpan = 3; td.appendChild(btn); tr.appendChild(td); tb.appendChild(tr);
      }
      if (!r.entries.length) {
        const tr = el("tr"), td = el("td", "sub-note", "Папка пуста — создай файл, загрузи ZIP или клонируй Git."); td.colSpan = 3; tr.appendChild(td); tb.appendChild(tr); return;
      }
      for (const e of r.entries) {
        const tr = el("tr");
        const nameTd = el("td");
        const link = el("button", "fm-link mono", `${e.is_dir ? "▸" : "·"} ${e.name}`); link.type = "button";
        link.onclick = () => e.is_dir ? loadDir(e.path) : openFile(e.path);
        nameTd.appendChild(link);
        const sizeTd = el("td", "num mono", e.is_dir ? "—" : B.fmtBytes(e.size, 0));
        const actTd = el("td", "num");
        const acts = el("span", "inline-actions end");
        const ren = el("button", "outline-btn sm", "Имя"); ren.type = "button";
        ren.onclick = async () => {
          const nn = prompt("Новое имя (относительно /app):", e.path);
          if (!nn || nn === e.path) return;
          try { await B.api(`/api/instances/${S.id}/rename`, { method: "POST", json: { old_path: e.path, new_path: nn.trim() } }); loadDir(S.cwd); } catch (err) { B.toast(err.message, true); }
        };
        const del = el("button", "outline-btn danger sm", "✕"); del.type = "button";
        del.onclick = async () => {
          if (!confirm(`Удалить ${e.path}?`)) return;
          try { await B.api(`/api/instances/${S.id}/file?path=${encodeURIComponent(e.path)}`, { method: "DELETE" }); loadDir(S.cwd); } catch (err) { B.toast(err.message, true); }
        };
        acts.append(ren, del); actTd.appendChild(acts);
        tr.append(nameTd, sizeTd, actTd); tb.appendChild(tr);
      }
    } catch (e) { B.toast(e.message, true); }
  }
  async function openFile(rel) {
    try {
      const r = await B.api(`/api/instances/${S.id}/file?path=${encodeURIComponent(rel)}`);
      S.editPath = r.path;
      $("ed-path").textContent = r.path;
      $("fm-browser").classList.add("hidden"); $("fm-editor").classList.remove("hidden");
      editor.setDocument(r.path, r.content || "");
      $("ed-area").focus();
    } catch (e) { B.toast(e.message, true); }
  }
  async function saveFile() {
    if (!S.id || !S.editPath) return;
    try {
      await B.api(`/api/instances/${S.id}/file`, { method: "PUT", json: { path: S.editPath, content: editor.getValue() } });
      editor.markSaved();
      B.toast(`Сохранено: ${S.editPath}`);
    } catch (e) { B.toast(e.message, true); }
  }

  // Startup & Env
  async function loadStartupReqs() {
    try { const r = await B.api(`/api/instances/${S.id}/file?path=requirements.txt`); $("su-reqs").value = r.content || ""; } catch { $("su-reqs").value = ""; }
  }
  async function loadEnv() {
    try {
      const r = await B.api(`/api/instances/${S.id}/env`);
      S.env = (r.items || []).map((x) => ({ key: x.key, value: x.is_secret ? "" : x.value, masked: x.masked, is_secret: x.is_secret, keep_existing: x.is_secret }));
      renderEnv();
    } catch {}
  }
  const SECRET_KEY_MARKERS = ["TOKEN", "SECRET", "KEY", "PASS", "DATABASE_URL", "DSN", "URI"];
  const isSecretKey = (k) => { const u = String(k || "").toUpperCase(); return SECRET_KEY_MARKERS.some((m) => u.includes(m)); };
  function renderEnv() {
    const w = $("env-rows"); w.textContent = "";
    if (!S.env.length) { w.appendChild(el("p", "sub-note", "Переменных пока нет. Добавь, например, BOT_TOKEN.")); return; }
    S.env.forEach((it, i) => {
      const r = el("div", "env-row");
      const k = el("input", "mono"); k.placeholder = "BOT_TOKEN"; k.value = it.key;
      const v = el("input", "mono"); v.type = it.is_secret ? "password" : "text"; v.placeholder = it.keep_existing && it.masked ? `Скрыто (${it.masked})` : "значение"; v.value = it.value;
      k.oninput = () => { it.key = k.value.trim(); it.is_secret = isSecretKey(it.key); v.type = it.is_secret ? "password" : "text"; };
      v.oninput = () => { it.value = v.value; it.keep_existing = false; };
      const d = el("button", "outline-btn danger sm", "✕"); d.type = "button"; d.onclick = () => { S.env.splice(i, 1); renderEnv(); };
      r.append(k, v, d); w.appendChild(r);
    });
  }

  async function loadTasks() {
    if (!S.id) return;
    try {
      const r = await B.api(`/api/instances/${S.id}/tasks`);
      const tb = $("tsk-tbody"); tb.textContent = "";
      const list = r.tasks || [];
      if (!list.length) {
        const tr = el("tr"), td = el("td", "sub-note", "Задач пока нет."); td.colSpan = 4; tr.appendChild(td); tb.appendChild(tr); return;
      }
      for (const t of list) {
        const tr = el("tr");
        const when = t.schedule_type === "daily" ? `${t.daily_time} UTC` : `/${t.interval_minutes}m`;
        const delTd = el("td", "num");
        const b = el("button", "outline-btn danger sm", "✕"); b.type = "button";
        b.onclick = async () => {
          try { await B.api(`/api/instances/${S.id}/tasks/${t.id}`, { method: "DELETE" }); loadTasks(); } catch (e) { B.toast(e.message, true); }
        };
        delTd.appendChild(b);
        tr.append(
          el("td", "", t.name),
          el("td", "mono", `${t.action} · ${when}`),
          el("td", "mono", t.last_status || "ожидание"),
          delTd
        );
        tb.appendChild(tr);
      }
    } catch {}
  }

  // Bindings
  const openCreate = async () => {
    $("cm-form").reset();
    $("cm-cmd").value = "python bot.py";
    $("cm-branch").value = "main";
    $("cm-err").classList.add("hidden");
    await loadMetaOptions();
    $("create-modal").classList.remove("hidden");
  };
  const closeCreate = () => $("create-modal").classList.add("hidden");
  B.openCreateModal = openCreate;
  B.onInstanceSub = (sub) => { if (S.id) switchSub(sub); };

  $("btn-bulk-start").onclick = async () => {
    try { const r = await B.api("/api/instances/bulk", { method: "POST", json: { action: "start_all" } }); B.toast(`Запущено: ${r.affected.length}${r.errors.length ? `, ошибок: ${r.errors.length}` : ""}`); refresh(); } catch (e) { B.toast(e.message, true); }
  };
  $("btn-bulk-stop").onclick = async () => {
    try { const r = await B.api("/api/instances/bulk", { method: "POST", json: { action: "stop_all" } }); B.toast(`Остановлено: ${r.affected.length}`); refresh(); } catch (e) { B.toast(e.message, true); }
  };
  $("btn-srv-refresh").onclick = () => { refresh(); B.toast("Обновлено"); };
  $("btn-open-create").onclick = openCreate;
  $("cm-close").onclick = $("cm-cancel").onclick = closeCreate;
  $("create-modal").onclick = (e) => { if (e.target === $("create-modal")) closeCreate(); };
  $("cm-form").onsubmit = async (e) => {
    e.preventDefault(); $("cm-err").classList.add("hidden"); $("cm-submit").disabled = true;
    try {
      const inst = await B.api("/api/instances", {
        method: "POST",
        json: {
          name: $("cm-name").value.trim(),
          description: $("cm-desc").value.trim(),
          template: $("cm-tpl").value,
          python_bin: $("cm-python").value || "/usr/bin/python3",
          startup_cmd: $("cm-cmd").value.trim(),
          git_url: $("cm-git").value.trim(),
          git_branch: $("cm-branch").value.trim() || "main",
          auto_restart: $("cm-auto").checked,
        },
      });
      closeCreate(); await refresh(); openInstance(inst.id); B.toast("Сервер создан");
    } catch (err) { $("cm-err").textContent = err.message; $("cm-err").classList.remove("hidden"); } finally { $("cm-submit").disabled = false; }
  };

  $("btn-back").onclick = closeInstance;
  $("pwr-start").onclick = () => power("start");
  $("pwr-restart").onclick = () => power("restart");
  $("pwr-stop").onclick = () => power("stop");
  $("pwr-kill").onclick = () => confirm("Принудительно завершить процесс (SIGKILL)?") && power("kill");
  $("srv-subnav").onclick = (e) => { const b = e.target.closest(".it-btn"); if (b) switchSub(b.dataset.sub); };
  $("log-level").onchange = (e) => { S.level = e.target.value; renderConsole(); };
  $("log-filter").oninput = (e) => { S.filter = e.target.value; renderConsole(); };
  $("inst-range").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    S.instRange = b.dataset.r || "24h";
    for (const x of $("inst-range").querySelectorAll("button")) x.classList.toggle("active", x === b);
    loadInstHistory();
  };
  $("log-clear").onclick = async () => { if (!S.id) return; await B.api(`/api/instances/${S.id}/logs/clear`, { method: "POST", json: {} }); S.lines = []; renderConsole(); };

  $("fm-new-dir").onclick = async () => {
    const n = prompt("Имя папки:"); if (!n || !n.trim()) return;
    try { await B.api(`/api/instances/${S.id}/mkdir`, { method: "POST", json: { path: S.cwd ? `${S.cwd}/${n.trim()}` : n.trim() } }); loadDir(S.cwd); } catch (e) { B.toast(e.message, true); }
  };
  $("fm-new-file").onclick = async () => {
    const n = prompt("Имя файла (например bot.py):"); if (!n || !n.trim()) return;
    const p = S.cwd ? `${S.cwd}/${n.trim()}` : n.trim();
    try { await B.api(`/api/instances/${S.id}/file`, { method: "PUT", json: { path: p, content: "" } }); openFile(p); } catch (e) { B.toast(e.message, true); }
  };
  $("fm-upload-file").onchange = async (e) => {
    const f = e.target.files?.[0]; e.target.value = ""; if (!f || !S.id) return;
    const p = S.cwd ? `${S.cwd}/${f.name}` : f.name;
    try { await B.api(`/api/instances/${S.id}/upload?path=${encodeURIComponent(p)}`, { method: "POST", body: f }); B.toast(`Загружен: ${f.name}`); loadDir(S.cwd); } catch (err) { B.toast(err.message, true); }
  };
  $("fm-upload-zip").onchange = async (e) => {
    const f = e.target.files?.[0]; e.target.value = ""; if (!f || !S.id) return;
    try { const r = await B.api(`/api/instances/${S.id}/upload-zip?dir=${encodeURIComponent(S.cwd)}`, { method: "POST", headers: { "Content-Type": "application/zip" }, body: f }); B.toast(`Распаковано: ${r.extracted}`); loadDir(S.cwd); } catch (err) { B.toast(err.message, true); }
  };
  $("fm-git-btn").onclick = async () => {
    const url = prompt("Публичный Git HTTPS URL:"); if (!url || !url.trim()) return;
    try { const r = await B.api(`/api/instances/${S.id}/clone`, { method: "POST", json: { git_url: url.trim() } }); B.toast(`Склонировано файлов: ${r.copied}`); loadDir(S.cwd); } catch (err) { B.toast(err.message, true); }
  };
  $("ed-back").onclick = () => {
    if (!confirmDiscardEditor()) return;
    S.editPath = null; editor.setDirty(false);
    $("fm-editor").classList.add("hidden"); $("fm-browser").classList.remove("hidden"); loadDir(S.cwd);
  };
  $("ed-save").onclick = saveFile;
  window.addEventListener("resize", () => { if (S.id && S.sub === "console") loadInstHistory(); });

  $("su-save").onclick = async () => {
    try {
      const r = await B.api(`/api/instances/${S.id}`, {
        method: "PATCH",
        json: {
          startup_cmd: $("su-cmd").value.trim(),
          python_bin: $("su-python").value || "/usr/bin/python3",
          cpu_quota_pct: Number($("su-cpu").value || 50),
          mem_limit_mb: Number($("su-mem").value || 256),
          tasks_max: Number($("su-tasks").value || 64),
          disk_limit_mb: Number($("su-disk").value || 1024),
          auto_restart: $("su-autorestart").checked,
        },
      });
      S.cur = r; renderHeader(r); B.toast("Startup и лимиты сохранены");
    } catch (e) { B.toast(e.message, true); }
  };
  $("su-install").onclick = async () => {
    try { const r = await B.api(`/api/instances/${S.id}/packages`, { method: "POST", json: { requirements: $("su-reqs").value } }); B.toast(r.message); if (r.started) switchSub("console"); } catch (e) { B.toast(e.message, true); }
  };
  $("git-save").onclick = async () => {
    try {
      const r = await B.api(`/api/instances/${S.id}/git`, { method: "PUT", json: { git_url: $("git-url").value.trim(), git_branch: $("git-branch").value.trim() || "main" } });
      S.cur = r; B.toast("Git-настройки сохранены");
    } catch (e) { B.toast(e.message, true); }
  };
  $("git-gen-secret").onclick = async () => {
    try {
      const r = await B.api(`/api/instances/${S.id}/git`, { method: "PUT", json: { git_url: $("git-url").value.trim(), git_branch: $("git-branch").value.trim() || "main", rotate_secret: true } });
      const box = $("git-wh-secret-box");
      box.textContent = `Секрет (сохраните сейчас): ${r.webhook_secret}`;
      box.classList.remove("hidden");
      B.toast("Секрет webhook обновлён");
    } catch (e) { B.toast(e.message, true); }
  };
  $("git-deploy").onclick = async () => {
    try {
      const r = await B.api(`/api/instances/${S.id}/git/deploy`, { method: "POST", json: { branch: $("git-branch").value.trim() || "main" } });
      $("git-commit").textContent = r.curr_commit ? `commit: ${r.curr_commit.slice(0, 8)}` : "commit: —";
      $("git-rollback").disabled = !r.prev_commit;
      B.toast(`Деплой выполнен: ${r.copied} файлов`);
    } catch (e) { B.toast(e.message, true); }
  };
  $("git-rollback").onclick = async () => {
    if (!confirm("Откатить файлы бота на предыдущий снимок?")) return;
    try {
      const r = await B.api(`/api/instances/${S.id}/git/rollback`, { method: "POST", json: {} });
      $("git-commit").textContent = r.curr_commit ? `commit: ${r.curr_commit.slice(0, 8)}` : "commit: —";
      B.toast(`Откат выполнен: ${r.restored} файлов`);
    } catch (e) { B.toast(e.message, true); }
  };
  $("tsk-action").onchange = () => $("tsk-script-wrap").classList.toggle("hidden", $("tsk-action").value !== "script");
  $("tsk-type").onchange = () => {
    const isDaily = $("tsk-type").value === "daily";
    $("tsk-int-wrap").classList.toggle("hidden", isDaily);
    $("tsk-time-wrap").classList.toggle("hidden", !isDaily);
  };
  $("tsk-add").onclick = async () => {
    try {
      await B.api(`/api/instances/${S.id}/tasks`, {
        method: "POST",
        json: {
          name: $("tsk-name").value.trim(),
          action: $("tsk-action").value,
          script_path: $("tsk-script").value.trim(),
          schedule_type: $("tsk-type").value,
          interval_minutes: Number($("tsk-interval").value || 60),
          daily_time: $("tsk-time").value.trim() || "03:00",
        },
      });
      $("tsk-name").value = ""; $("tsk-script").value = "";
      loadTasks(); B.toast("Задача добавлена");
    } catch (e) { B.toast(e.message, true); }
  };

  $("env-add").onclick = () => { S.env.push({ key: "", value: "", masked: "", is_secret: false, keep_existing: false }); renderEnv(); };
  $("env-save").onclick = async () => {
    try { await B.api(`/api/instances/${S.id}/env`, { method: "PUT", json: { items: S.env } }); B.toast(".env сохранён"); loadEnv(); } catch (e) { B.toast(e.message, true); }
  };

  $("is-save").onclick = async () => {
    try { const r = await B.api(`/api/instances/${S.id}`, { method: "PATCH", json: { name: $("is-name").value.trim(), description: $("is-desc").value.trim() } }); S.cur = r; renderHeader(r); $("nav-inst-label").textContent = r.name.toUpperCase(); B.toast("Сохранено"); } catch (e) { B.toast(e.message, true); }
  };
  $("is-clone").onclick = async () => {
    const nm = prompt("Название клона:", `${S.cur?.name || "Bot"} (copy)`);
    if (nm === null) return;
    try { const r = await B.api(`/api/instances/${S.id}/clone-bot`, { method: "POST", json: { name: nm.trim() } }); B.toast("Клон создан"); await refresh(); openInstance(r.id); } catch (e) { B.toast(e.message, true); }
  };
  $("is-reset-venv").onclick = async () => {
    if (!confirm("Удалить виртуальное окружение (venv)?")) return;
    try { await B.api(`/api/instances/${S.id}/venv-reset`, { method: "POST", json: {} }); B.toast("venv удалён"); refresh(); } catch (e) { B.toast(e.message, true); }
  };
  $("is-delete").onclick = async () => {
    if (!confirm(`Полностью удалить сервер «${S.cur?.name}» и все его файлы?`)) return;
    try { await B.api(`/api/instances/${S.id}`, { method: "DELETE" }); B.toast("Сервер удалён"); closeInstance(); } catch (e) { B.toast(e.message, true); }
  };

  B.onServers = () => { refresh(); clearInterval(S.poll); S.poll = setInterval(refresh, 3500); };
  B.onLeaveServers = () => { clearInterval(S.poll); S.poll = null; stopLog(); };
})();
