#!/usr/bin/env python3
"""Server-side GitHub release checker with SemVer comparison and ETag caching."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

CONFIG_ENV_PATH = Path(os.environ.get("BOTDACTYL_CONFIG_ENV", "/etc/botdactyl/config.env"))
REQUEST_TIMEOUT = 10.0
SEMVER_RE = re.compile(
    r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def parse_semver(raw: str) -> tuple[int, int, int, int, tuple[Any, ...]] | None:
    """Return comparable tuple per SemVer 2.0 (pre-release sorts before final)."""
    m = SEMVER_RE.match((raw or "").strip())
    if not m:
        return None
    major, minor, patch = int(m.group("major")), int(m.group("minor")), int(m.group("patch"))
    pre = m.group("pre")
    if not pre:
        return (major, minor, patch, 1, ())
    parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split("."))
    return (major, minor, patch, 0, parts)


def is_newer_version(latest: str, current: str) -> bool:
    lv = parse_semver(latest)
    cv = parse_semver(current)
    if lv is None:
        return False
    if cv is None:
        return True
    return lv > cv


def read_current_version(base_dir: Path) -> str:
    for cand in (base_dir / "VERSION", base_dir.parent / "VERSION"):
        if cand.is_file():
            val = cand.read_text(encoding="utf-8", errors="replace").strip()
            if val:
                return val.lstrip("v")
    return "0.0.0"


def read_config_env(path: Path = CONFIG_ENV_PATH) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def get_configured_repo() -> str:
    env_repo = os.environ.get("BOTDACTYL_REPO", "").strip()
    if env_repo and REPO_RE.match(env_repo):
        return env_repo
    cfg = read_config_env()
    repo = cfg.get("REPO", "").strip()
    if repo and REPO_RE.match(repo):
        return repo
    return "incomingroot/botdactyl"


def check_github_release(
    current_version: str,
    repo: str,
    cached_etag: str = "",
    cached_payload: dict[str, Any] | None = None,
    opener: Any = None,
) -> dict[str, Any]:
    """Query GitHub releases/latest on the server with ETag support and clear state taxonomy.

    Possible status values:
      - update_available
      - up_to_date
      - no_releases
      - rate_limited
      - error
    """
    now = time.time()
    if not REPO_RE.match(repo):
        return {
            "status": "error",
            "current_version": current_version,
            "repo": repo,
            "checked_at": now,
            "message": "Некорректное имя репозитория в конфигурации.",
            "etag": cached_etag,
        }

    url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"BotDactyl/{current_version}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if cached_etag:
        headers["If-None-Match"] = cached_etag

    req = urllib.request.Request(url, headers=headers, method="GET")
    open_fn = opener or urllib.request.urlopen

    try:
        with open_fn(req, timeout=REQUEST_TIMEOUT) as resp:
            raw_etag = resp.headers.get("ETag") or cached_etag
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        if err.code == 304 and cached_payload:
            refreshed = dict(cached_payload)
            refreshed["checked_at"] = now
            refreshed["cached"] = True
            refreshed["etag"] = (err.headers.get("ETag") if err.headers else None) or cached_etag
            # Re-evaluate against current_version in case panel was upgraded
            latest = refreshed.get("latest_version", "")
            if latest:
                if is_newer_version(latest, current_version):
                    refreshed["status"] = "update_available"
                    refreshed["message"] = f"Доступна новая версия v{latest}"
                else:
                    refreshed["status"] = "up_to_date"
                    refreshed["message"] = "Установлена последняя версия"
            refreshed["current_version"] = current_version
            return refreshed
        if err.code == 404:
            return {
                "status": "no_releases",
                "current_version": current_version,
                "repo": repo,
                "checked_at": now,
                "message": "Опубликованных релизов нет",
                "etag": err.headers.get("ETag", "") if err.headers else "",
            }
        remaining = err.headers.get("X-RateLimit-Remaining", "") if err.headers else ""
        reset_raw = err.headers.get("X-RateLimit-Reset", "") if err.headers else ""
        if err.code == 429 or (err.code == 403 and remaining == "0"):
            wait_hint = ""
            if reset_raw.isdigit():
                mins = max(1, int((int(reset_raw) - now) / 60))
                wait_hint = f" Повторите через ~{mins} мин."
            return {
                "status": "rate_limited",
                "current_version": current_version,
                "repo": repo,
                "checked_at": now,
                "message": f"Превышен лимит запросов GitHub API.{wait_hint}",
                "etag": cached_etag,
            }
        return {
            "status": "error",
            "current_version": current_version,
            "repo": repo,
            "checked_at": now,
            "message": f"GitHub API вернул HTTP {err.code}.",
            "etag": cached_etag,
        }
    except (urllib.error.URLError, TimeoutError, OSError):
        return {
            "status": "error",
            "current_version": current_version,
            "repo": repo,
            "checked_at": now,
            "message": "Не удалось связаться с GitHub (нет сети или таймаут).",
            "etag": cached_etag,
        }
    except (json.JSONDecodeError, ValueError):
        return {
            "status": "error",
            "current_version": current_version,
            "repo": repo,
            "checked_at": now,
            "message": "Некорректный ответ от GitHub API.",
            "etag": cached_etag,
        }

    tag = str(body.get("tag_name", "")).strip()
    latest = tag.lstrip("v")
    if not parse_semver(tag):
        return {
            "status": "error",
            "current_version": current_version,
            "repo": repo,
            "checked_at": now,
            "message": f"Последний тег релиза ({tag or 'пустой'}) не соответствует SemVer.",
            "etag": raw_etag,
        }

    notes = str(body.get("body") or "").strip()[:8000]
    published_at = str(body.get("published_at") or "")
    html_url = str(body.get("html_url") or "")
    has_update = is_newer_version(latest, current_version)
    return {
        "status": "update_available" if has_update else "up_to_date",
        "current_version": current_version,
        "latest_version": latest,
        "tag_name": tag,
        "release_name": str(body.get("name") or tag),
        "notes": notes,
        "published_at": published_at,
        "html_url": html_url,
        "repo": repo,
        "checked_at": now,
        "cached": False,
        "etag": raw_etag,
        "message": f"Доступна новая версия v{latest}" if has_update else "Установлена последняя версия",
    }


def trigger_update_request(data_dir: Path, username: str) -> dict[str, Any]:
    """Create a minimal trigger file watched by botdactyl-updater.path.

    Security: never includes URLs, paths, or filenames from the panel.
    """
    upd_dir = data_dir / "updater"
    upd_dir.mkdir(parents=True, exist_ok=True)
    req_file = upd_dir / "request.json"
    tmp_file = upd_dir / "request.json.tmp"
    payload = {"requested_at": time.time(), "requested_by": str(username)[:48]}
    tmp_file.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(str(tmp_file), str(req_file))
    return {"state": "running", "message": "Запрос на обновление отправлен системной службе."}


def read_update_status(data_dir: Path) -> dict[str, Any]:
    upd_dir = data_dir / "updater"
    status_file = upd_dir / "status.json"
    if status_file.is_file():
        try:
            data = json.loads(status_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, OSError):
            pass
    if (upd_dir / "request.json").is_file():
        return {"state": "running", "message": "Ожидаю запуск службы обновления…", "log": []}
    return {"state": "idle", "message": "", "log": []}
