(() => {
  "use strict";

  const LANG_MAP = {
    py: { id: "python", label: "Python", comment: "#", indent: 4 },
    pyw: { id: "python", label: "Python", comment: "#", indent: 4 },
    js: { id: "js", label: "JavaScript", comment: "//", indent: 2 },
    mjs: { id: "js", label: "JavaScript", comment: "//", indent: 2 },
    cjs: { id: "js", label: "JavaScript", comment: "//", indent: 2 },
    ts: { id: "js", label: "TypeScript", comment: "//", indent: 2 },
    tsx: { id: "js", label: "TSX", comment: "//", indent: 2 },
    jsx: { id: "js", label: "JSX", comment: "//", indent: 2 },
    json: { id: "json", label: "JSON", comment: "", indent: 2 },
    html: { id: "html", label: "HTML", comment: "", indent: 2 },
    htm: { id: "html", label: "HTML", comment: "", indent: 2 },
    xml: { id: "html", label: "XML", comment: "", indent: 2 },
    svg: { id: "html", label: "SVG", comment: "", indent: 2 },
    css: { id: "css", label: "CSS", comment: "", indent: 2 },
    sh: { id: "sh", label: "Shell", comment: "#", indent: 2 },
    bash: { id: "sh", label: "Bash", comment: "#", indent: 2 },
    yml: { id: "cfg", label: "YAML", comment: "#", indent: 2 },
    yaml: { id: "cfg", label: "YAML", comment: "#", indent: 2 },
    toml: { id: "cfg", label: "TOML", comment: "#", indent: 2 },
    ini: { id: "cfg", label: "INI", comment: "#", indent: 2 },
    cfg: { id: "cfg", label: "Config", comment: "#", indent: 2 },
    env: { id: "cfg", label: ".env", comment: "#", indent: 2 },
    md: { id: "md", label: "Markdown", comment: "", indent: 2 },
    sql: { id: "sql", label: "SQL", comment: "--", indent: 2 },
    txt: { id: "txt", label: "Text", comment: "", indent: 2 },
  };

  function detectLang(path) {
    const base = String(path || "").split("/").pop().toLowerCase();
    if (base === ".env" || base.endsWith(".env")) return LANG_MAP.env;
    if (base === "requirements.txt") return { id: "cfg", label: "Requirements", comment: "#", indent: 2 };
    if (base === "dockerfile") return { id: "sh", label: "Dockerfile", comment: "#", indent: 2 };
    const dot = base.lastIndexOf(".");
    const ext = dot >= 0 ? base.slice(dot + 1) : "";
    return LANG_MAP[ext] || LANG_MAP.txt;
  }

  function escHtml(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function span(cls, text) {
    return `<span class="tok-${cls}">${escHtml(text)}</span>`;
  }

  // Ordered single-pass regex tokenizer (avoids double-highlighting inside strings/comments)
  function tokenize(code, langId) {
    if (!code) return "";
    if (langId === "txt") return escHtml(code);

    const patterns = {
      python: /(#[^\n]*)|(@[A-Za-z_][A-Za-z0-9_.]*)|([rRbBuUfF]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))|\b(def|class|async|await|return|import|from|as|if|elif|else|for|while|break|continue|pass|try|except|finally|with|raise|yield|lambda|and|or|not|in|is|global|nonlocal|assert|del|match|case)\b|\b(True|False|None|self|cls)\b|\b(print|len|range|int|str|float|bool|list|dict|set|tuple|open|isinstance|enumerate|zip|map|filter|sorted|sum|min|max|abs|any|all|super|type|getattr|setattr|hasattr|Exception|ValueError|KeyError|RuntimeError|TypeError)\b|(\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\b0x[0-9a-fA-F]+\b)|([A-Za-z_][A-Za-z0-9_]*(?=\s*\())/g,
      js: /(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|(`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(const|let|var|function|return|async|await|import|export|from|default|if|else|for|while|do|switch|case|break|continue|try|catch|finally|throw|new|class|extends|super|typeof|instanceof|in|of|delete|void|yield)\b|\b(true|false|null|undefined|this|NaN|Infinity)\b|\b(console|window|document|Promise|Array|Object|String|Number|Boolean|JSON|Math|Date|Map|Set|Error|fetch|setTimeout|setInterval|clearTimeout|clearInterval)\b|(\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\b0x[0-9a-fA-F]+\b)|([A-Za-z_$][A-Za-z0-9_$]*(?=\s*\())/g,
      json: /("(?:\\.|[^"\\])*"\s*(?=:))|("(?:\\.|[^"\\])*")|\b(true|false|null)\b|(-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)|([{}[\]:,])/g,
      html: /(<!--[\s\S]*?-->)|(<\/?[A-Za-z][A-Za-z0-9:-]*|\s*\/?>)|([A-Za-z_:][A-Za-z0-9_.:-]*(?=\s*=))|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(&[A-Za-z0-9#]+;)/g,
      css: /(\/\*[\s\S]*?\*\/)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(#[0-9a-fA-F]{3,8}\b)|(--[A-Za-z0-9_-]+)|(@[A-Za-z-]+)|([A-Za-z-]+(?=\s*:))|(\b\d+(?:\.\d+)?(?:px|rem|em|vh|vw|%|s|ms|deg|fr)?\b)/g,
      sh: /(#[^\n]*)|("(?:\\.|[^"\\])*"|'[^']*')|(\$\{[^}]+\}|\$[A-Za-z_][A-Za-z0-9_]*|\$[0-9@*?#!-])|\b(if|then|elif|else|fi|for|in|do|done|while|case|esac|function|return|export|local|readonly|set|unset|exit|echo|printf|cd|sudo|curl|git|python|python3|pip|pip3|systemctl|chmod|chown|mkdir|rm|cp|mv|cat|grep|awk|sed)\b|(\s--?[A-Za-z0-9_-]+)/g,
      cfg: /(#[^\n]*|;[^\n]*)|(\[[^\]]+\])|("(?:\\.|[^"\\])*"|'[^']*')|(^[ \t]*[A-Za-z_][A-Za-z0-9_.-]*(?=\s*[:=]))|([<>!=~]+)|\b(true|false|null|yes|no|on|off)\b|(\b\d+(?:\.\d+)?\b)/gm,
      md: /(^#{1,6}[^\n]*)|(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\[[^\]]+\]\([^)]+\))/gm,
      sql: /(--[^\n]*|\/\*[\s\S]*?\*\/)|('(?:''|[^'])*')|\b(SELECT|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|TABLE|FROM|WHERE|JOIN|LEFT|RIGHT|INNER|ON|AND|OR|NOT|NULL|AS|ORDER|BY|GROUP|LIMIT|OFFSET|VALUES|INTO|SET|PRIMARY|KEY|FOREIGN|REFERENCES|INDEX|EXISTS|IF|BEGIN|COMMIT|ROLLBACK|PRAGMA|UNION|DISTINCT|COUNT|INTEGER|TEXT|REAL|BLOB)\b|(\b\d+(?:\.\d+)?\b)/gi,
    };

    const rx = patterns[langId];
    if (!rx) return escHtml(code);

    let out = "";
    let last = 0;
    rx.lastIndex = 0;
    let m;
    while ((m = rx.exec(code)) !== null) {
      if (m.index > last) out += escHtml(code.slice(last, m.index));
      const tok = m[0];
      let cls = "";
      if (langId === "python") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "dec";
        else if (m[3]) cls = "str";
        else if (m[4]) cls = "kw";
        else if (m[5]) cls = "num";
        else if (m[6]) cls = "bi";
        else if (m[7]) cls = "num";
        else if (m[8]) cls = "fn";
      } else if (langId === "js") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "str";
        else if (m[3]) cls = "kw";
        else if (m[4]) cls = "num";
        else if (m[5]) cls = "bi";
        else if (m[6]) cls = "num";
        else if (m[7]) cls = "fn";
      } else if (langId === "json") {
        if (m[1]) cls = "fn";
        else if (m[2]) cls = "str";
        else if (m[3]) cls = "num";
        else if (m[4]) cls = "num";
        else if (m[5]) cls = "op";
      } else if (langId === "html") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "kw";
        else if (m[3]) cls = "dec";
        else if (m[4]) cls = "str";
        else if (m[5]) cls = "num";
      } else if (langId === "css") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "str";
        else if (m[3]) cls = "num";
        else if (m[4]) cls = "dec";
        else if (m[5]) cls = "kw";
        else if (m[6]) cls = "fn";
        else if (m[7]) cls = "num";
      } else if (langId === "sh") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "str";
        else if (m[3]) cls = "dec";
        else if (m[4]) cls = "kw";
        else if (m[5]) cls = "fn";
      } else if (langId === "cfg") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "kw";
        else if (m[3]) cls = "str";
        else if (m[4]) cls = "fn";
        else if (m[5]) cls = "op";
        else if (m[6]) cls = "num";
        else if (m[7]) cls = "num";
      } else if (langId === "md") {
        if (m[1]) cls = "kw";
        else if (m[2]) cls = "str";
        else if (m[3]) cls = "num";
        else if (m[4]) cls = "fn";
      } else if (langId === "sql") {
        if (m[1]) cls = "com";
        else if (m[2]) cls = "str";
        else if (m[3]) cls = "kw";
        else if (m[4]) cls = "num";
      }
      out += cls ? span(cls, tok) : escHtml(tok);
      last = m.index + tok.length;
      if (tok.length === 0) rx.lastIndex++;
    }
    if (last < code.length) out += escHtml(code.slice(last));
    return out;
  }

  function replaceSelection(ta, text, selStart, selEnd) {
    ta.focus();
    ta.setSelectionRange(selStart, selEnd);
    let ok = false;
    try {
      ok = document.execCommand("insertText", false, text);
    } catch { ok = false; }
    if (!ok) {
      ta.setRangeText(text, selStart, selEnd, "end");
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }

  class CodeEditor {
    constructor(opts) {
      this.ta = opts.textarea;
      this.pre = opts.highlight;
      this.gutter = opts.gutter;
      this.activeBar = opts.activeLine;
      this.langBadge = opts.langBadge;
      this.cursorInfo = opts.cursorInfo;
      this.sizeInfo = opts.sizeInfo;
      this.dirtyDot = opts.dirtyDot;
      this.onSave = opts.onSave || (() => {});

      this.lang = LANG_MAP.txt;
      this.savedText = "";
      this.dirty = false;
      this._lastLineCount = -1;
      this._lastActiveLine = -1;

      this._bind();
    }

    setDocument(path, content) {
      this.lang = detectLang(path);
      this.ta.value = content || "";
      this.savedText = this.ta.value;
      this.setDirty(false);
      this.ta.style.tabSize = String(this.lang.indent);
      if (this.langBadge) this.langBadge.textContent = `${this.lang.label} · ${this.lang.indent} spc`;
      this.render();
      this.ta.scrollTop = 0;
      this.ta.scrollLeft = 0;
      this.syncScroll();
      this.updateCursor();
    }

    replaceContent(content, startPos = null, endPos = null) {
      const next = String(content ?? "");
      replaceSelection(this.ta, next, 0, this.ta.value.length);
      this.setDirty(this.ta.value !== this.savedText);
      if (startPos !== null) {
        const p = Math.max(0, Math.min(this.ta.value.length, startPos));
        const q = endPos !== null ? Math.max(p, Math.min(this.ta.value.length, endPos)) : p;
        this.ta.setSelectionRange(p, q);
      }
      this.updateCursor();
    }

    insertAtCursor(text) {
      const s = this.ta.selectionStart || 0;
      const en = this.ta.selectionEnd || 0;
      replaceSelection(this.ta, String(text ?? ""), s, en);
      this.setDirty(this.ta.value !== this.savedText);
      this.updateCursor();
    }

    scrollToLine(lineNo, colNo = 1) {
      const lines = this.ta.value.split("\n");
      const idx = Math.max(0, Math.min(lines.length - 1, (lineNo || 1) - 1));
      let pos = 0;
      for (let i = 0; i < idx; i++) pos += lines[i].length + 1;
      pos += Math.max(0, Math.min(lines[idx].length, (colNo || 1) - 1));
      this.ta.focus();
      this.ta.setSelectionRange(pos, pos);
      const cs = getComputedStyle(this.ta);
      const lh = parseFloat(cs.lineHeight) || 21;
      const targetTop = Math.max(0, idx * lh - this.ta.clientHeight / 2 + lh);
      this.ta.scrollTop = targetTop;
      this.syncScroll();
    }

    markSaved() {
      this.savedText = this.ta.value;
      this.setDirty(false);
    }

    setDirty(flag) {
      this.dirty = Boolean(flag);
      if (this.dirtyDot) this.dirtyDot.classList.toggle("hidden", !this.dirty);
    }

    getValue() {
      return this.ta.value;
    }

    render() {
      const val = this.ta.value;
      // Trailing newline guarantees <pre> height matches <textarea> last empty line
      const highlighted = tokenize(val, this.lang.id) + (val.endsWith("\n") ? " " : "");
      this.pre.innerHTML = highlighted;

      const lineCount = val.split("\n").length;
      if (lineCount !== this._lastLineCount) {
        this._lastLineCount = lineCount;
        const frag = document.createDocumentFragment();
        for (let i = 1; i <= lineCount; i++) {
          const d = document.createElement("div");
          d.textContent = String(i);
          frag.appendChild(d);
        }
        this.gutter.textContent = "";
        this.gutter.appendChild(frag);
        this._lastActiveLine = -1;
      }

      if (this.sizeInfo) {
        const bytes = new Blob([val]).size;
        const sz = bytes < 1024 ? `${bytes} Б` : `${(bytes / 1024).toFixed(1)} КБ`;
        this.sizeInfo.textContent = `${lineCount} стр. · ${sz}`;
      }
      this.updateCursor();
    }

    updateCursor() {
      const val = this.ta.value;
      const pos = this.ta.selectionStart || 0;
      const before = val.slice(0, pos);
      const lineIdx = before.split("\n").length - 1;
      const lastNl = before.lastIndexOf("\n");
      const col = pos - (lastNl + 1) + 1;

      if (this.cursorInfo) this.cursorInfo.textContent = `Ln ${lineIdx + 1}, Col ${col}`;

      if (lineIdx !== this._lastActiveLine) {
        const kids = this.gutter.children;
        if (this._lastActiveLine >= 0 && kids[this._lastActiveLine]) {
          kids[this._lastActiveLine].classList.remove("active");
        }
        if (kids[lineIdx]) kids[lineIdx].classList.add("active");
        this._lastActiveLine = lineIdx;
      }
      if (this.activeBar) {
        const cs = getComputedStyle(this.ta);
        const lh = parseFloat(cs.lineHeight) || 21;
        const pt = parseFloat(cs.paddingTop) || 14;
        const top = pt + lineIdx * lh - this.ta.scrollTop;
        this.activeBar.style.height = `${lh}px`;
        this.activeBar.style.transform = `translate3d(0, ${top}px, 0)`;
      }
    }

    syncScroll() {
      this.pre.scrollTop = this.ta.scrollTop;
      this.pre.scrollLeft = this.ta.scrollLeft;
      this.gutter.scrollTop = this.ta.scrollTop;
      this.updateCursor();
    }

    _handleKeydown(e) {
      const ta = this.ta;
      const mod = e.ctrlKey || e.metaKey;

      if (mod && e.key.toLowerCase() === "s") {
        e.preventDefault();
        this.onSave();
        return;
      }

      if (mod && e.key === "/" && this.lang.comment) {
        e.preventDefault();
        this._toggleComment();
        return;
      }

      if (e.key === "Tab") {
        e.preventDefault();
        const unit = " ".repeat(this.lang.indent);
        const s = ta.selectionStart;
        const end = ta.selectionEnd;
        const val = ta.value;
        if (s === end && !e.shiftKey) {
          replaceSelection(ta, unit, s, end);
          return;
        }
        const ls = val.lastIndexOf("\n", s - 1) + 1;
        const endAdj = end > s && val[end - 1] === "\n" ? end - 1 : end;
        const leRaw = val.indexOf("\n", endAdj);
        const le = leRaw === -1 ? val.length : leRaw;
        const block = val.slice(ls, le).split("\n");
        let deltaStart = 0;
        let deltaTotal = 0;
        const updated = block.map((ln, idx) => {
          if (e.shiftKey) {
            const rm = Math.min(unit.length, ln.match(/^ */)[0].length);
            if (idx === 0) deltaStart = -rm;
            deltaTotal -= rm;
            return ln.slice(rm);
          }
          if (idx === 0) deltaStart = unit.length;
          deltaTotal += unit.length;
          return unit + ln;
        }).join("\n");
        replaceSelection(ta, updated, ls, le);
        ta.setSelectionRange(Math.max(ls, s + deltaStart), Math.max(ls, end + deltaTotal));
        this.updateCursor();
        return;
      }

      if (e.key === "Enter") {
        e.preventDefault();
        const s = ta.selectionStart;
        const end = ta.selectionEnd;
        const val = ta.value;
        const ls = val.lastIndexOf("\n", s - 1) + 1;
        const line = val.slice(ls, s);
        const indent = (line.match(/^[ \t]*/) || [""])[0];
        const trimmed = line.trimEnd();
        const extra = (trimmed.endsWith(":") || trimmed.endsWith("{") || trimmed.endsWith("["))
          ? " ".repeat(this.lang.indent) : "";
        replaceSelection(ta, "\n" + indent + extra, s, end);
        return;
      }

      const pairs = { "(": ")", "[": "]", "{": "}", '"': '"', "'": "'" };
      if (!mod && !e.altKey && pairs[e.key] && ta.selectionStart === ta.selectionEnd) {
        const s = ta.selectionStart;
        const next = ta.value[s];
        if ((e.key === '"' || e.key === "'") && next === e.key) {
          e.preventDefault();
          ta.setSelectionRange(s + 1, s + 1);
          this.updateCursor();
          return;
        }
        if (e.key === "(" || e.key === "[" || e.key === "{" || !next || /[\s)\]},;:]/.test(next)) {
          e.preventDefault();
          replaceSelection(ta, e.key + pairs[e.key], s, s);
          ta.setSelectionRange(s + 1, s + 1);
          this.updateCursor();
          return;
        }
      }
      if (!mod && !e.altKey && (e.key === ")" || e.key === "]" || e.key === "}")) {
        const s = ta.selectionStart;
        if (s === ta.selectionEnd && ta.value[s] === e.key) {
          e.preventDefault();
          ta.setSelectionRange(s + 1, s + 1);
          this.updateCursor();
        }
      }
    }

    _toggleComment() {
      const ta = this.ta;
      const cm = this.lang.comment;
      const s = ta.selectionStart;
      const end = ta.selectionEnd;
      const val = ta.value;
      const ls = val.lastIndexOf("\n", s - 1) + 1;
      const leRaw = val.indexOf("\n", end);
      const le = leRaw === -1 ? val.length : leRaw;
      const lines = val.slice(ls, le).split("\n");
      const allCommented = lines.every((ln) => !ln.trim() || ln.trimStart().startsWith(cm));
      const updated = lines.map((ln) => {
        if (!ln.trim()) return ln;
        if (allCommented) return ln.replace(new RegExp(`^(\\s*)${cm.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s?`), "$1");
        return ln.replace(/^(\s*)/, `$1${cm} `);
      }).join("\n");
      replaceSelection(ta, updated, ls, le);
      ta.setSelectionRange(ls, ls + updated.length);
    }

    _bind() {
      this.ta.addEventListener("input", () => {
        this.setDirty(this.ta.value !== this.savedText);
        this.render();
      });
      this.ta.addEventListener("scroll", () => this.syncScroll(), { passive: true });
      this.ta.addEventListener("keydown", (e) => this._handleKeydown(e));
      this.ta.addEventListener("click", () => this.updateCursor());
      this.ta.addEventListener("keyup", () => this.updateCursor());
      this.ta.addEventListener("select", () => this.updateCursor());
    }
  }

  window.BDCodeEditor = CodeEditor;
})();
