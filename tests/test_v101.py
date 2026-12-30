import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import instance_manager as im  # noqa: E402
import server  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from updater import read_current_version  # noqa: E402


class Release101Tests(unittest.TestCase):
    def test_version_and_changelog_section(self) -> None:
        from updater import parse_semver
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.1"))
        cl = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [1.0.1]", cl)

    def test_bundled_woff2_fonts_and_static_routes(self) -> None:
        font_routes = [
            "/fonts/botdactyl-sans-cyr.woff2",
            "/fonts/botdactyl-sans-lat.woff2",
            "/fonts/botdactyl-mono-cyr.woff2",
            "/fonts/botdactyl-mono-lat.woff2",
        ]
        for route in font_routes:
            self.assertIn(route, server.STATIC_FILES)
            fn, ctype = server.STATIC_FILES[route]
            self.assertEqual(ctype, "font/woff2")
            fp = ROOT / "botdactyl" / "static" / fn
            self.assertTrue(fp.is_file(), f"missing font: {fp}")
            data = fp.read_bytes()
            self.assertGreater(len(data), 5000)
            self.assertEqual(data[:4], b"wOF2")

        self.assertIn("/editor.js", server.STATIC_FILES)
        ed_txt = (ROOT / "botdactyl" / "static" / "editor.js").read_text(encoding="utf-8")
        self.assertIn("escHtml", ed_txt)
        self.assertIn("class CodeEditor", ed_txt)
        self.assertIn("ide-gutter", (ROOT / "botdactyl" / "static" / "index.html").read_text(encoding="utf-8"))

    def test_disk_cache_invalidated_on_file_ops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            prev = im.SERVERS_DIR
            im.SERVERS_DIR = data_dir / "servers"
            db = PanelDB(data_dir / "panel.db")
            mgr = im.InstanceManager(db)
            try:
                inst = mgr.create_instance({"name": "CacheBot"})
                rt = mgr._get_rt(inst["id"])
                rt.disk_updated_at = 9999.0
                mgr.write_file(inst["id"], "bot.py", "print(1)\n")
                self.assertEqual(rt.disk_updated_at, 0.0)
                rt.disk_updated_at = 9999.0
                mgr.mkdir(inst["id"], "cogs")
                self.assertEqual(rt.disk_updated_at, 0.0)
                rt.disk_updated_at = 9999.0
                mgr.rename_entry(inst["id"], "bot.py", "main.py")
                self.assertEqual(rt.disk_updated_at, 0.0)
                rt.disk_updated_at = 9999.0
                mgr.delete_entry(inst["id"], "main.py")
                self.assertEqual(rt.disk_updated_at, 0.0)
            finally:
                mgr.shutdown()
                db.close()
                im.SERVERS_DIR = prev


if __name__ == "__main__":
    unittest.main()
