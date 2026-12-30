#!/usr/bin/env python3
"""Security primitives: RFC 6238 TOTP 2FA, backup codes, secret encryption at rest, webhook HMAC."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
import urllib.parse
from pathlib import Path

try:
    from cryptography.fernet import Fernet, InvalidToken  # type: ignore[import-untyped]
    HAS_FERNET = True
except ImportError:
    Fernet = None  # type: ignore[assignment]
    InvalidToken = Exception  # type: ignore[assignment]
    HAS_FERNET = False


# --- TOTP (RFC 6238, SHA-1, 6 digits, 30s period) ---

def generate_totp_secret(num_bytes: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def _b32_decode(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    pad = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + pad, casefold=True)


def compute_totp(secret: str, for_time: float | None = None, period: int = 30, digits: int = 6) -> str:
    t = time.time() if for_time is None else for_time
    counter = int(t // period)
    key = _b32_decode(secret)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


def verify_totp(secret: str, code: str, for_time: float | None = None, window: int = 1, period: int = 30) -> bool:
    clean = (code or "").strip().replace(" ", "")
    if not clean.isdigit() or len(clean) != 6:
        return False
    base_t = time.time() if for_time is None else for_time
    for drift in range(-window, window + 1):
        expected = compute_totp(secret, for_time=base_t + drift * period, period=period)
        if hmac.compare_digest(clean, expected):
            return True
    return False


def build_otpauth_uri(secret: str, username: str, issuer: str = "BotDactyl") -> str:
    label = urllib.parse.quote(f"{issuer}:{username}")
    params = urllib.parse.urlencode({"secret": secret, "issuer": issuer, "algorithm": "SHA1", "digits": "6", "period": "30"})
    return f"otpauth://totp/{label}?{params}"


# --- Backup recovery codes (hashed with SHA-256) ---

def generate_backup_codes(count: int = 8) -> tuple[list[str], list[str]]:
    plain: list[str] = []
    hashed: list[str] = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        formatted = f"{raw[:4]}-{raw[4:]}"
        plain.append(formatted)
        hashed.append(hash_backup_code(formatted))
    return plain, hashed


def hash_backup_code(code: str) -> str:
    norm = (code or "").strip().upper().replace("-", "").replace(" ", "")
    return hashlib.sha256(f"bd-backup:{norm}".encode("utf-8")).hexdigest()


def consume_backup_code(code: str, stored_hashes: list[str]) -> tuple[bool, list[str]]:
    target = hash_backup_code(code)
    for idx, h in enumerate(stored_hashes):
        if hmac.compare_digest(target, h):
            return True, stored_hashes[:idx] + stored_hashes[idx + 1 :]
    return False, stored_hashes


# --- Secrets encryption at rest ---

class SecretBox:
    """Encrypts sensitive values (.env secrets, TOTP secret, webhook tokens) at rest using Fernet."""

    PREFIX = "enc:v1:"

    def __init__(self, key_path: Path) -> None:
        self.key_path = key_path
        self._fernet = None
        if HAS_FERNET:
            key = self._load_or_create_key()
            self._fernet = Fernet(key)

    def _load_or_create_key(self) -> bytes:
        if self.key_path.is_file():
            raw = self.key_path.read_bytes().strip()
            if raw:
                return raw
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        self.key_path.write_bytes(key)
        try:
            os.chmod(str(self.key_path), 0o600)
        except OSError:
            pass
        return key

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        if plaintext.startswith(self.PREFIX):
            return plaintext
        if self._fernet is None:
            return plaintext
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return f"{self.PREFIX}{token}"

    def decrypt(self, stored: str) -> str:
        if not stored:
            return ""
        if not stored.startswith(self.PREFIX):
            return stored
        if self._fernet is None:
            return ""
        try:
            return self._fernet.decrypt(stored[len(self.PREFIX) :].encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return ""


# --- GitHub Webhook HMAC-SHA256 verification ---

def verify_github_signature(secret: str, payload: bytes, signature_header: str) -> bool:
    if not secret or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


# --- Safe client IP extraction behind local reverse proxy ---

def extract_client_ip(remote_addr: str, x_forwarded_for: str) -> str:
    """Only trust X-Forwarded-For when connected from loopback Caddy; use rightmost entry."""
    if remote_addr in ("127.0.0.1", "::1") and x_forwarded_for:
        parts = [p.strip() for p in x_forwarded_for.split(",") if p.strip()]
        if parts:
            return parts[-1][:64]
    return (remote_addr or "unknown")[:64]
