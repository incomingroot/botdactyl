import datetime
import io
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import backups  # noqa: E402
import notifications as notif  # noqa: E402
from openapi import build_openapi_spec  # noqa: E402
from panel_db import PanelDB  # noqa: E402


class Stage5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.db = PanelDB(self.data_dir / "panel.db")
        self.db.ensure_user("admin", "AdminPass123!")

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_7day_metrics_history_and_pruning(self) -> None:
        now = time.time()
        old = now - 8 * 86400
        self.db.record_vps_metric(old, 10.0, 20.0, 30.0, 1.0, 2.0, 3.0, 4.0)
        self.db.record_vps_metric(now - 60, 25.0, 40.0, 50.0, 100.0, 200.0, 0.0, 0.0)
        self.db.record_vps_metric(now, 35.0, 42.0, 50.0, 150.0, 250.0, 0.0, 0.0)
        pts = self.db.get_vps_history(7 * 86400)
        self.assertEqual(len(pts), 2)
        self.assertAlmostEqual(pts[-1]["cpu"], 35.0)

        inst = self.db.create_instance({"id": "aabbcc112233", "name": "HistBot"})
        self.db.record_instance_metric(inst["id"], old, 5.0, 100, 200)
        self.db.record_instance_metric(inst["id"], now, 12.5, 4096, 8192)
        ipts = self.db.get_instance_history(inst["id"], 7 * 86400)
        self.assertEqual(len(ipts), 1)
        self.assertEqual(ipts[0]["mem_bytes"], 4096)

    def test_notifications_validation_mock_and_cooldown(self) -> None:
        with self.assertRaises(ValueError):
            notif.validate_discord_webhook("https://evil.example/api/webhooks/1/2")
        self.assertTrue(notif.validate_discord_webhook("https://discord.com/api/webhooks/123/abc"))

        nm = notif.NotificationManager(self.db, cooldown_sec=60.0)
        nm.save_config({
            "tg_enabled": True,
            "tg_bot_token": "123:TOKEN",
            "tg_chat_id": "42",
            "discord_enabled": True,
            "discord_webhook": "https://discord.com/api/webhooks/123/abc",
            "notify_on_crash": True,
        })

        class FakeResp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False

        with mock.patch("urllib.request.urlopen", return_value=FakeResp()) as m_open:
            sent1 = nm.notify("crash", "crash:bot1", "Bot crashed", async_send=False)
            sent2 = nm.notify("crash", "crash:bot1", "Bot crashed again", async_send=False)
            self.assertTrue(sent1)
            self.assertFalse(sent2)  # deduplicated by cooldown
            self.assertEqual(m_open.call_count, 2)  # telegram + discord

    def test_backup_create_prune_restore_and_safety(self) -> None:
        srv_app = self.data_dir / "servers" / "aabbcc112233" / "app"
        srv_app.mkdir(parents=True)
        (srv_app / "bot.py").write_text("print('v1')\n", encoding="utf-8")
        venv_f = self.data_dir / "servers" / "aabbcc112233" / "venv" / "bin" / "python"
        venv_f.parent.mkdir(parents=True)
        venv_f.write_text("skip me", encoding="utf-8")

        backups.save_backup_settings(self.db, {"backup_retention_count": 2, "s3_enabled": False})
        b1 = backups.create_backup(self.db, self.data_dir, kind="manual", upload_s3=False)
        self.assertTrue(Path(b1["path"]).is_file())
        with tarfile.open(b1["path"], "r:gz") as tf:
            names = tf.getnames()
            self.assertIn("panel.db", names)
            self.assertIn("servers/aabbcc112233/app/bot.py", names)
            self.assertFalse(any("/venv/" in n for n in names))

        # Modify file and restore from b1
        (srv_app / "bot.py").write_text("print('v2')\n", encoding="utf-8")
        res = backups.restore_backup(self.db, self.data_dir, b1["id"])
        self.assertTrue(res["ok"])
        self.assertEqual((srv_app / "bot.py").read_text(encoding="utf-8"), "print('v1')\n")

        # Retention pruning keeps max 2
        backups.create_backup(self.db, self.data_dir, kind="scheduled", upload_s3=False)
        backups.create_backup(self.db, self.data_dir, kind="scheduled", upload_s3=False)
        self.assertLessEqual(len(self.db.list_backups()), 2)

        # Reject malicious symlink entry inside tar
        bad_tar = self.data_dir / "backups" / "bad.tar.gz"
        with tarfile.open(str(bad_tar), "w:gz") as tf:
            ti = tarfile.TarInfo("servers/evil_link")
            ti.type = tarfile.SYMTYPE
            ti.linkname = "/etc/passwd"
            tf.addfile(ti)
        with self.assertRaises(ValueError):
            backups.safe_extract_backup(bad_tar, self.data_dir / "tmp_extract")

    def test_s3_sigv4_signature_deterministic(self) -> None:
        dt = datetime.datetime(2025, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
        url, hdrs = backups.build_s3_sigv4_headers(
            endpoint="https://s3.example.com",
            region="us-east-1",
            bucket="my-bucket",
            object_key="botdactyl/test.tar.gz",
            access_key="AKIA123",
            secret_key="SECRET456",
            payload_sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            content_length=0,
            now_utc=dt,
        )
        self.assertEqual(url, "https://s3.example.com/my-bucket/botdactyl/test.tar.gz")
        self.assertIn("AWS4-HMAC-SHA256 Credential=AKIA123/20250102/us-east-1/s3/aws4_request", hdrs["Authorization"])
        self.assertEqual(hdrs["x-amz-date"], "20250102T030405Z")

        with self.assertRaises(ValueError):
            backups.build_s3_sigv4_headers("http://s3.example.com", "us-east-1", "b", "k", "a", "s", "0" * 64, 0, dt)

    def test_rbac_and_last_admin_protection(self) -> None:
        admin = self.db.list_users()[0]
        with self.assertRaises(ValueError):
            self.db.delete_user(admin["id"])
        with self.assertRaises(ValueError):
            self.db.update_user(admin["id"], role="viewer")

        op = self.db.create_user("oper1", "OperatorPass1!", "operator", ["bot111222333"])
        vw = self.db.create_user("view1", "ViewerPass123!", "viewer", ["bot111222333"])
        self.assertTrue(self.db.can_access_instance(admin, {"id": "other000111"}))
        self.assertTrue(self.db.can_access_instance(op, {"id": "bot111222333"}))
        self.assertFalse(self.db.can_access_instance(op, {"id": "other000111"}))
        self.assertTrue(self.db.can_access_instance(vw, {"id": "bot111222333"}))
        self.db.delete_user(vw["id"])
        self.assertEqual(len(self.db.list_users()), 2)

    def test_api_tokens_and_openapi(self) -> None:
        admin = self.db.list_users()[0]
        created = self.db.create_api_token(admin["id"], "CI", ["instances:read", "vps:read"], ttl_days=7)
        raw = created["token"]
        self.assertTrue(raw.startswith("bd_"))
        auth = self.db.authenticate_api_token(raw)
        self.assertIsNotNone(auth)
        self.assertIn("instances:read", auth["scopes"])
        self.assertNotIn("backups:write", auth["scopes"])
        self.assertTrue(self.db.revoke_api_token(created["id"], admin["id"]))
        self.assertIsNone(self.db.authenticate_api_token(raw))

        spec = build_openapi_spec("1.1.0")
        self.assertEqual(spec["openapi"], "3.0.3")
        self.assertIn("/api/v1/instances/{id}/{action}", spec["paths"])


if __name__ == "__main__":
    unittest.main()
