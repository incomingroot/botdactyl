import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import instance_manager as im  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from updater import is_newer_version, parse_semver, read_current_version  # noqa: E402


class Release107Tests(unittest.TestCase):
    def test_version_107_and_changelog(self) -> None:
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.7"))
        self.assertTrue(is_newer_version("1.0.7", "1.0.6"))
        self.assertIn("## [1.0.7]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_single_theme_button_and_radial_circle_transition(self) -> None:
        static = ROOT / "botdactyl" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        css = (static / "styles.css").read_text(encoding="utf-8")
        js = (static / "app.js").read_text(encoding="utf-8")

        # Duplicate switches removed from main sidebar & settings
        self.assertNotIn('id="std-accent-switch"', html)
        self.assertNotIn('id="accent-grid"', html)

        # Circular reveal animation present
        self.assertIn("clipPath", js)
        self.assertIn("::view-transition-new(root)", js)
        self.assertIn(".theme-ripple", css)

        # New v1.0.7 power tools present
        for dom_id in (
            "gen-theme-btn",
            "gen-reset-ui",
            "fm-dl-zip",
            "ed-snippets",
            "ed-fmt-json",
            "ed-wrap",
            "ed-fullscreen",
            "log-err-badge",
            "log-count",
            "log-bottom",
            "pkg-freeze",
            "sys-latency",
            "btn-sys-ping",
            "btn-sys-export-cfg",
            "srv-reset-filters",
        ):
            self.assertIn(f'id="{dom_id}"', html)

    def test_export_app_zip_excludes_hidden_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            prev = im.SERVERS_DIR
            im.SERVERS_DIR = data_dir / "servers"
            db = PanelDB(data_dir / "panel.db")
            mgr = im.InstanceManager(db)
            try:
                inst = mgr.create_instance({"name": "My Shop Bot"})
                mgr.write_file(inst["id"], "bot.py", "print('hello')\n")
                mgr.write_file(inst["id"], "sub/helper.py", "X = 1\n")
                # Inject venv & __pycache__ files that must be skipped
                venv_f = mgr._app_dir(inst["id"]) / "venv" / "skip.py"
                venv_f.parent.mkdir(parents=True, exist_ok=True)
                venv_f.write_text("skip", encoding="utf-8")
                pc_f = mgr._app_dir(inst["id"]) / "__pycache__" / "bot.pyc"
                pc_f.parent.mkdir(parents=True, exist_ok=True)
                pc_f.write_bytes(b"123")

                fname, raw = mgr.export_app_zip(inst["id"])
                self.assertTrue(fname.endswith(".zip"))
                with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                    names = sorted(zf.namelist())
                    self.assertEqual(names, ["bot.py", "sub/helper.py"])
                    self.assertEqual(zf.read("bot.py"), b"print('hello')\n")
            finally:
                mgr.shutdown()
                db.close()
                im.SERVERS_DIR = prev


if __name__ == "__main__":
    unittest.main()
