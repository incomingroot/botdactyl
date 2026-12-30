#!/usr/bin/env python3
"""VPS File Manager facade delegating to botdactyl-helper (or direct in-process fallback)."""

from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any

from helper_client import HelperUnavailable, helper_available, helper_call

MAX_VPS_UPLOAD_BYTES = 12 * 1024 * 1024
_HELPER_SCRIPT = Path(__file__).resolve().parent / "root" / "botdactyl-helper"
_LOCAL_MOD: Any = None


def _get_local_helper() -> Any:
    global _LOCAL_MOD
    if _LOCAL_MOD is None:
        loader = importlib.machinery.SourceFileLoader("bd_helper_direct", str(_HELPER_SCRIPT))
        spec = importlib.util.spec_from_loader("bd_helper_direct", loader)
        if spec is None or spec.loader is None:
            raise RuntimeError("Не удалось загрузить модуль файлового менеджера VPS")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LOCAL_MOD = mod
    return _LOCAL_MOD


def _call(op: str, params: dict[str, Any], timeout: float = 30.0) -> tuple[dict[str, Any], str]:
    if helper_available():
        try:
            res = helper_call(op, params, timeout=timeout)
            return res, "helper"
        except HelperUnavailable:
            pass
        except RuntimeError as err:
            msg = str(err)
            if "Unsupported operation: vps_fs_" in msg:
                raise RuntimeError(
                    "Служба botdactyl-helper ещё не обновлена. Выполните на VPS: "
                    "sudo systemctl restart botdactyl-helper"
                )
            raise
    mod = _get_local_helper()
    res = mod.dispatch(op, params)
    return res, "direct"


def list_dir(raw_dir: str = "/", show_hidden: bool = True) -> dict[str, Any]:
    res, mode = _call("vps_fs_list", {"dir": raw_dir or "/", "show_hidden": bool(show_hidden)})
    res.pop("ok", None)
    res["mode"] = mode
    return res


def read_file(raw_path: str) -> dict[str, Any]:
    res, mode = _call("vps_fs_read", {"path": raw_path})
    res.pop("ok", None)
    res["mode"] = mode
    return res


def write_file(raw_path: str, content: str) -> dict[str, Any]:
    res, mode = _call("vps_fs_write", {"path": raw_path, "content": content})
    res.pop("ok", None)
    res["mode"] = mode
    return res


def mkdir(raw_path: str) -> dict[str, Any]:
    res, mode = _call("vps_fs_mkdir", {"path": raw_path})
    res.pop("ok", None)
    res["mode"] = mode
    return res


def rename_entry(old_path: str, new_path: str) -> dict[str, Any]:
    res, mode = _call("vps_fs_rename", {"old_path": old_path, "new_path": new_path})
    res.pop("ok", None)
    res["mode"] = mode
    return res


def delete_entry(raw_path: str) -> dict[str, Any]:
    res, mode = _call("vps_fs_delete", {"path": raw_path})
    res.pop("ok", None)
    res["mode"] = mode
    return res


def chmod_entry(raw_path: str, mode_str: str) -> dict[str, Any]:
    res, mode = _call("vps_fs_chmod", {"path": raw_path, "mode": mode_str})
    res.pop("ok", None)
    res["mode_backend"] = mode
    return res


def upload_raw(raw_path: str, raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_VPS_UPLOAD_BYTES:
        raise ValueError("Файл превышает лимит загрузки (12 МБ)")
    b64 = base64.b64encode(raw).decode("ascii")
    res, mode = _call("vps_fs_upload", {"path": raw_path, "data_b64": b64}, timeout=60.0)
    res.pop("ok", None)
    res["mode"] = mode
    return res


def download_file(raw_path: str) -> tuple[str, bytes]:
    res, _ = _call("vps_fs_download", {"path": raw_path}, timeout=60.0)
    data = base64.b64decode(str(res.get("data_b64", "")).encode("ascii"))
    return str(res.get("name") or Path(raw_path).name or "file"), data
