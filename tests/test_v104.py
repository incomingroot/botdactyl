import io
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import notifications as notif  # noqa: E402
import server  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from updater import is_newer_version, read_current_version  # noqa: E402


class Release104Tests(unittest.TestCase):
    def test_version_104_and_changelog(self) -> None:
        self.assertEqual(read_current_version(ROOT), "1.0.4")
        self.assertTrue(is_newer_version("1.0.4", "1.0.3"))
        self.assertIn("## [1.0.4]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_small_font_bundle_and_light_cursor_vars(self) -> None:
        for route in ("/fonts/botdactyl-small-cyr.woff2", "/fonts/botdactyl-small-lat.woff2"):
            self.assertIn(route, server.STATIC_FILES)
            fn, ctype = server.STATIC_FILES[route]
            self.assertEqual(ctype, "font/woff2")
            raw = (ROOT / "botdactyl" / "static" / fn).read_bytes()
            self.assertEqual(raw[:4], b"wOF2")

        css = (ROOT / "botdactyl" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn('font-family: "BotDactyl Small"', css)
        self.assertIn("--cursor-dot:", css)
        self.assertIn("--cursor-ring:", css)
        self.assertIn("html.theme-anim", css)

        html = (ROOT / "botdactyl" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('class="top-bar"', html)
        for dom_id in ("side-brand", "btn-theme", "nt-tg-dot", "nt-dc-dot", "bk-dot"):
            self.assertIn(f'id="{dom_id}"', html)

    def test_notifications_test_dispatch_and_discord_error_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = PanelDB(Path(tmp) / "panel.db")
            try:
                nm = notif.NotificationManager(db)
                res_empty = nm.test_dispatch("hi", {})
                self.assertIn("info", res_empty)
                self.assertFalse(res_empty["info"]["ok"])

                err_body = io.BytesIO(b'{"message":"Unknown Webhook"}')
                http_err = urllib.error.HTTPError("https://discord.com/api/webhooks/1/2", 404, "Not Found", {}, err_body)
                with mock.patch("urllib.request.urlopen", side_effect=http_err):
                    ok, msg = notif.send_discord("https://discord.com/api/webhooks/1/2", "test")
                self.assertFalse(ok)
                self.assertIn("Unknown Webhook", msg)

                class FakeResp:
                    status = 204
                    def __enter__(self): return self
                    def __exit__(self, *args): return False

                with mock.patch("urllib.request.urlopen", return_value=FakeResp()):
                    res = nm.test_dispatch("hi", {
                        "tg_enabled": True, "tg_bot_token": "1:abc", "tg_chat_id": "99",
                        "discord_enabled": True, "discord_webhook": "https://discord.com/api/webhooks/1/abc",
                    })
                self.assertTrue(res["telegram"]["ok"])
                self.assertTrue(res["discord"]["ok"])
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
