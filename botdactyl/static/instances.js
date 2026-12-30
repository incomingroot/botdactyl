(() => {
  "use strict";
  const B = window.BD;
  const $ = B.$;
  const el = B.el;

  const S = { list: [], id: null, cur: null, sub: "console", poll: null, logSSE: null, lines: [], filter: "", level: "ALL", cwd: "", entries: [], fileQuery: "", editPath: null, env: [], envMode: "table", pythons: ["/usr/bin/python3"], templates: [], instRange: "24h", instPts: [], instHover: null, reqSeq: 0, srvQuery: "", srvStatus: "all", pkgs: [], pkgQuery: "", pinned: (() => { try { return new Set(JSON.parse(localStorage.getItem("bd_pinned_bots") || "[]")); } catch { return new Set(); } })() };
  const savePinned = () => { try { localStorage.setItem("bd_pinned_bots", JSON.stringify(Array.from(S.pinned))); } catch {} };

  // Safe wrapper so missing editor.js never crashes the Servers / File Manager UI
  const editor = (typeof window.BDCodeEditor === "function")
    ? new window.BDCodeEditor({
        textarea: $("ed-area"),
        highlight: $("ed-highlight"),
        gutter: $("ed-gutter"),
        activeLine: $("ed-active-line"),
        langBadge: $("ed-lang"),
        cursorInfo: $("ed-cursor"),
        sizeInfo: $("ed-size"),
        dirtyDot: $("ed-dirty"),
        onSave: () => saveFile(),
      })
    : {
        dirty: false,
        setDocument(_p, c) { $("ed-area").value = c || ""; $("ed-area").style.color = getComputedStyle(document.documentElement).getPropertyValue("--console-text").trim(); },
        replaceContent(c) { $("ed-area").value = c || ""; this.dirty = true; },
        insertAtCursor(t) { const ta = $("ed-area"); const s = ta.selectionStart || 0, en = ta.selectionEnd || 0; ta.value = ta.value.slice(0, s) + t + ta.value.slice(en); this.dirty = true; },
        scrollToLine(lineNo, colNo = 1) { const ta = $("ed-area"); const ls = ta.value.split("\n"); let p = 0; for (let i = 0; i < Math.min(ls.length, (lineNo || 1) - 1); i++) p += ls[i].length + 1; ta.focus(); ta.setSelectionRange(p + Math.max(0, (colNo || 1) - 1), p + Math.max(0, (colNo || 1) - 1)); },
        updateCursor() {},
        markSaved() { this.dirty = false; },
        setDirty(f) { this.dirty = Boolean(f); },
        getValue() { return $("ed-area").value; },
      };

  B.getInstances = () => S.list;
  B.openInstanceById = (id, sub = "console") => openInstance(id, sub);
  B.closeInstanceIfOpen = () => { if (S.id) closeInstance(); };

  function confirmDiscardEditor() {
    if (!S.editPath || !editor.dirty) return true;
    return confirm("Есть несохранённые изменения в файле. Покинуть редактор?");
  }

  function drawInstHistory() {
    const c = $("ch-inst");
    if (!c || !c.parentElement) return;
    let tt = c.parentElement.querySelector(".chart-tooltip");
    if (!tt) {
      tt = el("div", "chart-tooltip hidden");
      c.parentElement.appendChild(tt);
    }
    if (!c.dataset.hoverBound) {
      c.dataset.hoverBound = "1";
      c.addEventListener("mousemove", (e) => {
        if (!S.instPts.length) return;
        const rect = c.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const pL = 56, pR = 56, pw = rect.width - pL - pR;
        if (pw <= 0 || mx < pL - 8 || mx > pL + pw + 8) { S.instHover = null; tt.classList.add("hidden"); drawInstHistory(); return; }
        const ratio = Math.max(0, Math.min(1, (mx - pL) / pw));
        S.instHover = S.instPts.length === 1 ? 0 : Math.round(ratio * (S.instPts.length - 1));
        drawInstHistory();
      });
      c.addEventListener("mouseleave", () => { S.instHover = null; tt.classList.add("hidden"); drawInstHistory(); });
    }
    const pts = S.instPts;
    const w = c.parentElement.clientWidth, h = c.parentElement.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
    const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
    const cs = getComputedStyle(document.documentElement);
    const monoFont = cs.getPropertyValue("--font-mono").trim() || "ui-monospace, monospace";
    const text3 = cs.getPropertyValue("--text-3").trim();
    const gridCol = cs.getPropertyValue("--chart-grid").trim() || "rgba(255,255,255,0.065)";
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
      ctx.strokeStyle = gridCol;
      ctx.beginPath(); ctx.moveTo(pL, y); ctx.lineTo(pL + pw, y); ctx.stroke();
      ctx.fillStyle = text3;
      ctx.textAlign = "right";
      ctx.fillText(`${Math.round(maxCpu * (i / 2))}%`, pL - 6, y);
      ctx.textAlign = "left";
      ctx.fillText(B.fmtBytes(maxMem * (i / 2), 0), pL + pw + 6, y);
    }
    if (!pts.length) {
      tt.classList.add("hidden");
      ctx.fillStyle = text3;
      ctx.textAlign = "center";
      ctx.fillText("История появится через 1 минуту работы панели", pL + pw / 2, pT + ph / 2);
      return;
    }
    const xAt = (i) => pts.length === 1 ? pL + pw : pL + (i / (pts.length - 1)) * pw;
    const drawSeries = (vals, maxV, colVar) => {
      const col = cs.getPropertyValue(colVar).trim();
      const yAt = (v) => pT + ph * (1 - Math.max(0, Math.min(maxV, v)) / maxV);
      ctx.beginPath(); ctx.strokeStyle = col; ctx.lineWidth = 1.9; ctx.lineJoin = "round";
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
    if (S.instHover !== null && pts[S.instHover]) {
      const hp = pts[S.instHover];
      const hx = xAt(S.instHover);
      const colA = cs.getPropertyValue("--chart-a").trim();
      const colB = cs.getPropertyValue("--chart-b").trim();
      ctx.strokeStyle = cs.getPropertyValue("--border-strong").trim() || "rgba(255,255,255,0.3)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(hx, pT); ctx.lineTo(hx, pT + ph); ctx.stroke();
      ctx.setLineDash([]);
      const yCpu = pT + ph * (1 - Math.max(0, Math.min(maxCpu, hp.cpu || 0)) / maxCpu);
      const yMem = pT + ph * (1 - Math.max(0, Math.min(maxMem, hp.mem_bytes || 0)) / maxMem);
      [[yCpu, colA], [yMem, colB]].forEach(([yy, col]) => {
        ctx.fillStyle = col; ctx.beginPath(); ctx.arc(hx, yy, 4, 0, Math.PI * 2); ctx.fill();
      });
      tt.textContent = "";
      tt.appendChild(el("span", "tt-time mono", new Date(hp.ts * 1000).toLocaleString("ru-RU")));
      const r1 = el("div", "tt-row mono"); const d1 = el("i", "tt-dot"); d1.style.background = colA; r1.append(d1, el("span", "", `CPU: ${(hp.cpu || 0).toFixed(1)}%`));
      const r2 = el("div", "tt-row mono"); const d2 = el("i", "tt-dot"); d2.style.background = colB; r2.append(d2, el("span", "", `RAM: ${B.fmtBytes(hp.mem_bytes || 0, 1)}`));
      tt.append(r1, r2);
      const cLim = S.cur?.cpu_quota_pct || 0;
      const mLimMb = S.cur?.mem_limit_mb || 0;
      const parts = [];
      if (cLim) parts.push(`CPU ${Math.round(((hp.cpu || 0) / cLim) * 100)}% от лимита ${cLim}%`);
      if (mLimMb) parts.push(`RAM ${Math.round(((hp.mem_bytes || 0) / (mLimMb * 1048576)) * 100)}% от ${mLimMb} МБ`);
      if (parts.length) tt.appendChild(el("div", "tt-note", parts.join(" · ")));
      tt.classList.remove("hidden");
      const flip = hx > w * 0.65;
      tt.style.left = flip ? `${Math.max(8, hx - 12)}px` : `${Math.min(w - 14, hx)}px`;
      tt.style.transform = flip ? "translate(-100%, -50%)" : "translate(12px, -50%)";
      tt.style.top = `${pT + ph * 0.4}px`;
    } else {
      tt.classList.add("hidden");
    }
  }
  async function loadInstHistory() {
    const reqId = S.id;
    if (!reqId) return;
    try {
      const r = await B.api(`/api/instances/${reqId}/history?range=${encodeURIComponent(S.instRange)}`);
      if (S.id !== reqId) return;
      S.instPts = r.points || [];
    } catch { return; }
    drawInstHistory();
  }
  B.onThemeChange = () => { if (S.id && S.sub === "console") drawInstHistory(); };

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
      if ($("side-srv-count")) $("side-srv-count").textContent = String(sum.total);
      if ($("srv-kpi-total")) $("srv-kpi-total").textContent = String(sum.total);
      if ($("srv-kpi-total-sub")) $("srv-kpi-total-sub").textContent = `Запущено: ${sum.running} · Сбоев: ${sum.crashed}`;
      if ($("srv-kpi-run")) $("srv-kpi-run").textContent = String(sum.running);
      if ($("srv-kpi-run-bar")) $("srv-kpi-run-bar").style.width = sum.total ? `${Math.round((sum.running / sum.total) * 100)}%` : "0%";
      if ($("srv-kpi-ram")) $("srv-kpi-ram").textContent = B.fmtBytes(sum.ram_bytes, 1);
      if ($("srv-kpi-disk")) $("srv-kpi-disk").textContent = B.fmtBytes(sum.disk_bytes, 1);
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
    if (!S.list.length) return;
    w.appendChild(el("div", "nav-group-label", "КОНТЕЙНЕРЫ"));
    const ordered = [...S.list].sort((a, b) => Number(S.pinned.has(b.id)) - Number(S.pinned.has(a.id)));
    ordered.forEach((s) => {
      const [, dotCls] = stInfo(s.status);
      const b = el("button", `nav-item${S.id === s.id ? " active" : ""}`);
      b.type = "button";
      const meta = s.status === "running" ? `${(s.cpu_percent || 0).toFixed(0)}%` : "off";
      const prefix = S.pinned.has(s.id) ? "★ " : "";
      b.append(el("i", `s-dot ${dotCls}`), el("span", "nav-title truncate", `${prefix}${s.name}`), el("span", "nav-bot-meta mono", meta));
      b.onclick = () => {
        if (!$("tab-servers").classList.contains("active")) B.switchTab("servers");
        openInstance(s.id);
      };
      w.appendChild(b);
    });
  }

  function renderList() {
    const wrap = $("srv-list"), empty = $("srv-empty");
    wrap.textContent = "";
    if (!S.list.length) { wrap.classList.add("hidden"); empty.classList.remove("hidden"); return; }
    empty.classList.add("hidden"); wrap.classList.remove("hidden");
    const q = S.srvQuery.trim().toLowerCase();
    const filtered = S.list
      .filter((s) => {
        if (S.srvStatus !== "all" && s.status !== S.srvStatus) return false;
        if (q && !`${s.name} ${s.id} ${s.startup_cmd}`.toLowerCase().includes(q)) return false;
        return true;
      })
      .sort((a, b) => Number(S.pinned.has(b.id)) - Number(S.pinned.has(a.id)));
    if (!filtered.length) {
      wrap.appendChild(el("p", "sub-note", "Нет контейнеров по выбранному фильтру."));
      return;
    }
    for (const s of filtered) {
      const [lbl, dotCls] = stInfo(s.status);
      const row = el("div", "srv-row");
      const tile = el("div", `srv-tile ${dotCls}`);
      tile.appendChild(el("i", `s-dot ${dotCls}`));
      row.appendChild(tile);
      const t = el("div");
      t.style.minWidth = "0";
      t.append(el("div", "srv-title truncate", s.name), el("div", "srv-sub mono", `${s.id} · ${s.startup_cmd}`));
      const c1 = el("div", "srv-stat srv-hide-md"); c1.append(el("small", "", "CPU"), el("span", "mono", `${s.cpu_percent.toFixed(1)}%`));
      const c2 = el("div", "srv-stat srv-hide-md"); c2.append(el("small", "", "RAM"), el("span", "mono", B.fmtBytes(s.mem_bytes, 1)));
      const c3 = el("div", "srv-stat srv-hide-md"); c3.append(el("small", "", "Диск"), el("span", "mono", B.fmtBytes(s.disk_bytes, 1)));
      const acts = el("div", "srv-row-actions");
      const isPin = S.pinned.has(s.id);
      const pinBtn = el("button", `pin-btn${isPin ? " pinned" : ""}`, isPin ? "★" : "☆");
      pinBtn.type = "button";
      pinBtn.title = isPin ? "Открепить" : "Закрепить сверху";
      pinBtn.onclick = (e) => {
        e.stopPropagation();
        if (S.pinned.has(s.id)) S.pinned.delete(s.id); else S.pinned.add(s.id);
        savePinned(); renderList(); renderSidebarQuick();
      };
      const pill = el("span", `srv-pill ${dotCls}`, lbl);
      const filesBtn = el("button", "outline-btn sm srv-hide-md", "Files");
      filesBtn.type = "button";
      filesBtn.onclick = (e) => { e.stopPropagation(); openInstance(s.id, "files"); };
      const isRun = s.status === "running" || s.status === "starting";
      let rstBtn = null;
      if (isRun) {
        rstBtn = el("button", "outline-btn sm srv-hide-md", "↻");
        rstBtn.type = "button";
        rstBtn.title = "Перезапустить";
        rstBtn.onclick = async (e) => {
          e.stopPropagation();
          try { await B.api(`/api/instances/${s.id}/restart`, { method: "POST", json: {} }); B.toast("Перезапущен"); refresh(); } catch (err) { B.toast(err.message, true); }
        };
      }
      const qBtn = el("button", `outline-btn sm ${isRun ? "warn" : "accent"}`, isRun ? "Stop" : "Start");
      qBtn.type = "button";
      qBtn.onclick = async (e) => {
        e.stopPropagation();
        try { await B.api(`/api/instances/${s.id}/${isRun ? "stop" : "start"}`, { method: "POST", json: {} }); refresh(); } catch (err) { B.toast(err.message, true); }
      };
      if (rstBtn) acts.append(pinBtn, pill, filesBtn, rstBtn, qBtn);
      else acts.append(pinBtn, pill, filesBtn, qBtn);
      row.append(t, c1, c2, c3, acts);
      row.onclick = () => openInstance(s.id, "console");
      wrap.appendChild(row);
    }
  }

  function exitEditorFullscreen() {
    const card = $("fm-editor");
    if (card) card.classList.remove("fullscreen");
    if ($("ed-fullscreen")) {
      $("ed-fullscreen").textContent = "⛶";
      $("ed-fullscreen").title = "Развернуть редактор";
    }
  }

  async function openInstance(id, targetSub = "console") {
    if (!confirmDiscardEditor()) return;
    exitEditorFullscreen();
    const seq = ++S.reqSeq;
    stopLog();
    S.id = id; S.cwd = ""; S.editPath = null; editor.setDirty(false);
    // Clear previous container state immediately so stale logs/chart/packages never flash
    S.lines = []; S.instPts = []; S.pkgs = []; S.instHover = null;
    if ($("console-out")) $("console-out").textContent = "";
    if ($("ed-check-msg")) { $("ed-check-msg").classList.add("hidden"); $("ed-check-msg").textContent = ""; }
    try {
      const inst = await B.api(`/api/instances/${id}`);
      if (seq !== S.reqSeq || S.id !== id) return;
      S.cur = inst;
      $("srv-list-view").classList.add("hidden");
      $("srv-detail-view").classList.remove("hidden");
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
      updateInstMeta(inst);
      renderSidebarQuick();
      switchSub(targetSub);
    } catch (e) { B.toast(e.message, true); }
  }

  function updateInstMeta(inst) {
    if ($("is-meta-id")) $("is-meta-id").value = inst.id || "—";
    if ($("is-meta-py")) $("is-meta-py").value = inst.python_bin || "/usr/bin/python3";
    if ($("is-meta-status")) $("is-meta-status").textContent = stInfo(inst.status)[0];
    if ($("is-meta-created")) $("is-meta-created").textContent = inst.created_at ? new Date(inst.created_at * 1000).toLocaleString("ru-RU") : "—";
    if ($("is-meta-updated")) $("is-meta-updated").textContent = inst.updated_at ? new Date(inst.updated_at * 1000).toLocaleString("ru-RU") : "—";
    if ($("is-meta-restarts")) $("is-meta-restarts").textContent = String(inst.restarts || 0);
    if ($("is-meta-res")) $("is-meta-res").textContent = `${inst.cpu_quota_pct || 50}% / ${inst.mem_limit_mb || 256} МБ`;
    if ($("is-meta-disk")) $("is-meta-disk").textContent = `${inst.tasks_max || 64} / ${inst.disk_limit_mb || 1024} МБ`;
    if ($("is-meta-venv")) $("is-meta-venv").textContent = inst.has_venv ? "Изолированный venv" : "Системный Python";
    if ($("is-meta-commit")) $("is-meta-commit").textContent = inst.curr_commit ? inst.curr_commit.slice(0, 8) : "—";
    if ($("is-dl-logs")) $("is-dl-logs").href = `/api/instances/${inst.id}/logs/download`;
    if ($("fm-dl-zip")) $("fm-dl-zip").href = `/api/instances/${inst.id}/files/archive`;
  }

  function closeInstance() {
    if (!confirmDiscardEditor()) return;
    exitEditorFullscreen();
    S.reqSeq++;
    stopLog(); S.id = null; S.cur = null; S.editPath = null; editor.setDirty(false);
    $("srv-detail-view").classList.add("hidden");
    $("srv-list-view").classList.remove("hidden");
    B.setSidebarActive('#side-nav .nav-item[data-tab="servers"]');
    renderSidebarQuick();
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
    updateInstMeta(inst);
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
    if (S.sub === "files" && sub !== "files") { exitEditorFullscreen(); S.editPath = null; editor.setDirty(false); }
    S.sub = sub;
    $("sd-subhead").textContent = ({ console: "console", files: "files", startup: "startup", env: "env", settings: "settings" })[sub] || sub;
    for (const b of $("srv-subnav").querySelectorAll(".it-btn")) b.classList.toggle("active", b.dataset.sub === sub);
    for (const k of ["console", "files", "startup", "env", "settings"]) $(`sub-${k}`).classList.toggle("hidden", k !== sub);
    if (sub !== "console") stopLog();
    if (sub === "console") { startLog(); setTimeout(loadInstHistory, 40); }
    else if (sub === "files") {
      $("fm-editor").classList.add("hidden");
      $("fm-binary").classList.add("hidden");
      $("fm-browser").classList.remove("hidden");
      loadDir(S.cwd);
    }
    else if (sub === "startup") { loadStartupReqs(); loadTasks(); loadPackages(); }
    else if (sub === "env") loadEnv();
  }

  // Console SSE with safe DOM level highlighting
  function renderConsole() {
    const pre = $("console-out");
    const q = S.filter.trim().toLowerCase();
    const rx = LEVEL_RX[S.level] || null;
    const errCount = S.lines.reduce((n, l) => n + (LEVEL_RX.ERROR.test(l) ? 1 : 0), 0);
    if ($("log-err-badge")) {
      $("log-err-badge").textContent = `ERR: ${errCount}`;
      $("log-err-badge").classList.toggle("has-err", errCount > 0);
    }
    const out = S.lines.filter((l) => (!rx || rx.test(l)) && (!q || l.toLowerCase().includes(q)));
    if ($("log-count")) $("log-count").textContent = out.length === S.lines.length ? `${S.lines.length} стр.` : `${out.length} / ${S.lines.length} стр.`;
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

  // File Manager (fast row-click, search, drag-and-drop, binary safety, download)
  function fileBadge(e) {
    if (e.is_dir) return ["DIR", "dir"];
    const ext = (e.ext || "").toLowerCase();
    if (ext === "py" || ext === "pyw") return ["PY", "py"];
    if (["js", "mjs", "ts", "jsx", "tsx"].includes(ext)) return [ext.toUpperCase().slice(0, 3), "py"];
    if (["json", "yml", "yaml", "toml", "ini", "cfg"].includes(ext) || e.name.toLowerCase() === ".env") return [ext ? ext.toUpperCase().slice(0, 4) : "ENV", "cfg"];
    if (["zip", "tar", "gz", "png", "jpg", "jpeg", "webp", "db", "sqlite", "sqlite3", "pyc"].includes(ext)) return [(ext || "BIN").toUpperCase().slice(0, 4), "bin"];
    return [(ext || "TXT").toUpperCase().slice(0, 4), ""];
  }
  function fmtMtime(ts) {
    if (!ts) return "—";
    const dt = new Date(ts * 1000);
    return dt.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) + " " + dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  }
  function showFmErr(msg) {
    const box = $("fm-err");
    if (!msg) { box.classList.add("hidden"); box.textContent = ""; return; }
    box.textContent = msg;
    box.classList.remove("hidden");
  }
  function renderFilesTable() {
    const tb = $("fm-tbody"); tb.textContent = "";
    const q = S.fileQuery.trim().toLowerCase();
    if (S.cwd && !q) {
      const up = S.cwd.includes("/") ? S.cwd.slice(0, S.cwd.lastIndexOf("/")) : "";
      const tr = el("tr", "fm-row"), td = el("td");
      td.colSpan = 4;
      const wrap = el("span", "fm-link mono");
      wrap.append(el("span", "fm-type dir", ".."), document.createTextNode("Назад"));
      td.appendChild(wrap); tr.appendChild(td);
      tr.onclick = () => loadDir(up);
      tb.appendChild(tr);
    }
    const items = S.entries.filter((e) => !q || e.name.toLowerCase().includes(q));
    $("fm-empty-quick").classList.toggle("hidden", S.entries.length > 0 || Boolean(q));
    if (!items.length) {
      const tr = el("tr"), td = el("td", "sub-note", q ? "По запросу ничего не найдено." : "Папка пуста.");
      td.colSpan = 4; tr.appendChild(td); tb.appendChild(tr); return;
    }
    for (const e of items) {
      const tr = el("tr", "fm-row");
      const [tag, tagCls] = fileBadge(e);
      const nameTd = el("td");
      const inner = el("span", "fm-link mono");
      inner.append(el("span", `fm-type ${tagCls}`, tag), document.createTextNode(e.name));
      nameTd.appendChild(inner);
      const timeTd = el("td", "num mono fm-hide-sm sub-note", fmtMtime(e.mtime));
      const sizeTd = el("td", "num mono", e.is_dir ? "—" : B.fmtBytes(e.size, 0));
      const actTd = el("td", "num");
      const acts = el("span", "inline-actions end");
      if (!e.is_dir) {
        const dl = el("a", "outline-btn sm", "↓");
        dl.title = "Скачать";
        dl.href = `/api/instances/${S.id}/file/download?path=${encodeURIComponent(e.path)}`;
        dl.onclick = (ev) => ev.stopPropagation();
        acts.appendChild(dl);
      }
      const ren = el("button", "outline-btn sm", "Имя"); ren.type = "button";
      ren.onclick = async (ev) => {
        ev.stopPropagation();
        const nn = prompt("Новое имя (относительно /app):", e.path);
        if (!nn || nn === e.path) return;
        try { await B.api(`/api/instances/${S.id}/rename`, { method: "POST", json: { old_path: e.path, new_path: nn.trim() } }); loadDir(S.cwd); } catch (err) { showFmErr(err.message); }
      };
      const del = el("button", "outline-btn danger sm", "✕"); del.type = "button";
      del.onclick = async (ev) => {
        ev.stopPropagation();
        if (!confirm(`Удалить ${e.path}?`)) return;
        try { await B.api(`/api/instances/${S.id}/file?path=${encodeURIComponent(e.path)}`, { method: "DELETE" }); loadDir(S.cwd); } catch (err) { showFmErr(err.message); }
      };
      acts.append(ren, del); actTd.appendChild(acts);
      tr.append(nameTd, timeTd, sizeTd, actTd);
      tr.onclick = () => e.is_dir ? loadDir(e.path) : openFile(e.path);
      tb.appendChild(tr);
    }
  }
  async function loadDir(dir = "") {
    const reqId = S.id;
    if (!reqId) return;
    showFmErr("");
    try {
      const r = await B.api(`/api/instances/${reqId}/files?dir=${encodeURIComponent(dir)}`);
      if (S.id !== reqId) return;
      S.cwd = r.cwd || "";
      S.entries = r.entries || [];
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
      renderFilesTable();
    } catch (e) { showFmErr(e.message || "Не удалось открыть каталог"); }
  }
  async function openFile(rel) {
    showFmErr("");
    try {
      const r = await B.api(`/api/instances/${S.id}/file?path=${encodeURIComponent(rel)}`);
      const dlUrl = `/api/instances/${S.id}/file/download?path=${encodeURIComponent(r.path)}`;
      if (r.is_binary) {
        $("bin-path").textContent = r.path;
        $("bin-dl").href = dlUrl;
        $("bin-note").textContent = r.too_large
          ? `Файл слишком большой для редактора (${B.fmtBytes(r.size || 0, 1)}, лимит 512 КБ). Скачай его для локального просмотра.`
          : `Бинарный файл (${B.fmtBytes(r.size || 0, 1)}) — скачай его, чтобы открыть локально.`;
        $("fm-browser").classList.add("hidden");
        $("fm-editor").classList.add("hidden");
        $("fm-binary").classList.remove("hidden");
        return;
      }
      S.editPath = r.path;
      $("ed-path").textContent = r.path;
      $("ed-dl").href = dlUrl;
      if ($("ed-check")) $("ed-check").classList.toggle("hidden", !/\.(py|pyw)$/i.test(r.path));
      if ($("ed-snippets")) $("ed-snippets").classList.toggle("hidden", !/\.(py|pyw)$/i.test(r.path));
      if ($("ed-fmt-json")) $("ed-fmt-json").classList.toggle("hidden", !/\.json$/i.test(r.path));
      if ($("ed-check-msg")) { $("ed-check-msg").classList.add("hidden"); $("ed-check-msg").textContent = ""; }
      $("fm-browser").classList.add("hidden");
      $("fm-binary").classList.add("hidden");
      $("fm-editor").classList.remove("hidden");
      editor.setDocument(r.path, r.content || "");
      $("ed-area").focus();
    } catch (e) { showFmErr(e.message || "Не удалось открыть файл"); }
  }
  async function uploadFileObj(f) {
    if (!f || !S.id) return;
    showFmErr("");
    try {
      if (f.name.toLowerCase().endsWith(".zip")) {
        const r = await B.api(`/api/instances/${S.id}/upload-zip?dir=${encodeURIComponent(S.cwd)}`, { method: "POST", headers: { "Content-Type": "application/zip" }, body: f });
        B.toast(`Распаковано: ${r.extracted}`);
      } else {
        const p = S.cwd ? `${S.cwd}/${f.name}` : f.name;
        await B.api(`/api/instances/${S.id}/upload?path=${encodeURIComponent(p)}`, { method: "POST", body: f });
        B.toast(`Загружен: ${f.name}`);
      }
      loadDir(S.cwd);
    } catch (err) { showFmErr(err.message); }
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
  function renderPackages() {
    const tb = $("pkg-tbody"); if (!tb) return;
    tb.textContent = "";
    const q = (S.pkgQuery || "").trim().toLowerCase();
    const list = S.pkgs.filter((p) => !q || `${p.name} ${p.version}`.toLowerCase().includes(q));
    if ($("pkg-count")) $("pkg-count").textContent = String(S.pkgs.length);
    if (!list.length) {
      const tr = el("tr"), td = el("td", "sub-note", S.pkgs.length ? "Пакет не найден." : "Список пуст или pip недоступен.");
      td.colSpan = 2; tr.appendChild(td); tb.appendChild(tr); return;
    }
    for (const p of list) {
      const tr = el("tr");
      tr.append(el("td", "mono", p.name), el("td", "num mono sub-note", p.version));
      tb.appendChild(tr);
    }
  }
  async function loadPackages() {
    const reqId = S.id;
    if (!reqId || !$("pkg-tbody")) return;
    try {
      const r = await B.api(`/api/instances/${reqId}/packages`);
      if (S.id !== reqId) return;
      S.pkgs = r.packages || [];
      renderPackages();
    } catch { S.pkgs = []; renderPackages(); }
  }
  async function loadEnv() {
    try {
      const r = await B.api(`/api/instances/${S.id}/env`);
      S.env = (r.items || []).map((x) => ({ key: x.key, value: x.is_secret ? "" : x.value, masked: x.masked, is_secret: x.is_secret, keep_existing: x.is_secret }));
      renderEnv();
      if ($("env-raw-area")) $("env-raw-area").value = envItemsToRaw(S.env);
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
  if ($("btn-bulk-restart")) $("btn-bulk-restart").onclick = async () => {
    if (!confirm("Перезапустить все доступные контейнеры?")) return;
    try { const r = await B.api("/api/instances/bulk", { method: "POST", json: { action: "restart_all" } }); B.toast(`Перезапущено: ${r.affected.length}${r.errors.length ? `, ошибок: ${r.errors.length}` : ""}`); refresh(); } catch (e) { B.toast(e.message, true); }
  };
  $("btn-bulk-stop").onclick = async () => {
    try { const r = await B.api("/api/instances/bulk", { method: "POST", json: { action: "stop_all" } }); B.toast(`Остановлено: ${r.affected.length}`); refresh(); } catch (e) { B.toast(e.message, true); }
  };
  $("btn-srv-refresh").onclick = () => { refresh(); B.toast("Обновлено"); };
  $("srv-search").oninput = (e) => {
    S.srvQuery = e.target.value;
    if ($("srv-reset-filters")) $("srv-reset-filters").classList.toggle("hidden", !S.srvQuery && S.srvStatus === "all");
    renderList();
  };
  $("srv-status-filter").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    S.srvStatus = b.dataset.st || "all";
    for (const x of $("srv-status-filter").querySelectorAll("button")) x.classList.toggle("active", x === b);
    if ($("srv-reset-filters")) $("srv-reset-filters").classList.toggle("hidden", !S.srvQuery && S.srvStatus === "all");
    renderList();
  };
  if ($("srv-reset-filters")) $("srv-reset-filters").onclick = () => {
    S.srvQuery = ""; S.srvStatus = "all";
    $("srv-search").value = "";
    for (const x of $("srv-status-filter").querySelectorAll("button")) x.classList.toggle("active", x.dataset.st === "all");
    $("srv-reset-filters").classList.add("hidden");
    renderList();
  };
  if ($("sd-id")) $("sd-id").onclick = async () => {
    if (!S.cur?.id) return;
    try { await navigator.clipboard.writeText(S.cur.id); B.toast(`ID скопирован: ${S.cur.id}`); } catch {}
  };
  if ($("log-err-badge")) $("log-err-badge").onclick = () => {
    S.level = S.level === "ERROR" ? "ALL" : "ERROR";
    if ($("log-level")) $("log-level").value = S.level;
    renderConsole();
  };
  if ($("log-bottom")) $("log-bottom").onclick = () => {
    const pre = $("console-out");
    pre.scrollTo({ top: pre.scrollHeight, behavior: "smooth" });
  };
  $("log-wrap").onchange = (e) => $("console-out").classList.toggle("nowrap", !e.target.checked);
  $("log-copy").onclick = async () => {
    const txt = Array.from($("console-out").querySelectorAll(".log-line")).map((n) => n.textContent).join("\n");
    if (!txt) { B.toast("Лог пуст"); return; }
    try { await navigator.clipboard.writeText(txt); B.toast("Логи скопированы"); } catch { B.toast("Не удалось скопировать", true); }
  };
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
  $("log-clear").onclick = async () => {
    if (!S.id) return;
    try {
      await B.api(`/api/instances/${S.id}/logs/clear`, { method: "POST", json: {} });
      S.lines = [];
      renderConsole();
    } catch (e) { B.toast(e.message, true); }
  };

  $("fm-search").oninput = (e) => { S.fileQuery = e.target.value; renderFilesTable(); };
  $("fm-refresh").onclick = () => { loadDir(S.cwd); B.toast("Файлы обновлены"); };
  $("fm-new-dir").onclick = async () => {
    const n = prompt("Имя папки:"); if (!n || !n.trim()) return;
    try { await B.api(`/api/instances/${S.id}/mkdir`, { method: "POST", json: { path: S.cwd ? `${S.cwd}/${n.trim()}` : n.trim() } }); loadDir(S.cwd); } catch (e) { showFmErr(e.message); }
  };
  $("fm-new-file").onclick = async () => {
    const n = prompt("Имя файла (например bot.py):", "bot.py"); if (!n || !n.trim()) return;
    const p = S.cwd ? `${S.cwd}/${n.trim()}` : n.trim();
    try { await B.api(`/api/instances/${S.id}/file`, { method: "PUT", json: { path: p, content: "" } }); openFile(p); } catch (e) { showFmErr(e.message); }
  };
  $("fm-mk-bot").onclick = async () => {
    const p = S.cwd ? `${S.cwd}/bot.py` : "bot.py";
    try { await B.api(`/api/instances/${S.id}/file`, { method: "PUT", json: { path: p, content: "print('BotDactyl ready')\n" } }); openFile(p); } catch (e) { showFmErr(e.message); }
  };
  $("fm-mk-reqs").onclick = async () => {
    const p = S.cwd ? `${S.cwd}/requirements.txt` : "requirements.txt";
    try { await B.api(`/api/instances/${S.id}/file`, { method: "PUT", json: { path: p, content: "aiogram>=3.13,<4\n" } }); openFile(p); } catch (e) { showFmErr(e.message); }
  };
  $("fm-upload-file").onchange = async (e) => {
    const f = e.target.files?.[0]; e.target.value = "";
    if (f) await uploadFileObj(f);
  };
  $("fm-upload-zip").onchange = async (e) => {
    const f = e.target.files?.[0]; e.target.value = "";
    if (f) await uploadFileObj(f);
  };
  const dz = $("fm-browser");
  const hint = $("fm-drop-hint");
  let dragDepth = 0;
  dz.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; dz.classList.add("drag-over"); hint.classList.remove("hidden"); });
  dz.addEventListener("dragover", (e) => { e.preventDefault(); });
  dz.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) { dz.classList.remove("drag-over"); hint.classList.add("hidden"); } });
  dz.addEventListener("drop", async (e) => {
    e.preventDefault(); dragDepth = 0; dz.classList.remove("drag-over"); hint.classList.add("hidden");
    const files = Array.from(e.dataTransfer?.files || []);
    for (const f of files) await uploadFileObj(f);
  });
  $("bin-back").onclick = () => { $("fm-binary").classList.add("hidden"); $("fm-browser").classList.remove("hidden"); loadDir(S.cwd); };
  $("fm-git-btn").onclick = async () => {
    const url = prompt("Публичный Git HTTPS URL:"); if (!url || !url.trim()) return;
    try { const r = await B.api(`/api/instances/${S.id}/clone`, { method: "POST", json: { git_url: url.trim() } }); B.toast(`Склонировано файлов: ${r.copied}`); loadDir(S.cwd); } catch (err) { showFmErr(err.message); }
  };
  $("ed-back").onclick = () => {
    if (!confirmDiscardEditor()) return;
    exitEditorFullscreen();
    S.editPath = null; editor.setDirty(false);
    $("fm-editor").classList.add("hidden"); $("fm-browser").classList.remove("hidden"); loadDir(S.cwd);
  };
  $("ed-save").onclick = saveFile;
  if ($("ed-check")) $("ed-check").onclick = async () => {
    if (!S.id || !S.editPath) return;
    const msg = $("ed-check-msg");
    try {
      const r = await B.api(`/api/instances/${S.id}/file/check`, { method: "POST", json: { path: S.editPath, content: editor.getValue() } });
      if (r.ok) {
        msg.className = "alert alert-ok";
        msg.textContent = `✓ ${r.message || "Синтаксис Python корректен"}`;
      } else {
        msg.className = "alert alert-err";
        msg.textContent = r.line ? `✗ Строка ${r.line}, кол. ${r.col || 1}: ${r.error}` : `✗ ${r.error}`;
        if (r.line && typeof editor.scrollToLine === "function") {
          editor.scrollToLine(r.line, r.col || 1);
        }
      }
      msg.classList.remove("hidden");
    } catch (e) { B.toast(e.message, true); }
  };
  if ($("pkg-search")) $("pkg-search").oninput = (e) => { S.pkgQuery = e.target.value; renderPackages(); };
  if ($("pkg-freeze")) $("pkg-freeze").onclick = async () => {
    if (!S.pkgs.length) { B.toast("Список пакетов пуст"); return; }
    const txt = S.pkgs.map((p) => `${p.name}==${p.version}`).join("\n") + "\n";
    try { await navigator.clipboard.writeText(txt); B.toast("pip freeze скопирован"); } catch { B.toast("Не удалось скопировать", true); }
  };
  if ($("pkg-refresh")) $("pkg-refresh").onclick = () => { loadPackages(); B.toast("Список пакетов обновлён"); };
  const PY_SNIPPETS = {
    aiogram: 'import asyncio\nimport os\nfrom aiogram import Bot, Dispatcher, types\n\n\nasync def main() -> None:\n    bot = Bot(token=os.environ["BOT_TOKEN"])\n    dp = Dispatcher()\n\n    @dp.message()\n    async def echo(message: types.Message) -> None:\n        await message.answer(message.text or "OK")\n\n    await dp.start_polling(bot)\n\n\nif __name__ == "__main__":\n    asyncio.run(main())\n',
    logging: 'import logging\n\nlogging.basicConfig(\n    level=logging.INFO,\n    format="%(asctime)s %(levelname)s %(name)s: %(message)s",\n)\nlogger = logging.getLogger(__name__)\n',
    dotenv: 'import os\nfrom pathlib import Path\n\n\ndef load_env(path: str = ".env") -> None:\n    p = Path(path)\n    if not p.is_file():\n        return\n    for line in p.read_text(encoding="utf-8").splitlines():\n        line = line.strip()\n        if line and not line.startswith("#") and "=" in line:\n            k, v = line.split("=", 1)\n            os.environ.setdefault(k.strip(), v.strip().strip(\'"\\\'\'))\n',
    asyncio: 'import asyncio\n\n\nasync def main() -> None:\n    print("Started")\n\n\nif __name__ == "__main__":\n    asyncio.run(main())\n',
  };
  if ($("ed-snippets")) $("ed-snippets").onchange = (e) => {
    const key = e.target.value; e.target.value = "";
    const code = PY_SNIPPETS[key];
    if (!code) return;
    if (typeof editor.insertAtCursor === "function") editor.insertAtCursor(code);
    B.toast(`Сниппет вставлен: ${key}`);
  };
  if ($("ed-fmt-json")) $("ed-fmt-json").onclick = () => {
    const msg = $("ed-check-msg");
    try {
      const pretty = JSON.stringify(JSON.parse(editor.getValue()), null, 2) + "\n";
      if (typeof editor.replaceContent === "function") editor.replaceContent(pretty, 0, 0);
      msg.className = "alert alert-ok"; msg.textContent = "✓ JSON отформатирован"; msg.classList.remove("hidden");
    } catch (err) {
      msg.className = "alert alert-err"; msg.textContent = `✗ Ошибка JSON: ${err.message}`; msg.classList.remove("hidden");
    }
  };
  if ($("ed-wrap")) $("ed-wrap").onchange = (e) => {
    const sh = document.querySelector("#fm-editor .ide-shell");
    if (sh) sh.classList.toggle("wrap", e.target.checked);
  };
  if ($("ed-fullscreen")) $("ed-fullscreen").onclick = () => {
    const card = $("fm-editor");
    const on = card.classList.toggle("fullscreen");
    $("ed-fullscreen").textContent = on ? "✕" : "⛶";
    $("ed-fullscreen").title = on ? "Выйти из полного экрана (Esc)" : "Развернуть редактор";
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("fm-editor")?.classList.contains("fullscreen")) {
      $("fm-editor").classList.remove("fullscreen");
      if ($("ed-fullscreen")) $("ed-fullscreen").textContent = "⛶";
    }
  });
  if ($("env-copy-example")) $("env-copy-example").onclick = async () => {
    const items = S.envMode === "raw" ? parseRawEnv($("env-raw-area").value) : S.env;
    const tpl = items.filter((it) => it.key).map((it) => `${it.key}=${it.is_secret ? "" : it.value}`).join("\n");
    if (!tpl) { B.toast("Переменных пока нет"); return; }
    try { await navigator.clipboard.writeText(tpl + "\n"); B.toast("Шаблон .env.example скопирован (без секретов)"); } catch { B.toast("Не удалось скопировать", true); }
  };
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

  function envItemsToRaw(items) {
    return items.filter((it) => it.key).map((it) => `${it.key}=${it.keep_existing ? "__KEEP__" : it.value}`).join("\n");
  }
  function parseRawEnv(text) {
    const out = [];
    for (const raw of String(text || "").split(/\r?\n/)) {
      const ln = raw.trim();
      if (!ln || ln.startsWith("#") || !ln.includes("=")) continue;
      const idx = ln.indexOf("=");
      const key = ln.slice(0, idx).trim();
      let val = ln.slice(idx + 1).trim();
      if (val.length >= 2 && (val[0] === '"' || val[0] === "'") && val[val.length - 1] === val[0]) val = val.slice(1, -1);
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;
      if (val === "__KEEP__") out.push({ key, value: "", masked: "", is_secret: isSecretKey(key), keep_existing: true });
      else out.push({ key, value: val, masked: "", is_secret: isSecretKey(key), keep_existing: false });
    }
    return out;
  }
  function setEnvMode(mode) {
    if (mode === S.envMode) return;
    if (mode === "raw") {
      $("env-raw-area").value = envItemsToRaw(S.env);
    } else {
      S.env = parseRawEnv($("env-raw-area").value);
      renderEnv();
    }
    S.envMode = mode;
    for (const b of $("env-mode").querySelectorAll("button")) b.classList.toggle("active", b.dataset.m === mode);
    $("env-table-wrap").classList.toggle("hidden", mode !== "table");
    $("env-raw-wrap").classList.toggle("hidden", mode !== "raw");
    $("env-add").classList.toggle("hidden", mode !== "table");
  }
  $("env-mode").onclick = (e) => { const b = e.target.closest("button"); if (b) setEnvMode(b.dataset.m); };
  $("env-add").onclick = () => { S.env.push({ key: "", value: "", masked: "", is_secret: false, keep_existing: false }); renderEnv(); };
  $("env-save").onclick = async () => {
    const items = S.envMode === "raw" ? parseRawEnv($("env-raw-area").value) : S.env;
    try {
      await B.api(`/api/instances/${S.id}/env`, { method: "PUT", json: { items } });
      B.toast(".env сохранён");
      await loadEnv();
      if (S.envMode === "raw") $("env-raw-area").value = envItemsToRaw(S.env);
    } catch (e) { B.toast(e.message, true); }
  };

  $("is-save").onclick = async () => {
    try { const r = await B.api(`/api/instances/${S.id}`, { method: "PATCH", json: { name: $("is-name").value.trim(), description: $("is-desc").value.trim() } }); S.cur = r; renderHeader(r); updateInstMeta(r); B.toast("Сохранено"); } catch (e) { B.toast(e.message, true); }
  };
  if ($("is-clear-logs")) $("is-clear-logs").onclick = async () => {
    if (!S.id) return;
    await B.api(`/api/instances/${S.id}/logs/clear`, { method: "POST", json: {} });
    S.lines = []; renderConsole(); B.toast("Логи очищены");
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
