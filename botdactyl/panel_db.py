#!/usr/bin/env python3
"""SQLite WAL storage, scrypt password hashing, sessions, CSRF, and rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from migrations import migrate_up
from security import SecretBox, consume_backup_code, verify_totp

DATA_DIR = Path(os.environ.get("BOTDACTYL_DATA_DIR", "/var/lib/botdactyl"))
DB_PATH = DATA_DIR / "panel.db"
SESSION_TTL_SECONDS = 7 * 24 * 3600
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1


def hash_password(password: str, salt: bytes | None = None) -> str:
    if salt is None:
        salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=32,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        parts = encoded.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 12:
        return "*" * len(value)
    prefix = value[:9] if ":" in value[:14] else value[:6]
    return f"{prefix}•••••{value[-4:]}"


class RateLimiter:
    def __init__(self, max_attempts: int = 8, window_sec: float = 300.0) -> None:
        self._max = max_attempts
        self._window = window_sec
        self._lock = threading.Lock()
        self._attempts: dict[str, list[float]] = {}

    def is_blocked(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            lst = [t for t in self._attempts.get(key, []) if now - t < self._window]
            if lst:
                self._attempts[key] = lst
            else:
                self._attempts.pop(key, None)
            if len(lst) >= self._max:
                return True, int(max(1, self._window - (now - lst[0])))
            return False, 0

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            lst = [t for t in self._attempts.get(key, []) if now - t < self._window]
            lst.append(now)
            self._attempts[key] = lst

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


class PanelDB:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        migrate_up(db_path)
        self.secret_box = SecretBox(db_path.parent / ".secret_key")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        try:
            os.chmod(str(db_path), 0o600)
        except OSError:
            pass

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # Auth
    def has_users(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
            return bool(row and row["c"] > 0)

    def ensure_user(self, username: str, password: str, must_change_password: bool = False) -> bool:
        if self.has_users():
            return False
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users (username, password_hash, must_change_password, role, created_at, updated_at)
                VALUES (?, ?, ?, 'admin', ?, ?)
                """,
                (username.strip(), hash_password(password), 1 if must_change_password else 0, now, now),
            )
            self._conn.commit()
        return True

    def authenticate(self, username: str, password: str, totp_code: str = "") -> tuple[dict[str, Any] | None, str]:
        """Returns (user_dict, status) where status is 'ok' | 'invalid' | 'requires_2fa'."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id, username, password_hash, must_change_password,
                       totp_secret_enc, totp_enabled, backup_codes_json, role, allowed_instances_json
                FROM users WHERE username = ?
                """,
                (username.strip(),),
            ).fetchone()
        if not row:
            verify_password(password, "scrypt$16384$8$1$" + ("00" * 16) + "$" + ("00" * 32))
            return None, "invalid"
        if not verify_password(password, row["password_hash"]):
            return None, "invalid"
        if row["totp_enabled"]:
            if not totp_code:
                return None, "requires_2fa"
            secret = self.secret_box.decrypt(row["totp_secret_enc"])
            ok = bool(secret and verify_totp(secret, totp_code))
            if not ok:
                try:
                    codes = json.loads(row["backup_codes_json"] or "[]")
                except json.JSONDecodeError:
                    codes = []
                matched, remaining = consume_backup_code(totp_code, codes)
                if not matched:
                    return None, "invalid"
                with self._lock:
                    self._conn.execute(
                        "UPDATE users SET backup_codes_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(remaining), time.time(), row["id"]),
                    )
                    self._conn.commit()
        return {
            "id": row["id"],
            "username": row["username"],
            "must_change_password": bool(row["must_change_password"]),
            "totp_enabled": bool(row["totp_enabled"]),
            "role": row["role"] or "admin",
            "allowed_instances": json.loads(row["allowed_instances_json"] or "[]"),
        }, "ok"

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, must_change_password, totp_enabled, role, allowed_instances_json, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "username": row["username"],
            "must_change_password": bool(row["must_change_password"]),
            "totp_enabled": bool(row["totp_enabled"]),
            "role": row["role"] or "admin",
            "allowed_instances": json.loads(row["allowed_instances_json"] or "[]"),
            "created_at": row["created_at"],
        }

    def set_totp_pending(self, user_id: int, secret: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE users SET totp_secret_enc = ?, updated_at = ? WHERE id = ?",
                (self.secret_box.encrypt(secret), time.time(), user_id),
            )
            self._conn.commit()

    def enable_totp(self, user_id: int, code: str, backup_hashes: list[str]) -> tuple[bool, str]:
        with self._lock:
            row = self._conn.execute("SELECT totp_secret_enc FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not row["totp_secret_enc"]:
            return False, "Сначала сгенерируйте секрет 2FA"
        secret = self.secret_box.decrypt(row["totp_secret_enc"])
        if not verify_totp(secret, code):
            return False, "Неверный 6-значный код 2FA"
        with self._lock:
            self._conn.execute(
                "UPDATE users SET totp_enabled = 1, backup_codes_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(backup_hashes), time.time(), user_id),
            )
            self._conn.commit()
        return True, "2FA включена"

    def disable_totp(self, user_id: int, current_password: str, code: str) -> tuple[bool, str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT password_hash, totp_secret_enc, totp_enabled, backup_codes_json FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return False, "Пользователь не найден"
        if not verify_password(current_password, row["password_hash"]):
            return False, "Неверный пароль"
        if row["totp_enabled"]:
            secret = self.secret_box.decrypt(row["totp_secret_enc"])
            ok = bool(secret and verify_totp(secret, code))
            if not ok:
                try:
                    codes = json.loads(row["backup_codes_json"] or "[]")
                except json.JSONDecodeError:
                    codes = []
                ok, _ = consume_backup_code(code, codes)
            if not ok:
                return False, "Неверный код 2FA или резервный код"
        with self._lock:
            self._conn.execute(
                "UPDATE users SET totp_enabled = 0, totp_secret_enc = '', backup_codes_json = '[]', updated_at = ? WHERE id = ?",
                (time.time(), user_id),
            )
            self._conn.commit()
        return True, "2FA отключена"

    def update_credentials(
        self,
        user_id: int,
        current_password: str,
        new_username: str | None = None,
        new_password: str | None = None,
        keep_session_hash: str | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, password_hash FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        if not row:
            return False, "Пользователь не найден"
        if not verify_password(current_password, row["password_hash"]):
            return False, "Неверный текущий пароль"

        final_user = (new_username or row["username"]).strip()
        if len(final_user) < 3 or len(final_user) > 32:
            return False, "Логин должен быть от 3 до 32 символов"
        if not all(ch.isalnum() or ch in "._-" for ch in final_user):
            return False, "Логин может содержать только буквы, цифры и . _ -"

        final_hash = row["password_hash"]
        clear_must_change = False
        if new_password:
            if len(new_password) < 8:
                return False, "Новый пароль должен быть не короче 8 символов"
            final_hash = hash_password(new_password)
            clear_must_change = True

        try:
            with self._lock:
                self._conn.execute(
                    "UPDATE users SET username = ?, password_hash = ?, must_change_password = CASE WHEN ? THEN 0 ELSE must_change_password END, updated_at = ? WHERE id = ?",
                    (final_user, final_hash, 1 if clear_must_change else 0, time.time(), user_id),
                )
                if new_password:
                    if keep_session_hash:
                        self._conn.execute(
                            "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                            (user_id, keep_session_hash),
                        )
                    else:
                        self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                self._conn.commit()
            if clear_must_change:
                creds = self.db_path.parent / "credentials.txt"
                if creds.is_file():
                    try:
                        creds.unlink()
                    except OSError:
                        pass
            return True, "Данные входа обновлены"
        except sqlite3.IntegrityError:
            return False, "Такой логин уже занят"

    # Sessions
    def create_session(self, user_id: int, user_agent: str = "", ip: str = "") -> tuple[str, str, float]:
        raw = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        now = time.time()
        exp = now + SESSION_TTL_SECONDS
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            self._conn.execute(
                "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at, user_agent, ip, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (hash_token(raw), user_id, csrf, now, exp, user_agent[:200], ip[:64], now),
            )
            self._conn.commit()
        return raw, csrf, exp

    def get_session(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token:
            return None
        th = hash_token(raw_token)
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.token_hash, s.user_id, s.csrf_token, s.expires_at, s.ip,
                       u.username, u.must_change_password, u.totp_enabled, u.role, u.allowed_instances_json
                FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (th,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= now:
                self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (th,))
                self._conn.commit()
                return None
            self._conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, th))
            self._conn.commit()
            d = dict(row)
            d["must_change_password"] = bool(d["must_change_password"])
            d["totp_enabled"] = bool(d["totp_enabled"])
            d["role"] = d["role"] or "admin"
            d["allowed_instances"] = json.loads(d.pop("allowed_instances_json", "[]") or "[]")
            return d

    def list_sessions(self, user_id: int, current_token_hash: str) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT token_hash, created_at, expires_at, last_seen_at, user_agent, ip FROM sessions WHERE user_id = ? AND expires_at > ? ORDER BY last_seen_at DESC",
                (user_id, now),
            ).fetchall()
        return [
            {
                "id": r["token_hash"][:16],
                "created_at": r["created_at"],
                "expires_at": r["expires_at"],
                "last_seen_at": r["last_seen_at"],
                "user_agent": r["user_agent"],
                "ip": r["ip"],
                "is_current": r["token_hash"] == current_token_hash,
            }
            for r in rows
        ]

    def revoke_session_prefix(self, user_id: int, prefix: str) -> bool:
        if len(prefix) < 12:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash LIKE ?",
                (user_id, f"{prefix}%"),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def revoke_other_sessions(self, user_id: int, keep_token_hash: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (user_id, keep_token_hash),
            )
            self._conn.commit()
            return int(cur.rowcount)

    # Audit log
    def log_audit(self, user_id: int | None, username: str, action: str, target: str = "", ip: str = "", details: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_logs (ts, user_id, username, action, target, ip, details) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.time(), user_id, str(username)[:64], str(action)[:64], str(target)[:128], str(ip)[:64], str(details)[:400]),
            )
            self._conn.execute(
                "DELETE FROM audit_logs WHERE id NOT IN (SELECT id FROM audit_logs ORDER BY id DESC LIMIT 5000)"
            )
            self._conn.commit()

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, username, action, target, ip, details FROM audit_logs ORDER BY id DESC LIMIT ?",
                (max(1, min(500, limit)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_session(self, raw_token: str) -> None:
        if not raw_token:
            return
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw_token),))
            self._conn.commit()

    def count_sessions(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM sessions WHERE expires_at > ?", (time.time(),)
            ).fetchone()
            return int(row["c"]) if row else 0

    # Instances
    def list_instances(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM instances ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_instance(self, inst_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM instances WHERE id = ?", (inst_id,)).fetchone()
        return dict(row) if row else None

    def create_instance(self, data: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        inst_id = data["id"]
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO instances (
                    id, name, description, startup_cmd, auto_restart, desired_state,
                    cpu_quota_pct, mem_limit_mb, tasks_max, disk_limit_mb, python_bin,
                    git_url, git_branch, git_webhook_secret_enc, prev_commit, curr_commit,
                    owner_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    inst_id,
                    data["name"],
                    data.get("description", ""),
                    data.get("startup_cmd", "python bot.py"),
                    1 if data.get("auto_restart", True) else 0,
                    data.get("desired_state", "stopped"),
                    int(data.get("cpu_quota_pct", 50)),
                    int(data.get("mem_limit_mb", 256)),
                    int(data.get("tasks_max", 64)),
                    int(data.get("disk_limit_mb", 1024)),
                    str(data.get("python_bin", "/usr/bin/python3")),
                    str(data.get("git_url", "")),
                    str(data.get("git_branch", "main")),
                    str(data.get("git_webhook_secret_enc", "")),
                    str(data.get("prev_commit", "")),
                    str(data.get("curr_commit", "")),
                    data.get("owner_id"),
                    now,
                    now,
                ),
            )
            self._conn.commit()
        inst = self.get_instance(inst_id)
        assert inst is not None
        return inst

    def update_instance(self, inst_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "description",
            "startup_cmd",
            "auto_restart",
            "desired_state",
            "cpu_quota_pct",
            "mem_limit_mb",
            "tasks_max",
            "disk_limit_mb",
            "python_bin",
            "git_url",
            "git_branch",
            "git_webhook_secret_enc",
            "prev_commit",
            "curr_commit",
            "owner_id",
        }
        int_fields = {"cpu_quota_pct", "mem_limit_mb", "tasks_max", "disk_limit_mb"}
        updates: list[str] = []
        values: list[Any] = []
        for k, v in fields.items():
            if k not in allowed:
                continue
            updates.append(f"{k} = ?")
            if k == "auto_restart":
                values.append(1 if v else 0)
            elif k in int_fields:
                values.append(int(v))
            else:
                values.append(v)
        if not updates:
            return self.get_instance(inst_id)
        updates.append("updated_at = ?")
        values.append(time.time())
        values.append(inst_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE instances SET {', '.join(updates)} WHERE id = ?", tuple(values)
            )
            self._conn.commit()
        return self.get_instance(inst_id)

    def delete_instance(self, inst_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM instances WHERE id = ?", (inst_id,))
            self._conn.commit()

    # Encrypted instance secrets
    def get_instance_secrets(self, inst_id: str) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value_enc FROM instance_secrets WHERE instance_id = ?",
                (inst_id,),
            ).fetchall()
        out: dict[str, str] = {}
        for r in rows:
            val = self.secret_box.decrypt(str(r["value_enc"]))
            if val is not None:
                out[str(r["key"])] = val
        return out

    def set_instance_secrets(self, inst_id: str, secrets_map: dict[str, str]) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM instance_secrets WHERE instance_id = ?", (inst_id,))
            for k, v in secrets_map.items():
                self._conn.execute(
                    """
                    INSERT INTO instance_secrets (instance_id, key, value_enc, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (inst_id, str(k), self.secret_box.encrypt(str(v)), now),
                )
            self._conn.commit()

    def get_git_webhook_secret(self, inst_id: str) -> str:
        inst = self.get_instance(inst_id)
        if not inst or not inst.get("git_webhook_secret_enc"):
            return ""
        return self.secret_box.decrypt(str(inst["git_webhook_secret_enc"])) or ""

    def set_git_webhook_secret(self, inst_id: str, raw_secret: str) -> None:
        enc = self.secret_box.encrypt(raw_secret) if raw_secret else ""
        self.update_instance(inst_id, {"git_webhook_secret_enc": enc})

    # Scheduled tasks
    def list_scheduled_tasks(self, inst_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM scheduled_tasks WHERE instance_id = ? ORDER BY id ASC",
                (inst_id,),
            ).fetchall()
        return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]

    def list_all_scheduled_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM scheduled_tasks WHERE enabled = 1 ORDER BY id ASC"
            ).fetchall()
        return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]

    def create_scheduled_task(self, inst_id: str, data: dict[str, Any]) -> dict[str, Any]:
        action = str(data.get("action", "restart")).strip()
        if action not in ("restart", "script"):
            raise ValueError("Действие задачи: restart или script")
        sched_type = str(data.get("schedule_type", "interval")).strip()
        if sched_type not in ("interval", "daily"):
            raise ValueError("Тип расписания: interval или daily")
        name = str(data.get("name", "")).strip()[:64] or (f"Рестарт ({sched_type})" if action == "restart" else "Скрипт")
        script_path = str(data.get("script_path", "")).strip()[:200] if action == "script" else ""
        if action == "script" and not script_path:
            raise ValueError("Укажи путь к .py скрипту внутри /app")
        interval_min = max(1, min(10080, int(data.get("interval_minutes") or 60)))
        daily_time = str(data.get("daily_time") or "03:00").strip()
        if sched_type == "daily":
            parts = daily_time.split(":")
            if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit() and 0 <= int(parts[0]) <= 23 and 0 <= int(parts[1]) <= 59):
                raise ValueError("Время daily должно быть в формате HH:MM (UTC)")
            daily_time = f"{int(parts[0]):02d}:{int(parts[1]):02d}"
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO scheduled_tasks (
                    instance_id, name, action, script_path, schedule_type,
                    interval_minutes, daily_time, enabled, last_run_at, last_status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)
                """,
                (inst_id, name, action, script_path, sched_type, interval_min, daily_time, 1 if data.get("enabled", True) else 0, now),
            )
            tid = int(cur.lastrowid)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM scheduled_tasks WHERE id = ?", (tid,)).fetchone()
        return {**dict(row), "enabled": bool(row["enabled"])}

    def delete_scheduled_task(self, inst_id: str, task_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM scheduled_tasks WHERE instance_id = ? AND id = ?",
                (inst_id, int(task_id)),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def mark_task_run(self, task_id: int, ts: float, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE scheduled_tasks SET last_run_at = ?, last_status = ? WHERE id = ?",
                (ts, str(status)[:200], int(task_id)),
            )
            self._conn.commit()

    # Settings key/value store
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM panel_settings WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO panel_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, str(value), time.time()),
            )
            self._conn.commit()

    def get_settings(self, keys: list[str] | None = None) -> dict[str, str]:
        with self._lock:
            if keys:
                ph = ",".join("?" for _ in keys)
                rows = self._conn.execute(
                    f"SELECT key, value FROM panel_settings WHERE key IN ({ph})", tuple(keys)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT key, value FROM panel_settings").fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    # Multi-user RBAC
    VALID_ROLES = ("admin", "operator", "viewer")
    VALID_SCOPES = ("instances:read", "instances:control", "instances:write", "vps:read", "backups:read", "backups:write")

    @staticmethod
    def can_access_instance(user: dict[str, Any], inst: dict[str, Any] | None) -> bool:
        if not inst:
            return False
        if (user.get("role") or "admin") == "admin":
            return True
        if inst.get("owner_id") is not None and int(inst["owner_id"]) == int(user.get("id", user.get("user_id", -1))):
            return True
        allowed = user.get("allowed_instances") or []
        return inst["id"] in allowed

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, username, role, allowed_instances_json, totp_enabled, must_change_password, created_at FROM users ORDER BY id ASC"
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "username": r["username"],
                "role": r["role"] or "admin",
                "allowed_instances": json.loads(r["allowed_instances_json"] or "[]"),
                "totp_enabled": bool(r["totp_enabled"]),
                "must_change_password": bool(r["must_change_password"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def create_user(self, username: str, password: str, role: str = "operator", allowed_instances: list[str] | None = None) -> dict[str, Any]:
        u = username.strip()
        if len(u) < 3 or len(u) > 32 or not all(ch.isalnum() or ch in "._-" for ch in u):
            raise ValueError("Логин: 3..32 символа (буквы, цифры, . _ -)")
        if len(password) < 8:
            raise ValueError("Пароль должен быть не короче 8 символов")
        if role not in self.VALID_ROLES:
            raise ValueError("Роль должна быть admin, operator или viewer")
        allowed = [str(x).strip() for x in (allowed_instances or []) if str(x).strip()]
        now = time.time()
        try:
            with self._lock:
                cur = self._conn.execute(
                    """
                    INSERT INTO users (username, password_hash, must_change_password, role, allowed_instances_json, created_at, updated_at)
                    VALUES (?, ?, 0, ?, ?, ?, ?)
                    """,
                    (u, hash_password(password), role, json.dumps(allowed), now, now),
                )
                uid = int(cur.lastrowid)
                self._conn.commit()
        except sqlite3.IntegrityError:
            raise ValueError("Пользователь с таким логином уже существует")
        res = self.get_user(uid)
        assert res is not None
        return res

    def update_user(
        self,
        user_id: int,
        role: str | None = None,
        allowed_instances: list[str] | None = None,
        new_password: str | None = None,
    ) -> dict[str, Any]:
        target = self.get_user(user_id)
        if not target:
            raise KeyError("Пользователь не найден")
        if role is not None:
            if role not in self.VALID_ROLES:
                raise ValueError("Недопустимая роль")
            if target["role"] == "admin" and role != "admin":
                admins = sum(1 for x in self.list_users() if x["role"] == "admin")
                if admins <= 1:
                    raise ValueError("Нельзя понизить последнего администратора")
        updates = ["updated_at = ?"]
        vals: list[Any] = [time.time()]
        if role is not None:
            updates.append("role = ?")
            vals.append(role)
        if allowed_instances is not None:
            allowed = [str(x).strip() for x in allowed_instances if str(x).strip()]
            updates.append("allowed_instances_json = ?")
            vals.append(json.dumps(allowed))
        if new_password:
            if len(new_password) < 8:
                raise ValueError("Пароль должен быть не короче 8 символов")
            updates.append("password_hash = ?")
            vals.append(hash_password(new_password))
        vals.append(int(user_id))
        with self._lock:
            self._conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", tuple(vals))
            if new_password:
                self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (int(user_id),))
            self._conn.commit()
        res = self.get_user(user_id)
        assert res is not None
        return res

    def delete_user(self, user_id: int) -> None:
        target = self.get_user(user_id)
        if not target:
            raise KeyError("Пользователь не найден")
        if target["role"] == "admin":
            admins = sum(1 for x in self.list_users() if x["role"] == "admin")
            if admins <= 1:
                raise ValueError("Нельзя удалить последнего администратора")
        with self._lock:
            self._conn.execute("DELETE FROM users WHERE id = ?", (int(user_id),))
            self._conn.commit()

    # Scoped REST API v1 tokens
    def create_api_token(self, user_id: int, name: str, scopes: list[str], ttl_days: int = 0) -> dict[str, Any]:
        clean_name = name.strip()[:64] or "API token"
        valid = [sc for sc in scopes if sc in self.VALID_SCOPES]
        if not valid:
            raise ValueError("Выберите хотя бы одно право доступа (scope)")
        tid = secrets.token_hex(6)
        raw_tok = f"bd_{secrets.token_urlsafe(24)}"
        now = time.time()
        exp = now + ttl_days * 86400 if ttl_days and ttl_days > 0 else 0.0
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO api_tokens (id, name, token_hash, prefix, user_id, scopes_json, created_at, last_used_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (tid, clean_name, hash_token(raw_tok), raw_tok[:10], int(user_id), json.dumps(valid), now, exp),
            )
            self._conn.commit()
        return {
            "id": tid,
            "name": clean_name,
            "prefix": raw_tok[:10],
            "scopes": valid,
            "token": raw_tok,
            "created_at": now,
            "expires_at": exp,
        }

    def list_api_tokens(self, user_id: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if user_id is not None:
                rows = self._conn.execute(
                    "SELECT id, name, prefix, user_id, scopes_json, created_at, last_used_at, expires_at FROM api_tokens WHERE user_id = ? ORDER BY created_at DESC",
                    (int(user_id),),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, name, prefix, user_id, scopes_json, created_at, last_used_at, expires_at FROM api_tokens ORDER BY created_at DESC"
                ).fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "prefix": r["prefix"],
                "user_id": int(r["user_id"]),
                "scopes": json.loads(r["scopes_json"] or "[]"),
                "created_at": r["created_at"],
                "last_used_at": r["last_used_at"],
                "expires_at": r["expires_at"],
            }
            for r in rows
        ]

    def authenticate_api_token(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token or not raw_token.startswith("bd_"):
            return None
        th = hash_token(raw_token)
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT t.id AS token_id, t.name AS token_name, t.user_id, t.scopes_json, t.expires_at,
                       u.username, u.role, u.allowed_instances_json
                FROM api_tokens t JOIN users u ON u.id = t.user_id
                WHERE t.token_hash = ?
                """,
                (th,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] and float(row["expires_at"]) <= now:
                return None
            self._conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (now, row["token_id"]))
            self._conn.commit()
        return {
            "token_id": row["token_id"],
            "token_name": row["token_name"],
            "user_id": int(row["user_id"]),
            "id": int(row["user_id"]),
            "username": row["username"],
            "role": row["role"] or "admin",
            "allowed_instances": json.loads(row["allowed_instances_json"] or "[]"),
            "scopes": json.loads(row["scopes_json"] or "[]"),
        }

    def revoke_api_token(self, token_id: str, user_id: int | None = None) -> bool:
        with self._lock:
            if user_id is not None:
                cur = self._conn.execute("DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, int(user_id)))
            else:
                cur = self._conn.execute("DELETE FROM api_tokens WHERE id = ?", (token_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # 7-day persisted metrics history
    def record_vps_metric(self, ts: float, cpu: float, ram: float, disk_pct: float, rx_bps: float, tx_bps: float, dr_bps: float, dw_bps: float) -> None:
        cutoff = ts - 7 * 86400
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO vps_metrics_history (ts, cpu, ram, disk_pct, rx_bps, tx_bps, disk_read_bps, disk_write_bps)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (round(ts, 1), cpu, ram, disk_pct, rx_bps, tx_bps, dr_bps, dw_bps),
            )
            self._conn.execute("DELETE FROM vps_metrics_history WHERE ts < ?", (cutoff,))
            self._conn.commit()

    def get_vps_history(self, since_sec: float = 86400.0, max_points: int = 240) -> list[dict[str, Any]]:
        since_ts = time.time() - min(7 * 86400.0, max(60.0, since_sec))
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, cpu, ram, disk_pct, rx_bps, tx_bps, disk_read_bps, disk_write_bps FROM vps_metrics_history WHERE ts >= ? ORDER BY ts ASC",
                (since_ts,),
            ).fetchall()
        data = [dict(r) for r in rows]
        if len(data) <= max_points:
            return data
        step = len(data) / max_points
        return [data[int(i * step)] for i in range(max_points)]

    def record_instance_metric(self, inst_id: str, ts: float, cpu: float, mem_bytes: int, disk_bytes: int) -> None:
        cutoff = ts - 7 * 86400
        with self._lock:
            self._conn.execute(
                "INSERT INTO instance_metrics_history (instance_id, ts, cpu, mem_bytes, disk_bytes) VALUES (?, ?, ?, ?, ?)",
                (inst_id, round(ts, 1), cpu, int(mem_bytes), int(disk_bytes)),
            )
            self._conn.execute("DELETE FROM instance_metrics_history WHERE ts < ?", (cutoff,))
            self._conn.commit()

    def get_instance_history(self, inst_id: str, since_sec: float = 86400.0, max_points: int = 240) -> list[dict[str, Any]]:
        since_ts = time.time() - min(7 * 86400.0, max(60.0, since_sec))
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, cpu, mem_bytes, disk_bytes FROM instance_metrics_history WHERE instance_id = ? AND ts >= ? ORDER BY ts ASC",
                (inst_id, since_ts),
            ).fetchall()
        data = [dict(r) for r in rows]
        if len(data) <= max_points:
            return data
        step = len(data) / max_points
        return [data[int(i * step)] for i in range(max_points)]

    # Backups registry
    def record_backup(self, bid: str, ts: float, kind: str, path: str, size_bytes: int, s3_key: str, status: str, error: str) -> dict[str, Any]:
        with self._lock:
            self._conn.execute(
                "INSERT INTO backups (id, ts, kind, path, size_bytes, s3_key, status, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (bid, ts, kind, path, int(size_bytes), s3_key, status, str(error)[:300]),
            )
            self._conn.commit()
        return self.get_backup(bid) or {}

    def list_backups(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM backups ORDER BY ts DESC").fetchall()
        return [dict(r) for r in rows]

    def get_backup(self, bid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM backups WHERE id = ?", (bid,)).fetchone()
        return dict(row) if row else None

    def delete_backup_row(self, bid: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM backups WHERE id = ?", (bid,))
            self._conn.commit()
