import base64
import importlib.machinery
import importlib.util
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "botdactyl"))

from updater import is_newer_version, parse_semver, read_current_version  # noqa: E402
import vps_fs  # noqa: E402

EMOJI_RX = re.compile(r"[\U0001F000-\U0001FAFF]")


def _load_helper():
    p = ROOT / "botdactyl" / "root" / "botdactyl-helper"
    loader = importlib.machinery.SourceFileLoader("bd_helper_v109", str(p))
    spec = importlib.util.spec_from_loader("bd_helper_v109", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Release109VpsFileManagerTests(unittest.TestCase):
    def test_version_109_and_changelog_emojis_on_github_only(self) -> None:
        self.assertGreaterEqual(parse_semver(read_current_version(ROOT)), parse_semver("1.0.9"))
        self.assertTrue(is_newer_version("1.0.9", "1.0.8"))
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [1.0.9]", changelog)
        section = changelog.split("## [1.0.9]", 1)[1].split("## [1.0.8]", 1)[0]
        # GitHub release notes include emojis
        self.assertTrue(EMOJI_RX.search(section), "GitHub v1.0.9 changelog section should include emojis")

        # Website static UI MUST remain free of emojis
        static = ROOT / "botdactyl" / "static"
        for fn in ("index.html", "app.js", "vps-files.js", "instances.js", "editor.js", "styles.css"):
            txt = (static / fn).read_text(encoding="utf-8")
            self.assertIsNone(EMOJI_RX.search(txt), f"Emoji found in website asset {fn}")

        # In-panel changelog renderer strips emojis so GitHub notes stay clean on site
        app_js = (static / "app.js").read_text(encoding="utf-8")
        self.assertIn("stripUiEmojis", app_js)

    def test_vps_fs_crud_and_security_boundaries(self) -> None:
        helper = _load_helper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "etc" / "caddy").mkdir(parents=True)
            (root / "etc" / "shadow").write_text("secret-hash\n", encoding="utf-8")
            (root / "var" / "lib" / "botdactyl").mkdir(parents=True)
            (root / "var" / "lib" / "botdactyl" / "panel.db").write_bytes(b"sqlite")
            (root / "var" / "lib" / "botdactyl" / ".secret_key").write_text("key", encoding="utf-8")
            (root / "etc" / "caddy" / "Caddyfile").write_text("example.com {\n}\n", encoding="utf-8")
            (root / "proc").mkdir()
            (root / "proc" / "kcore").write_text("nope", encoding="utf-8")
            (root / "tmp").mkdir()

            with mock.patch.dict(os.environ, {"BOTDACTYL_VPS_FS_ROOT": str(root)}):
                # Root listing hides /proc
                listing = helper.vps_fs_list("/", show_hidden=True)
                names = [e["name"] for e in listing["entries"]]
                self.assertIn("etc", names)
                self.assertNotIn("proc", names)

                # Read, write, mkdir, rename, chmod, upload, download, delete
                rd = helper.vps_fs_read("/etc/caddy/Caddyfile")
                self.assertFalse(rd["is_binary"])
                self.assertIn("example.com", rd["content"])

                helper.vps_fs_mkdir("/tmp/demo")
                helper.vps_fs_write("/tmp/demo/app.conf", "port=8080\n")
                self.assertEqual(helper.vps_fs_read("/tmp/demo/app.conf")["content"], "port=8080\n")

                # Hidden toggle filters dotfiles
                helper.vps_fs_write("/tmp/demo/.hidden", "x=1\n")
                no_hidden = [e["name"] for e in helper.vps_fs_list("/tmp/demo", show_hidden=False)["entries"]]
                with_hidden = [e["name"] for e in helper.vps_fs_list("/tmp/demo", show_hidden=True)["entries"]]
                self.assertNotIn(".hidden", no_hidden)
                self.assertIn(".hidden", with_hidden)

                # Rename & self-nesting block
                helper.vps_fs_rename("/tmp/demo/app.conf", "/tmp/demo/app2.conf")
                with self.assertRaises(ValueError):
                    helper.vps_fs_rename("/tmp/demo", "/tmp/demo/nested")

                # Upload & download binary
                raw = b"\x00\x01\x02botdactyl\xff"
                helper.vps_fs_upload("/tmp/demo/bin.dat", base64.b64encode(raw).decode("ascii"))
                self.assertTrue(helper.vps_fs_read("/tmp/demo/bin.dat")["is_binary"])
                dl = helper.vps_fs_download("/tmp/demo/bin.dat")
                self.assertEqual(base64.b64decode(dl["data_b64"]), raw)

                # Chmod validation
                helper.vps_fs_chmod("/tmp/demo/app2.conf", "0644")
                with self.assertRaises(ValueError):
                    helper.vps_fs_chmod("/tmp/demo/app2.conf", "bad")

                # Delete file and dir
                helper.vps_fs_delete("/tmp/demo/app2.conf")
                self.assertFalse((root / "tmp" / "demo" / "app2.conf").exists())
                helper.vps_fs_delete("/tmp/demo")
                self.assertFalse((root / "tmp" / "demo").exists())

                # Security blocks: /proc, /etc/shadow, panel.db, .secret_key, protected dirs
                with self.assertRaises(PermissionError):
                    helper.vps_fs_list("/proc")
                with self.assertRaises(PermissionError):
                    helper.vps_fs_read("/etc/shadow")
                with self.assertRaises(PermissionError):
                    helper.vps_fs_read("/var/lib/botdactyl/panel.db")
                with self.assertRaises(PermissionError):
                    helper.vps_fs_write("/var/lib/botdactyl/.secret_key", "pwned")
                with self.assertRaises(PermissionError):
                    helper.vps_fs_delete("/etc")
                with self.assertRaises(PermissionError):
                    helper.vps_fs_rename("/etc", "/tmp/etc-moved")
                with self.assertRaises(ValueError):
                    helper.vps_fs_delete("/")

                # Facade works in direct mode when helper socket is absent
                with mock.patch.object(vps_fs, "helper_available", return_value=False):
                    res = vps_fs.list_dir("/etc/caddy")
                    self.assertEqual(res["mode"], "direct")
                    self.assertEqual([e["name"] for e in res["entries"]], ["Caddyfile"])

    def test_vps_fs_symlink_cannot_escape_secret_check(self) -> None:
        helper = _load_helper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "etc").mkdir()
            (root / "etc" / "shadow").write_text("secret\n", encoding="utf-8")
            (root / "tmp").mkdir()
            link = root / "tmp" / "shadow_link"
            try:
                os.symlink(str(root / "etc" / "shadow"), str(link))
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks unavailable on this platform")
            with mock.patch.dict(os.environ, {"BOTDACTYL_VPS_FS_ROOT": str(root)}):
                with self.assertRaises(PermissionError):
                    helper.vps_fs_read("/tmp/shadow_link")
                with self.assertRaises(PermissionError):
                    helper.vps_fs_write("/tmp/shadow_link", "overwrite")
                # Deleting symlink removes the link only, NOT target
                helper.vps_fs_delete("/tmp/shadow_link")
                self.assertFalse(link.exists())
                self.assertTrue((root / "etc" / "shadow").exists())

    def test_vps_ui_and_server_routes_wired(self) -> None:
        static = ROOT / "botdactyl" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        srv = (ROOT / "botdactyl" / "server.py").read_text(encoding="utf-8")
        for dom_id in (
            "vps-subnav",
            "vps-tab-files-btn",
            "vpssub-telemetry",
            "vpssub-files",
            "vfm-browser",
            "vfm-path-form",
            "vfm-path-input",
            "vfm-roots",
            "vfm-crumbs",
            "vfm-tbody",
            "vfm-editor",
            "vfm-ed-area",
            "vfm-ed-save",
            "vfm-binary",
        ):
            self.assertIn(f'id="{dom_id}"', html)
        self.assertIn('"/vps-files.js"', srv)
        self.assertIn('"/api/vps/files"', srv)
        self.assertIn('"/api/vps/file"', srv)
        self.assertIn('"/api/vps/files/upload"', srv)
        self.assertIn('"/api/vps/file/download"', srv)
        self.assertIn('"/api/vps/files/chmod"', srv)
        self.assertIn("vps_fs.delete", srv)
        self.assertIn("vps_fs.write", srv)


if __name__ == "__main__":
    unittest.main()
