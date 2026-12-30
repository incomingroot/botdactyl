#!/usr/bin/env python3
"""Telegram & Discord notifications with cooldown deduplication and encrypted secrets."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DISCORD_ALLOWED_HOSTS = {"discord.com", "discordapp.com", "canary.discord.com", "ptb.discord.com"}
DEFAULT_COOLDOWN_SEC = 1800.0


def validate_discord_webhook(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        return ""
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in DISCORD_ALLOWED_HOSTS:
        raise ValueError("Разрешены только HTTPS webhook URL discord.com")
    if not parsed.path.startswith("/api/webhooks/"):
        raise ValueError("Некорректный путь Discord webhook")
    return clean


def send_telegram(bot_token: str, chat_id: str, text: str, timeout: int = 10) -> tuple[bool, str]:
    tok = (bot_token or "").strip()
    cid = (chat_id or "").strip()
    if not tok or not cid:
        return False, "Не указаны токен бота или chat_id"
    url = f"https://api.telegram.org/bot{urllib.parse.quote(tok, safe=':')}/sendMessage"
    payload = json.dumps({"chat_id": cid, "text": text[:3800], "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            raw = err.read(300).decode("utf-8", errors="replace").strip()
            if raw:
                try:
                    parsed = json.loads(raw)
                    desc = str(parsed.get("description") or "").strip()
                    detail = f" ({(desc or raw)[:140]})"
                except ValueError:
                    detail = f" ({raw[:120]})"
        except Exception:
            pass
        return False, f"Telegram HTTP {err.code}{detail}"
    except Exception as err:
        return False, f"Telegram error: {err}"


def send_discord(webhook_url: str, text: str, timeout: int = 10) -> tuple[bool, str]:
    try:
        clean = validate_discord_webhook(webhook_url)
    except ValueError as err:
        return False, str(err)
    if not clean:
        return False, "Не указан Discord webhook URL"
    payload = json.dumps({"content": text[:1900], "allowed_mentions": {"parse": []}}).encode("utf-8")
    req = urllib.request.Request(
        clean,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; BotDactyl/1.0; +https://github.com/incomingroot/botdactyl)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            raw = err.read(300).decode("utf-8", errors="replace").strip()
            if raw:
                detail = f" ({raw[:120]})"
        except Exception:
            pass
        return False, f"Discord HTTP {err.code}{detail}"
    except Exception as err:
        return False, f"Discord error: {err}"


class NotificationManager:
    def __init__(self, db: Any, cooldown_sec: float = DEFAULT_COOLDOWN_SEC) -> None:
        self.db = db
        self.cooldown_sec = cooldown_sec
        self._lock = threading.Lock()
        self._last_sent: dict[str, float] = {}

    def get_config(self, masked: bool = True) -> dict[str, Any]:
        keys = [
            "tg_enabled", "tg_bot_token_enc", "tg_chat_id",
            "discord_enabled", "discord_webhook_enc",
            "notify_on_crash", "notify_on_low_disk", "notify_on_update",
            "low_disk_threshold_pct",
        ]
        raw = self.db.get_settings(keys)
        tg_tok = self.db.secret_box.decrypt(raw.get("tg_bot_token_enc", "")) if raw.get("tg_bot_token_enc") else ""
        dc_url = self.db.secret_box.decrypt(raw.get("discord_webhook_enc", "")) if raw.get("discord_webhook_enc") else ""
        return {
            "tg_enabled": raw.get("tg_enabled") == "1",
            "tg_has_token": bool(tg_tok),
            "tg_bot_token": "" if masked else tg_tok,
            "tg_chat_id": raw.get("tg_chat_id", ""),
            "discord_enabled": raw.get("discord_enabled") == "1",
            "discord_has_webhook": bool(dc_url),
            "discord_webhook": "" if masked else dc_url,
            "notify_on_crash": raw.get("notify_on_crash", "1") == "1",
            "notify_on_low_disk": raw.get("notify_on_low_disk", "1") == "1",
            "notify_on_update": raw.get("notify_on_update", "1") == "1",
            "low_disk_threshold_pct": int(raw.get("low_disk_threshold_pct") or 90),
        }

    def save_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.db.set_setting("tg_enabled", "1" if payload.get("tg_enabled") else "0")
        self.db.set_setting("tg_chat_id", str(payload.get("tg_chat_id", "")).strip()[:64])
        if "tg_bot_token" in payload and not payload.get("keep_tg_token"):
            tok = str(payload.get("tg_bot_token", "")).strip()
            self.db.set_setting("tg_bot_token_enc", self.db.secret_box.encrypt(tok) if tok else "")

        self.db.set_setting("discord_enabled", "1" if payload.get("discord_enabled") else "0")
        if "discord_webhook" in payload and not payload.get("keep_discord_webhook"):
            wh = str(payload.get("discord_webhook", "")).strip()
            if wh:
                validate_discord_webhook(wh)
            self.db.set_setting("discord_webhook_enc", self.db.secret_box.encrypt(wh) if wh else "")

        self.db.set_setting("notify_on_crash", "1" if payload.get("notify_on_crash", True) else "0")
        self.db.set_setting("notify_on_low_disk", "1" if payload.get("notify_on_low_disk", True) else "0")
        self.db.set_setting("notify_on_update", "1" if payload.get("notify_on_update", True) else "0")
        thr = max(50, min(99, int(payload.get("low_disk_threshold_pct") or 90)))
        self.db.set_setting("low_disk_threshold_pct", str(thr))
        return self.get_config(masked=True)

    def dispatch_now(self, text: str) -> dict[str, dict[str, Any]]:
        cfg = self.get_config(masked=False)
        results: dict[str, dict[str, Any]] = {}
        if cfg["tg_enabled"]:
            if cfg["tg_bot_token"] and cfg["tg_chat_id"]:
                ok, msg = send_telegram(cfg["tg_bot_token"], cfg["tg_chat_id"], text)
                results["telegram"] = {"ok": ok, "message": msg}
            else:
                results["telegram"] = {"ok": False, "message": "Не указан токен или Chat ID"}
        if cfg["discord_enabled"]:
            if cfg["discord_webhook"]:
                ok, msg = send_discord(cfg["discord_webhook"], text)
                results["discord"] = {"ok": ok, "message": msg}
            else:
                results["discord"] = {"ok": False, "message": "Не указан Discord webhook URL"}
        return results

    def test_dispatch(self, text: str, overrides: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        ov = overrides or {}
        cfg = self.get_config(masked=False)
        tg_on = bool(ov["tg_enabled"]) if "tg_enabled" in ov else cfg["tg_enabled"]
        tg_tok = str(ov.get("tg_bot_token") or "").strip() or cfg["tg_bot_token"]
        tg_cid = str(ov["tg_chat_id"]).strip() if "tg_chat_id" in ov else cfg["tg_chat_id"]
        dc_on = bool(ov["discord_enabled"]) if "discord_enabled" in ov else cfg["discord_enabled"]
        dc_wh = str(ov.get("discord_webhook") or "").strip() or cfg["discord_webhook"]
        results: dict[str, dict[str, Any]] = {}
        if tg_on:
            ok, msg = send_telegram(tg_tok, tg_cid, text)
            results["telegram"] = {"ok": ok, "message": msg}
        if dc_on:
            ok, msg = send_discord(dc_wh, text)
            results["discord"] = {"ok": ok, "message": msg}
        if not results:
            results["info"] = {"ok": False, "message": "Включите хотя бы один канал (Telegram или Discord)"}
        return results

    def notify(self, event_type: str, dedup_key: str, text: str, async_send: bool = True) -> bool:
        cfg = self.get_config(masked=False)
        if event_type == "crash" and not cfg["notify_on_crash"]:
            return False
        if event_type == "low_disk" and not cfg["notify_on_low_disk"]:
            return False
        if event_type == "update" and not cfg["notify_on_update"]:
            return False
        if not (cfg["tg_enabled"] or cfg["discord_enabled"]):
            return False
        now = time.monotonic()
        with self._lock:
            last = self._last_sent.get(dedup_key, -self.cooldown_sec - 1.0)
            if (now - last) < self.cooldown_sec:
                return False
            self._last_sent[dedup_key] = now
        if async_send:
            threading.Thread(target=self.dispatch_now, args=(text,), daemon=True).start()
        else:
            self.dispatch_now(text)
        return True
