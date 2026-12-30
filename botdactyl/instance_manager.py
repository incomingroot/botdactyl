#!/usr/bin/env python3
"""Pterodactyl-style isolated Python runtime, file manager, console log streaming, and venv manager."""

from __future__ import annotations

import ast
import collections
import io
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

from bot_templates import BOT_TEMPLATES
from helper_client import HelperUnavailable, helper_available, helper_call
from panel_db import DATA_DIR, PanelDB, mask_secret

SERVERS_DIR = DATA_DIR / "servers"
MAX_LOG_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED = 60 * 1024 * 1024
MAX_ZIP_FILES = 1500
MAX_FILE_EDIT_BYTES = 512 * 1024
INST_ID_RE = re.compile(r"^[a-z0-9]{6,20}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,80}$")
PYTHON_BIN_RE = re.compile(r"^/usr/bin/python3(\.\d{1,2})?$")
SECRET_KEY_MARKERS = ("TOKEN", "SECRET", "KEY", "PASS", "DATABASE_URL", "DSN", "URI")
LOG_LEVEL_PATTERNS = {
    "DEBUG": re.compile(r"\bDEBUG\b", re.IGNORECASE),
    "INFO": re.compile(r"\bINFO\b", re.IGNORECASE),
    "WARN": re.compile(r"\bWARN(?:ING)?\b", re.IGNORECASE),
    "ERROR": re.compile(r"\b(?:ERROR|CRITICAL|FATAL|TRACEBACK|EXCEPTION)\b", re.IGNORECASE),
}
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
HIDDEN_DIRS = {"__pycache__", ".git", ".venv", "venv"}


def list_installed_pythons() -> list[str]:
    candidates = ["/usr/bin/python3"] + [f"/usr/bin/python3.{minor}" for minor in range(10, 14)]
    found = [p for p in candidates if Path(p).is_file()]
    return found or ["/usr/bin/python3"]


def validate_python_bin(python_bin: str) -> str:
    val = (python_bin or "/usr/bin/python3").strip()
    if not PYTHON_BIN_RE.match(val):
        raise ValueError("Недопустимый путь Python (разрешены /usr/bin/python3[.X])")
    return val


def validate_branch(branch: str) -> str:
    b = (branch or "main").strip()
    if not BRANCH_RE.match(b) or b.startswith("-") or ".." in b:
        raise ValueError("Некорректное имя ветки Git")
    return b


def matches_log_level(line: str, level: str) -> bool:
    lv = (level or "ALL").upper().strip()
    if lv in ("", "ALL"):
        return True
    rx = LOG_LEVEL_PATTERNS.get(lv)
    return bool(rx and rx.search(line))


def parse_env_text(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        if ENV_KEY_RE.match(k):
            out[k] = v
    return out


def format_env_text(env_map: dict[str, str]) -> str:
    lines = []
    for k, v in env_map.items():
        if not ENV_KEY_RE.match(k):
            continue
        sv = str(v).replace("\r", "").replace("\n", "")
        if any(c in sv for c in (" ", "#", '"', "'", "$")):
            sv = '"' + sv.replace("\\", "\\\\").replace('"', '\\"') + '"'
        lines.append(f"{k}={sv}")
    return "\n".join(lines) + ("\n" if lines else "")


def dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def is_secret_key(key: str) -> bool:
    ku = key.upper()
    return any(m in ku for m in SECRET_KEY_MARKERS)


class InstanceRuntime:
    def __init__(self, inst_id: str) -> None:
        self.inst_id = inst_id
        self.proc: subprocess.Popen[bytes] | None = None
        self.log_thread: threading.Thread | None = None
        self.status = "offline"  # offline | starting | running | stopping | crashed | installing
        self.started_at: float | None = None
        self.last_exit_code: int | None = None
        self.last_error = ""
        self.restarts = 0
        self.consecutive_crashes = 0
        self.next_restart_at = 0.0
        self.installing = False
        self.prev_cpu_ticks = 0
        self.prev_cpu_mono = 0.0
        self.cpu_percent = 0.0
        self.mem_bytes = 0
        self.disk_bytes = 0
        self.disk_updated_at = 0.0
        self.log_cond = threading.Condition()
        self.log_seq = 0
        self.log_ring: collections.deque[tuple[int, str]] = collections.deque(maxlen=400)
        self.systemd_mode = False
        self.systemd_pid = 0
        self.systemd_cpu_ns = 0
        self.systemd_cpu_mono = 0.0
        self.log_file_pos = 0


class InstanceManager:
    def __init__(self, db: PanelDB, on_crash: Any = None) -> None:
        self.db = db
        self.on_crash = on_crash
        SERVERS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(SERVERS_DIR), 0o711)
        except OSError:
            pass
        self._lock = threading.RLock()
        self._runtimes: dict[str, InstanceRuntime] = {}
        self._stop_event = threading.Event()
        self._sup_thread: threading.Thread | None = None
        self._cached_total_disk = 0
        self._cached_total_disk_ts = 0.0
        self._last_hist_ts = 0.0

        for inst in self.db.list_instances():
            rt = InstanceRuntime(inst["id"])
            self._runtimes[inst["id"]] = rt
            self._preload_logs(inst["id"], rt)

    def start_supervisor(self) -> None:
        for inst in self.db.list_instances():
            if inst["desired_state"] == "running":
                try:
                    self.start_instance(inst["id"])
                except Exception as err:
                    rt = self._get_rt(inst["id"])
                    rt.status = "crashed"
                    rt.last_error = str(err)
        self._sup_thread = threading.Thread(target=self._supervise_loop, name="instance-supervisor", daemon=True)
        self._sup_thread.start()

    def shutdown(self) -> None:
        self._stop_event.set()
        if self._sup_thread:
            self._sup_thread.join(timeout=3)
        with self._lock:
            runtimes = list(self._runtimes.values())
        for rt in runtimes:
            self._terminate(rt, force=False, update_desired=False)

    def _inst_dir(self, inst_id: str) -> Path:
        if not INST_ID_RE.match(inst_id):
            raise ValueError("Некорректный ID контейнера")
        p = (SERVERS_DIR / inst_id).resolve()
        if SERVERS_DIR.resolve() not in p.parents:
            raise ValueError("Некорректный путь")
        return p

    def _app_dir(self, inst_id: str) -> Path:
        return self._inst_dir(inst_id) / "app"

    def _venv_dir(self, inst_id: str) -> Path:
        return self._inst_dir(inst_id) / "venv"

    def _env_path(self, inst_id: str) -> Path:
        return self._inst_dir(inst_id) / ".env"

    def _log_path(self, inst_id: str) -> Path:
        return self._inst_dir(inst_id) / "console.log"

    def _get_secrets(self, inst_id: str) -> list[str]:
        vals: set[str] = set()
        ep = self._env_path(inst_id)
        if ep.is_file():
            try:
                env_map = parse_env_text(ep.read_text(encoding="utf-8", errors="replace"))
                for k, v in env_map.items():
                    if is_secret_key(k) and len(v) >= 6:
                        vals.add(v)
            except OSError:
                pass
        try:
            for v in self.db.get_instance_secrets(inst_id).values():
                if len(v) >= 6:
                    vals.add(v)
        except Exception:
            pass
        return sorted(vals, key=len, reverse=True)

    def _scrub(self, text: str, secrets_list: list[str]) -> str:
        for s in secrets_list:
            if s in text:
                text = text.replace(s, "[SECRET]")
        return text

    def _get_rt(self, inst_id: str) -> InstanceRuntime:
        with self._lock:
            rt = self._runtimes.get(inst_id)
            if rt is None:
                rt = InstanceRuntime(inst_id)
                self._runtimes[inst_id] = rt
            return rt

    def _python_bin(self, inst_id: str) -> str:
        vp = self._venv_dir(inst_id) / "bin" / "python"
        if vp.is_file():
            return str(vp)
        inst = self.db.get_instance(inst_id)
        py = str((inst or {}).get("python_bin") or "/usr/bin/python3")
        return py if PYTHON_BIN_RE.match(py) else "/usr/bin/python3"

    def _preload_logs(self, inst_id: str, rt: InstanceRuntime) -> None:
        lp = self._log_path(inst_id)
        if not lp.is_file():
            return
        try:
            with open(lp, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()[-300:]
                rt.log_file_pos = fh.tell()
            with rt.log_cond:
                for line in lines:
                    rt.log_seq += 1
                    rt.log_ring.append((rt.log_seq, line.rstrip("\r\n")))
        except OSError:
            pass

    def _tail_systemd_log(self, inst_id: str, rt: InstanceRuntime) -> None:
        lp = self._log_path(inst_id)
        if not lp.is_file():
            return
        try:
            size = lp.stat().st_size
            if size < rt.log_file_pos:
                rt.log_file_pos = 0
            if size == rt.log_file_pos:
                return
            if size > MAX_LOG_BYTES:
                try:
                    os.replace(str(lp), str(lp.with_suffix(".log.1")))
                    lp.write_text("", encoding="utf-8")
                    rt.log_file_pos = 0
                except OSError:
                    pass
                return
            secs = self._get_secrets(inst_id)
            with open(lp, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(rt.log_file_pos)
                chunk = fh.read()
                rt.log_file_pos = fh.tell()
            new_lines = [self._scrub(ln.rstrip("\r\n"), secs) for ln in chunk.splitlines() if ln.strip() or ln == ""]
            if new_lines:
                with rt.log_cond:
                    for ln in new_lines[-200:]:
                        rt.log_seq += 1
                        rt.log_ring.append((rt.log_seq, ln))
                    rt.log_cond.notify_all()
        except OSError:
            pass

    def _append_log(self, inst_id: str, line: str, secrets_list: list[str] | None = None) -> None:
        clean = self._scrub(line.rstrip("\r\n"), secrets_list or [])
        lp = self._log_path(inst_id)
        try:
            lp.parent.mkdir(parents=True, exist_ok=True)
            if lp.is_file() and lp.stat().st_size > MAX_LOG_BYTES:
                try:
                    os.replace(str(lp), str(lp.with_suffix(".log.1")))
                except OSError:
                    pass
            with open(lp, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(clean + "\n")
        except OSError:
            pass
        rt = self._get_rt(inst_id)
        with rt.log_cond:
            rt.log_seq += 1
            rt.log_ring.append((rt.log_seq, clean))
            rt.log_cond.notify_all()

    def _sys_log(self, inst_id: str, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self._append_log(inst_id, f"[BotDactyl {ts}] {msg}")

    def _resolve_path(self, inst_id: str, rel_path: str, allow_root: bool = False) -> Path:
        norm = (rel_path or "").replace("\\", "/").strip("/")
        if "\x00" in norm:
            raise ValueError("Некорректный путь")
        app_root = self._app_dir(inst_id).resolve()
        if not norm:
            if allow_root:
                return app_root
            raise ValueError("Укажи путь")
        parts = [p for p in norm.split("/") if p]
        if any(p in (".", "..") for p in parts):
            raise ValueError("Недопустимый путь")
        if any(p in HIDDEN_DIRS for p in parts):
            raise ValueError("Служебная директория защищена")
        target = app_root.joinpath(*parts)
        # Reject explicit symlinks anywhere inside the requested path
        cur = app_root
        for part in parts:
            cur = cur / part
            if cur.is_symlink():
                raise ValueError("Символические ссылки запрещены")
        resolved = target.resolve()
        if resolved != app_root and app_root not in resolved.parents:
            raise ValueError("Выход за пределы каталога запрещён")
        if not allow_root and resolved == app_root:
            raise ValueError("Нельзя изменить корневой каталог")
        return resolved

    def _read_proc_stats(self, rt: InstanceRuntime) -> None:
        proc = rt.proc
        if proc is None or proc.poll() is not None:
            rt.cpu_percent = 0.0
            rt.mem_bytes = 0
            rt.prev_cpu_ticks = 0
            rt.prev_cpu_mono = 0.0
            return
        try:
            with open(f"/proc/{proc.pid}/stat", "r", encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
            rest = txt[txt.rfind(")") + 2 :].split()
            ticks = int(rest[11]) + int(rest[12])
            rss_pages = max(0, int(rest[21]))
            now_m = time.monotonic()
            if rt.prev_cpu_mono > 0 and now_m > rt.prev_cpu_mono:
                rt.cpu_percent = round((max(0, ticks - rt.prev_cpu_ticks) / (CLK_TCK * (now_m - rt.prev_cpu_mono))) * 100.0, 1)
            rt.prev_cpu_ticks = ticks
            rt.prev_cpu_mono = now_m
            rt.mem_bytes = rss_pages * PAGE_SIZE
        except (OSError, ValueError, IndexError):
            rt.cpu_percent = 0.0
            rt.mem_bytes = 0

    def _supervise_loop(self) -> None:
        while not self._stop_event.wait(2.0):
            now_m = time.monotonic()
            for inst in self.db.list_instances():
                iid = inst["id"]
                rt = self._get_rt(iid)
                if now_m - rt.disk_updated_at >= 20.0:
                    rt.disk_bytes = dir_size_bytes(self._inst_dir(iid))
                    rt.disk_updated_at = now_m
                if rt.installing:
                    rt.status = "installing"
                    continue
                disk_lim_mb = int(inst.get("disk_limit_mb") or 1024)
                if disk_lim_mb > 0 and rt.disk_bytes > disk_lim_mb * 1024 * 1024 and rt.status == "running":
                    self._sys_log(iid, f"Превышен лимит диска ({disk_lim_mb} МБ) — останавливаю контейнер.")
                    self._terminate(rt, force=False, update_desired=True)
                    rt.last_error = f"Превышен лимит диска ({disk_lim_mb} МБ)"
                    continue
                if rt.systemd_mode and helper_available():
                    try:
                        resp = helper_call("bot_status", {"bot_id": iid})
                        kv = resp.get("status") or {}
                        act_state = kv.get("ActiveState", "")
                        if act_state in ("active", "activating"):
                            rt.status = "running" if act_state == "active" else "starting"
                            mp = kv.get("MainPID", "0")
                            rt.systemd_pid = int(mp) if mp.isdigit() else 0
                            mem_s = kv.get("MemoryCurrent", "")
                            rt.mem_bytes = int(mem_s) if mem_s.isdigit() and int(mem_s) < (1 << 60) else 0
                            cpu_s = kv.get("CPUUsageNSec", "")
                            if cpu_s.isdigit():
                                cns = int(cpu_s)
                                if rt.systemd_cpu_mono > 0 and now_m > rt.systemd_cpu_mono:
                                    rt.cpu_percent = round(max(0.0, (cns - rt.systemd_cpu_ns) / ((now_m - rt.systemd_cpu_mono) * 1e9)) * 100.0, 1)
                                rt.systemd_cpu_ns = cns
                                rt.systemd_cpu_mono = now_m
                        elif act_state == "failed":
                            prev_st = rt.status
                            rt.status = "crashed"
                            rt.started_at = None
                            rt.systemd_pid = 0
                            rt.cpu_percent = 0.0
                            rt.mem_bytes = 0
                            ec = kv.get("ExecMainStatus", "")
                            rt.last_exit_code = int(ec) if ec.lstrip("-").isdigit() else None
                            rt.last_error = f"Юнит завершился с ошибкой (код {rt.last_exit_code})"
                            if prev_st != "crashed" and self.on_crash:
                                try:
                                    self.on_crash(iid, inst["name"], rt.last_error)
                                except Exception:
                                    pass
                        else:
                            rt.status = "offline"
                            rt.started_at = None
                            rt.systemd_pid = 0
                            rt.cpu_percent = 0.0
                            rt.mem_bytes = 0
                        self._tail_systemd_log(iid, rt)
                    except HelperUnavailable:
                        pass
                    continue
                if rt.proc is not None:
                    rc = rt.proc.poll()
                    if rc is None:
                        rt.status = "running"
                        self._read_proc_stats(rt)
                        if rt.started_at and (time.time() - rt.started_at) >= 60.0:
                            rt.consecutive_crashes = 0
                    else:
                        rt.last_exit_code = rc
                        rt.proc = None
                        rt.started_at = None
                        rt.cpu_percent = 0.0
                        rt.mem_bytes = 0
                        if inst["desired_state"] == "running":
                            if inst["auto_restart"] and rt.consecutive_crashes < 8:
                                rt.consecutive_crashes += 1
                                delay = min(60, 3 * (2 ** (rt.consecutive_crashes - 1)))
                                rt.next_restart_at = now_m + delay
                                rt.status = "crashed"
                                rt.last_error = f"Процесс завершился (код {rc}). Перезапуск через {delay} с ({rt.consecutive_crashes}/8)"
                                self._sys_log(iid, rt.last_error)
                            else:
                                rt.status = "crashed"
                                rt.last_error = f"Процесс завершился (код {rc}). Автоперезапуск остановлен."
                                self.db.update_instance(iid, {"desired_state": "stopped"})
                                self._sys_log(iid, rt.last_error)
                            if self.on_crash:
                                try:
                                    self.on_crash(iid, inst["name"], rt.last_error)
                                except Exception:
                                    pass
                        else:
                            rt.status = "offline"
                elif inst["desired_state"] == "running" and inst["auto_restart"] and rt.next_restart_at > 0 and now_m >= rt.next_restart_at:
                    rt.next_restart_at = 0.0
                    rt.restarts += 1
                    self._sys_log(iid, f"Автоперезапуск #{rt.restarts}…")
                    try:
                        self._spawn(inst, rt)
                    except Exception as err:
                        rt.status = "crashed"
                        rt.last_error = str(err)
                        self._sys_log(iid, f"Ошибка запуска: {err}")
            if (time.time() - self._last_hist_ts) >= 60.0:
                self._last_hist_ts = time.time()
                for inst in self.db.list_instances():
                    iid = inst["id"]
                    rt = self._get_rt(iid)
                    try:
                        self.db.record_instance_metric(iid, self._last_hist_ts, rt.cpu_percent, rt.mem_bytes, rt.disk_bytes)
                    except Exception:
                        pass

    def _serialize(self, inst: dict[str, Any]) -> dict[str, Any]:
        rt = self._get_rt(inst["id"])
        if rt.disk_updated_at == 0.0:
            rt.disk_bytes = dir_size_bytes(self._inst_dir(inst["id"]))
            rt.disk_updated_at = time.monotonic()
        pid = rt.systemd_pid if rt.systemd_mode and rt.systemd_pid else (rt.proc.pid if rt.proc and rt.proc.poll() is None else None)
        return {
            "id": inst["id"],
            "name": inst["name"],
            "description": inst["description"],
            "startup_cmd": inst["startup_cmd"],
            "auto_restart": bool(inst["auto_restart"]),
            "desired_state": inst["desired_state"],
            "status": rt.status,
            "pid": pid,
            "uptime_seconds": round(time.time() - rt.started_at, 0) if rt.started_at and rt.status == "running" else None,
            "cpu_percent": rt.cpu_percent,
            "mem_bytes": rt.mem_bytes,
            "disk_bytes": rt.disk_bytes,
            "cpu_quota_pct": int(inst.get("cpu_quota_pct") or 50),
            "mem_limit_mb": int(inst.get("mem_limit_mb") or 256),
            "tasks_max": int(inst.get("tasks_max") or 64),
            "disk_limit_mb": int(inst.get("disk_limit_mb") or 1024),
            "python_bin": inst.get("python_bin") or "/usr/bin/python3",
            "git_url": inst.get("git_url") or "",
            "git_branch": inst.get("git_branch") or "main",
            "has_git_webhook": bool(inst.get("git_webhook_secret_enc")),
            "curr_commit": inst.get("curr_commit") or "",
            "prev_commit": inst.get("prev_commit") or "",
            "owner_id": inst.get("owner_id"),
            "restarts": rt.restarts,
            "last_exit_code": rt.last_exit_code,
            "last_error": rt.last_error,
            "has_venv": (self._venv_dir(inst["id"]) / "bin" / "python").is_file(),
            "created_at": inst["created_at"],
            "updated_at": inst["updated_at"],
        }

    def list_instances(self) -> list[dict[str, Any]]:
        return [self._serialize(i) for i in self.db.list_instances()]

    def get_instance(self, inst_id: str) -> dict[str, Any] | None:
        inst = self.db.get_instance(inst_id)
        return self._serialize(inst) if inst else None

    def get_summary(self) -> dict[str, Any]:
        items = self.list_instances()
        running = sum(1 for x in items if x["status"] == "running")
        crashed = sum(1 for x in items if x["status"] == "crashed")
        now_m = time.monotonic()
        if now_m - self._cached_total_disk_ts >= 25.0:
            self._cached_total_disk = dir_size_bytes(SERVERS_DIR)
            self._cached_total_disk_ts = now_m
        return {
            "total": len(items),
            "running": running,
            "offline": len(items) - running - crashed,
            "crashed": crashed,
            "ram_bytes": sum(x["mem_bytes"] for x in items),
            "cpu_percent": round(sum(x["cpu_percent"] for x in items), 1),
            "disk_bytes": self._cached_total_disk,
        }

    def _parse_startup_cmd(self, inst_id: str, startup_cmd: str) -> list[str]:
        raw = (startup_cmd or "").strip()
        if not raw:
            raise ValueError("Команда запуска не может быть пустой")
        try:
            argv = shlex.split(raw)
        except ValueError as err:
            raise ValueError(f"Ошибка синтаксиса команды запуска: {err}")
        if not argv:
            raise ValueError("Команда запуска пуста")
        exe = argv[0]
        if exe in ("python", "python3"):
            argv[0] = self._python_bin(inst_id)
        elif exe == "pip" or exe == "pip3":
            vp = self._venv_dir(inst_id) / "bin" / "pip"
            if not vp.is_file():
                raise ValueError("Сначала создай venv через установку зависимостей")
            argv[0] = str(vp)
        else:
            raise ValueError("Разрешены команды, начинающиеся с python, python3, pip или pip3")
        return argv

    def create_instance(self, payload: dict[str, Any], owner_id: int | None = None) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()[:64]
        if not name:
            raise ValueError("Укажи название сервера/бота")
        description = str(payload.get("description", "")).strip()[:200]
        template_key = str(payload.get("template", "")).strip()
        tpl = BOT_TEMPLATES.get(template_key) if template_key else None
        if template_key and tpl is None:
            raise ValueError(f"Неизвестный шаблон: {template_key}")
        startup_cmd = str(payload.get("startup_cmd") or (tpl["startup_cmd"] if tpl else "python bot.py")).strip()[:250] or "python bot.py"
        auto_restart = bool(payload.get("auto_restart", True))
        git_url = str(payload.get("git_url", "")).strip()
        git_branch = validate_branch(str(payload.get("git_branch", "main")))
        python_bin = validate_python_bin(str(payload.get("python_bin", "/usr/bin/python3")))
        cpu_quota_pct = max(5, min(400, int(payload.get("cpu_quota_pct") or 50)))
        mem_limit_mb = max(32, min(8192, int(payload.get("mem_limit_mb") or 256)))
        tasks_max = max(8, min(1024, int(payload.get("tasks_max") or 64)))
        disk_limit_mb = max(64, min(65536, int(payload.get("disk_limit_mb") or 1024)))

        inst_id = secrets.token_hex(6)
        self._parse_startup_cmd(inst_id, startup_cmd)

        idir = self._inst_dir(inst_id)
        app_dir = self._app_dir(inst_id)
        app_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(idir), 0o770 if helper_available() else 0o700)
        except OSError:
            pass

        ep = self._env_path(inst_id)
        ep.write_text("", encoding="utf-8")
        try:
            os.chmod(str(ep), 0o660 if helper_available() else 0o600)
        except OSError:
            pass

        if tpl:
            for rel_name, content in tpl["files"].items():
                dst = self._resolve_path(inst_id, rel_name)
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(content, encoding="utf-8")
            if tpl.get("requirements"):
                (app_dir / "requirements.txt").write_text(tpl["requirements"], encoding="utf-8")

        curr_commit = ""
        if git_url:
            _, curr_commit = self._clone_into(inst_id, git_url, git_branch)

        inst = self.db.create_instance(
            {
                "id": inst_id,
                "name": name,
                "description": description,
                "startup_cmd": startup_cmd,
                "auto_restart": auto_restart,
                "desired_state": "stopped",
                "cpu_quota_pct": cpu_quota_pct,
                "mem_limit_mb": mem_limit_mb,
                "tasks_max": tasks_max,
                "disk_limit_mb": disk_limit_mb,
                "python_bin": python_bin,
                "git_url": git_url,
                "git_branch": git_branch,
                "curr_commit": curr_commit,
                "owner_id": owner_id if owner_id is not None else payload.get("owner_id"),
            }
        )
        self._sys_log(inst_id, f"Контейнер «{name}» создан." + (f" Применён шаблон: {tpl['title']}." if tpl else " Загрузи файлы во вкладке «Files»."))
        if git_url:
            self._sys_log(inst_id, f"Репозиторий ({git_branch}) успешно клонирован" + (f" @ {curr_commit[:8]}." if curr_commit else "."))
        return self._serialize(inst)

    def update_instance(self, inst_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        updates: dict[str, Any] = {}
        if "name" in payload:
            n = str(payload["name"]).strip()[:64]
            if not n:
                raise ValueError("Название не может быть пустым")
            updates["name"] = n
        if "description" in payload:
            updates["description"] = str(payload["description"]).strip()[:200]
        if "startup_cmd" in payload:
            cmd = str(payload["startup_cmd"]).strip()[:250]
            self._parse_startup_cmd(inst_id, cmd)
            updates["startup_cmd"] = cmd
        if "auto_restart" in payload:
            updates["auto_restart"] = bool(payload["auto_restart"])
        if "python_bin" in payload:
            updates["python_bin"] = validate_python_bin(str(payload["python_bin"]))
        if "cpu_quota_pct" in payload:
            updates["cpu_quota_pct"] = max(5, min(400, int(payload["cpu_quota_pct"])))
        if "mem_limit_mb" in payload:
            updates["mem_limit_mb"] = max(32, min(8192, int(payload["mem_limit_mb"])))
        if "tasks_max" in payload:
            updates["tasks_max"] = max(8, min(1024, int(payload["tasks_max"])))
        if "disk_limit_mb" in payload:
            updates["disk_limit_mb"] = max(64, min(65536, int(payload["disk_limit_mb"])))
        if "git_url" in payload:
            gu = str(payload["git_url"]).strip()
            if gu:
                parsed = urllib.parse.urlparse(gu)
                if parsed.scheme != "https" or not parsed.netloc or gu.startswith("-"):
                    raise ValueError("Разрешены только публичные HTTPS Git-ссылки")
            updates["git_url"] = gu
        if "git_branch" in payload:
            updates["git_branch"] = validate_branch(str(payload["git_branch"]))
        inst = self.db.update_instance(inst_id, updates) or inst
        if helper_available() and "auto_restart" in updates:
            try:
                helper_call("bot_enable" if updates["auto_restart"] else "bot_disable", {"bot_id": inst_id})
            except HelperUnavailable:
                pass
        self._sys_log(inst_id, "Настройки контейнера обновлены.")
        return self._serialize(inst)

    def clone_instance(self, inst_id: str, new_name: str = "", owner_id: int | None = None) -> dict[str, Any]:
        src = self.db.get_instance(inst_id)
        if not src:
            raise KeyError("Контейнер не найден")
        name = (new_name or f"{src['name']} (copy)").strip()[:64]
        new_id = secrets.token_hex(6)
        src_dir = self._inst_dir(inst_id)
        dst_dir = self._inst_dir(new_id)
        dst_app = self._app_dir(new_id)
        dst_app.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(dst_dir), 0o770 if helper_available() else 0o700)
        except OSError:
            pass
        src_app = self._app_dir(inst_id)
        if src_app.is_dir():
            for root, dirs, files in os.walk(src_app):
                dirs[:] = [d for d in dirs if d not in HIDDEN_DIRS]
                for f in files:
                    sp = Path(root) / f
                    if sp.is_symlink():
                        continue
                    rel = sp.relative_to(src_app)
                    dp = dst_app / rel
                    dp.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(sp), str(dp))
        src_env = src_dir / ".env"
        dst_env = dst_dir / ".env"
        if src_env.is_file():
            shutil.copy2(str(src_env), str(dst_env))
        else:
            dst_env.write_text("", encoding="utf-8")
        try:
            os.chmod(str(dst_env), 0o660 if helper_available() else 0o600)
        except OSError:
            pass
        inst = self.db.create_instance({
            "id": new_id,
            "name": name,
            "description": src.get("description", ""),
            "startup_cmd": src.get("startup_cmd", "python bot.py"),
            "auto_restart": bool(src.get("auto_restart", True)),
            "desired_state": "stopped",
            "cpu_quota_pct": int(src.get("cpu_quota_pct") or 50),
            "mem_limit_mb": int(src.get("mem_limit_mb") or 256),
            "tasks_max": int(src.get("tasks_max") or 64),
            "disk_limit_mb": int(src.get("disk_limit_mb") or 1024),
            "python_bin": src.get("python_bin") or "/usr/bin/python3",
            "git_url": src.get("git_url") or "",
            "git_branch": src.get("git_branch") or "main",
            "curr_commit": src.get("curr_commit") or "",
            "owner_id": owner_id if owner_id is not None else src.get("owner_id"),
        })
        secs = self.db.get_instance_secrets(inst_id)
        if secs:
            self.db.set_instance_secrets(new_id, secs)
        self._sys_log(new_id, f"Создан клон контейнера «{src['name']}» ({inst_id}).")
        return self._serialize(inst)

    def delete_instance(self, inst_id: str) -> None:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        self._terminate(rt, force=True, update_desired=False)
        if helper_available():
            try:
                helper_call("deprovision_bot", {"bot_id": inst_id})
            except HelperUnavailable:
                pass
        idir = self._inst_dir(inst_id)
        if idir.exists():
            shutil.rmtree(idir, ignore_errors=True)
        self.db.delete_instance(inst_id)
        with self._lock:
            self._runtimes.pop(inst_id, None)

    def _spawn(self, inst: dict[str, Any], rt: InstanceRuntime) -> None:
        iid = inst["id"]
        argv = self._parse_startup_cmd(iid, inst["startup_cmd"])
        # Quick check if the second arg is a local .py script that doesn't exist
        if len(argv) >= 2 and argv[1].endswith(".py") and not argv[1].startswith("-"):
            script_path = (self._app_dir(iid) / argv[1]).resolve()
            if self._app_dir(iid).resolve() in script_path.parents and not script_path.is_file():
                raise ValueError(f"Файл запуска не найден: {argv[1]}. Загрузи его во вкладке «Files».")

        # Ensure safe ownership/isolation via root helper BEFORE reading/writing permissions
        # Enforce disk quota before start
        disk_lim_mb = int(inst.get("disk_limit_mb") or 1024)
        cur_bytes = dir_size_bytes(self._inst_dir(iid))
        rt.disk_bytes = cur_bytes
        rt.disk_updated_at = time.monotonic()
        if disk_lim_mb > 0 and cur_bytes > disk_lim_mb * 1024 * 1024:
            raise ValueError(f"Превышен лимит диска контейнера ({disk_lim_mb} МБ)")

        # Ensure safe ownership/isolation via root helper when available
        rt.last_error = ""
        if helper_available():
            try:
                helper_call("provision_bot", {
                    "bot_id": iid,
                    "startup_cmd": inst["startup_cmd"],
                    "python_bin": inst.get("python_bin") or "/usr/bin/python3",
                    "cpu_quota": int(inst.get("cpu_quota_pct") or 50),
                    "mem_limit_mb": int(inst.get("mem_limit_mb") or 256),
                    "tasks_max": int(inst.get("tasks_max") or 64),
                    "auto_restart": bool(inst.get("auto_restart", True)),
                })
                if inst.get("auto_restart", True):
                    helper_call("bot_enable", {"bot_id": iid})
                helper_call("bot_start", {"bot_id": iid})
                rt.systemd_mode = True
                rt.systemd_cpu_mono = 0.0
                rt.status = "running"
                rt.started_at = time.time()
                self._sys_log(iid, f"Started isolated systemd unit botdactyl-bot-{iid}.service (user bd-{iid})")
                return
            except HelperUnavailable:
                pass

        # Fallback (local dev / non-systemd environments): direct isolated subprocess
        env = {
            "PATH": f"{self._venv_dir(iid) / 'bin'}:/usr/local/bin:/usr/bin:/bin",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(self._inst_dir(iid)),
            "LANG": "C.UTF-8",
        }
        ep = self._env_path(iid)
        if ep.is_file():
            env.update(parse_env_text(ep.read_text(encoding="utf-8", errors="replace")))
        secrets_list = self._get_secrets(iid)
        rt.status = "starting"
        rt.last_error = ""
        rt.prev_cpu_ticks = 0
        rt.prev_cpu_mono = 0.0
        if len(argv) >= 2 and argv[1] != "-u":
            argv = [argv[0], "-u", *argv[1:]]

        proc = subprocess.Popen(
            argv,
            cwd=str(self._app_dir(iid)),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        rt.proc = proc
        rt.started_at = time.time()
        rt.status = "running"

        def reader() -> None:
            assert proc.stdout is not None
            try:
                for raw in iter(proc.stdout.readline, b""):
                    if not raw:
                        break
                    self._append_log(iid, raw.decode("utf-8", errors="replace"), secrets_list)
            except Exception:
                pass
            finally:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

        t = threading.Thread(target=reader, name=f"log-{iid}", daemon=True)
        rt.log_thread = t
        t.start()
        self._sys_log(iid, f"Marked as running · PID {proc.pid} · {inst['startup_cmd']}")

    def _terminate(self, rt: InstanceRuntime, force: bool = False, update_desired: bool = True) -> None:
        proc = rt.proc
        rt.next_restart_at = 0.0
        if update_desired:
            self.db.update_instance(rt.inst_id, {"desired_state": "stopped"})
        if rt.systemd_mode and helper_available():
            rt.status = "stopping"
            try:
                helper_call("bot_kill" if force else "bot_stop", {"bot_id": rt.inst_id})
                if update_desired:
                    helper_call("bot_disable", {"bot_id": rt.inst_id})
            except HelperUnavailable:
                pass
            rt.systemd_pid = 0
            rt.systemd_cpu_mono = 0.0
        if proc is not None and proc.poll() is None:
            rt.status = "stopping"
            sig = signal.SIGKILL if force else signal.SIGTERM
            try:
                os.killpg(os.getpgid(proc.pid), sig)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill() if force else proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2.0 if force else 5.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        rt.proc = None
        rt.started_at = None
        rt.cpu_percent = 0.0
        rt.mem_bytes = 0
        rt.status = "offline"

    def bulk_action(self, action: str, allowed_ids: set[str] | None = None) -> dict[str, Any]:
        if action not in ("start_all", "stop_all", "restart_all"):
            raise ValueError("Неизвестное массовое действие")
        affected: list[str] = []
        errors: list[dict[str, str]] = []
        for inst in self.db.list_instances():
            iid = inst["id"]
            if allowed_ids is not None and iid not in allowed_ids:
                continue
            try:
                if action == "start_all":
                    self.start_instance(iid)
                elif action == "restart_all":
                    self.restart_instance(iid)
                else:
                    self.stop_instance(iid, force=False)
                affected.append(iid)
            except Exception as err:
                errors.append({"id": iid, "error": str(err)})
        return {"ok": True, "action": action, "affected": affected, "errors": errors}

    def start_instance(self, inst_id: str) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        if rt.installing:
            raise ValueError("Дождись завершения установки зависимостей")
        if rt.proc is not None and rt.proc.poll() is None:
            return self._serialize(inst)
        rt.consecutive_crashes = 0
        self.db.update_instance(inst_id, {"desired_state": "running"})
        inst["desired_state"] = "running"
        self._spawn(inst, rt)
        return self._serialize(inst)

    def stop_instance(self, inst_id: str, force: bool = False) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        self._terminate(rt, force=force, update_desired=True)
        self._sys_log(inst_id, "Процесс принудительно завершён (SIGKILL)." if force else "Marked as offline.")
        inst = self.db.get_instance(inst_id) or inst
        return self._serialize(inst)

    def restart_instance(self, inst_id: str) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        if rt.installing:
            raise ValueError("Дождись завершения установки зависимостей")
        self._terminate(rt, force=False, update_desired=False)
        rt.consecutive_crashes = 0
        rt.restarts += 1
        self.db.update_instance(inst_id, {"desired_state": "running"})
        inst["desired_state"] = "running"
        self._sys_log(inst_id, "Restarting…")
        self._spawn(inst, rt)
        return self._serialize(inst)

    # File Manager (full directory support)
    def list_dir(self, inst_id: str, rel_dir: str = "") -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target_dir = self._resolve_path(inst_id, rel_dir, allow_root=True)
        if not target_dir.is_dir():
            raise FileNotFoundError("Каталог не найден")
        app_root = self._app_dir(inst_id).resolve()
        entries: list[dict[str, Any]] = []
        for entry in sorted(target_dir.iterdir(), key=lambda p: (0 if p.is_dir() else 1, p.name.lower())):
            if entry.name in HIDDEN_DIRS:
                continue
            rel = str(entry.relative_to(app_root)).replace(os.sep, "/")
            try:
                st = entry.stat()
                size = st.st_size if entry.is_file() else 0
                mtime = st.st_mtime
            except OSError:
                size, mtime = 0, 0
            entries.append({
                "name": entry.name,
                "path": rel,
                "is_dir": entry.is_dir(),
                "ext": "" if entry.is_dir() else entry.suffix.lstrip(".").lower(),
                "size": size,
                "mtime": mtime,
            })
        cur_rel = "" if target_dir == app_root else str(target_dir.relative_to(app_root)).replace(os.sep, "/")
        return {"cwd": cur_rel, "entries": entries, "total": len(entries)}

    def read_file(self, inst_id: str, rel_path: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target = self._resolve_path(inst_id, rel_path)
        if not target.is_file():
            raise FileNotFoundError("Файл не найден")
        size = target.stat().st_size
        clean_rel = rel_path.replace("\\", "/").strip("/")
        if size > MAX_FILE_EDIT_BYTES:
            return {"path": clean_rel, "is_binary": True, "too_large": True, "size": size, "content": ""}
        raw = target.read_bytes()
        # Treat null-byte files or heavily invalid UTF-8 as binary safely
        if b"\x00" in raw[:8192]:
            return {"path": clean_rel, "is_binary": True, "too_large": False, "size": size, "content": ""}
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
            if text.count("\ufffd") > max(4, len(text) // 10):
                return {"path": clean_rel, "is_binary": True, "too_large": False, "size": size, "content": ""}
        return {"path": clean_rel, "is_binary": False, "too_large": False, "size": size, "content": text}

    def download_file(self, inst_id: str, rel_path: str) -> tuple[str, bytes]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target = self._resolve_path(inst_id, rel_path)
        if not target.is_file():
            raise FileNotFoundError("Файл не найден")
        if target.stat().st_size > MAX_UPLOAD_BYTES:
            raise ValueError("Файл превышает лимит скачивания (16 МБ)")
        return target.name, target.read_bytes()

    def export_app_zip(self, inst_id: str, max_bytes: int = 64 * 1024 * 1024) -> tuple[str, bytes]:
        """Export container /app directory as a safe ZIP archive (skips venv/cache/.git)."""
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        app_dir = self._app_dir(inst_id).resolve()
        buf = io.BytesIO()
        total = 0
        count = 0
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            if app_dir.is_dir():
                for root, dirs, files in os.walk(app_dir, followlinks=False):
                    dirs[:] = sorted(d for d in dirs if d not in HIDDEN_DIRS)
                    for fname in sorted(files):
                        fp = Path(root) / fname
                        if fp.is_symlink() or not fp.is_file():
                            continue
                        try:
                            resolved = fp.resolve()
                            if app_dir not in resolved.parents:
                                continue
                            sz = resolved.stat().st_size
                        except OSError:
                            continue
                        total += sz
                        count += 1
                        if total > max_bytes or count > MAX_ZIP_FILES:
                            raise ValueError("Проект превышает лимит архивации (64 МБ / 1500 файлов)")
                        arcname = fp.relative_to(app_dir).as_posix()
                        zf.write(resolved, arcname)
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(inst.get("name") or inst_id)).strip("-") or inst_id
        return f"{safe_name}-{inst_id}.zip", buf.getvalue()

    def write_file(self, inst_id: str, rel_path: str, content: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        raw = content.encode("utf-8")
        if len(raw) > MAX_FILE_EDIT_BYTES:
            raise ValueError("Файл слишком большой (макс. 512 КБ)")
        target = self._resolve_path(inst_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        self._get_rt(inst_id).disk_updated_at = 0.0
        return {"path": rel_path.replace("\\", "/").strip("/"), "size": len(raw)}

    def check_python_syntax(self, inst_id: str, rel_path: str, content: str) -> dict[str, Any]:
        """Static AST syntax check without executing any user code."""
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        clean_rel = (rel_path or "bot.py").replace("\\", "/").strip("/")
        if not clean_rel.lower().endswith((".py", ".pyw")):
            return {"ok": False, "path": clean_rel, "line": None, "col": None, "error": "Проверка синтаксиса доступна только для файлов .py / .pyw"}
        if len(content.encode("utf-8")) > MAX_FILE_EDIT_BYTES:
            raise ValueError("Файл слишком большой (макс. 512 КБ)")
        try:
            ast.parse(content.replace("\r\n", "\n"), filename=clean_rel)
            return {"ok": True, "path": clean_rel, "line": None, "col": None, "message": "Синтаксис Python корректен"}
        except SyntaxError as exc:
            return {
                "ok": False,
                "path": clean_rel,
                "line": exc.lineno or 1,
                "col": exc.offset or 1,
                "error": f"{type(exc).__name__}: {exc.msg}",
            }

    def list_packages(self, inst_id: str) -> dict[str, Any]:
        """List installed Python packages inside the container's venv (or system Python)."""
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        vp = self._venv_dir(inst_id) / "bin" / "python"
        if not vp.is_file():
            vp_win = self._venv_dir(inst_id) / "Scripts" / "python.exe"
            vp = vp_win if vp_win.is_file() else vp
        has_venv = vp.is_file()
        py = str(vp) if has_venv else self._python_bin(inst_id)
        try:
            proc = subprocess.run(
                [py, "-m", "pip", "list", "--format=json", "--disable-pip-version-check"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
                check=False,
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "HOME": str(self._inst_dir(inst_id)),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
            if proc.returncode != 0:
                return {"has_venv": has_venv, "python": py, "packages": [], "error": "pip недоступен в этом окружении"}
            import json as _json
            data = _json.loads(proc.stdout.decode("utf-8", errors="replace") or "[]")
            pkgs = [
                {"name": str(x.get("name", "")), "version": str(x.get("version", ""))}
                for x in data
                if isinstance(x, dict) and x.get("name")
            ]
            pkgs.sort(key=lambda x: x["name"].lower())
            return {"has_venv": has_venv, "python": py, "packages": pkgs, "error": ""}
        except subprocess.TimeoutExpired:
            return {"has_venv": has_venv, "python": py, "packages": [], "error": "Таймаут чтения списка пакетов"}
        except Exception as exc:
            return {"has_venv": has_venv, "python": py, "packages": [], "error": str(exc)[:160]}

    def mkdir(self, inst_id: str, rel_path: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target = self._resolve_path(inst_id, rel_path)
        target.mkdir(parents=True, exist_ok=True)
        self._get_rt(inst_id).disk_updated_at = 0.0
        return {"path": rel_path.replace("\\", "/").strip("/")}

    def rename_entry(self, inst_id: str, old_rel: str, new_rel: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        src = self._resolve_path(inst_id, old_rel)
        dst = self._resolve_path(inst_id, new_rel)
        if not src.exists():
            raise FileNotFoundError("Исходный объект не найден")
        if dst.exists():
            raise ValueError("Объект с таким именем уже существует")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        self._get_rt(inst_id).disk_updated_at = 0.0
        return {"path": new_rel.replace("\\", "/").strip("/")}

    def delete_entry(self, inst_id: str, rel_path: str) -> None:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target = self._resolve_path(inst_id, rel_path)
        if not target.exists():
            raise FileNotFoundError("Файл или папка не найдены")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        self._get_rt(inst_id).disk_updated_at = 0.0

    def upload_raw_file(self, inst_id: str, rel_path: str, raw: bytes) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("Файл превышает лимит 16 МБ")
        target = self._resolve_path(inst_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        self._get_rt(inst_id).disk_updated_at = 0.0
        self._sys_log(inst_id, f"Загружен файл: {rel_path} ({len(raw)} байт)")
        return {"path": rel_path.replace("\\", "/").strip("/"), "size": len(raw)}

    def extract_zip_bytes(self, inst_id: str, raw: bytes, dest_dir_rel: str = "") -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("ZIP слишком большой (макс. 16 МБ)")
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise ValueError("Некорректный ZIP-архив")
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError(f"Слишком много файлов в архиве (макс. {MAX_ZIP_FILES})")
        if sum(i.file_size for i in infos) > MAX_ZIP_UNCOMPRESSED:
            raise ValueError("Распакованный размер превышает 60 МБ")

        dest_root = self._resolve_path(inst_id, dest_dir_rel, allow_root=True)
        norm_names = [i.filename.replace("\\", "/").lstrip("/") for i in infos]
        top_dirs = {n.split("/", 1)[0] for n in norm_names if "/" in n}
        strip_prefix = next(iter(top_dirs)) + "/" if (len(top_dirs) == 1 and all("/" in n for n in norm_names)) else ""

        count = 0
        with zf:
            for info in infos:
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    continue
                name = info.filename.replace("\\", "/")
                if strip_prefix and name.startswith(strip_prefix):
                    name = name[len(strip_prefix) :]
                parts = [p for p in name.split("/") if p]
                if not parts or any(p in (".", "..") or p in HIDDEN_DIRS for p in parts):
                    continue
                target = dest_root.joinpath(*parts).resolve()
                if dest_root not in target.parents:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                count += 1
        self._get_rt(inst_id).disk_updated_at = 0.0
        self._sys_log(inst_id, f"Распакован ZIP: {count} файлов.")
        return {"extracted": count}

    def _clone_into(self, inst_id: str, git_url: str, branch: str = "main") -> tuple[int, str]:
        parsed = urllib.parse.urlparse(git_url.strip())
        if parsed.scheme != "https" or not parsed.netloc or git_url.strip().startswith("-"):
            raise ValueError("Разрешены только публичные HTTPS Git-ссылки (https://...)")
        br = validate_branch(branch)
        app_root = self._app_dir(inst_id).resolve()
        with tempfile.TemporaryDirectory(dir=str(self._inst_dir(inst_id))) as tmp:
            clone_dir = Path(tmp) / "repo"
            env_git = {"PATH": "/usr/local/bin:/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "HOME": str(self._inst_dir(inst_id))}
            res = subprocess.run(
                ["git", "-c", "protocol.file.allow=never", "clone", "--depth", "1", "--branch", br, "--", git_url.strip(), str(clone_dir)],
                env=env_git,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
            )
            if res.returncode != 0 and br == "main" and "not found in upstream" in (res.stdout or "").lower():
                res = subprocess.run(
                    ["git", "-c", "protocol.file.allow=never", "clone", "--depth", "1", "--", git_url.strip(), str(clone_dir)],
                    env=env_git,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
                )
            if res.returncode != 0:
                raise ValueError(f"Ошибка git clone: {res.stdout[-300:]}")
            rev = subprocess.run(
                ["git", "-C", str(clone_dir), "rev-parse", "HEAD"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=10,
            )
            commit_sha = rev.stdout.strip() if rev.returncode == 0 else ""
            count = 0
            for root, dirs, files in os.walk(clone_dir):
                dirs[:] = [d for d in dirs if d != ".git"]
                for f in files:
                    src = Path(root) / f
                    if src.is_symlink():
                        continue
                    rel = src.relative_to(clone_dir)
                    dst = (app_root / rel).resolve()
                    if app_root not in dst.parents:
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(src), str(dst))
                    count += 1
            return count, commit_sha

    def _snapshot_app(self, inst_id: str) -> None:
        app_root = self._app_dir(inst_id)
        prev_dir = self._inst_dir(inst_id) / ".prev_release"
        if prev_dir.exists():
            shutil.rmtree(prev_dir, ignore_errors=True)
        prev_dir.mkdir(parents=True, exist_ok=True)
        if not app_root.is_dir():
            return
        for root, dirs, files in os.walk(app_root):
            dirs[:] = [d for d in dirs if d not in HIDDEN_DIRS]
            for f in files:
                sp = Path(root) / f
                if sp.is_symlink():
                    continue
                dp = prev_dir / sp.relative_to(app_root)
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(sp), str(dp))

    def set_git_config(self, inst_id: str, git_url: str, git_branch: str, rotate_secret: bool = False) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        gu = git_url.strip()
        if gu:
            parsed = urllib.parse.urlparse(gu)
            if parsed.scheme != "https" or not parsed.netloc or gu.startswith("-"):
                raise ValueError("Разрешены только публичные HTTPS Git-ссылки")
        br = validate_branch(git_branch)
        self.db.update_instance(inst_id, {"git_url": gu, "git_branch": br})
        new_secret = ""
        if rotate_secret:
            new_secret = secrets.token_hex(24)
            self.db.set_git_webhook_secret(inst_id, new_secret)
        inst = self.db.get_instance(inst_id)
        assert inst is not None
        out = self._serialize(inst)
        if new_secret:
            out["webhook_secret"] = new_secret
        return out

    def git_deploy(self, inst_id: str, branch: str | None = None) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        git_url = str(inst.get("git_url") or "").strip()
        if not git_url:
            raise ValueError("Сначала укажи Git HTTPS URL в настройках деплоя")
        br = validate_branch(branch or str(inst.get("git_branch") or "main"))
        rt = self._get_rt(inst_id)
        was_running = rt.status == "running"
        self._snapshot_app(inst_id)
        old_commit = str(inst.get("curr_commit") or "")
        count, new_commit = self._clone_into(inst_id, git_url, br)
        if helper_available():
            try:
                helper_call("fix_permissions", {"bot_id": inst_id})
            except HelperUnavailable:
                pass
        self.db.update_instance(inst_id, {"git_branch": br, "prev_commit": old_commit, "curr_commit": new_commit})
        self._sys_log(inst_id, f"Git deploy ({br}): {count} файлов, коммит {new_commit[:8] or '—'}.")
        if was_running:
            self.restart_instance(inst_id)
        return {"copied": count, "branch": br, "prev_commit": old_commit, "curr_commit": new_commit}

    def git_rollback(self, inst_id: str) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        prev_dir = self._inst_dir(inst_id) / ".prev_release"
        if not prev_dir.is_dir():
            raise ValueError("Снимок предыдущей версии не найден")
        rt = self._get_rt(inst_id)
        was_running = rt.status == "running"
        app_root = self._app_dir(inst_id)
        if app_root.exists():
            shutil.rmtree(app_root, ignore_errors=True)
        app_root.mkdir(parents=True, exist_ok=True)
        restored = 0
        for root, _, files in os.walk(prev_dir):
            for f in files:
                sp = Path(root) / f
                dp = app_root / sp.relative_to(prev_dir)
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(sp), str(dp))
                restored += 1
        if helper_available():
            try:
                helper_call("fix_permissions", {"bot_id": inst_id})
            except HelperUnavailable:
                pass
        cur_c = str(inst.get("curr_commit") or "")
        prev_c = str(inst.get("prev_commit") or "")
        self.db.update_instance(inst_id, {"curr_commit": prev_c, "prev_commit": cur_c})
        self._sys_log(inst_id, f"Выполнен откат на коммит {prev_c[:8] or 'previous'} ({restored} файлов).")
        if was_running:
            self.restart_instance(inst_id)
        return {"restored": restored, "curr_commit": prev_c}

    def clone_repo(self, inst_id: str, git_url: str, branch: str = "main") -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        self._snapshot_app(inst_id)
        count, commit_sha = self._clone_into(inst_id, git_url, branch)
        if helper_available():
            try:
                helper_call("fix_permissions", {"bot_id": inst_id})
            except HelperUnavailable:
                pass
        self.db.update_instance(
            inst_id,
            {"git_url": git_url.strip(), "git_branch": validate_branch(branch), "prev_commit": inst.get("curr_commit", ""), "curr_commit": commit_sha},
        )
        self._sys_log(inst_id, f"Git clone завершён: {count} файлов ({commit_sha[:8] if commit_sha else '—'}).")
        return {"copied": count, "curr_commit": commit_sha}

    def run_scheduled_task(self, task: dict[str, Any]) -> str:
        iid = str(task["instance_id"])
        if not self.db.get_instance(iid):
            return "instance missing"
        if task["action"] == "restart":
            self.restart_instance(iid)
            self._sys_log(iid, f"Планировщик: перезапуск «{task['name']}».")
            return "restarted"
        rel = str(task.get("script_path") or "").strip()
        target = self._resolve_path(iid, rel)
        if not target.is_file() or target.suffix != ".py":
            raise ValueError("Скрипт планировщика не найден или не .py")
        py_bin = self._python_bin(iid)
        env = {
            "PATH": f"{self._venv_dir(iid) / 'bin'}:/usr/local/bin:/usr/bin:/bin",
            "PYTHONUNBUFFERED": "1",
            "HOME": str(self._inst_dir(iid)),
        }
        ep = self._env_path(iid)
        if ep.is_file():
            env.update(parse_env_text(ep.read_text(encoding="utf-8", errors="replace")))
        env.update(self.db.get_instance_secrets(iid))
        res = subprocess.run([py_bin, "-u", str(target)], cwd=str(self._app_dir(iid)), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        secs = self._get_secrets(iid)
        for line in (res.stdout or "").splitlines()[-40:]:
            self._append_log(iid, f"[task:{task['name']}] {line}", secs)
        return f"exit={res.returncode}"

    # .env
    def get_env(self, inst_id: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        ep = self._env_path(inst_id)
        env_map = parse_env_text(ep.read_text(encoding="utf-8", errors="replace")) if ep.is_file() else {}
        enc_map = self.db.get_instance_secrets(inst_id)
        for k, v in enc_map.items():
            env_map.setdefault(k, v)
        items = []
        for k, v in env_map.items():
            sec = is_secret_key(k)
            items.append({"key": k, "value": "" if sec else v, "masked": mask_secret(v) if sec else v, "is_secret": sec})
        return {"items": items}

    def save_env(self, inst_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        ep = self._env_path(inst_id)
        old_map = parse_env_text(ep.read_text(encoding="utf-8", errors="replace")) if ep.is_file() else {}
        old_map.update(self.db.get_instance_secrets(inst_id))
        new_map: dict[str, str] = {}
        secret_map: dict[str, str] = {}
        for row in items[:100]:
            k = str(row.get("key", "")).strip()
            if not ENV_KEY_RE.match(k):
                continue
            if bool(row.get("keep_existing", False)) and k in old_map:
                val = old_map[k]
            else:
                val = str(row.get("value", "")).replace("\r", "").replace("\n", "")
            new_map[k] = val
            if is_secret_key(k):
                secret_map[k] = val
        self.db.set_instance_secrets(inst_id, secret_map)
        ep.write_text(format_env_text(new_map), encoding="utf-8")
        try:
            os.chmod(str(ep), 0o660 if helper_available() else 0o600)
        except OSError:
            pass
        if helper_available():
            try:
                helper_call("fix_permissions", {"bot_id": inst_id})
            except HelperUnavailable:
                pass
        self._sys_log(inst_id, "Переменные окружения (.env) обновлены (секреты зашифрованы в базе).")
        return self.get_env(inst_id)

    # Packages / venv
    def install_packages(self, inst_id: str, requirements_text: str) -> dict[str, Any]:
        inst = self.db.get_instance(inst_id)
        if not inst:
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        if rt.installing:
            raise ValueError("Установка уже выполняется")
        lines = [ln.strip() for ln in requirements_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        for ln in lines:
            low = ln.lower()
            if ln.startswith("-") or "://" in ln or "file:" in low or "git+" in low or not re.match(r"^[A-Za-z0-9._\-\[\]<>=!~,; ]+$", ln):
                raise ValueError(f"Недопустимая строка зависимости: {ln}")

        req_file = self._app_dir(inst_id) / "requirements.txt"
        req_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        if not lines:
            return {"started": False, "message": "requirements.txt сохранён (пуст)."}

        was_running = rt.status == "running"
        if was_running:
            self._terminate(rt, force=False, update_desired=False)
        rt.installing = True
        rt.status = "installing"
        secrets_list = self._get_secrets(inst_id)

        def worker() -> None:
            try:
                vdir = self._venv_dir(inst_id)
                vpip = vdir / "bin" / "pip"
                if not vpip.is_file():
                    py_sel = validate_python_bin(str(inst.get("python_bin") or "/usr/bin/python3"))
                    self._sys_log(inst_id, f"Создаю изолированное окружение Python (venv: {py_sel})…")
                    p = subprocess.Popen([py_sel, "-m", "venv", str(vdir)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    assert p.stdout is not None
                    for raw in iter(p.stdout.readline, b""):
                        self._append_log(inst_id, raw.decode("utf-8", errors="replace"), secrets_list)
                    p.wait()
                    if p.returncode != 0:
                        self._sys_log(inst_id, f"Ошибка создания venv (код {p.returncode})")
                        return
                self._sys_log(inst_id, f"pip install -r requirements.txt ({len(lines)} шт.)…")
                p = subprocess.Popen(
                    [str(vpip), "install", "--no-cache-dir", "-r", str(req_file)],
                    cwd=str(self._app_dir(inst_id)),
                    env={"PATH": f"{vdir / 'bin'}:/usr/local/bin:/usr/bin:/bin", "HOME": str(self._inst_dir(inst_id)), "PYTHONUNBUFFERED": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                )
                assert p.stdout is not None
                for raw in iter(p.stdout.readline, b""):
                    self._append_log(inst_id, raw.decode("utf-8", errors="replace"), secrets_list)
                p.wait()
                if helper_available():
                    try:
                        helper_call("fix_permissions", {"bot_id": inst_id})
                    except HelperUnavailable:
                        pass
                self._sys_log(inst_id, "Зависимости установлены." if p.returncode == 0 else f"Ошибка pip install (код {p.returncode}).")
            except Exception as err:
                self._sys_log(inst_id, f"Ошибка установки: {err}")
            finally:
                rt.installing = False
                rt.status = "offline"
                rt.disk_updated_at = 0.0
                if was_running:
                    fresh = self.db.get_instance(inst_id)
                    if fresh:
                        try:
                            self._spawn(fresh, rt)
                        except Exception as e:
                            rt.status = "crashed"
                            rt.last_error = str(e)

        threading.Thread(target=worker, name=f"pip-{inst_id}", daemon=True).start()
        return {"started": True, "message": "Установка запущена — смотри вывод в «Console»."}

    def reset_venv(self, inst_id: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        if rt.status == "running" or rt.installing:
            raise ValueError("Сначала останови контейнер")
        vdir = self._venv_dir(inst_id)
        if vdir.exists():
            shutil.rmtree(vdir, ignore_errors=True)
        rt.disk_updated_at = 0.0
        self._sys_log(inst_id, "Виртуальное окружение (venv) удалено.")
        return {"ok": True}

    # Console logs
    def get_logs(self, inst_id: str, tail: int = 250, level: str = "ALL") -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        secs = self._get_secrets(inst_id)
        with rt.log_cond:
            raw = [self._scrub(line, secs) for _, line in list(rt.log_ring)]
            seq = rt.log_seq
        filtered = [ln for ln in raw if matches_log_level(ln, level)]
        return {"lines": filtered[-max(1, min(400, tail)):], "seq": seq}

    def clear_logs(self, inst_id: str) -> None:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        lp = self._log_path(inst_id)
        try:
            if lp.is_file():
                lp.write_text("", encoding="utf-8")
        except OSError:
            pass
        with rt.log_cond:
            rt.log_ring.clear()
            rt.log_seq += 1
            rt.log_cond.notify_all()

    def download_log(self, inst_id: str) -> bytes:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        lp = self._log_path(inst_id)
        if not lp.is_file():
            return b""
        return self._scrub(lp.read_text(encoding="utf-8", errors="replace"), self._get_secrets(inst_id)).encode("utf-8")

    def wait_logs(self, inst_id: str, last_seq: int, timeout: float = 15.0) -> tuple[int, list[str]]:
        rt = self._get_rt(inst_id)
        with rt.log_cond:
            if rt.log_seq == last_seq and not self._stop_event.is_set():
                rt.log_cond.wait(timeout=timeout)
            return rt.log_seq, [line for seq, line in rt.log_ring if seq > last_seq]
