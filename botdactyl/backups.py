#!/usr/bin/env python3
"""Local & S3-compatible backups with WAL-safe SQLite snapshot, retention pruning, and safe restore."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import os
import secrets
import shutil
import sqlite3
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

EXCLUDE_DIRS = {"venv", ".venv", "__pycache__", ".prev_release"}


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def build_s3_sigv4_headers(
    endpoint: str,
    region: str,
    bucket: str,
    object_key: str,
    access_key: str,
    secret_key: str,
    payload_sha256: str,
    content_length: int,
    now_utc: datetime.datetime | None = None,
) -> tuple[str, dict[str, str]]:
    """Builds PUT URL and AWS SigV4 headers for any S3-compatible storage (path-style)."""
    parsed = urllib.parse.urlparse(endpoint.strip().rstrip("/"))
    if parsed.scheme not in ("https", "http"):
        raise ValueError("S3 endpoint должен начинаться с https://")
    if parsed.scheme == "http" and (parsed.hostname or "") not in ("127.0.0.1", "localhost"):
        raise ValueError("Нешифрованный HTTP S3 разрешён только для localhost")
    host = parsed.netloc
    clean_key = object_key.lstrip("/")
    quoted_key = urllib.parse.quote(clean_key, safe="/-_.~")
    base_path = parsed.path.rstrip("/")
    canonical_uri = f"{base_path}/{urllib.parse.quote(bucket, safe='-_.~')}/{quoted_key}"
    url = f"{parsed.scheme}://{host}{canonical_uri}"

    dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")

    canonical_headers = (
        f"content-type:application/gzip\n"
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_sha256}\n"
        f"x-amz-date:{amz_date}\n"
    )
    signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join([
        "PUT",
        canonical_uri,
        "",
        canonical_headers,
        signed_headers,
        payload_sha256,
    ])
    scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, "s3")
    k_signing = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers = {
        "Content-Type": "application/gzip",
        "Content-Length": str(content_length),
        "Host": host,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_sha256,
        "Authorization": f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={signature}",
    }
    return url, headers


def upload_to_s3(cfg: dict[str, Any], file_path: Path, object_key: str, timeout: int = 60) -> tuple[bool, str]:
    endpoint = str(cfg.get("s3_endpoint") or "").strip()
    region = str(cfg.get("s3_region") or "us-east-1").strip()
    bucket = str(cfg.get("s3_bucket") or "").strip()
    ak = str(cfg.get("s3_access_key") or "").strip()
    sk = str(cfg.get("s3_secret_key") or "").strip()
    if not all([endpoint, bucket, ak, sk]):
        return False, "Не заполнены параметры S3"
    data = file_path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    url, headers = build_s3_sigv4_headers(endpoint, region, bucket, object_key, ak, sk, sha, len(data))
    req = urllib.request.Request(url, data=data, headers=headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                return True, f"HTTP {resp.status}"
            return False, f"S3 HTTP {resp.status}"
    except urllib.error.HTTPError as err:
        return False, f"S3 HTTP {err.code}"
    except Exception as err:
        return False, f"S3 error: {err}"


def get_backup_settings(db: Any, masked: bool = True) -> dict[str, Any]:
    keys = [
        "backup_enabled", "backup_interval_hours", "backup_retention_count",
        "s3_enabled", "s3_endpoint", "s3_region", "s3_bucket", "s3_prefix",
        "s3_access_key", "s3_secret_key_enc",
    ]
    raw = db.get_settings(keys)
    sk = db.secret_box.decrypt(raw.get("s3_secret_key_enc", "")) if raw.get("s3_secret_key_enc") else ""
    return {
        "backup_enabled": raw.get("backup_enabled") == "1",
        "backup_interval_hours": max(1, min(168, int(raw.get("backup_interval_hours") or 24))),
        "backup_retention_count": max(1, min(100, int(raw.get("backup_retention_count") or 7))),
        "s3_enabled": raw.get("s3_enabled") == "1",
        "s3_endpoint": raw.get("s3_endpoint", ""),
        "s3_region": raw.get("s3_region", "us-east-1") or "us-east-1",
        "s3_bucket": raw.get("s3_bucket", ""),
        "s3_prefix": raw.get("s3_prefix", "botdactyl/") or "botdactyl/",
        "s3_access_key": raw.get("s3_access_key", ""),
        "s3_has_secret": bool(sk),
        "s3_secret_key": "" if masked else sk,
    }


def save_backup_settings(db: Any, payload: dict[str, Any]) -> dict[str, Any]:
    db.set_setting("backup_enabled", "1" if payload.get("backup_enabled") else "0")
    db.set_setting("backup_interval_hours", str(max(1, min(168, int(payload.get("backup_interval_hours") or 24)))))
    db.set_setting("backup_retention_count", str(max(1, min(100, int(payload.get("backup_retention_count") or 7)))))
    db.set_setting("s3_enabled", "1" if payload.get("s3_enabled") else "0")
    ep = str(payload.get("s3_endpoint", "")).strip()
    if ep:
        parsed = urllib.parse.urlparse(ep)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            raise ValueError("Некорректный S3 endpoint")
        if parsed.scheme == "http" and (parsed.hostname or "") not in ("127.0.0.1", "localhost"):
            raise ValueError("HTTP для S3 разрешён только на localhost")
    db.set_setting("s3_endpoint", ep)
    db.set_setting("s3_region", str(payload.get("s3_region", "us-east-1")).strip()[:40] or "us-east-1")
    db.set_setting("s3_bucket", str(payload.get("s3_bucket", "")).strip()[:80])
    db.set_setting("s3_prefix", str(payload.get("s3_prefix", "botdactyl/")).strip()[:80] or "botdactyl/")
    db.set_setting("s3_access_key", str(payload.get("s3_access_key", "")).strip()[:120])
    if "s3_secret_key" in payload and not payload.get("keep_s3_secret"):
        sk = str(payload.get("s3_secret_key", "")).strip()
        db.set_setting("s3_secret_key_enc", db.secret_box.encrypt(sk) if sk else "")
    return get_backup_settings(db, masked=True)


def create_backup(db: Any, data_dir: Path, kind: str = "manual", upload_s3: bool = True) -> dict[str, Any]:
    bdir = data_dir / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(bdir), 0o700)
    except OSError:
        pass
    bid = secrets.token_hex(6)
    ts = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(ts))
    archive_path = bdir / f"botdactyl-{stamp}-{bid}.tar.gz"

    with tempfile.TemporaryDirectory(dir=str(bdir)) as tmp:
        snap_db = Path(tmp) / "panel.db"
        src_conn = sqlite3.connect(str(data_dir / "panel.db"), timeout=30.0)
        dst_conn = sqlite3.connect(str(snap_db), timeout=30.0)
        try:
            with dst_conn:
                src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        with tarfile.open(str(archive_path), "w:gz") as tf:
            tf.add(str(snap_db), arcname="panel.db")
            srv_root = data_dir / "servers"
            if srv_root.is_dir():
                for root, dirs, files in os.walk(srv_root):
                    dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
                    for fname in files:
                        fpath = Path(root) / fname
                        if fpath.is_symlink():
                            continue
                        rel = str(fpath.relative_to(data_dir)).replace(os.sep, "/")
                        tf.add(str(fpath), arcname=rel)

    try:
        os.chmod(str(archive_path), 0o600)
    except OSError:
        pass
    size = archive_path.stat().st_size
    s3_key = ""
    status = "ok"
    error = ""

    cfg = get_backup_settings(db, masked=False)
    if upload_s3 and cfg["s3_enabled"]:
        prefix = cfg["s3_prefix"].strip("/")
        key = f"{prefix}/{archive_path.name}" if prefix else archive_path.name
        ok, msg = upload_to_s3(cfg, archive_path, key)
        if ok:
            s3_key = key
        else:
            status = "local_only"
            error = msg

    rec = db.record_backup(bid, ts, kind, str(archive_path), size, s3_key, status, error)
    prune_backups(db, data_dir, cfg["backup_retention_count"])
    return rec


def prune_backups(db: Any, data_dir: Path, retention_count: int) -> int:
    keep = max(1, int(retention_count))
    items = db.list_backups()
    broot = (data_dir / "backups").resolve()
    removed = 0
    for item in items[keep:]:
        p = Path(item["path"]).resolve()
        if broot in p.parents and p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
        db.delete_backup_row(item["id"])
        removed += 1
    return removed


def safe_extract_backup(archive_path: Path, target_dir: Path) -> None:
    root = target_dir.resolve()
    with tarfile.open(str(archive_path), "r:gz") as tf:
        for member in tf.getmembers():
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise ValueError(f"Недопустимый тип записи в архиве: {member.name}")
            clean = member.name.replace("\\", "/").lstrip("/")
            parts = [p for p in clean.split("/") if p]
            if not parts or any(p in (".", "..") for p in parts):
                raise ValueError(f"Небезопасный путь в архиве: {member.name}")
            if parts[0] != "panel.db" and parts[0] != "servers":
                raise ValueError(f"Неожиданный файл в архиве: {member.name}")
            dst = root.joinpath(*parts).resolve()
            if dst != root and root not in dst.parents:
                raise ValueError("Обнаружен выход за пределы каталога")
            if member.isdir():
                dst.mkdir(parents=True, exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    with src, open(dst, "wb") as out:
                        shutil.copyfileobj(src, out)


def restore_backup(db: Any, data_dir: Path, backup_id: str) -> dict[str, Any]:
    item = db.get_backup(backup_id)
    if not item:
        raise KeyError("Резервная копия не найдена")
    broot = (data_dir / "backups").resolve()
    arch = Path(item["path"]).resolve()
    if broot not in arch.parents or not arch.is_file():
        raise FileNotFoundError("Файл резервной копии отсутствует на диске")

    # Safety snapshot before restore
    create_backup(db, data_dir, kind="pre-restore", upload_s3=False)

    with tempfile.TemporaryDirectory(dir=str(broot)) as tmp:
        stage = Path(tmp)
        safe_extract_backup(arch, stage)
        staged_db = stage / "panel.db"
        if not staged_db.is_file():
            raise ValueError("Архив не содержит panel.db")
        # Restore SQLite using backup API safely
        src_conn = sqlite3.connect(str(staged_db), timeout=30.0)
        dst_conn = sqlite3.connect(str(data_dir / "panel.db"), timeout=30.0)
        try:
            with dst_conn:
                src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        staged_srv = stage / "servers"
        if staged_srv.is_dir():
            srv_dst = (data_dir / "servers").resolve()
            srv_dst.mkdir(parents=True, exist_ok=True)
            # Overlay files cleanly without wiping existing bot venv/ directories or Linux ownership
            for root, dirs, files in os.walk(staged_srv):
                rel_root = Path(root).relative_to(staged_srv)
                dst_root = (srv_dst / rel_root).resolve()
                if dst_root != srv_dst and srv_dst not in dst_root.parents:
                    raise ValueError("Обнаружен выход за пределы каталога servers")
                dst_root.mkdir(parents=True, exist_ok=True)
                for fname in files:
                    src_f = Path(root) / fname
                    dst_f = dst_root / fname
                    shutil.copy2(str(src_f), str(dst_f))
            try:
                os.chmod(str(srv_dst), 0o711)
            except OSError:
                pass
    return {"ok": True, "restored_from": backup_id, "message": "Восстановление выполнено. Рекомендуется перезапустить панель."}


class BackupScheduler:
    def __init__(self, db: Any, data_dir: Path, tick_sec: float = 300.0) -> None:
        self.db = db
        self.data_dir = data_dir
        self.tick_sec = tick_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="bd-backups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_sec):
            try:
                cfg = get_backup_settings(self.db, masked=True)
                if not cfg["backup_enabled"]:
                    continue
                items = self.db.list_backups()
                last_ts = float(items[0]["ts"]) if items else 0.0
                if (time.time() - last_ts) >= cfg["backup_interval_hours"] * 3600:
                    create_backup(self.db, self.data_dir, kind="scheduled", upload_s3=True)
            except Exception:
                continue
