#!/usr/bin/env python3
"""Reversible versioned SQLite migrations with automatic pre-migration backups."""

from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path
from typing import Callable

MigrationFn = Callable[[sqlite3.Connection], None]


def _backup_db(db_path: Path, from_ver: int, to_ver: int) -> Path | None:
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    ts = time.strftime("%Y%m%d-%H%M%S")
    bak = db_path.with_name(f"{db_path.name}.bak-v{from_ver}-to-v{to_ver}-{ts}")
    # Flush WAL cleanly via SQLite backup API when possible
    try:
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(bak))
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
    except sqlite3.Error:
        shutil.copy2(str(db_path), str(bak))
    try:
        bak.chmod(0o600)
    except OSError:
        pass
    return bak


def _m1_up(conn: sqlite3.Connection) -> None:
    conn.executescript(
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


def _m1_down(_conn: sqlite3.Connection) -> None:
    # Baseline tables intentionally kept on rollback to avoid wiping user data.
    pass


def _m2_up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS panel_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )


def _m2_down(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS panel_settings")


# Ordered (version, name, up_fn, down_fn)
MIGRATIONS: list[tuple[int, str, MigrationFn, MigrationFn]] = [
    (1, "baseline_core_tables", _m1_up, _m1_down),
    (2, "panel_settings_table", _m2_up, _m2_down),
]

LATEST_VERSION = MIGRATIONS[-1][0]


def _ensure_meta(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at REAL NOT NULL
        )
        """
    )


def current_version(conn: sqlite3.Connection) -> int:
    _ensure_meta(conn)
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def migrate_up(db_path: Path, target_version: int | None = None) -> tuple[int, int, Path | None]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    target = LATEST_VERSION if target_version is None else target_version
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        cur = current_version(conn)
        pending = [m for m in MIGRATIONS if cur < m[0] <= target]
        if not pending:
            return cur, cur, None
        bak = _backup_db(db_path, cur, target)
        for ver, name, up_fn, _ in pending:
            up_fn(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (ver, name, time.time()),
            )
            conn.commit()
        return cur, current_version(conn), bak
    finally:
        conn.close()


def migrate_down(db_path: Path, target_version: int) -> tuple[int, int, Path | None]:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        cur = current_version(conn)
        to_revert = [m for m in reversed(MIGRATIONS) if target_version < m[0] <= cur]
        if not to_revert:
            return cur, cur, None
        bak = _backup_db(db_path, cur, target_version)
        for ver, _name, _, down_fn in to_revert:
            down_fn(conn)
            conn.execute("DELETE FROM schema_migrations WHERE version = ?", (ver,))
            conn.commit()
        return cur, current_version(conn), bak
    finally:
        conn.close()
