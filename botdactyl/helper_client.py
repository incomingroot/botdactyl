#!/usr/bin/env python3
"""Unix socket RPC client for the privileged botdactyl-helper daemon."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any

HELPER_SOCKET = Path(os.environ.get("BOTDACTYL_HELPER_SOCKET", "/run/botdactyl/helper.sock"))


class HelperUnavailable(RuntimeError):
    pass


def helper_available() -> bool:
    return HELPER_SOCKET.exists()


def helper_call(op: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    if not HELPER_SOCKET.exists():
        raise HelperUnavailable("Privileged helper socket is not available")
    if not hasattr(socket, "AF_UNIX"):
        raise HelperUnavailable("AF_UNIX not supported on this platform")
    payload = json.dumps({"op": op, "params": params or {}}, separators=(",", ":")).encode("utf-8") + b"\n"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(HELPER_SOCKET))
        sock.sendall(payload)
        chunks: list[bytes] = []
        while True:
            buf = sock.recv(65536)
            if not buf:
                break
            chunks.append(buf)
            if b"\n" in buf:
                break
        raw = b"".join(chunks).split(b"\n", 1)[0]
        if not raw:
            raise RuntimeError("Empty response from botdactyl-helper")
        resp = json.loads(raw.decode("utf-8", errors="replace"))
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error", "Helper operation failed")))
        return resp
    finally:
        sock.close()
