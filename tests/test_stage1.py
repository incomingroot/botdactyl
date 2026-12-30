#!/usr/bin/env python3
"""Stage 1 tests: SemVer, GitHub update check (4 cases + ETag 304), reversible SQLite migrations."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "botdactyl"))

import migrations
import updater
from panel_db import PanelDB


class FakeHeaders(dict):
    def get(self, key, default=None):
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


class FakeResp:
    def __init__(self, body: dict, headers: dict | None = None):
        self._raw = json.dumps(body).encode("utf-8")
        self.headers = FakeHeaders(headers or {})

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestSemVer(unittest.TestCase):
    def test_ordering(self):
        self.assertTrue(updater.is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(updater.is_newer_version("1.2.0", "1.1.9"))
        self.assertTrue(updater.is_newer_version("2.0.0", "1.99.99"))
        self.assertTrue(updater.is_newer_version("1.0.0", "1.0.0-rc1"))
        self.assertFalse(updater.is_newer_version("v1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer_version("0.9.9", "1.0.0"))
        self.assertFalse(updater.is_newer_version("not-a-ver", "1.0.0"))


class TestUpdaterCases(unittest.TestCase):
    def test_update_available(self):
        def opener(req, timeout=10):
            return FakeResp(
                {"tag_name": "v1.2.0", "name": "v1.2.0", "body": "<script>alert(1)</script>\nFixed bug", "published_at": "2026-12-30T10:00:00Z"},
                {"ETag": '"etag-1"'},
            )
        res = updater.check_github_release("1.0.0", "incomingroot/botdactyl", opener=opener)
        self.assertEqual(res["status"], "update_available")
        self.assertEqual(res["latest_version"], "1.2.0")
        self.assertEqual(res["etag"], '"etag-1"')
        self.assertIn("Fixed bug", res["notes"])

    def test_up_to_date(self):
        res = updater.check_github_release(
            "1.2.0",
            "incomingroot/botdactyl",
            opener=lambda req, timeout=10: FakeResp({"tag_name": "v1.2.0", "body": "ok"}),
        )
        self.assertEqual(res["status"], "up_to_date")
        self.assertEqual(res["message"], "Установлена последняя версия")

    def test_no_releases_404(self):
        def opener(req, timeout=10):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", FakeHeaders(), io.BytesIO(b""))
        res = updater.check_github_release("1.0.0", "incomingroot/botdactyl", opener=opener)
        self.assertEqual(res["status"], "no_releases")
        self.assertEqual(res["message"], "Опубликованных релизов нет")

    def test_rate_limited(self):
        def opener(req, timeout=10):
            raise urllib.error.HTTPError(
                req.full_url, 403, "Forbidden", FakeHeaders({"X-RateLimit-Remaining": "0"}), io.BytesIO(b"")
            )
        res = updater.check_github_release("1.0.0", "incomingroot/botdactyl", opener=opener)
        self.assertEqual(res["status"], "rate_limited")

    def test_network_unavailable(self):
        def opener(req, timeout=10):
            raise urllib.error.URLError("offline")
        res = updater.check_github_release("1.0.0", "incomingroot/botdactyl", opener=opener)
        self.assertEqual(res["status"], "error")

    def test_etag_304_cache_reuse(self):
        seen_hdrs = {}
        def opener(req, timeout=10):
            seen_hdrs.update(dict(req.header_items()))
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", FakeHeaders(), io.BytesIO(b""))
        cached = {"status": "update_available", "latest_version": "1.3.0", "notes": "cached notes"}
        res = updater.check_github_release("1.0.0", "incomingroot/botdactyl", cached_etag='"abc"', cached_payload=cached, opener=opener)
        self.assertEqual(seen_hdrs.get("If-none-match"), '"abc"')
        self.assertEqual(res["status"], "update_available")
        self.assertTrue(res.get("cached"))
        # After upgrade to 1.3.0, same cached payload becomes up_to_date
        res2 = updater.check_github_release("1.3.0", "incomingroot/botdactyl", cached_etag='"abc"', cached_payload=cached, opener=opener)
        self.assertEqual(res2["status"], "up_to_date")


class TestMigrations(unittest.TestCase):
    def test_up_backup_and_down(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "panel.db"
            # Seed a legacy v0 DB with users table
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT UNIQUE, password_hash TEXT, created_at REAL, updated_at REAL)")
            conn.execute("INSERT INTO users (username, password_hash, created_at, updated_at) VALUES ('admin', 'x', 1, 1)")
            conn.commit()
            conn.close()

            prev, cur, bak = migrations.migrate_up(db_path)
            self.assertEqual(prev, 0)
            self.assertEqual(cur, migrations.LATEST_VERSION)
            self.assertIsNotNone(bak)
            self.assertTrue(bak.is_file())

            db = PanelDB(db_path)
            db.set_setting("panel_name", "TestPanel")
            self.assertEqual(db.get_setting("panel_name"), "TestPanel")
            db.close()

            prev_d, cur_d, _ = migrations.migrate_down(db_path, 1)
            self.assertEqual(prev_d, migrations.LATEST_VERSION)
            self.assertEqual(cur_d, 1)
            conn2 = sqlite3.connect(str(db_path))
            tables = {r[0] for r in conn2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            conn2.close()
            self.assertNotIn("panel_settings", tables)
            self.assertIn("users", tables)


if __name__ == "__main__":
    unittest.main()
