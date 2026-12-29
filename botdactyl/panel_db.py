#!/usr/bin/env python3
"""SQLite WAL storage, scrypt password hashing, sessions, CSRF, and rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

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
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._init_schema()
        try:
            os.chmod(str(db_path), 0o600)
        except OSError:
            pass

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                csrf_token TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                user_agent TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS instances (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                startup_cmd TEXT NOT NULL DEFAULT 'python bot.py',
                auto_restart INTEGER NOT NULL DEFAULT 1,
                desired_state TEXT NOT NULL DEFAULT 'stopped' CHECK(desired_state IN ('running', 'stopped')),
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # Auth
    def has_users(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
            return bool(row and row["c"] > 0)

    def ensure_user(self, username: str, password: str) -> bool:
        if self.has_users():
            return False
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO users (username, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (username.strip(), hash_password(password), now, now),
            )
            self._conn.commit()
        return True

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, password_hash FROM users WHERE username = ?",
                (username.strip(),),
            ).fetchone()
        if not row:
            verify_password(password, "scrypt$16384$8$1$" + ("00" * 16) + "$" + ("00" * 32))
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        return {"id": row["id"], "username": row["username"]}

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
        if new_password:
            if len(new_password) < 8:
                return False, "Новый пароль должен быть не короче 8 символов"
            final_hash = hash_password(new_password)

        try:
            with self._lock:
                self._conn.execute(
                    "UPDATE users SET username = ?, password_hash = ?, updated_at = ? WHERE id = ?",
                    (final_user, final_hash, time.time(), user_id),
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
            return True, "Данные входа обновлены"
        except sqlite3.IntegrityError:
            return False, "Такой логин уже занят"

    # Sessions
    def create_session(self, user_id: int, user_agent: str = "") -> tuple[str, str, float]:
        raw = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        now = time.time()
        exp = now + SESSION_TTL_SECONDS
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            self._conn.execute(
                "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at, user_agent) VALUES (?, ?, ?, ?, ?, ?)",
                (hash_token(raw), user_id, csrf, now, exp, user_agent[:200]),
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
                SELECT s.token_hash, s.user_id, s.csrf_token, s.expires_at, u.username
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
            return dict(row)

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
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO instances (id, name, description, startup_cmd, auto_restart, desired_state, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["id"],
                    data["name"],
                    data.get("description", ""),
                    data.get("startup_cmd", "python bot.py"),
                    1 if data.get("auto_restart", True) else 0,
                    data.get("desired_state", "stopped"),
                    now,
                    now,
                ),
            )
            self._conn.commit()
        inst = self.get_instance(data["id"])
        assert inst is not None
        return inst

    def update_instance(self, inst_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "description", "startup_cmd", "auto_restart", "desired_state"}
        updates: list[str] = []
        values: list[Any] = []
        for k, v in fields.items():
            if k not in allowed:
                continue
            updates.append(f"{k} = ?")
            values.append((1 if v else 0) if k == "auto_restart" else v)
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
