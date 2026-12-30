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


def _col_exists(conn: sqlite3.Connection, table: str, col: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r[1] == col for r in rows)


def _m3_up(conn: sqlite3.Connection) -> None:
    user_cols = [
        ("must_change_password", "INTEGER NOT NULL DEFAULT 0"),
        ("totp_secret_enc", "TEXT NOT NULL DEFAULT ''"),
        ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("backup_codes_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("role", "TEXT NOT NULL DEFAULT 'admin'"),
        ("allowed_instances_json", "TEXT NOT NULL DEFAULT '[]'"),
    ]
    for col, decl in user_cols:
        if not _col_exists(conn, "users", col):
            conn.execute(f"ALTER TABLE users ADD COLUMN {col} {decl}")

    sess_cols = [
        ("ip", "TEXT NOT NULL DEFAULT ''"),
        ("last_seen_at", "REAL NOT NULL DEFAULT 0"),
    ]
    for col, decl in sess_cols:
        if not _col_exists(conn, "sessions", col):
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} {decl}")

    inst_cols = [
        ("cpu_quota_pct", "INTEGER NOT NULL DEFAULT 50"),
        ("mem_limit_mb", "INTEGER NOT NULL DEFAULT 256"),
        ("tasks_max", "INTEGER NOT NULL DEFAULT 64"),
        ("disk_limit_mb", "INTEGER NOT NULL DEFAULT 1024"),
        ("python_bin", "TEXT NOT NULL DEFAULT '/usr/bin/python3'"),
        ("git_url", "TEXT NOT NULL DEFAULT ''"),
        ("git_branch", "TEXT NOT NULL DEFAULT 'main'"),
        ("git_webhook_secret_enc", "TEXT NOT NULL DEFAULT ''"),
        ("prev_commit", "TEXT NOT NULL DEFAULT ''"),
        ("curr_commit", "TEXT NOT NULL DEFAULT ''"),
        ("owner_id", "INTEGER"),
    ]
    for col, decl in inst_cols:
        if not _col_exists(conn, "instances", col):
            conn.execute(f"ALTER TABLE instances ADD COLUMN {col} {decl}")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            user_id INTEGER,
            username TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            target TEXT NOT NULL DEFAULT '',
            ip TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(ts DESC);
        """
    )


def _m3_down(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS audit_logs")
    # SQLite column removal kept non-destructive to preserve compatibility on rollback.


def _m4_up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS instance_secrets (
            instance_id TEXT NOT NULL,
            key TEXT NOT NULL,
            value_enc TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (instance_id, key),
            FOREIGN KEY (instance_id) REFERENCES instances(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS scheduled_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instance_id TEXT NOT NULL,
            name TEXT NOT NULL,
            action TEXT NOT NULL CHECK(action IN ('restart', 'script')),
            script_path TEXT NOT NULL DEFAULT '',
            schedule_type TEXT NOT NULL CHECK(schedule_type IN ('interval', 'daily')),
            interval_minutes INTEGER NOT NULL DEFAULT 60,
            daily_time TEXT NOT NULL DEFAULT '03:00',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_run_at REAL NOT NULL DEFAULT 0,
            last_status TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            FOREIGN KEY (instance_id) REFERENCES instances(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_inst ON scheduled_tasks(instance_id);
        """
    )


def _m4_down(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS scheduled_tasks")
    conn.execute("DROP TABLE IF EXISTS instance_secrets")


def _m5_up(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS vps_metrics_history (
            ts REAL PRIMARY KEY,
            cpu REAL NOT NULL,
            ram REAL NOT NULL,
            disk_pct REAL NOT NULL,
            rx_bps REAL NOT NULL,
            tx_bps REAL NOT NULL,
            disk_read_bps REAL NOT NULL,
            disk_write_bps REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS instance_metrics_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instance_id TEXT NOT NULL,
            ts REAL NOT NULL,
            cpu REAL NOT NULL,
            mem_bytes INTEGER NOT NULL,
            disk_bytes INTEGER NOT NULL,
            FOREIGN KEY (instance_id) REFERENCES instances(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_inst_hist ON instance_metrics_history(instance_id, ts);

        CREATE TABLE IF NOT EXISTS backups (
            id TEXT PRIMARY KEY,
            ts REAL NOT NULL,
            kind TEXT NOT NULL DEFAULT 'manual',
            path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            s3_key TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ok',
            error TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS api_tokens (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            prefix TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            scopes_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            last_used_at REAL NOT NULL DEFAULT 0,
            expires_at REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """
    )


def _m5_down(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS api_tokens")
    conn.execute("DROP TABLE IF EXISTS backups")
    conn.execute("DROP TABLE IF EXISTS instance_metrics_history")
    conn.execute("DROP TABLE IF EXISTS vps_metrics_history")


# Ordered (version, name, up_fn, down_fn)
MIGRATIONS: list[tuple[int, str, MigrationFn, MigrationFn]] = [
    (1, "baseline_core_tables", _m1_up, _m1_down),
    (2, "panel_settings_table", _m2_up, _m2_down),
    (3, "security_2fa_audit_isolation_meta", _m3_up, _m3_down),
    (4, "instance_secrets_and_scheduler", _m4_up, _m4_down),
    (5, "metrics_backups_api_tokens", _m5_up, _m5_down),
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
