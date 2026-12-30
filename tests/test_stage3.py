#!/usr/bin/env python3
"""Stage 3 tests: 2FA TOTP, backup codes, forced pw change, sessions, audit, helper isolation, XFF."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import security
from panel_db import PanelDB

HELPER_PATH = ROOT / "botdactyl" / "root" / "botdactyl-helper"
loader = importlib.machinery.SourceFileLoader("botdactyl_helper", str(HELPER_PATH))
spec = importlib.util.spec_from_loader("botdactyl_helper", loader)
helper = importlib.util.module_from_spec(spec)
loader.exec_module(helper)


class TestSecurityPrimitives(unittest.TestCase):
    def test_totp_and_backup_codes(self):
        sec = security.generate_totp_secret()
        code = security.compute_totp(sec, for_time=1700000000)
        self.assertEqual(len(code), 6)
        self.assertTrue(security.verify_totp(sec, code, for_time=1700000000))
        self.assertTrue(security.verify_totp(sec, code, for_time=1700000030))  # ±1 step drift
        self.assertFalse(security.verify_totp(sec, "000000", for_time=1700000000) and code != "000000")
        uri = security.build_otpauth_uri(sec, "admin")
        self.assertTrue(uri.startswith("otpauth://totp/"))

        plain, hashed = security.generate_backup_codes(4)
        ok, remaining = security.consume_backup_code(plain[0], hashed)
        self.assertTrue(ok)
        self.assertEqual(len(remaining), 3)
        ok2, _ = security.consume_backup_code(plain[0], remaining)
        self.assertFalse(ok2)  # single-use

    def test_webhook_hmac(self):
        body = b'{"ref":"refs/heads/main"}'
        import hashlib, hmac
        sig = "sha256=" + hmac.new(b"s3cr3t", body, hashlib.sha256).hexdigest()
        self.assertTrue(security.verify_github_signature("s3cr3t", body, sig))
        self.assertFalse(security.verify_github_signature("wrong", body, sig))
        self.assertFalse(security.verify_github_signature("s3cr3t", body, "sha1=deadbeef"))

    def test_xff_spoof_resistance(self):
        # Spoofed leftmost IP ignored; rightmost proxy-appended IP used behind loopback
        self.assertEqual(security.extract_client_ip("127.0.0.1", "1.2.3.4, 203.0.113.9"), "203.0.113.9")
        # Direct non-loopback connection ignores XFF entirely
        self.assertEqual(security.extract_client_ip("198.51.100.5", "1.2.3.4"), "198.51.100.5")

    def test_secret_box_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            box = security.SecretBox(Path(td) / ".secret_key")
            ct = box.encrypt("123456:ABCDEF_secret_token")
            if box.enabled:
                self.assertTrue(ct.startswith("enc:v1:"))
            self.assertEqual(box.decrypt(ct), "123456:ABCDEF_secret_token")


class TestAuthSessionsAudit(unittest.TestCase):
    def test_forced_pw_change_deletes_credentials_txt(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            creds = tdp / "credentials.txt"
            creds.write_text("username=admin\npassword=TempPass123\n", encoding="utf-8")
            db = PanelDB(tdp / "panel.db")
            db.ensure_user("admin", "TempPass123", must_change_password=True)
            u, st = db.authenticate("admin", "TempPass123")
            self.assertEqual(st, "ok")
            self.assertTrue(u["must_change_password"])

            ok, _ = db.update_credentials(u["id"], "TempPass123", "admin", "NewStrongPass!99")
            self.assertTrue(ok)
            self.assertFalse(creds.exists())
            u2, _ = db.authenticate("admin", "NewStrongPass!99")
            self.assertFalse(u2["must_change_password"])
            db.close()

    def test_2fa_sessions_and_audit(self):
        with tempfile.TemporaryDirectory() as td:
            db = PanelDB(Path(td) / "panel.db")
            db.ensure_user("admin", "StrongPass!123")
            u, _ = db.authenticate("admin", "StrongPass!123")

            sec = security.generate_totp_secret()
            plain, hashed = security.generate_backup_codes(4)
            db.set_totp_pending(u["id"], sec)
            ok, _ = db.enable_totp(u["id"], security.compute_totp(sec), hashed)
            self.assertTrue(ok)

            _, st = db.authenticate("admin", "StrongPass!123", "")
            self.assertEqual(st, "requires_2fa")
            _, st_ok = db.authenticate("admin", "StrongPass!123", plain[0])
            self.assertEqual(st_ok, "ok")
            _, st_reused = db.authenticate("admin", "StrongPass!123", plain[0])
            self.assertEqual(st_reused, "invalid")

            t1, _, _ = db.create_session(u["id"], "Browser1", "10.0.0.1")
            t2, _, _ = db.create_session(u["id"], "Browser2", "10.0.0.2")
            s1 = db.get_session(t1)
            lst = db.list_sessions(u["id"], s1["token_hash"])
            self.assertEqual(len(lst), 2)
            revoked = db.revoke_other_sessions(u["id"], s1["token_hash"])
            self.assertEqual(revoked, 1)
            self.assertIsNone(db.get_session(t2))

            db.log_audit(u["id"], "admin", "bot.start", "abc123def456", "10.0.0.1")
            logs = db.list_audit_logs(10)
            self.assertEqual(logs[0]["action"], "bot.start")
            db.close()


class TestRootHelperIsolation(unittest.TestCase):
    def test_validation_and_unit_isolation(self):
        with self.assertRaises(ValueError):
            helper.validate_bot_id("../etc/passwd")
        with self.assertRaises(ValueError):
            helper.validate_bot_id("bad;id")
        with self.assertRaises(ValueError):
            helper.dispatch("rm_rf_root", {})
        with self.assertRaises(ValueError):
            helper.build_startup_exec("abcdef123456", "bash -c id")
        with self.assertRaises(ValueError):
            helper.validate_limits(500, 256, 64)

        unit = helper.render_bot_unit("abcdef123456", "/usr/bin/python3 -u bot.py", cpu_quota=40, mem_mb=128, tasks_max=32)
        self.assertIn("User=bd-abcdef123456", unit)
        self.assertIn("Group=bd-abcdef123456", unit)
        self.assertIn("CPUQuota=40%", unit)
        self.assertIn("MemoryMax=128M", unit)
        self.assertIn("TasksMax=32", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("panel.db", unit)
        self.assertIn("InaccessiblePaths=", unit)


if __name__ == "__main__":
    unittest.main()
