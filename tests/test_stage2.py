#!/usr/bin/env python3
"""Stage 2 tests: privileged updater SHA256 check, safe extraction, symlink swap, and DB rollback."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT_UPDATER_PATH = Path(__file__).resolve().parent.parent / "botdactyl" / "root" / "botdactyl-updater"
loader = importlib.machinery.SourceFileLoader("botdactyl_updater", str(ROOT_UPDATER_PATH))
spec = importlib.util.spec_from_loader("botdactyl_updater", loader)
bu = importlib.util.module_from_spec(spec)
loader.exec_module(bu)


def make_release_tar(dest: Path, version: str, marker: str = "NEW", add_symlink: bool = False) -> tuple[str, str]:
    with tarfile.open(str(dest), "w:gz") as tf:
        files = {
            f"botdactyl-v{version}/VERSION": version.encode("utf-8"),
            f"botdactyl-v{version}/botdactyl/server.py": f"# {marker}\n".encode("utf-8"),
        }
        for name, data in files.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        if add_symlink:
            sym = tarfile.TarInfo(name=f"botdactyl-v{version}/botdactyl/evil")
            sym.type = tarfile.SYMTYPE
            sym.linkname = "/etc/passwd"
            tf.addfile(sym)
    sha = hashlib.sha256(dest.read_bytes()).hexdigest()
    return dest.name, sha


class TestPrivilegedUpdater(unittest.TestCase):
    def _setup_env(self, td: Path, ver: str = "1.0.0"):
        cfg = td / "config.env"
        cfg.write_text("REPO=incomingroot/botdactyl\n", encoding="utf-8")
        data_dir = td / "data"
        (data_dir / "updater").mkdir(parents=True)
        (data_dir / "updater" / "request.json").write_text('{"requested_by":"admin"}', encoding="utf-8")
        db_path = data_dir / "panel.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE state (val TEXT)")
        conn.execute("INSERT INTO state VALUES ('original')")
        conn.commit()
        conn.close()

        releases = td / "releases"
        old_rel = releases / f"v{ver}-old"
        old_rel.mkdir(parents=True)
        (old_rel / "VERSION").write_text(ver, encoding="utf-8")
        (old_rel / "server.py").write_text("# OLD\n", encoding="utf-8")
        link = td / "botdactyl"
        try:
            os.symlink(str(old_rel), str(link))
        except OSError as e:
            if getattr(e, "winerror", None) == 1314:
                self.skipTest("Symlink privilege unavailable on non-elevated Windows (verified on Linux)")
            raise
        return cfg, data_dir, db_path, releases, old_rel, link

    def test_url_allowlist(self):
        bu.validate_download_url("https://api.github.com/repos/a/b/releases/latest")
        with self.assertRaises(ValueError):
            bu.validate_download_url("http://api.github.com/repos/a/b")
        with self.assertRaises(ValueError):
            bu.validate_download_url("https://evil.example/botdactyl.tar.gz")

    def test_reject_symlink_in_tar(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            arc = tdp / "botdactyl-v1.1.0.tar.gz"
            make_release_tar(arc, "1.1.0", add_symlink=True)
            with self.assertRaises(ValueError):
                bu.safe_extract_release(arc, tdp / "out")

    def test_bad_sha256_aborts_without_switch(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cfg, data_dir, _, releases, old_rel, link = self._setup_env(tdp)
            src_arc = tdp / "botdactyl-v1.1.0.tar.gz"
            name, _ = make_release_tar(src_arc, "1.1.0")
            fake_sums = tdp / "SHA256SUMS"
            fake_sums.write_text(f"{'0' * 64}  {name}\n", encoding="utf-8")

            def dl(url, dest):
                dest.write_bytes(src_arc.read_bytes() if url.endswith(".tar.gz") else fake_sums.read_bytes())

            res = bu.run_update(
                config_env_path=cfg,
                data_dir=data_dir,
                install_link=link,
                releases_dir=releases,
                fetch_release_fn=lambda r: {
                    "tag_name": "v1.1.0",
                    "assets": [
                        {"name": name, "browser_download_url": f"https://github.com/{name}"},
                        {"name": "SHA256SUMS", "browser_download_url": "https://github.com/SHA256SUMS"},
                    ],
                },
                download_fn=dl,
                restart_fn=lambda: None,
                healthcheck_fn=lambda: True,
            )
            self.assertEqual(res["state"], "failed")
            self.assertEqual(Path(os.readlink(str(link))), old_rel)
            self.assertFalse((data_dir / "updater" / "request.json").exists())

    def test_success_update_switches_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cfg, data_dir, _, releases, _, link = self._setup_env(tdp)
            src_arc = tdp / "botdactyl-v1.2.0.tar.gz"
            name, sha = make_release_tar(src_arc, "1.2.0", marker="NEW_120")
            sums = tdp / "SHA256SUMS"
            sums.write_text(f"{sha}  {name}\n", encoding="utf-8")

            res = bu.run_update(
                config_env_path=cfg,
                data_dir=data_dir,
                install_link=link,
                releases_dir=releases,
                fetch_release_fn=lambda r: {
                    "tag_name": "v1.2.0",
                    "assets": [
                        {"name": name, "browser_download_url": f"https://github.com/{name}"},
                        {"name": "SHA256SUMS", "browser_download_url": "https://github.com/SHA256SUMS"},
                    ],
                },
                download_fn=lambda url, dest: dest.write_bytes(src_arc.read_bytes() if url.endswith(".tar.gz") else sums.read_bytes()),
                restart_fn=lambda: None,
                healthcheck_fn=lambda: True,
            )
            self.assertEqual(res["state"], "succeeded")
            self.assertIn("NEW_120", (link / "server.py").read_text(encoding="utf-8"))
            status = json.loads((data_dir / "updater" / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "succeeded")

    def test_failed_healthcheck_rolls_back_symlink_and_db(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cfg, data_dir, db_path, releases, old_rel, link = self._setup_env(tdp)
            src_arc = tdp / "botdactyl-v1.3.0.tar.gz"
            name, sha = make_release_tar(src_arc, "1.3.0", marker="BROKEN_130")
            sums = tdp / "SHA256SUMS"
            sums.write_text(f"{sha}  {name}\n", encoding="utf-8")

            def mutate_db_on_restart():
                # Simulate a broken migration mutating panel.db on new version start
                if "BROKEN_130" in (link / "server.py").read_text(encoding="utf-8"):
                    conn = sqlite3.connect(str(db_path))
                    conn.execute("UPDATE state SET val = 'corrupted'")
                    conn.commit()
                    conn.close()

            res = bu.run_update(
                config_env_path=cfg,
                data_dir=data_dir,
                install_link=link,
                releases_dir=releases,
                fetch_release_fn=lambda r: {
                    "tag_name": "v1.3.0",
                    "assets": [
                        {"name": name, "browser_download_url": f"https://github.com/{name}"},
                        {"name": "SHA256SUMS", "browser_download_url": "https://github.com/SHA256SUMS"},
                    ],
                },
                download_fn=lambda url, dest: dest.write_bytes(src_arc.read_bytes() if url.endswith(".tar.gz") else sums.read_bytes()),
                restart_fn=mutate_db_on_restart,
                healthcheck_fn=lambda: False,
            )
            self.assertEqual(res["state"], "rolled_back")
            self.assertEqual(Path(os.readlink(str(link))), old_rel)
            self.assertIn("# OLD", (link / "server.py").read_text(encoding="utf-8"))
            conn = sqlite3.connect(str(db_path))
            val = conn.execute("SELECT val FROM state").fetchone()[0]
            conn.close()
            self.assertEqual(val, "original")


if __name__ == "__main__":
    unittest.main()
