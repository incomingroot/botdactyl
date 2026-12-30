import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import instance_manager as im  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from updater import is_newer_version, read_current_version  # noqa: E402


class Release102Tests(unittest.TestCase):
    def test_version_102_and_changelog(self) -> None:
        from updater import parse_semver
        ver = read_current_version(ROOT)
        self.assertGreaterEqual(parse_semver(ver), parse_semver("1.0.2"))
        self.assertTrue(is_newer_version("1.0.2", "1.0.1"))
        self.assertFalse(is_newer_version("1.0.1", "1.0.2"))
        cl = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [1.0.2]", cl)

    def test_index_html_cache_bust_regex_and_ui_elements(self) -> None:
        html = (ROOT / "botdactyl" / "static" / "index.html").read_text(encoding="utf-8")
        busted = re.sub(
            r'((?:href|src)="/(?:styles\.css|app\.js|editor\.js|instances\.js))(?:\?v=[^"]*)?(")',
            r"\1?v=1.0.2\2",
            html,
        )
        self.assertIn('/styles.css?v=1.0.2"', busted)
        self.assertIn('/app.js?v=1.0.2"', busted)
        self.assertIn('/editor.js?v=1.0.2"', busted)
        self.assertIn('/instances.js?v=1.0.2"', busted)
        for dom_id in ("side-ver", "cmdk-modal", "fm-search", "fm-binary", "vps-mounts", "vps-export"):
            self.assertIn(f'id="{dom_id}"', html)

    def test_binary_detection_and_download_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            prev = im.SERVERS_DIR
            im.SERVERS_DIR = data_dir / "servers"
            db = PanelDB(data_dir / "panel.db")
            mgr = im.InstanceManager(db)
            try:
                inst = mgr.create_instance({"name": "FilesBot"})
                mgr.write_file(inst["id"], "bot.py", "print('ok')\n")
                txt = mgr.read_file(inst["id"], "bot.py")
                self.assertFalse(txt["is_binary"])
                self.assertEqual(txt["content"], "print('ok')\n")

                bin_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                mgr.upload_raw_file(inst["id"], "pic.png", bin_bytes)
                binfo = mgr.read_file(inst["id"], "pic.png")
                self.assertTrue(binfo["is_binary"])
                self.assertFalse(binfo["too_large"])

                fname, raw = mgr.download_file(inst["id"], "pic.png")
                self.assertEqual(fname, "pic.png")
                self.assertEqual(raw, bin_bytes)

                with self.assertRaises(ValueError):
                    mgr.download_file(inst["id"], "../.env")
            finally:
                mgr.shutdown()
                db.close()
                im.SERVERS_DIR = prev


if __name__ == "__main__":
    unittest.main()
