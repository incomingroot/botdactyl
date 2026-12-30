import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

import instance_manager as im  # noqa: E402
import server  # noqa: E402
from panel_db import PanelDB  # noqa: E402
from updater import is_newer_version, parse_semver, read_current_version  # noqa: E402


class Release106Tests(unittest.TestCase):
    def test_version_106_and_changelog(self) -> None:
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.6"))
        self.assertTrue(is_newer_version("1.0.6", "1.0.5"))
        self.assertIn("## [1.0.6]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_palettes_vps_explanations_and_ui_tools(self) -> None:
        self.assertEqual(server.ALLOWED_ACCENTS[:2], ("mono", "ice"))
        self.assertGreaterEqual(len(server.ALLOWED_ACCENTS), 10)
        static = ROOT / "botdactyl" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        css = (static / "styles.css").read_text(encoding="utf-8")
        for acc in ("mono", "ice", "slate", "cobalt", "teal", "emerald", "olive", "amber", "terracotta", "burgundy"):
            self.assertIn(f'data-accent="{acc}"', css)
            self.assertIn(f'data-accent="{acc}"', html)
        for dom_id in (
            "std-accent-switch",
            "accent-grid",
            "bg-mode-seg",
            "density-seg",
            "gen-clock",
            "vps-verdict-text",
            "vps-guide-toggle",
            "vps-guide",
            "proc-search",
            "btn-bulk-restart",
            "ed-check",
            "pkg-tbody",
            "env-copy-example",
            "btn-sys-diag",
            "keys-modal",
        ):
            self.assertIn(f'id="{dom_id}"', html)

    def test_syntax_check_restart_all_and_packages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            prev = im.SERVERS_DIR
            im.SERVERS_DIR = data_dir / "servers"
            db = PanelDB(data_dir / "panel.db")
            mgr = im.InstanceManager(db)
            try:
                inst = mgr.create_instance({"name": "CheckBot"})
                ok_res = mgr.check_python_syntax(inst["id"], "bot.py", "def hi():\n    return 42\n")
                self.assertTrue(ok_res["ok"])

                # Ensure dangerous code is never executed during syntax check
                marker = data_dir / "pwned.txt"
                safe_res = mgr.check_python_syntax(
                    inst["id"], "bot.py", f"open({str(marker)!r}, 'w').write('bad')\n"
                )
                self.assertTrue(safe_res["ok"])
                self.assertFalse(marker.exists())

                bad_res = mgr.check_python_syntax(inst["id"], "bot.py", "def broken(:\n    pass\n")
                self.assertFalse(bad_res["ok"])
                self.assertEqual(bad_res["line"], 1)

                non_py = mgr.check_python_syntax(inst["id"], "config.json", "{}")
                self.assertFalse(non_py["ok"])

                pkgs = mgr.list_packages(inst["id"])
                self.assertIn("packages", pkgs)
                self.assertIsInstance(pkgs["packages"], list)

                bulk = mgr.bulk_action("restart_all")
                self.assertEqual(bulk["action"], "restart_all")
                self.assertIn("affected", bulk)
            finally:
                mgr.shutdown()
                db.close()
                im.SERVERS_DIR = prev


if __name__ == "__main__":
    unittest.main()
