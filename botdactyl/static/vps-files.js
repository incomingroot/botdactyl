(() => {
  "use strict";
  const B = window.BD;
  const $ = B.$;
  const el = B.el;

  const V = {
    sub: "telemetry",
    cwd: "/",
    parent: "",
    entries: [],
    roots: [],
    query: "",
    showHidden: true,
    editPath: null,
    mode: "",
  };

  const editor = (typeof window.BDCodeEditor === "function" && $("vfm-ed-area"))
    ? new window.BDCodeEditor({
        textarea: $("vfm-ed-area"),
        highlight: $("vfm-ed-highlight"),
        gutter: $("vfm-ed-gutter"),
        activeLine: $("vfm-ed-active-line"),
        langBadge: $("vfm-ed-lang"),
        cursorInfo: $("vfm-ed-cursor"),
        sizeInfo: $("vfm-ed-size"),
        dirtyDot: $("vfm-ed-dirty"),
        onSave: () => saveFile(),
      })
    : {
        dirty: false,
        setDocument(_p, c) { if ($("vfm-ed-area")) $("vfm-ed-area").value = c || ""; },
        markSaved() { this.dirty = false; },
        setDirty(f) { this.dirty = Boolean(f); },
        getValue() { return $("vfm-ed-area") ? $("vfm-ed-area").value : ""; },
      };

  function confirmDiscard() {
    if (!V.editPath || !editor.dirty) return true;
    return confirm("Есть несохранённые изменения в файле VPS. Покинуть редактор?");
  }

  function exitFullscreen() {
    const card = $("vfm-editor");
    if (card) card.classList.remove("fullscreen");
    if ($("vfm-ed-fullscreen")) {
      $("vfm-ed-fullscreen").textContent = "⛶";
      $("vfm-ed-fullscreen").title = "Развернуть редактор";
    }
  }

  function showErr(msg) {
    const box = $("vfm-err");
    if (!box) return;
    if (!msg) { box.classList.add("hidden"); box.textContent = ""; return; }
    box.textContent = msg;
    box.classList.remove("hidden");
  }

  function fileBadge(e) {
    if (e.is_link && !e.is_dir) return ["LNK", "lnk"];
    if (e.is_dir) return [e.is_link ? "DLK" : "DIR", "dir"];
    const ext = (e.ext || "").toLowerCase();
    const nm = (e.name || "").toLowerCase();
    if (ext === "py" || ext === "pyw" || ["js", "mjs", "ts", "jsx", "tsx"].includes(ext)) return [ext.toUpperCase().slice(0, 4), "py"];
    if (["sh", "bash"].includes(ext)) return ["SH", "sh"];
    if (["json", "yml", "yaml", "toml", "ini", "cfg", "conf", "service", "path", "timer", "env"].includes(ext) || nm === "caddyfile" || nm === ".env") {
      return [(ext || (nm === "caddyfile" ? "CAD" : "ENV")).toUpperCase().slice(0, 4), "cfg"];
    }
    if (["zip", "tar", "gz", "xz", "bz2", "png", "jpg", "jpeg", "webp", "db", "sqlite", "sqlite3", "pyc", "so", "bin", "woff2"].includes(ext)) {
      return [(ext || "BIN").toUpperCase().slice(0, 4), "bin"];
    }
    return [(ext || "TXT").toUpperCase().slice(0, 4), ""];
  }

  function fmtMtime(ts) {
    if (!ts) return "—";
    const dt = new Date(ts * 1000);
    return dt.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) + " " + dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  }

  function joinPath(dir, name) {
    const clean = String(name || "").trim();
    if (!clean) return dir;
    if (clean.startsWith("/")) return clean;
    return dir === "/" ? `/${clean}` : `${dir}/${clean}`;
  }

  function renderRoots() {
    const wrap = $("vfm-roots");
    if (!wrap) return;
    wrap.textContent = "";
    for (const r of V.roots) {
      const b = el("button", `vfm-root-chip mono${V.cwd === r ? " active" : ""}`, r);
      b.type = "button";
      b.onclick = () => loadDir(r);
      wrap.appendChild(b);
    }
  }

  function renderCrumbs() {
    const cb = $("vfm-crumbs");
    if (!cb) return;
    cb.textContent = "";
    const rootBtn = el("button", "crumb", "/");
    rootBtn.type = "button";
    rootBtn.onclick = () => loadDir("/");
    cb.appendChild(rootBtn);
    if (V.cwd && V.cwd !== "/") {
      let acc = "";
      for (const seg of V.cwd.split("/").filter(Boolean)) {
        acc += `/${seg}`;
        cb.appendChild(el("span", "", "/"));
        const target = acc;
        const b = el("button", "crumb", seg);
        b.type = "button";
        b.onclick = () => loadDir(target);
        cb.appendChild(b);
      }
    }
  }

  function renderTable() {
    const tb = $("vfm-tbody");
    if (!tb) return;
    tb.textContent = "";
    const q = V.query.trim().toLowerCase();
    if (V.cwd !== "/" && !q) {
      const tr = el("tr", "fm-row");
      const td = el("td");
      td.colSpan = 5;
      const inner = el("span", "fm-link mono");
      inner.append(el("span", "fm-type dir", ".."), document.createTextNode("Наверх"));
      td.appendChild(inner);
      tr.appendChild(td);
      tr.onclick = () => loadDir(V.parent || "/");
      tb.appendChild(tr);
    }
    const items = V.entries.filter((e) => !q || e.name.toLowerCase().includes(q));
    if (!items.length) {
      const tr = el("tr");
      const td = el("td", "sub-note", q ? "По запросу ничего не найдено." : "Каталог пуст.");
      td.colSpan = 5;
      tr.appendChild(td);
      tb.appendChild(tr);
      return;
    }
    for (const e of items) {
      const tr = el("tr", "fm-row");
      const [tag, tagCls] = fileBadge(e);
      const nameTd = el("td");
      const inner = el("span", "fm-link mono");
      inner.append(el("span", `fm-type ${tagCls}`, tag), document.createTextNode(e.name));
      if (e.is_link && e.link_target) {
        inner.appendChild(el("span", "sub-note vfm-link-target", ` -> ${e.link_target}`));
      }
      if (e.protected) {
        inner.title = "Системный или защищённый объект";
      }
      nameTd.appendChild(inner);

      const permTd = el("td", "num mono fm-hide-sm sub-note", `${e.mode || "—"} ${e.owner || ""}:${e.group || ""}`);
      const timeTd = el("td", "num mono fm-hide-sm sub-note", fmtMtime(e.mtime));
      const sizeTd = el("td", "num mono", e.is_dir ? "—" : B.fmtBytes(e.size, 0));

      const actTd = el("td", "num");
      const acts = el("span", "inline-actions end");
      if (!e.is_dir && !e.protected) {
        const dl = el("a", "outline-btn sm", "↓");
        dl.title = "Скачать файл";
        dl.href = `/api/vps/file/download?path=${encodeURIComponent(e.path)}`;
        dl.onclick = (ev) => ev.stopPropagation();
        acts.appendChild(dl);
      }
      if (!e.is_link && !e.protected) {
        const ch = el("button", "outline-btn sm fm-hide-sm", "chmod");
        ch.type = "button";
        ch.title = "Изменить права доступа (например 0644 или 0755)";
        ch.onclick = async (ev) => {
          ev.stopPropagation();
          const m = prompt(`Права для ${e.path} (восьмеричный формат):`, e.mode || "0644");
          if (!m || m.trim() === e.mode) return;
          try {
            await B.api("/api/vps/files/chmod", { method: "POST", json: { path: e.path, mode: m.trim() } });
            B.toast(`Права обновлены: ${m.trim()}`);
            loadDir(V.cwd);
          } catch (err) { showErr(err.message); }
        };
        acts.appendChild(ch);
      }
      if (!e.protected) {
        const ren = el("button", "outline-btn sm", "Имя");
        ren.type = "button";
        ren.onclick = async (ev) => {
          ev.stopPropagation();
          const nn = prompt("Новый полный путь или имя:", e.path);
          if (!nn || nn.trim() === e.path) return;
          const dst = nn.trim().startsWith("/") ? nn.trim() : joinPath(V.cwd, nn.trim());
          try {
            await B.api("/api/vps/files/rename", { method: "POST", json: { old_path: e.path, new_path: dst } });
            B.toast("Переименовано");
            loadDir(V.cwd);
          } catch (err) { showErr(err.message); }
        };
        const del = el("button", "outline-btn danger sm", "✕");
        del.type = "button";
        del.title = "Удалить";
        del.onclick = async (ev) => {
          ev.stopPropagation();
          if (!confirm(`Удалить с VPS: ${e.path}?`)) return;
          try {
            await B.api(`/api/vps/file?path=${encodeURIComponent(e.path)}`, { method: "DELETE" });
            B.toast("Удалено");
            loadDir(V.cwd);
          } catch (err) { showErr(err.message); }
        };
        acts.append(ren, del);
      } else {
        acts.appendChild(el("span", "sub-note mono", "защ."));
      }
      actTd.appendChild(acts);
      tr.append(nameTd, permTd, timeTd, sizeTd, actTd);
      tr.onclick = () => e.is_dir ? loadDir(e.path) : openFile(e.path);
      tb.appendChild(tr);
    }
  }

  async function loadDir(dir = V.cwd) {
    showErr("");
    if (B.getRole && B.getRole() !== "admin") {
      showErr("Файловый менеджер VPS доступен только администратору.");
      return;
    }
    try {
      const target = (dir || "/").trim() || "/";
      const r = await B.api(`/api/vps/files?dir=${encodeURIComponent(target)}&hidden=${V.showHidden ? "1" : "0"}`);
      V.cwd = r.cwd || "/";
      V.parent = r.parent || "";
      V.entries = r.entries || [];
      V.roots = r.quick_roots || [];
      V.mode = r.mode || "";
      if ($("vfm-path-input")) $("vfm-path-input").value = V.cwd;
      if ($("vfm-mode")) $("vfm-mode").textContent = V.mode === "helper" ? "root-helper" : "direct";
      if ($("vfm-trunc-note")) $("vfm-trunc-note").classList.toggle("hidden", !r.truncated);
      $("vfm-editor").classList.add("hidden");
      $("vfm-binary").classList.add("hidden");
      $("vfm-browser").classList.remove("hidden");
      renderRoots();
      renderCrumbs();
      renderTable();
    } catch (err) {
      if (err.data && err.data.is_file) {
        openFile(dir);
        return;
      }
      showErr(err.message || "Не удалось открыть каталог VPS");
    }
  }

  async function openFile(absPath) {
    showErr("");
    try {
      const r = await B.api(`/api/vps/file?path=${encodeURIComponent(absPath)}`);
      const dlUrl = `/api/vps/file/download?path=${encodeURIComponent(r.path)}`;
      if (r.is_binary) {
        $("vfm-bin-path").textContent = r.path;
        $("vfm-bin-dl").href = dlUrl;
        $("vfm-bin-note").textContent = r.too_large
          ? `Файл слишком большой для редактора (${B.fmtBytes(r.size || 0, 1)}, лимит 512 КБ). Скачайте его локально.`
          : `Бинарный файл (${B.fmtBytes(r.size || 0, 1)}) — скачайте его для локального просмотра.`;
        $("vfm-browser").classList.add("hidden");
        $("vfm-editor").classList.add("hidden");
        $("vfm-binary").classList.remove("hidden");
        return;
      }
      V.editPath = r.path;
      $("vfm-ed-path").textContent = r.path;
      $("vfm-ed-dl").href = dlUrl;
      $("vfm-browser").classList.add("hidden");
      $("vfm-binary").classList.add("hidden");
      $("vfm-editor").classList.remove("hidden");
      editor.setDocument(r.path, r.content || "");
      $("vfm-ed-area").focus();
    } catch (err) {
      showErr(err.message || "Не удалось открыть файл VPS");
    }
  }

  async function saveFile() {
    if (!V.editPath) return;
    try {
      await B.api("/api/vps/file", { method: "PUT", json: { path: V.editPath, content: editor.getValue() } });
      editor.markSaved();
      B.toast(`Сохранено: ${V.editPath}`);
    } catch (err) {
      B.toast(err.message || "Ошибка сохранения", true);
    }
  }

  async function uploadFileObj(f) {
    if (!f) return;
    showErr("");
    try {
      const dst = joinPath(V.cwd, f.name);
      await B.api(`/api/vps/files/upload?path=${encodeURIComponent(dst)}`, { method: "POST", body: f });
      B.toast(`Загружен: ${f.name}`);
      loadDir(V.cwd);
    } catch (err) {
      showErr(err.message || "Ошибка загрузки файла");
    }
  }

  function switchVpsSub(target) {
    if (target === "files" && B.getRole && B.getRole() !== "admin") {
      B.toast("Доступно только администратору", true);
      return;
    }
    if (V.sub === "files" && target !== "files") {
      if (!confirmDiscard()) return;
      exitFullscreen();
    }
    V.sub = target;
    const nav = $("vps-subnav");
    if (nav) {
      for (const b of nav.querySelectorAll(".it-btn")) b.classList.toggle("active", b.dataset.vpssub === target);
    }
    if ($("vpssub-telemetry")) $("vpssub-telemetry").classList.toggle("hidden", target !== "telemetry");
    if ($("vpssub-files")) $("vpssub-files").classList.toggle("hidden", target !== "files");
    if (target === "files") {
      loadDir(V.cwd);
    } else if (B.redrawVpsCharts) {
      setTimeout(B.redrawVpsCharts, 30);
    }
  }

  B.switchVpsSub = switchVpsSub;
  B.openVpsFiles = (dir = null) => {
    B.switchTab("vps");
    if (dir) V.cwd = dir;
    switchVpsSub("files");
  };
  B.onVpsTabOpen = () => {
    if (V.sub === "files" && B.getRole && B.getRole() === "admin") loadDir(V.cwd);
    else if (V.sub !== "telemetry") switchVpsSub("telemetry");
  };

  if ($("vps-subnav")) {
    $("vps-subnav").onclick = (e) => {
      const b = e.target.closest(".it-btn");
      if (b && b.dataset.vpssub) switchVpsSub(b.dataset.vpssub);
    };
  }
  if ($("vfm-path-form")) {
    $("vfm-path-form").onsubmit = (e) => {
      e.preventDefault();
      const val = ($("vfm-path-input").value || "/").trim() || "/";
      loadDir(val);
    };
  }
  if ($("vfm-search")) $("vfm-search").oninput = (e) => { V.query = e.target.value; renderTable(); };
  if ($("vfm-hidden")) $("vfm-hidden").onchange = (e) => { V.showHidden = Boolean(e.target.checked); loadDir(V.cwd); };
  if ($("vfm-refresh")) $("vfm-refresh").onclick = () => { loadDir(V.cwd); B.toast("Каталог VPS обновлён"); };
  if ($("vfm-new-dir")) $("vfm-new-dir").onclick = async () => {
    const n = prompt("Имя новой папки:");
    if (!n || !n.trim()) return;
    try {
      await B.api("/api/vps/files/mkdir", { method: "POST", json: { path: joinPath(V.cwd, n.trim()) } });
      B.toast("Папка создана");
      loadDir(V.cwd);
    } catch (err) { showErr(err.message); }
  };
  if ($("vfm-new-file")) $("vfm-new-file").onclick = async () => {
    const n = prompt("Имя файла:", "config.conf");
    if (!n || !n.trim()) return;
    const p = joinPath(V.cwd, n.trim());
    try {
      await B.api("/api/vps/file", { method: "PUT", json: { path: p, content: "" } });
      openFile(p);
    } catch (err) { showErr(err.message); }
  };
  if ($("vfm-upload-file")) $("vfm-upload-file").onchange = async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) await uploadFileObj(f);
  };
  const dz = $("vfm-browser");
  const hint = $("vfm-drop-hint");
  if (dz && hint) {
    let dragDepth = 0;
    dz.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; dz.classList.add("drag-over"); hint.classList.remove("hidden"); });
    dz.addEventListener("dragover", (e) => { e.preventDefault(); });
    dz.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) { dz.classList.remove("drag-over"); hint.classList.add("hidden"); } });
    dz.addEventListener("drop", async (e) => {
      e.preventDefault(); dragDepth = 0; dz.classList.remove("drag-over"); hint.classList.add("hidden");
      const files = Array.from(e.dataTransfer?.files || []);
      for (const f of files) await uploadFileObj(f);
    });
  }
  if ($("vfm-bin-back")) $("vfm-bin-back").onclick = () => {
    $("vfm-binary").classList.add("hidden");
    $("vfm-browser").classList.remove("hidden");
    loadDir(V.cwd);
  };
  if ($("vfm-ed-back")) $("vfm-ed-back").onclick = () => {
    if (!confirmDiscard()) return;
    exitFullscreen();
    V.editPath = null;
    editor.setDirty(false);
    $("vfm-editor").classList.add("hidden");
    $("vfm-browser").classList.remove("hidden");
    loadDir(V.cwd);
  };
  if ($("vfm-ed-save")) $("vfm-ed-save").onclick = saveFile;
  if ($("vfm-ed-wrap")) $("vfm-ed-wrap").onchange = (e) => {
    const sh = document.querySelector("#vfm-editor .ide-shell");
    if (sh) sh.classList.toggle("wrap", e.target.checked);
  };
  if ($("vfm-ed-fullscreen")) $("vfm-ed-fullscreen").onclick = () => {
    const card = $("vfm-editor");
    const on = card.classList.toggle("fullscreen");
    $("vfm-ed-fullscreen").textContent = on ? "✕" : "⛶";
    $("vfm-ed-fullscreen").title = on ? "Выйти из полного экрана (Esc)" : "Развернуть редактор";
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("vfm-editor")?.classList.contains("fullscreen")) exitFullscreen();
  });
})();
