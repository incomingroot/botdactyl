(() => {
  "use strict";
  const B = window.BD;
  const $ = B.$;
  const el = B.el;

  const S = { list: [], id: null, cur: null, sub: "console", poll: null, logSSE: null, lines: [], filter: "", cwd: "", editPath: null, env: [] };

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
    stopLog();
    S.id = id; S.cwd = ""; S.editPath = null;
    try {
      const inst = await B.api(`/api/instances/${id}`);
      S.cur = inst;
      $("srv-list-view").classList.add("hidden");
      $("srv-detail-view").classList.remove("hidden");
      $("nav-inst-section").classList.remove("hidden");
      $("nav-inst-label").textContent = inst.name.toUpperCase();
      $("nav-quick-list").textContent = "";
      renderHeader(inst);
      updateLiveStats(inst);
      $("su-cmd").value = inst.startup_cmd;
      $("su-autorestart").checked = Boolean(inst.auto_restart);
      $("is-name").value = inst.name;
      $("is-desc").value = inst.description || "";
      switchSub("console");
    } catch (e) { B.toast(e.message, true); }
  }

  function closeInstance() {
    stopLog(); S.id = null; S.cur = null;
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
    if (!S.id) return;
    try {
      const r = await B.api(`/api/instances/${S.id}/${act}`, { method: "POST", json: {} });
      S.cur = r; renderHeader(r); updateLiveStats(r); refresh();
    } catch (e) { B.toast(e.message, true); }
  }

  function switchSub(sub) {
    S.sub = sub;
    $("sd-subhead").textContent = ({ console: "console", files: "files", startup: "startup", env: "env", settings: "settings" })[sub] || sub;
    for (const b of $("srv-subnav").querySelectorAll(".it-btn")) b.classList.toggle("active", b.dataset.sub === sub);
    for (const k of ["console", "files", "startup", "env", "settings"]) $(`sub-${k}`).classList.toggle("hidden", k !== sub);
    if (S.id) B.setSidebarActive(`#nav-inst-section .nav-item[data-sub="${sub}"]`);
    if (sub !== "console") stopLog();
    if (sub === "console") startLog();
    else if (sub === "files") { $("fm-editor").classList.add("hidden"); $("fm-browser").classList.remove("hidden"); loadDir(S.cwd); }
    else if (sub === "startup") loadStartupReqs();
    else if (sub === "env") loadEnv();
  }

  // Console SSE
  function renderConsole() {
    const pre = $("console-out");
    const q = S.filter.trim().toLowerCase();
    const out = q ? S.lines.filter((l) => l.toLowerCase().includes(q)) : S.lines;
    pre.textContent = out.length ? out.join("\n") : "Консоль пуста. Нажми Start для запуска контейнера.";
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
      $("ed-path").textContent = r.path; $("ed-area").value = r.content;
      $("fm-browser").classList.add("hidden"); $("fm-editor").classList.remove("hidden");
    } catch (e) { B.toast(e.message, true); }
  }
  async function saveFile() {
    if (!S.id || !S.editPath) return;
    try {
      await B.api(`/api/instances/${S.id}/file`, { method: "PUT", json: { path: S.editPath, content: $("ed-area").value } });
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
  function renderEnv() {
    const w = $("env-rows"); w.textContent = "";
    if (!S.env.length) { w.appendChild(el("p", "sub-note", "Переменных пока нет. Добавь, например, BOT_TOKEN.")); return; }
    S.env.forEach((it, i) => {
      const r = el("div", "env-row");
      const k = el("input", "mono"); k.placeholder = "BOT_TOKEN"; k.value = it.key; k.oninput = () => { it.key = k.value.trim(); };
      const v = el("input", "mono"); v.type = it.is_secret ? "password" : "text"; v.placeholder = it.keep_existing && it.masked ? `Скрыто (${it.masked})` : "значение"; v.value = it.value;
      v.oninput = () => { it.value = v.value; it.keep_existing = false; };
      const d = el("button", "outline-btn danger sm", "✕"); d.type = "button"; d.onclick = () => { S.env.splice(i, 1); renderEnv(); };
      r.append(k, v, d); w.appendChild(r);
    });
  }

  // Bindings
  const openCreate = () => { $("cm-form").reset(); $("cm-cmd").value = "python bot.py"; $("cm-err").classList.add("hidden"); $("create-modal").classList.remove("hidden"); };
  const closeCreate = () => $("create-modal").classList.add("hidden");
  B.openCreateModal = openCreate;
  B.onInstanceSub = (sub) => { if (S.id) switchSub(sub); };

  $("btn-srv-refresh").onclick = () => { refresh(); B.toast("Обновлено"); };
  $("btn-open-create").onclick = openCreate;
  $("cm-close").onclick = $("cm-cancel").onclick = closeCreate;
  $("create-modal").onclick = (e) => { if (e.target === $("create-modal")) closeCreate(); };
  $("cm-form").onsubmit = async (e) => {
    e.preventDefault(); $("cm-err").classList.add("hidden"); $("cm-submit").disabled = true;
    try {
      const inst = await B.api("/api/instances", { method: "POST", json: { name: $("cm-name").value.trim(), description: $("cm-desc").value.trim(), startup_cmd: $("cm-cmd").value.trim(), git_url: $("cm-git").value.trim(), auto_restart: $("cm-auto").checked } });
      closeCreate(); await refresh(); openInstance(inst.id); B.toast("Сервер создан");
    } catch (err) { $("cm-err").textContent = err.message; $("cm-err").classList.remove("hidden"); } finally { $("cm-submit").disabled = false; }
  };

  $("btn-back").onclick = closeInstance;
  $("pwr-start").onclick = () => power("start");
  $("pwr-restart").onclick = () => power("restart");
  $("pwr-stop").onclick = () => power("stop");
  $("pwr-kill").onclick = () => confirm("Принудительно завершить процесс (SIGKILL)?") && power("kill");
  $("srv-subnav").onclick = (e) => { const b = e.target.closest(".it-btn"); if (b) switchSub(b.dataset.sub); };
  $("log-filter").oninput = (e) => { S.filter = e.target.value; renderConsole(); };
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
  $("ed-back").onclick = () => { $("fm-editor").classList.add("hidden"); $("fm-browser").classList.remove("hidden"); loadDir(S.cwd); };
  $("ed-save").onclick = saveFile;
  $("ed-area").onkeydown = (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); saveFile(); }
    if (e.key === "Tab") { e.preventDefault(); const a = e.target, s = a.selectionStart, end = a.selectionEnd; a.value = a.value.slice(0, s) + "    " + a.value.slice(end); a.selectionStart = a.selectionEnd = s + 4; }
  };

  $("su-save").onclick = async () => {
    try { const r = await B.api(`/api/instances/${S.id}`, { method: "PATCH", json: { startup_cmd: $("su-cmd").value.trim(), auto_restart: $("su-autorestart").checked } }); S.cur = r; renderHeader(r); B.toast("Startup сохранён"); } catch (e) { B.toast(e.message, true); }
  };
  $("su-install").onclick = async () => {
    try { const r = await B.api(`/api/instances/${S.id}/packages`, { method: "POST", json: { requirements: $("su-reqs").value } }); B.toast(r.message); if (r.started) switchSub("console"); } catch (e) { B.toast(e.message, true); }
  };

  $("env-add").onclick = () => { S.env.push({ key: "", value: "", masked: "", is_secret: false, keep_existing: false }); renderEnv(); };
  $("env-save").onclick = async () => {
    try { await B.api(`/api/instances/${S.id}/env`, { method: "PUT", json: { items: S.env } }); B.toast(".env сохранён"); loadEnv(); } catch (e) { B.toast(e.message, true); }
  };

  $("is-save").onclick = async () => {
    try { const r = await B.api(`/api/instances/${S.id}`, { method: "PATCH", json: { name: $("is-name").value.trim(), description: $("is-desc").value.trim() } }); S.cur = r; renderHeader(r); $("nav-inst-label").textContent = r.name.toUpperCase(); B.toast("Сохранено"); } catch (e) { B.toast(e.message, true); }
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
