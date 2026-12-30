import hashlib
import hmac
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import instance_manager as im  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from scheduler import TaskScheduler, is_task_due  # noqa: E402
from security import verify_github_signature  # noqa: E402


class Stage4Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.prev_servers = im.SERVERS_DIR
        im.SERVERS_DIR = self.data_dir / "servers"
        self.db = PanelDB(self.data_dir / "panel.db")
        self.mgr = im.InstanceManager(self.db)

    def tearDown(self) -> None:
        self.mgr.shutdown()
        self.db.close()
        im.SERVERS_DIR = self.prev_servers
        self.tmp.cleanup()

    def test_empty_default_and_templates(self) -> None:
        empty = self.mgr.create_instance({"name": "EmptyBot"})
        app_empty = im.SERVERS_DIR / empty["id"] / "app"
        self.assertEqual(list(app_empty.iterdir()), [])

        tg = self.mgr.create_instance({"name": "TgBot", "template": "aiogram"})
        app_tg = im.SERVERS_DIR / tg["id"] / "app"
        self.assertTrue((app_tg / "bot.py").is_file())
        self.assertIn("aiogram", (app_tg / "requirements.txt").read_text(encoding="utf-8"))

        dc = self.mgr.create_instance({"name": "DcBot", "template": "discord"})
        app_dc = im.SERVERS_DIR / dc["id"] / "app"
        self.assertTrue((app_dc / "bot.py").is_file())
        self.assertIn("discord.py", (app_dc / "requirements.txt").read_text(encoding="utf-8"))

        with self.assertRaises(ValueError):
            self.mgr.create_instance({"name": "BadTpl", "template": "unknown"})

    def test_clone_bot_and_encrypted_secrets(self) -> None:
        src = self.mgr.create_instance({"name": "SourceBot", "cpu_quota_pct": 80, "mem_limit_mb": 512})
        self.mgr.write_file(src["id"], "bot.py", "print('hello')\n")
        self.mgr.save_env(src["id"], [
            {"key": "BOT_TOKEN", "value": "123456:ABCDEF_SUPER_SECRET_TOKEN"},
            {"key": "LOG_MODE", "value": "verbose"},
        ])

        env_view = self.mgr.get_env(src["id"])["items"]
        tok_row = next(x for x in env_view if x["key"] == "BOT_TOKEN")
        self.assertTrue(tok_row["is_secret"])
        self.assertEqual(tok_row["value"], "")
        self.assertNotIn("SUPER_SECRET", tok_row["masked"])

        sec_db = self.db.get_instance_secrets(src["id"])
        self.assertEqual(sec_db["BOT_TOKEN"], "123456:ABCDEF_SUPER_SECRET_TOKEN")

        clone = self.mgr.clone_instance(src["id"], "ClonedBot")
        self.assertNotEqual(clone["id"], src["id"])
        self.assertEqual(clone["name"], "ClonedBot")
        self.assertEqual(clone["cpu_quota_pct"], 80)
        self.assertEqual(clone["mem_limit_mb"], 512)
        self.assertEqual(self.mgr.read_file(clone["id"], "bot.py")["content"], "print('hello')\n")
        self.assertEqual(self.db.get_instance_secrets(clone["id"])["BOT_TOKEN"], "123456:ABCDEF_SUPER_SECRET_TOKEN")

    def test_log_level_filter_and_secret_scrubbing(self) -> None:
        inst = self.mgr.create_instance({"name": "LogBot"})
        self.mgr.save_env(inst["id"], [{"key": "API_SECRET", "value": "MY_TOP_SECRET_VALUE_999"}])
        self.mgr._append_log(inst["id"], "2026-01-01 INFO started with MY_TOP_SECRET_VALUE_999")
        self.mgr._append_log(inst["id"], "2026-01-01 WARN retrying connection")
        self.mgr._append_log(inst["id"], "2026-01-01 ERROR crash boom")
        self.mgr._append_log(inst["id"], "2026-01-01 DEBUG payload=1")

        all_lines = self.mgr.get_logs(inst["id"], level="ALL")["lines"]
        self.assertTrue(any("[SECRET]" in l for l in all_lines))
        self.assertFalse(any("MY_TOP_SECRET_VALUE_999" in l for l in all_lines))
        self.assertEqual(len(self.mgr.get_logs(inst["id"], level="ERROR")["lines"]), 1)
        self.assertEqual(len(self.mgr.get_logs(inst["id"], level="WARN")["lines"]), 1)
        self.assertEqual(len(self.mgr.get_logs(inst["id"], level="DEBUG")["lines"]), 1)
        dl = self.mgr.download_log(inst["id"]).decode("utf-8")
        self.assertNotIn("MY_TOP_SECRET_VALUE_999", dl)

    def test_git_config_webhook_and_rollback(self) -> None:
        inst = self.mgr.create_instance({"name": "GitBot"})
        cfg = self.mgr.set_git_config(inst["id"], "https://github.com/example/bot.git", "release-1", rotate_secret=True)
        sec = cfg["webhook_secret"]
        self.assertTrue(len(sec) >= 32)
        self.assertEqual(self.db.get_git_webhook_secret(inst["id"]), sec)

        body = b'{"ref":"refs/heads/release-1"}'
        good_sig = "sha256=" + hmac.new(sec.encode("utf-8"), body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_github_signature(sec, body, good_sig))
        self.assertFalse(verify_github_signature(sec, body, "sha256=deadbeef"))

        with self.assertRaises(ValueError):
            self.mgr.set_git_config(inst["id"], "http://insecure.local/repo.git", "main")
        with self.assertRaises(ValueError):
            im.validate_branch("--exec")

        # Verify rollback restores snapshot
        self.mgr.write_file(inst["id"], "bot.py", "print('v1')\n")
        self.mgr._snapshot_app(inst["id"])
        self.db.update_instance(inst["id"], {"prev_commit": "aaa111", "curr_commit": "bbb222"})
        self.mgr.write_file(inst["id"], "bot.py", "print('v2')\n")
        rb = self.mgr.git_rollback(inst["id"])
        self.assertEqual(rb["curr_commit"], "aaa111")
        self.assertEqual(self.mgr.read_file(inst["id"], "bot.py")["content"], "print('v1')\n")

    def test_python_validation_and_bulk_stop(self) -> None:
        self.assertEqual(im.validate_python_bin("/usr/bin/python3.12"), "/usr/bin/python3.12")
        with self.assertRaises(ValueError):
            im.validate_python_bin("/tmp/evil_python")

        a = self.mgr.create_instance({"name": "BotA"})
        b = self.mgr.create_instance({"name": "BotB"})
        res = self.mgr.bulk_action("stop_all", allowed_ids={a["id"]})
        self.assertEqual(res["affected"], [a["id"]])
        self.assertNotIn(b["id"], res["affected"])

    def test_scheduler_interval_and_daily(self) -> None:
        inst = self.mgr.create_instance({"name": "SchedBot"})
        t1 = self.db.create_scheduled_task(inst["id"], {"name": "Every 10m", "action": "restart", "schedule_type": "interval", "interval_minutes": 10})
        self.assertTrue(is_task_due(t1, time.time()))
        now = time.time()
        self.db.mark_task_run(t1["id"], now, "ok")
        t1_fresh = self.db.list_scheduled_tasks(inst["id"])[0]
        self.assertFalse(is_task_due(t1_fresh, now + 60))
        self.assertTrue(is_task_due(t1_fresh, now + 601))

        import datetime
        t2 = self.db.create_scheduled_task(inst["id"], {"name": "Daily", "action": "script", "script_path": "clean.py", "schedule_type": "daily", "daily_time": "03:00"})
        ts_03 = datetime.datetime(2025, 1, 1, 3, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        self.assertTrue(is_task_due(t2, ts_03))
        self.assertFalse(is_task_due(t2, ts_03 + 60))

        ran_ids = []
        sched = TaskScheduler(self.db, lambda task: (ran_ids.append(task["id"]), "done")[1])
        count = sched.run_pending(now_ts=ts_03)
        self.assertGreaterEqual(count, 1)
        self.assertIn(t2["id"], ran_ids)
        self.assertTrue(self.db.delete_scheduled_task(inst["id"], t1["id"]))


if __name__ == "__main__":
    unittest.main()
