import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

from updater import is_newer_version, parse_semver, read_current_version  # noqa: E402


class Release105Tests(unittest.TestCase):
    def test_version_105_and_changelog(self) -> None:
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.5"))
        self.assertTrue(is_newer_version("1.0.5", "1.0.4"))
        self.assertIn("## [1.0.5]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_custom_cursor_completely_removed(self) -> None:
        static = ROOT / "botdactyl" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        css = (static / "styles.css").read_text(encoding="utf-8")
        js = (static / "app.js").read_text(encoding="utf-8")
        for needle in ("cur-dot", "cur-ring", "has-cursor"):
            self.assertNotIn(needle, html)
            self.assertNotIn(needle, css)
            self.assertNotIn(needle, js)
        self.assertNotIn("cursor: none", css)
        self.assertNotIn("--cursor-", css)
        self.assertNotIn("initCustomCursor", js)

    def test_ios_wallpaper_wide_layout_and_remnawave_elements(self) -> None:
        static = ROOT / "botdactyl" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        css = (static / "styles.css").read_text(encoding="utf-8")
        self.assertIn('class="ios-bg"', html)
        self.assertIn("@keyframes iosAurora", css)
        self.assertIn("max-width: 1760px;", css)
        self.assertIn("grid-template-columns: 292px minmax(0, 1fr);", css)
        for dom_id in (
            "side-srv-count",
            "side-cpu-bar",
            "side-ram-bar",
            "side-avatar",
            "srv-kpi-total",
            "srv-kpi-run",
            "srv-kpi-ram",
            "srv-kpi-disk",
        ):
            self.assertIn(f'id="{dom_id}"', html)


if __name__ == "__main__":
    unittest.main()
