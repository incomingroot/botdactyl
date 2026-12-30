import importlib.machinery
import importlib.util
import io
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import backups  # noqa: E402
import notifications as notif  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from updater import is_newer_version, parse_semver, read_current_version  # noqa: E402


def _load_updater_script():
    p = ROOT / "botdactyl" / "root" / "botdactyl-updater"
    loader = importlib.machinery.SourceFileLoader("bd_upd_v108", str(p))
    spec = importlib.util.spec_from_loader("bd_upd_v108", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Release108BugfixTests(unittest.TestCase):
    def test_version_108_and_changelog(self) -> None:
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.8"))
        self.assertTrue(is_newer_version("1.0.8", "1.0.7"))
        self.assertIn("## [1.0.8]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_restore_backup_preserves_existing_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            db = PanelDB(data_dir / "panel.db")
            try:
                bot_app = data_dir / "servers" / "abc123" / "app"
                bot_venv = data_dir / "servers" / "abc123" / "venv"
                bot_app.mkdir(parents=True)
                bot_venv.mkdir(parents=True)
                (bot_app / "bot.py").write_text("v1\n", encoding="utf-8")
                (bot_venv / "marker.txt").write_text("keep-me", encoding="utf-8")

                rec = backups.create_backup(db, data_dir, kind="manual", upload_s3=False)
                # Mutate app code after backup
                (bot_app / "bot.py").write_text("v2-broken\n", encoding="utf-8")

                backups.restore_backup(db, data_dir, rec["id"])
                self.assertEqual((bot_app / "bot.py").read_text(encoding="utf-8"), "v1\n")
                # Crucial regression check: venv must survive restore!
                self.assertEqual((bot_venv / "marker.txt").read_text(encoding="utf-8"), "keep-me")
            finally:
                db.close()

    def test_telegram_error_detail_and_empty_chat_id_override(self) -> None:
        err_body = io.BytesIO(b'{"ok":false,"description":"Bad Request: chat not found"}')
        http_err = urllib.error.HTTPError("https://api.telegram.org/bot1:a/sendMessage", 400, "Bad Request", {}, err_body)
        with mock.patch("urllib.request.urlopen", side_effect=http_err):
            ok, msg = notif.send_telegram("1:a", "123", "hello")
        self.assertFalse(ok)
        self.assertIn("chat not found", msg)

        with tempfile.TemporaryDirectory() as tmp:
            db = PanelDB(Path(tmp) / "panel.db")
            try:
                nm = notif.NotificationManager(db)
                nm.save_config({"tg_enabled": True, "tg_bot_token": "1:abc", "tg_chat_id": "999"})
                res = nm.test_dispatch("hi", {"tg_enabled": True, "tg_chat_id": ""})
                self.assertFalse(res["telegram"]["ok"])
                self.assertIn("chat_id", res["telegram"]["message"])
            finally:
                db.close()

    def test_updater_nested_botdactyl_dir_extract(self) -> None:
        upd = _load_updater_script()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            arc = td / "botdactyl-v1.0.8.tar.gz"
            with tarfile.open(arc, "w:gz") as tf:
                for name, data in [
                    ("botdactyl/botdactyl/server.py", b"print('ok')\n"),
                    ("botdactyl/VERSION", b"1.0.8\n"),
                ]:
                    info = tarfile.TarInfo(name=name)
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))
            dest = td / "out"
            upd.safe_extract_release(arc, dest)
            self.assertTrue((dest / "server.py").is_file())
            self.assertEqual((dest / "server.py").read_bytes(), b"print('ok')\n")

    def test_frontend_regression_guards(self) -> None:
        static = ROOT / "botdactyl" / "static"
        app_js = (static / "app.js").read_text(encoding="utf-8")
        inst_js = (static / "instances.js").read_text(encoding="utf-8")
        ed_js = (static / "editor.js").read_text(encoding="utf-8")
        css = (static / "styles.css").read_text(encoding="utf-8")

        self.assertIn("activeThemeVT", app_js)
        self.assertIn("if (!resp.ok)", app_js)
        self.assertIn('sys.update_status.state === "running"', app_js)
        self.assertIn("exitEditorFullscreen()", inst_js)
        self.assertIn("editor.insertAtCursor", inst_js)
        self.assertIn("editor.replaceContent", inst_js)
        self.assertIn("editor.scrollToLine", inst_js)
        self.assertIn("scrollToLine(", ed_js)
        self.assertIn("replaceContent(", ed_js)
        self.assertIn("endAdj", ed_js)
        self.assertIn(".ide-shell.wrap .ide-active-line", css)


if __name__ == "__main__":
    unittest.main()
