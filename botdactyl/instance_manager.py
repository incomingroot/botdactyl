#!/usr/bin/env python3
"""Pterodactyl-style isolated Python runtime, file manager, console log streaming, and venv manager."""

from __future__ import annotations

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
SECRET_KEY_MARKERS = ("TOKEN", "SECRET", "KEY", "PASS", "DATABASE_URL", "DSN", "URI")
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
CLK_TCK = os.sysconf("SC_CLK_TCK")
HIDDEN_DIRS = {"__pycache__", ".git", ".venv", "venv"}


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


class InstanceManager:
    def __init__(self, db: PanelDB) -> None:
        self.db = db
        SERVERS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(SERVERS_DIR), 0o700)
        except OSError:
            pass
        self._lock = threading.RLock()
        self._runtimes: dict[str, InstanceRuntime] = {}
        self._stop_event = threading.Event()
        self._sup_thread: threading.Thread | None = None
        self._cached_total_disk = 0
        self._cached_total_disk_ts = 0.0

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
        ep = self._env_path(inst_id)
        if not ep.is_file():
            return []
        try:
            env_map = parse_env_text(ep.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return []
        return [v for k, v in env_map.items() if is_secret_key(k) and len(v) >= 10]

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
        return str(vp) if vp.is_file() else "/usr/bin/python3"

    def _preload_logs(self, inst_id: str, rt: InstanceRuntime) -> None:
        lp = self._log_path(inst_id)
        if not lp.is_file():
            return
        try:
            with open(lp, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()[-300:]
            with rt.log_cond:
                for line in lines:
                    rt.log_seq += 1
                    rt.log_ring.append((rt.log_seq, line.rstrip("\r\n")))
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

    def _serialize(self, inst: dict[str, Any]) -> dict[str, Any]:
        rt = self._get_rt(inst["id"])
        if rt.disk_updated_at == 0.0:
            rt.disk_bytes = dir_size_bytes(self._inst_dir(inst["id"]))
            rt.disk_updated_at = time.monotonic()
        return {
            "id": inst["id"],
            "name": inst["name"],
            "description": inst["description"],
            "startup_cmd": inst["startup_cmd"],
            "auto_restart": bool(inst["auto_restart"]),
            "desired_state": inst["desired_state"],
            "status": rt.status,
            "pid": rt.proc.pid if rt.proc and rt.proc.poll() is None else None,
            "uptime_seconds": round(time.time() - rt.started_at, 0) if rt.started_at and rt.status == "running" else None,
            "cpu_percent": rt.cpu_percent,
            "mem_bytes": rt.mem_bytes,
            "disk_bytes": rt.disk_bytes,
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

    def create_instance(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()[:64]
        if not name:
            raise ValueError("Укажи название сервера/бота")
        description = str(payload.get("description", "")).strip()[:200]
        startup_cmd = str(payload.get("startup_cmd", "python bot.py")).strip()[:250] or "python bot.py"
        auto_restart = bool(payload.get("auto_restart", True))
        git_url = str(payload.get("git_url", "")).strip()

        inst_id = secrets.token_hex(6)
        # Validate startup syntax early
        self._parse_startup_cmd(inst_id, startup_cmd)

        idir = self._inst_dir(inst_id)
        app_dir = self._app_dir(inst_id)
        app_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(idir), 0o700)
        except OSError:
            pass

        # Create empty .env safely
        ep = self._env_path(inst_id)
        ep.write_text("", encoding="utf-8")
        try:
            os.chmod(str(ep), 0o600)
        except OSError:
            pass

        if git_url:
            self._clone_into(inst_id, git_url)

        inst = self.db.create_instance(
            {
                "id": inst_id,
                "name": name,
                "description": description,
                "startup_cmd": startup_cmd,
                "auto_restart": auto_restart,
                "desired_state": "stopped",
            }
        )
        self._sys_log(inst_id, f"Контейнер «{name}» создан. Загрузи файлы во вкладке «Files» и задай команду запуска в «Startup».")
        if git_url:
            self._sys_log(inst_id, "Репозиторий успешно клонирован.")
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
        inst = self.db.update_instance(inst_id, updates) or inst
        self._sys_log(inst_id, "Настройки контейнера обновлены.")
        return self._serialize(inst)

    def delete_instance(self, inst_id: str) -> None:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        self._terminate(rt, force=True, update_desired=False)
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

        # Ensure safe ownership/isolation via root helper when available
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
                helper_call("bot_start", {"bot_id": iid})
                rt.status = "running"
                rt.started_at = time.time()
                self._sys_log(iid, f"Started isolated systemd unit botdactyl-bot-{iid}.service (user bd-{iid})")
                return
            except HelperUnavailable:
                pass

        # Fallback (local dev / non-systemd environments): direct isolated subprocess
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
            entries.append({"name": entry.name, "path": rel, "is_dir": entry.is_dir(), "size": size, "mtime": mtime})
        cur_rel = "" if target_dir == app_root else str(target_dir.relative_to(app_root)).replace(os.sep, "/")
        return {"cwd": cur_rel, "entries": entries}

    def read_file(self, inst_id: str, rel_path: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target = self._resolve_path(inst_id, rel_path)
        if not target.is_file():
            raise FileNotFoundError("Файл не найден")
        if target.stat().st_size > MAX_FILE_EDIT_BYTES:
            raise ValueError("Файл слишком большой для текстового редактора (макс. 512 КБ)")
        return {"path": rel_path.replace("\\", "/").strip("/"), "content": target.read_text(encoding="utf-8", errors="replace")}

    def write_file(self, inst_id: str, rel_path: str, content: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        raw = content.encode("utf-8")
        if len(raw) > MAX_FILE_EDIT_BYTES:
            raise ValueError("Файл слишком большой (макс. 512 КБ)")
        target = self._resolve_path(inst_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return {"path": rel_path.replace("\\", "/").strip("/"), "size": len(raw)}

    def mkdir(self, inst_id: str, rel_path: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        target = self._resolve_path(inst_id, rel_path)
        target.mkdir(parents=True, exist_ok=True)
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

    def upload_raw_file(self, inst_id: str, rel_path: str, raw: bytes) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("Файл превышает лимит 16 МБ")
        target = self._resolve_path(inst_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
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
        self._sys_log(inst_id, f"Распакован ZIP: {count} файлов.")
        return {"extracted": count}

    def _clone_into(self, inst_id: str, git_url: str) -> int:
        parsed = urllib.parse.urlparse(git_url.strip())
        if parsed.scheme != "https" or not parsed.netloc or git_url.strip().startswith("-"):
            raise ValueError("Разрешены только публичные HTTPS Git-ссылки (https://...)")
        app_root = self._app_dir(inst_id).resolve()
        with tempfile.TemporaryDirectory(dir=str(self._inst_dir(inst_id))) as tmp:
            clone_dir = Path(tmp) / "repo"
            res = subprocess.run(
                ["git", "-c", "protocol.file.allow=never", "clone", "--depth", "1", "--", git_url.strip(), str(clone_dir)],
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0", "HOME": str(self._inst_dir(inst_id))},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
            )
            if res.returncode != 0:
                raise ValueError(f"Ошибка git clone: {res.stdout[-300:]}")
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
            return count

    def clone_repo(self, inst_id: str, git_url: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        count = self._clone_into(inst_id, git_url)
        self._sys_log(inst_id, f"Git clone завершён: {count} файлов.")
        return {"copied": count}

    # .env
    def get_env(self, inst_id: str) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        ep = self._env_path(inst_id)
        env_map = parse_env_text(ep.read_text(encoding="utf-8", errors="replace")) if ep.is_file() else {}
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
        new_map: dict[str, str] = {}
        for row in items[:100]:
            k = str(row.get("key", "")).strip()
            if not ENV_KEY_RE.match(k):
                continue
            if bool(row.get("keep_existing", False)) and k in old_map:
                new_map[k] = old_map[k]
            else:
                new_map[k] = str(row.get("value", "")).replace("\r", "").replace("\n", "")
        ep.write_text(format_env_text(new_map), encoding="utf-8")
        try:
            os.chmod(str(ep), 0o600)
        except OSError:
            pass
        self._sys_log(inst_id, "Переменные окружения (.env) обновлены.")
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
                    self._sys_log(inst_id, "Создаю изолированное окружение Python (venv)…")
                    p = subprocess.Popen(["/usr/bin/python3", "-m", "venv", str(vdir)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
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
    def get_logs(self, inst_id: str, tail: int = 250) -> dict[str, Any]:
        if not self.db.get_instance(inst_id):
            raise KeyError("Контейнер не найден")
        rt = self._get_rt(inst_id)
        with rt.log_cond:
            return {"lines": [line for _, line in list(rt.log_ring)[-max(1, min(400, tail)):]], "seq": rt.log_seq}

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
