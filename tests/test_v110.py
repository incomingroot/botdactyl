import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

from updater import is_newer_version, parse_semver, read_current_version  # noqa: E402

EMOJI_RX = re.compile(r"[\U0001F000-\U0001FAFF]")
CMD = "sudo systemctl restart botdactyl-helper"


class Release110HelperRestartTests(unittest.TestCase):
    def test_version_110_and_github_emojis_only(self) -> None:
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.1.0"))
        self.assertTrue(is_newer_version("1.1.0", "1.0.9"))
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [1.1.0]", changelog)
        sec = changelog.split("## [1.1.0]", 1)[1].split("## [1.0.9]", 1)[0]
        self.assertTrue(EMOJI_RX.search(sec))

        static = ROOT / "botdactyl" / "static"
        for fn in ("index.html", "app.js", "vps-files.js", "instances.js", "editor.js", "styles.css"):
            self.assertIsNone(EMOJI_RX.search((static / fn).read_text(encoding="utf-8")), f"Emoji found in {fn}")

    def test_helper_restart_command_printed_on_install_update_and_ui(self) -> None:
        install_sh = (ROOT / "install.sh").read_text(encoding="utf-8")
        updater_py = (ROOT / "botdactyl" / "root" / "botdactyl-updater").read_text(encoding="utf-8")
        index_html = (ROOT / "botdactyl" / "static" / "index.html").read_text(encoding="utf-8")
        app_js = (ROOT / "botdactyl" / "static" / "app.js").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn(CMD, install_sh)
        self.assertIn("systemctl restart botdactyl-helper", install_sh)
        self.assertIn(CMD, updater_py)
        self.assertIn("helper_restart", updater_py)
        self.assertIn('id="upd-helper-hint"', index_html)
        self.assertIn(CMD, index_html)
        self.assertIn("upd-helper-hint", app_js)
        self.assertIn(CMD, readme)


if __name__ == "__main__":
    unittest.main()
