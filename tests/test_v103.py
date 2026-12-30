import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

from updater import is_newer_version, read_current_version  # noqa: E402


class Release103Tests(unittest.TestCase):
    def test_version_103_and_changelog(self) -> None:
        from updater import parse_semver
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.3"))
        self.assertTrue(is_newer_version("1.0.3", "1.0.2"))
        cl = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [1.0.3]", cl)

    def test_layout_cleanup_and_features_in_html(self) -> None:
        html = (ROOT / "botdactyl" / "static" / "index.html").read_text(encoding="utf-8")
        # Sidebar duplicates & bottom CTA removed
        self.assertNotIn('id="nav-inst-section"', html)
        self.assertNotIn('class="side-card cta-card"', html)
        # Theme switch, Env raw mode, expanded settings, clean update block
        for dom_id in ("btn-theme", "mobile-theme-btn", "env-mode", "env-raw-area", "is-meta-res", "is-clear-logs", "upd-log-toggle"):
            self.assertIn(f'id="{dom_id}"', html)

    def test_liquid_glass_light_theme_and_tooltips(self) -> None:
        css = (ROOT / "botdactyl" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(':root[data-theme="light"]', css)
        self.assertIn("backdrop-filter: var(--glass-blur);", css)
        self.assertIn(".chart-tooltip", css)
        js = (ROOT / "botdactyl" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function applyTheme", js)
        self.assertIn("function renderChangelog", js)
        self.assertIn("chartHover", js)


if __name__ == "__main__":
    unittest.main()
