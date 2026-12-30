#!/usr/bin/env python3
"""BotDactyl — lightweight Pterodactyl-style VPS & Python Bot Panel (HTTP/SSE)."""

from __future__ import annotations

import collections
import hmac
import json
import os
import platform
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from backups import (
    BackupScheduler,
    create_backup,
    get_backup_settings,
    restore_backup,
    save_backup_settings,
)
from bot_templates import BOT_TEMPLATES
from instance_manager import InstanceManager, MAX_UPLOAD_BYTES, list_installed_pythons
from notifications import NotificationManager
from openapi import build_openapi_spec
from panel_db import DATA_DIR, PanelDB, RateLimiter, SESSION_TTL_SECONDS
from scheduler import TaskScheduler
from security import (
    build_otpauth_uri,
    extract_client_ip,
    generate_backup_codes,
    generate_totp_secret,
    verify_github_signature,
)
from updater import (
    check_github_release,
    get_configured_repo,
    is_newer_version,
    read_current_version,
    read_update_status,
    trigger_update_request,
)
import vps_fs

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
LISTEN_HOST = os.environ.get("BOTDACTYL_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("BOTDACTYL_PORT", "8080"))
PUBLIC_DOMAIN = os.environ.get("BOTDACTYL_DOMAIN", "localhost")
PUBLIC_IP_HINT = os.environ.get("BOTDACTYL_IP", "127.0.0.1")
SAMPLE_INTERVAL = 2.0
HISTORY_MAXLEN = 120
MAX_SSE_CLIENTS = 20
MAX_JSON_BYTES = 1024 * 1024
SESSION_COOKIE_NAME = "bd_session"
ALLOWED_ACCENTS = ("mono", "ice", "slate", "cobalt", "teal", "emerald", "olive", "amber", "terracotta", "burgundy")
ALLOWED_BG_MODES = ("calm", "normal", "vivid")
ALLOWED_DENSITIES = ("comfortable", "compact")

STATIC_FILES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/editor.js": ("editor.js", "application/javascript; charset=utf-8"),
    "/vps-files.js": ("vps-files.js", "application/javascript; charset=utf-8"),
    "/instances.js": ("instances.js", "application/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/fonts/botdactyl-sans-cyr.woff2": ("fonts/botdactyl-sans-cyr.woff2", "font/woff2"),
    "/fonts/botdactyl-sans-lat.woff2": ("fonts/botdactyl-sans-lat.woff2", "font/woff2"),
    "/fonts/botdactyl-mono-cyr.woff2": ("fonts/botdactyl-mono-cyr.woff2", "font/woff2"),
    "/fonts/botdactyl-mono-lat.woff2": ("fonts/botdactyl-mono-lat.woff2", "font/woff2"),
    "/fonts/botdactyl-small-cyr.woff2": ("fonts/botdactyl-small-cyr.woff2", "font/woff2"),
    "/fonts/botdactyl-small-lat.woff2": ("fonts/botdactyl-small-lat.woff2", "font/woff2"),
}

SERVICE_ALLOWLIST: list[tuple[str, str]] = [
    ("caddy", "Веб-сервер / HTTPS"),
    ("botdactyl", "Панель BotDactyl"),
    ("ssh", "SSH-доступ"),
    ("ufw", "Межсетевой экран"),
    ("systemd-resolved", "DNS-резолвер"),
    ("systemd-journald", "Журнал системы"),
    ("cron", "Планировщик"),
]

KNOWN_PORTS: dict[tuple[str, int], str] = {
    ("tcp", 22): "SSH",
    ("udp", 53): "DNS",
    ("tcp", 53): "DNS",
    ("tcp", 80): "HTTP (Caddy)",
    ("tcp", 443): "HTTPS (Caddy)",
    ("udp", 443): "HTTP/3 QUIC",
    ("tcp", 2019): "Caddy Admin",
    ("tcp", LISTEN_PORT): "BotDactyl API",
}

VIRTUAL_DISK_PREFIXES = ("loop", "ram", "sr", "fd", "dm-", "zram")
EXCLUDED_FSTYPES = {
    "tmpfs", "devtmpfs", "squashfs", "overlay", "proc", "sysfs", "cgroup2",
    "debugfs", "tracefs", "securityfs", "fusectl", "configfs", "pstore",
    "devpts", "mqueue", "hugetlbfs", "autofs", "efivarfs",
}
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


def parse_os_release() -> dict[str, str]:
    data: dict[str, str] = {}
    for line in read_text("/etc/os-release").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip().strip('"')
    return data


def detect_virtualization() -> str:
    try:
        return subprocess.check_output(["systemd-detect-virt"], stderr=subprocess.DEVNULL, text=True, timeout=2).strip() or "bare-metal"
    except Exception:
        return "unknown"


def parse_cpu_meta() -> dict[str, Any]:
    model, cache = "Unknown CPU", ""
    for line in read_text("/proc/cpuinfo").splitlines():
        if ":" not in line:
            continue
        k, v = [p.strip() for p in line.split(":", 1)]
        if k == "model name" and model == "Unknown CPU":
            model = v
        elif k == "cache size" and not cache:
            cache = v
    try:
        for line in subprocess.check_output(["lscpu"], stderr=subprocess.DEVNULL, text=True, timeout=2).splitlines():
            if line.startswith("L3 cache:"):
                cache = line.split(":", 1)[1].strip()
                break
    except Exception:
        pass
    return {"model": model, "cores": os.cpu_count() or 1, "cache": cache or "—"}


def detect_primary_iface() -> str:
    for line in read_text("/proc/net/route").splitlines()[1:]:
        p = line.split()
        if len(p) >= 3 and p[1] == "00000000":
            return p[0]
    nd = Path("/sys/class/net")
    if nd.is_dir():
        for e in sorted(nd.iterdir()):
            if e.name != "lo":
                return e.name
    return "lo"


def get_iface_ipv4(iface: str) -> str:
    try:
        out = subprocess.check_output(["ip", "-j", "-4", "addr", "show", "dev", iface], stderr=subprocess.DEVNULL, text=True, timeout=2)
        for item in json.loads(out):
            for addr in item.get("addr_info", []):
                if addr.get("family") == "inet" and addr.get("local"):
                    return str(addr["local"])
    except Exception:
        pass
    return PUBLIC_IP_HINT


def read_cpu_times() -> dict[str, int]:
    for line in read_text("/proc/stat").splitlines():
        if line.startswith("cpu "):
            p = [int(x) for x in line.split()[1:]]
            while len(p) < 8:
                p.append(0)
            return {"user": p[0], "nice": p[1], "system": p[2], "idle": p[3], "iowait": p[4], "irq": p[5], "softirq": p[6], "steal": p[7], "total": sum(p[:8])}
    return {k: 0 for k in ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal", "total")}


def read_meminfo() -> dict[str, Any]:
    raw: dict[str, int] = {}
    for line in read_text("/proc/meminfo").splitlines():
        if ":" in line:
            k, rest = line.split(":", 1)
            vp = rest.strip().split()
            if vp:
                try:
                    raw[k.strip()] = int(vp[0]) * 1024
                except ValueError:
                    pass
    total = raw.get("MemTotal", 0)
    avail = raw.get("MemAvailable", raw.get("MemFree", 0))
    cached = max(0, raw.get("Cached", 0) + raw.get("SReclaimable", 0) - raw.get("Shmem", 0))
    used = max(0, total - avail)
    st = raw.get("SwapTotal", 0)
    su = max(0, st - raw.get("SwapFree", 0))
    return {
        "total": total, "used": used, "available": avail, "buffers": raw.get("Buffers", 0), "cached": cached,
        "percent": round((used / total) * 100.0, 1) if total > 0 else 0.0,
        "swap_total": st, "swap_used": su, "swap_percent": round((su / st) * 100.0, 1) if st > 0 else 0.0,
    }


def is_whole_disk(name: str) -> bool:
    if name.startswith(VIRTUAL_DISK_PREFIXES):
        return False
    if name.startswith("nvme"):
        return bool(re.fullmatch(r"nvme\d+n\d+", name))
    return not name[-1].isdigit()


def read_diskstats_totals() -> dict[str, int]:
    rs = ws = 0
    for line in read_text("/proc/diskstats").splitlines():
        p = line.split()
        if len(p) >= 14 and is_whole_disk(p[2]):
            rs += int(p[5]); ws += int(p[9])
    return {"read_bytes": rs * 512, "write_bytes": ws * 512}


def read_mounts() -> list[dict[str, Any]]:
    mounts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in read_text("/proc/mounts").splitlines():
        p = line.split()
        if len(p) < 3:
            continue
        dev, mnt, fstype = p[0], p[1], p[2]
        if fstype in EXCLUDED_FSTYPES or not dev.startswith("/dev/") or mnt.startswith(("/snap/", "/boot/efi")) or dev in seen:
            continue
        try:
            st = os.statvfs(mnt)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if total == 0:
            continue
        seen.add(dev)
        used = max(0, total - st.f_bfree * st.f_frsize)
        avail = st.f_bavail * st.f_frsize
        mounts.append({
            "device": dev, "mount": mnt, "fstype": fstype,
            "total": total, "used": used, "available": avail,
            "percent": round((used / (used + avail)) * 100.0, 1) if (used + avail) > 0 else 0.0,
            "inodes_total": st.f_files, "inodes_used": max(0, st.f_files - st.f_ffree),
        })
    mounts.sort(key=lambda m: (0 if m["mount"] == "/" else 1, m["mount"]))
    return mounts


def read_net_dev(iface: str) -> dict[str, int]:
    for line in read_text("/proc/net/dev").splitlines()[2:]:
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        if name.strip() == iface:
            p = [int(x) for x in rest.split()]
            if len(p) >= 16:
                return {"rx_bytes": p[0], "rx_packets": p[1], "rx_errors": p[2], "rx_dropped": p[3], "tx_bytes": p[8], "tx_packets": p[9], "tx_errors": p[10], "tx_dropped": p[11]}
    return {k: 0 for k in ("rx_bytes", "rx_packets", "rx_errors", "rx_dropped", "tx_bytes", "tx_packets", "tx_errors", "tx_dropped")}


def read_ports() -> list[dict[str, Any]]:
    tables = [("tcp", "/proc/net/tcp", False, "0A"), ("tcp", "/proc/net/tcp6", True, "0A"), ("udp", "/proc/net/udp", False, "07"), ("udp", "/proc/net/udp6", True, "07")]
    seen: set[tuple[str, int, str]] = set()
    out: list[dict[str, Any]] = []
    for proto, path, is_v6, target in tables:
        for line in read_text(path).splitlines()[1:]:
            p = line.split()
            if len(p) < 4 or p[3] != target or ":" not in p[1]:
                continue
            ip_hex, port_hex = p[1].split(":", 1)
            try:
                port = int(port_hex, 16)
                if not is_v6:
                    ip = ".".join(str(int(ip_hex[i : i + 2], 16)) for i in (6, 4, 2, 0))
                    is_local = ip.startswith("127.")
                else:
                    raw = bytes.fromhex(ip_hex)
                    ip = socket.inet_ntop(socket.AF_INET6, b"".join(raw[i : i + 4][::-1] for i in range(0, 16, 4)))
                    is_local = ip == "::1" or ip.startswith("::ffff:127.")
            except (ValueError, OSError):
                continue
            scope = "local" if is_local else "public"
            if (proto, port, scope) in seen:
                continue
            seen.add((proto, port, scope))
            out.append({"proto": proto.upper(), "port": port, "scope": scope, "address": ip, "service": KNOWN_PORTS.get((proto, port), "—")})
    out.sort(key=lambda x: (0 if x["scope"] == "public" else 1, x["port"], x["proto"]))
    return out


def read_services() -> tuple[list[dict[str, Any]], int]:
    units = [f"{n}.service" for n, _ in SERVICE_ALLOWLIST]
    roles = {f"{n}.service": r for n, r in SERVICE_ALLOWLIST}
    services: list[dict[str, Any]] = []
    now_m = time.monotonic()
    try:
        out = subprocess.check_output(["systemctl", "show", *units, "--property=Id,ActiveState,LoadState,MainPID,MemoryCurrent,ActiveEnterTimestampMonotonic"], stderr=subprocess.DEVNULL, text=True, timeout=4)
        for blk in [b.strip() for b in out.strip().split("\n\n") if b.strip()]:
            kv = dict(ln.split("=", 1) for ln in blk.splitlines() if "=" in ln)
            uid = kv.get("Id", "")
            mr, er = kv.get("MemoryCurrent", ""), kv.get("ActiveEnterTimestampMonotonic", "0")
            services.append({
                "name": uid[:-8] if uid.endswith(".service") else uid,
                "role": roles.get(uid, ""),
                "active_state": kv.get("ActiveState", "unknown"),
                "load_state": kv.get("LoadState", ""),
                "pid": int(kv["MainPID"]) if kv.get("MainPID", "0").isdigit() else 0,
                "memory_bytes": int(mr) if mr.isdigit() and int(mr) < (1 << 60) else None,
                "uptime_seconds": round(max(0.0, now_m - int(er) / 1_000_000.0), 0) if kv.get("ActiveState") == "active" and er.isdigit() and int(er) > 0 else None,
            })
    except Exception:
        services = [{"name": n, "role": r, "active_state": "unknown", "load_state": "", "pid": 0, "memory_bytes": None, "uptime_seconds": None} for n, r in SERVICE_ALLOWLIST]
    failed = 0
    try:
        failed = sum(1 for ln in subprocess.check_output(["systemctl", "list-units", "--state=failed", "--no-legend", "--plain"], stderr=subprocess.DEVNULL, text=True, timeout=3).splitlines() if ln.strip())
    except Exception:
        pass
    return services, failed


def read_procs(prev_ticks: dict[tuple[int, int], int], dt: float, total_mem: int) -> tuple[dict[tuple[int, int], int], list[dict[str, Any]], dict[str, int]]:
    nt: dict[tuple[int, int], int] = {}
    procs: list[dict[str, Any]] = []
    counts = {"total": 0, "running": 0, "zombie": 0}
    for e in Path("/proc").iterdir():
        if not e.name.isdigit():
            continue
        pid = int(e.name)
        s = read_text(f"/proc/{pid}/stat")
        lpar, rpar = s.find("("), s.rfind(")")
        if lpar == -1 or rpar <= lpar:
            continue
        rest = s[rpar + 2 :].split()
        if len(rest) < 22:
            continue
        try:
            ticks = int(rest[11]) + int(rest[12])
            key = (pid, int(rest[19]))
            rss = max(0, int(rest[21])) * PAGE_SIZE
        except ValueError:
            continue
        counts["total"] += 1
        if rest[0] == "R":
            counts["running"] += 1
        elif rest[0] == "Z":
            counts["zombie"] += 1
        nt[key] = ticks
        cpu = (max(0, ticks - prev_ticks[key]) / (CLK_TCK * dt)) * 100.0 if (dt > 0 and key in prev_ticks) else 0.0
        procs.append({"pid": pid, "name": s[lpar + 1 : rpar], "state": rest[0], "cpu_percent": round(cpu, 1), "mem_bytes": rss, "mem_percent": round((rss / total_mem) * 100.0, 1) if total_mem > 0 else 0.0})
    return nt, procs, counts


class MetricsCollector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ver = 0
        os_rel, cpu_m = parse_os_release(), parse_cpu_meta()
        self._iface = detect_primary_iface()
        self._static = {
            "hostname": socket.gethostname(), "domain": PUBLIC_DOMAIN,
            "os": os_rel.get("PRETTY_NAME", platform.platform()),
            "kernel": f"{platform.system()} {platform.release()}",
            "arch": platform.machine(), "virtualization": detect_virtualization(),
            "cpu_model": cpu_m["model"], "cpu_cores": cpu_m["cores"], "cpu_cache": cpu_m["cache"],
            "primary_iface": self._iface, "ipv4": get_iface_ipv4(self._iface),
            "sample_interval_sec": SAMPLE_INTERVAL,
        }
        self._prev_cpu = read_cpu_times()
        self._prev_disk = read_diskstats_totals()
        self._prev_net = read_net_dev(self._iface)
        self._prev_pticks, _, _ = read_procs({}, 0.0, 1)
        self._prev_m = time.monotonic()
        self._last_slow = 0.0
        self._mounts: list[dict[str, Any]] = []
        self._ports: list[dict[str, Any]] = []
        self._services: list[dict[str, Any]] = []
        self._failed = 0
        self._users = 0
        self._hist: collections.deque[dict[str, Any]] = collections.deque(maxlen=HISTORY_MAXLEN)
        self._latest: dict[str, Any] = {}
        self._last_persist_ts = 0.0
        time.sleep(0.5)
        self._collect()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="vps-metrics", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop.wait(SAMPLE_INTERVAL):
            try:
                self._collect()
            except Exception:
                continue

    def _collect(self) -> None:
        nm, nt = time.monotonic(), time.time()
        dt = max(0.1, nm - self._prev_m)
        cc = read_cpu_times()
        dtot = max(1, cc["total"] - self._prev_cpu["total"])
        du = max(0, (cc["user"] + cc["nice"]) - (self._prev_cpu["user"] + self._prev_cpu["nice"]))
        ds = max(0, (cc["system"] + cc["irq"] + cc["softirq"]) - (self._prev_cpu["system"] + self._prev_cpu["irq"] + self._prev_cpu["softirq"]))
        dio = max(0, cc["iowait"] - self._prev_cpu["iowait"])
        didle = max(0, cc["idle"] - self._prev_cpu["idle"])
        cpu_pct = round(max(0.0, min(100.0, ((dtot - didle - dio) / dtot) * 100.0)), 1)
        self._prev_cpu = cc
        try:
            l1, l5, l15 = os.getloadavg()
        except OSError:
            l1 = l5 = l15 = 0.0
        mem = read_meminfo()
        cd = read_diskstats_totals()
        dr = max(0.0, (cd["read_bytes"] - self._prev_disk["read_bytes"]) / dt)
        dw = max(0.0, (cd["write_bytes"] - self._prev_disk["write_bytes"]) / dt)
        self._prev_disk = cd
        cn = read_net_dev(self._iface)
        rx = max(0.0, (cn["rx_bytes"] - self._prev_net["rx_bytes"]) / dt)
        tx = max(0.0, (cn["tx_bytes"] - self._prev_net["tx_bytes"]) / dt)
        rxp = max(0.0, (cn["rx_packets"] - self._prev_net["rx_packets"]) / dt)
        txp = max(0.0, (cn["tx_packets"] - self._prev_net["tx_packets"]) / dt)
        self._prev_net = cn
        mtu_raw = read_text(f"/sys/class/net/{self._iface}/mtu", "0").strip()
        oper = read_text(f"/sys/class/net/{self._iface}/operstate", "unknown").strip() or "unknown"
        self._prev_pticks, procs, pcounts = read_procs(self._prev_pticks, dt, mem["total"])

        if nm - self._last_slow >= 6.0 or not self._mounts:
            self._mounts = read_mounts()
            self._ports = read_ports()
            self._services, self._failed = read_services()
            try:
                self._users = sum(1 for ln in subprocess.check_output(["who"], stderr=subprocess.DEVNULL, text=True, timeout=2).splitlines() if ln.strip())
            except Exception:
                self._users = 0
            self._last_slow = nm
        self._prev_m = nm

        up_txt = read_text("/proc/uptime").split()
        uptime_s = float(up_txt[0]) if up_txt else 0.0
        pm = self._mounts[0] if self._mounts else {"device": "/dev/vda2", "mount": "/", "fstype": "ext4", "total": 0, "used": 0, "available": 0, "percent": 0.0, "inodes_total": 0, "inodes_used": 0}
        hp = {"ts": round(nt, 1), "cpu": cpu_pct, "ram": mem["percent"], "rx_bps": round(rx, 1), "tx_bps": round(tx, 1), "disk_read_bps": round(dr, 1), "disk_write_bps": round(dw, 1)}
        snap = {
            "timestamp": round(nt, 3),
            "host": {**self._static, "uptime_seconds": round(uptime_s, 0), "users_online": self._users, "failed_units": self._failed},
            "cpu": {"percent": cpu_pct, "user": round(du / dtot * 100.0, 1), "system": round(ds / dtot * 100.0, 1), "iowait": round(dio / dtot * 100.0, 1), "load_avg": [round(l1, 2), round(l5, 2), round(l15, 2)]},
            "memory": mem,
            "disk": {"primary": pm, "mounts": self._mounts, "read_bps": round(dr, 1), "write_bps": round(dw, 1)},
            "network": {"iface": self._iface, "operstate": oper, "mtu": int(mtu_raw) if mtu_raw.isdigit() else 0, "rx_bps": round(rx, 1), "tx_bps": round(tx, 1), "rx_pps": round(rxp, 1), "tx_pps": round(txp, 1), "rx_bytes_total": cn["rx_bytes"], "tx_bytes_total": cn["tx_bytes"], "rx_errors": cn["rx_errors"], "tx_errors": cn["tx_errors"], "rx_dropped": cn["rx_dropped"], "tx_dropped": cn["tx_dropped"]},
            "services": self._services, "ports": self._ports,
            "processes": {"counts": pcounts, "top_cpu": sorted(procs, key=lambda p: (p["cpu_percent"], p["mem_bytes"]), reverse=True)[:12], "top_mem": sorted(procs, key=lambda p: (p["mem_bytes"], p["cpu_percent"]), reverse=True)[:12]},
        }
        with self._cond:
            self._hist.append(hp)
            self._latest = snap
            self._ver += 1
            self._cond.notify_all()
        if (nt - self._last_persist_ts) >= 60.0:
            self._last_persist_ts = nt
            try:
                panel_db.record_vps_metric(nt, cpu_pct, mem["percent"], pm["percent"], rx, tx, dr, dw)
            except Exception:
                pass
            try:
                cfg = notifier.get_config(masked=True)
                if pm["percent"] >= cfg["low_disk_threshold_pct"]:
                    notifier.notify(
                        "low_disk",
                        "low_disk:/",
                        f"⚠ BotDactyl ({PUBLIC_DOMAIN}): мало места на диске / — занято {pm['percent']:.1f}% (порог {cfg['low_disk_threshold_pct']}%).",
                    )
            except Exception:
                pass

    def get_full(self) -> tuple[int, dict[str, Any]]:
        with self._lock:
            return self._ver, {**self._latest, "history": list(self._hist)}

    def wait_next(self, last_ver: int, timeout: float = 15.0) -> tuple[int, dict[str, Any] | None]:
        with self._cond:
            if self._ver == last_ver and not self._stop.is_set():
                self._cond.wait(timeout=timeout)
            if self._stop.is_set() or self._ver == last_ver:
                return last_ver, None
            return self._ver, {**self._latest, "history_point": self._hist[-1] if self._hist else None}


collector: MetricsCollector
panel_db: PanelDB
mgr: InstanceManager
scheduler: TaskScheduler
notifier: NotificationManager
backup_sched: BackupScheduler
login_limiter = RateLimiter(max_attempts=8, window_sec=300.0)
sse_sem = threading.Semaphore(MAX_SSE_CLIENTS)


class Handler(BaseHTTPRequestHandler):
    # Clean per-request close behind Caddy (clients still get HTTP/2 & HTTP/3 from Caddy)
    protocol_version = "HTTP/1.0"
    timeout = 30

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _ip(self) -> str:
        remote = self.client_address[0] if self.client_address else ""
        return extract_client_ip(remote, self.headers.get("X-Forwarded-For", ""))

    def _cookie_tok(self) -> str:
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:
            return ""
        m = c.get(SESSION_COOKIE_NAME)
        return m.value if m else ""

    def _session(self) -> dict[str, Any] | None:
        return panel_db.get_session(self._cookie_tok())

    def _cookie_hdr(self, tok: str, clear: bool = False) -> str:
        if clear:
            return f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0"
        return f"{SESSION_COOKIE_NAME}={tok}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_TTL_SECONDS}"

    def _json(self, payload: Any, status: int = HTTPStatus.OK, extra: dict[str, str] | None = None, head: bool = False) -> None:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _bytes(self, data: bytes, ctype: str, filename: str | None = None, cache: str = "no-store", head: bool = False) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        if filename:
            safe_name = re.sub(r'["\r\n\\]+', "_", filename)
            self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def _read_body(self, limit: int = MAX_JSON_BYTES) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Некорректный Content-Length")
        if length < 0 or length > limit:
            raise ValueError("Размер запроса превышает лимит")
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BYTES)
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("Некорректный JSON")
        if not isinstance(obj, dict):
            raise ValueError("Ожидается JSON-объект")
        return obj

    def _auth(self, csrf: bool = False, allow_password_change_only: bool = False) -> dict[str, Any] | None:
        s = self._session()
        if not s:
            self._json({"error": "Требуется вход"}, HTTPStatus.UNAUTHORIZED)
            return None
        if csrf:
            sent = self.headers.get("X-CSRF-Token", "")
            if not sent or not hmac.compare_digest(sent, s["csrf_token"]):
                self._json({"error": "Недействительный CSRF-токен"}, HTTPStatus.FORBIDDEN)
                return None
        if s.get("must_change_password") and not allow_password_change_only:
            self._json({"error": "Требуется обязательная смена временного пароля", "must_change_password": True}, HTTPStatus.FORBIDDEN)
            return None
        return s

    def _require_admin(self, s: dict[str, Any]) -> bool:
        if (s.get("role") or "admin") != "admin":
            self._json({"error": "Требуются права администратора"}, HTTPStatus.FORBIDDEN)
            return False
        return True

    def _require_inst(self, s: dict[str, Any], inst_id: str, need_write: bool = False) -> dict[str, Any] | None:
        inst = panel_db.get_instance(inst_id)
        if not inst:
            self._json({"error": "Контейнер не найден"}, HTTPStatus.NOT_FOUND)
            return None
        if not panel_db.can_access_instance(s, inst):
            self._json({"error": "Нет доступа к этому контейнеру"}, HTTPStatus.FORBIDDEN)
            return None
        if need_write and (s.get("role") or "admin") == "viewer":
            self._json({"error": "Роль наблюдателя (viewer) не позволяет менять контейнеры"}, HTTPStatus.FORBIDDEN)
            return None
        return inst

    def _auth_v1(self, required_scope: str) -> dict[str, Any] | None:
        hdr = self.headers.get("Authorization", "")
        if not hdr.startswith("Bearer "):
            self._json({"error": "Missing Bearer token"}, HTTPStatus.UNAUTHORIZED)
            return None
        tok = panel_db.authenticate_api_token(hdr[7:].strip())
        if not tok:
            self._json({"error": "Invalid or expired API token"}, HTTPStatus.UNAUTHORIZED)
            return None
        if required_scope not in (tok.get("scopes") or []):
            self._json({"error": f"Token lacks scope: {required_scope}"}, HTTPStatus.FORBIDDEN)
            return None
        return tok

    @staticmethod
    def _parse_range_sec(raw: str) -> float:
        mapping = {"1h": 3600.0, "6h": 21600.0, "24h": 86400.0, "7d": 7 * 86400.0}
        return mapping.get((raw or "24h").strip().lower(), 86400.0)

    def _exec(self, fn: Any) -> None:
        try:
            res = fn()
            self._json(res if res is not None else {"ok": True})
        except KeyError as e:
            self._json({"error": str(e.args[0] if e.args else "Не найдено")}, HTTPStatus.NOT_FOUND)
        except FileNotFoundError as e:
            self._json({"error": str(e)}, HTTPStatus.NOT_FOUND)
        except PermissionError as e:
            self._json({"error": str(e)}, HTTPStatus.FORBIDDEN)
        except NotADirectoryError as e:
            self._json({"error": f"Это файл, а не каталог: {e}", "is_file": True}, HTTPStatus.BAD_REQUEST)
        except IsADirectoryError as e:
            self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        except ValueError as e:
            self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        except Exception as e:
            self._json({"error": f"Ошибка сервера: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _sse_metrics(self) -> None:
        if not sse_sem.acquire(blocking=False):
            self._json({"error": "Слишком много потоков"}, HTTPStatus.TOO_MANY_REQUESTS)
            return
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            lv, init = collector.get_full()
            self.wfile.write(f"event: init\ndata: {json.dumps(init, separators=(',', ':'), ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                nv, payload = collector.wait_next(lv, timeout=15.0)
                if payload is None:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    if collector._stop.is_set():
                        break
                    continue
                lv = nv
                self.wfile.write(f"event: update\ndata: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            sse_sem.release()

    def _sse_logs(self, iid: str) -> None:
        try:
            init = mgr.get_logs(iid, tail=250)
        except KeyError:
            self._json({"error": "Контейнер не найден"}, HTTPStatus.NOT_FOUND)
            return
        if not sse_sem.acquire(blocking=False):
            self._json({"error": "Слишком много потоков"}, HTTPStatus.TOO_MANY_REQUESTS)
            return
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            ls = init["seq"]
            self.wfile.write(f"event: init\ndata: {json.dumps({'lines': init['lines']}, separators=(',', ':'), ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                ns, lines = mgr.wait_logs(iid, ls, timeout=15.0)
                if not lines:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    if mgr._stop_event.is_set():
                        break
                    ls = ns
                    continue
                ls = ns
                self.wfile.write(f"event: lines\ndata: {json.dumps({'lines': lines}, separators=(',', ':'), ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            sse_sem.release()

    def _serve_static(self, path: str, head: bool = False) -> bool:
        if path not in STATIC_FILES:
            return False
        fn, ct = STATIC_FILES[path]
        fp = (STATIC_DIR / fn).resolve()
        if not (fp.is_file() and STATIC_DIR.resolve() in fp.parents):
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND, head=head)
            return True
        if fn == "index.html":
            ver = read_current_version(BASE_DIR)
            html = fp.read_text(encoding="utf-8")
            html = re.sub(
                r'((?:href|src)="/(?:styles\.css|app\.js|editor\.js|vps-files\.js|instances\.js))(?:\?v=[^"]*)?(")',
                rf"\1?v={ver}\2",
                html,
            )
            self._bytes(html.encode("utf-8"), ct, cache="no-store", head=head)
            return True
        if fn.endswith(".woff2"):
            cache_hdr = "public, max-age=604800, immutable"
        else:
            cache_hdr = "no-cache"
        self._bytes(fp.read_bytes(), ct, cache=cache_hdr, head=head)
        return True

    def do_HEAD(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json({"status": "ok", "version": read_current_version(BASE_DIR)}, head=True)
        elif not self._serve_static(path, head=True):
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND, head=True)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        if path == "/api/health":
            self._json({"status": "ok", "version": read_current_version(BASE_DIR)}); return
        if path == "/api/v1/openapi.json":
            self._json(build_openapi_spec(read_current_version(BASE_DIR))); return
        if path.startswith("/api/v1/"):
            self._handle_v1_get(path, qs); return
        if self._serve_static(path, head=False):
            return
        if path == "/api/auth/me":
            s = self._session()
            self._json({
                "authenticated": bool(s),
                "version": read_current_version(BASE_DIR),
                **({
                    "username": s["username"],
                    "csrf_token": s["csrf_token"],
                    "sessions_active": panel_db.count_sessions(),
                    "must_change_password": s.get("must_change_password", False),
                    "totp_enabled": s.get("totp_enabled", False),
                    "role": s.get("role", "admin"),
                } if s else {}),
            })
            return

        s = self._auth(csrf=False)
        if not s:
            return
        if path == "/api/auth/sessions":
            self._json({"sessions": panel_db.list_sessions(s["user_id"], s["token_hash"])})
            return
        if path == "/api/security/audit":
            if not self._require_admin(s):
                return
            self._json({"entries": panel_db.list_audit_logs(150)})
            return
        if path == "/api/vps/metrics":
            self._json(collector.get_full()[1])
        elif path == "/api/vps/history":
            rng = (qs.get("range") or ["24h"])[0]
            self._json({"range": rng, "points": panel_db.get_vps_history(self._parse_range_sec(rng))})
        elif path == "/api/vps/stream":
            self._sse_metrics()
        elif path == "/api/vps/files":
            if not self._require_admin(s):
                return
            d_raw = unquote((qs.get("dir") or ["/"])[0])
            show_h = (qs.get("hidden") or ["1"])[0] not in ("0", "false", "no")
            self._exec(lambda: vps_fs.list_dir(d_raw, show_hidden=show_h))
        elif path == "/api/vps/file":
            if not self._require_admin(s):
                return
            p_raw = unquote((qs.get("path") or [""])[0])
            self._exec(lambda: vps_fs.read_file(p_raw))
        elif path == "/api/vps/file/download":
            if not self._require_admin(s):
                return
            p_raw = unquote((qs.get("path") or [""])[0])
            try:
                fname, data = vps_fs.download_file(p_raw)
                self._bytes(data, "application/octet-stream", filename=fname)
            except (KeyError, FileNotFoundError) as e:
                self._json({"error": str(e)}, HTTPStatus.NOT_FOUND)
            except PermissionError as e:
                self._json({"error": str(e)}, HTTPStatus.FORBIDDEN)
            except (ValueError, IsADirectoryError) as e:
                self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            except Exception as e:
                self._json({"error": f"Ошибка сервера: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
        elif path == "/api/templates":
            self._json({
                "templates": [
                    {"id": "", "title": "Пустой контейнер", "description": "Чистый Python без шаблонов"},
                    *[
                        {"id": k, "title": v["title"], "description": v["description"], "startup_cmd": v["startup_cmd"]}
                        for k, v in BOT_TEMPLATES.items()
                    ],
                ]
            })
        elif path == "/api/pythons":
            self._json({"pythons": list_installed_pythons()})
        elif path == "/api/instances":
            raw_list = panel_db.list_instances()
            visible_ids = {i["id"] for i in raw_list if panel_db.can_access_instance(s, i)}
            items = [x for x in mgr.list_instances() if x["id"] in visible_ids]
            running = sum(1 for x in items if x["status"] == "running")
            crashed = sum(1 for x in items if x["status"] == "crashed")
            self._json({
                "instances": items,
                "summary": {
                    "total": len(items),
                    "running": running,
                    "offline": len(items) - running - crashed,
                    "crashed": crashed,
                    "ram_bytes": sum(x["mem_bytes"] for x in items),
                    "cpu_percent": round(sum(x["cpu_percent"] for x in items), 1),
                    "disk_bytes": sum(x["disk_bytes"] for x in items),
                },
            })
        elif path == "/api/users":
            if not self._require_admin(s):
                return
            self._json({"users": panel_db.list_users()})
        elif path == "/api/tokens":
            uid_filter = None if s.get("role") == "admin" else s["user_id"]
            self._json({"tokens": panel_db.list_api_tokens(uid_filter), "scopes": list(PanelDB.VALID_SCOPES)})
        elif path == "/api/settings/notifications":
            if not self._require_admin(s):
                return
            self._json(notifier.get_config(masked=True))
        elif path == "/api/settings/backups":
            if not self._require_admin(s):
                return
            self._json(get_backup_settings(panel_db, masked=True))
        elif path == "/api/backups":
            if not self._require_admin(s):
                return
            self._json({"backups": panel_db.list_backups()})
        elif path == "/api/settings/summary":
            self._json({
                "username": s["username"],
                "sessions_active": panel_db.count_sessions(),
                "domain": PUBLIC_DOMAIN,
                "ipv4": PUBLIC_IP_HINT,
                "data_dir": str(DATA_DIR),
                "summary": mgr.get_summary(),
                "version": read_current_version(BASE_DIR),
                "repo": get_configured_repo(),
            })
        elif path == "/api/settings/general":
            cfg = panel_db.get_settings(["panel_name", "language", "timezone", "accent", "bg_intensity", "ui_density"])
            acc = cfg.get("accent") or "mono"
            bg_m = cfg.get("bg_intensity") or "normal"
            dens = cfg.get("ui_density") or "comfortable"
            self._json({
                "panel_name": cfg.get("panel_name") or "BotDactyl",
                "language": cfg.get("language") or "ru",
                "timezone": cfg.get("timezone") or "UTC",
                "accent": acc if acc in ALLOWED_ACCENTS else "mono",
                "bg_intensity": bg_m if bg_m in ALLOWED_BG_MODES else "normal",
                "ui_density": dens if dens in ALLOWED_DENSITIES else "comfortable",
            })
        elif path == "/api/settings/system/diagnostics":
            if not self._require_admin(s):
                return
            snap = collector.get_full()[1] or {}
            inst_list = mgr.list_instances()
            report = {
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "version": read_current_version(BASE_DIR),
                "repo": get_configured_repo(),
                "system": {
                    "hostname": socket.gethostname(),
                    "os": parse_os_release().get("PRETTY_NAME", platform.platform()),
                    "kernel": f"{platform.system()} {platform.release()}",
                    "arch": platform.machine(),
                    "python_version": platform.python_version(),
                },
                "vps": {
                    "cpu": snap.get("cpu"),
                    "memory": snap.get("memory"),
                    "disk": snap.get("disk"),
                    "services": snap.get("services"),
                    "failed_units": (snap.get("host") or {}).get("failed_units", 0),
                    "uptime_seconds": (snap.get("host") or {}).get("uptime_seconds", 0),
                },
                "instances_summary": mgr.get_summary(),
                "instances": [
                    {
                        "id": i["id"],
                        "status": i["status"],
                        "python_bin": i.get("python_bin"),
                        "has_venv": i.get("has_venv"),
                        "cpu_percent": i.get("cpu_percent"),
                        "mem_bytes": i.get("mem_bytes"),
                        "disk_bytes": i.get("disk_bytes"),
                        "restarts": i.get("restarts"),
                    }
                    for i in inst_list
                ],
            }
            payload = json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8")
            self._bytes(payload, "application/json; charset=utf-8", filename=f"botdactyl-diagnostics-{read_current_version(BASE_DIR)}.json")
        elif path == "/api/settings/system":
            cur_ver = read_current_version(BASE_DIR)
            cache_raw = panel_db.get_setting("update_cache_json", "")
            last_check = None
            if cache_raw:
                try:
                    last_check = json.loads(cache_raw)
                    last_check.pop("etag", None)
                    # Re-evaluate cached check against the live running version so upgraded panel stops prompting
                    latest_v = str(last_check.get("latest_version") or "")
                    if latest_v and last_check.get("status") in ("update_available", "up_to_date"):
                        if is_newer_version(latest_v, cur_ver):
                            last_check["status"] = "update_available"
                            last_check["message"] = f"Доступна новая версия v{latest_v}"
                        else:
                            last_check["status"] = "up_to_date"
                            last_check["message"] = "Установлена последняя версия"
                    last_check["current_version"] = cur_ver
                except json.JSONDecodeError:
                    last_check = None
            self._json({
                "version": cur_ver,
                "repo": get_configured_repo(),
                "hostname": socket.gethostname(),
                "os": parse_os_release().get("PRETTY_NAME", platform.platform()),
                "kernel": f"{platform.system()} {platform.release()}",
                "arch": platform.machine(),
                "python_version": platform.python_version(),
                "domain": PUBLIC_DOMAIN,
                "ipv4": PUBLIC_IP_HINT,
                "last_check": last_check,
                "update_status": read_update_status(DATA_DIR),
            })
        elif path == "/api/settings/system/update-status":
            st = read_update_status(DATA_DIR)
            st["current_version"] = read_current_version(BASE_DIR)
            self._json(st)
        else:
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                d = mgr.get_instance(m.group(1))
                self._json(d) if d else self._json({"error": "Не найдено"}, HTTPStatus.NOT_FOUND)
                return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/history", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                rng = (qs.get("range") or ["24h"])[0]
                self._json({"range": rng, "points": panel_db.get_instance_history(m.group(1), self._parse_range_sec(rng))}); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/files", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                self._exec(lambda: mgr.list_dir(m.group(1), unquote((qs.get("dir") or [""])[0]))); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/file", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                self._exec(lambda: mgr.read_file(m.group(1), unquote((qs.get("path") or [""])[0]))); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/files/archive", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                try:
                    fname, data = mgr.export_app_zip(m.group(1))
                    self._bytes(data, "application/zip", filename=fname)
                except (KeyError, FileNotFoundError) as e:
                    self._json({"error": str(e)}, HTTPStatus.NOT_FOUND)
                except ValueError as e:
                    self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
                return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/file/download", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                try:
                    fname, data = mgr.download_file(m.group(1), unquote((qs.get("path") or [""])[0]))
                    self._bytes(data, "application/octet-stream", filename=fname)
                except (KeyError, FileNotFoundError) as e:
                    self._json({"error": str(e)}, HTTPStatus.NOT_FOUND)
                except ValueError as e:
                    self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
                return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/env", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                self._exec(lambda: mgr.get_env(m.group(1))); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/logs", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                t = (qs.get("tail") or ["250"])[0]
                lvl = (qs.get("level") or ["ALL"])[0]
                self._exec(lambda: mgr.get_logs(m.group(1), int(t) if t.isdigit() else 250, lvl)); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/packages", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                self._exec(lambda: mgr.list_packages(m.group(1))); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/tasks", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                self._exec(lambda: {"tasks": panel_db.list_scheduled_tasks(m.group(1))}); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/logs/stream", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                self._sse_logs(m.group(1)); return
            m = re.fullmatch(r"/api/instances/([a-z0-9]+)/logs/download", path)
            if m:
                if not self._require_inst(s, m.group(1)):
                    return
                try:
                    self._bytes(mgr.download_log(m.group(1)), "text/plain; charset=utf-8", filename=f"server-{m.group(1)}.log")
                except KeyError:
                    self._json({"error": "Не найдено"}, HTTPStatus.NOT_FOUND)
                return
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        if path.startswith("/api/v1/"):
            self._handle_v1_post(path); return
        m_wh = re.fullmatch(r"/api/webhooks/git/([a-z0-9]{6,20})", path)
        if m_wh:
            iid = m_wh.group(1)
            secret = panel_db.get_git_webhook_secret(iid)
            if not secret:
                self._json({"error": "Webhook не настроен"}, HTTPStatus.FORBIDDEN); return
            try:
                raw = self._read_body(MAX_JSON_BYTES)
            except ValueError as e:
                self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST); return
            sig = self.headers.get("X-Hub-Signature-256", "")
            if not verify_github_signature(secret, raw, sig):
                panel_db.log_audit(None, "webhook", "git.webhook_rejected", iid, self._ip())
                self._json({"error": "Неверная подпись HMAC"}, HTTPStatus.FORBIDDEN); return
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                payload = {}
            ref = str(payload.get("ref", ""))
            inst = panel_db.get_instance(iid)
            if not inst:
                self._json({"error": "Не найдено"}, HTTPStatus.NOT_FOUND); return
            target_br = str(inst.get("git_branch") or "main")
            if ref and ref != f"refs/heads/{target_br}":
                self._json({"ok": True, "skipped": f"branch {ref}"}); return
            def act():
                res = mgr.git_deploy(iid, target_br)
                panel_db.log_audit(None, "webhook", "git.webhook_deploy", iid, self._ip(), target_br)
                return res
            self._exec(act); return
        if path == "/api/auth/login":
            ip = self._ip()
            blocked, ra = login_limiter.is_blocked(ip)
            if blocked:
                self._json({"error": f"Слишком много попыток. Подожди {ra} с."}, HTTPStatus.TOO_MANY_REQUESTS, {"Retry-After": str(ra)}); return
            try:
                b = self._read_json()
            except ValueError as e:
                self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST); return
            u, auth_status = panel_db.authenticate(
                str(b.get("username", "")),
                str(b.get("password", "")),
                str(b.get("totp_code", "")),
            )
            if auth_status == "requires_2fa":
                self._json({"error": "Введите 6-значный код 2FA или резервный код", "requires_2fa": True}, HTTPStatus.UNAUTHORIZED); return
            if not u:
                login_limiter.record_failure(ip)
                panel_db.log_audit(None, str(b.get("username", ""))[:48], "auth.login_failed", "", ip)
                self._json({"error": "Неверный логин, пароль или код 2FA"}, HTTPStatus.UNAUTHORIZED); return
            login_limiter.reset(ip)
            tok, csrf, _ = panel_db.create_session(u["id"], self.headers.get("User-Agent", ""), ip)
            panel_db.log_audit(u["id"], u["username"], "auth.login", "", ip)
            self._json({
                "authenticated": True,
                "version": read_current_version(BASE_DIR),
                "username": u["username"],
                "csrf_token": csrf,
                "must_change_password": u["must_change_password"],
                "totp_enabled": u["totp_enabled"],
                "role": u["role"],
            }, HTTPStatus.OK, {"Set-Cookie": self._cookie_hdr(tok)})
            return

        allow_pw_only = path in ("/api/auth/logout", "/api/auth/password")
        s = self._auth(csrf=True, allow_password_change_only=allow_pw_only)
        if not s:
            return
        if path == "/api/auth/logout":
            panel_db.delete_session(self._cookie_tok())
            panel_db.log_audit(s["user_id"], s["username"], "auth.logout", "", self._ip())
            self._json({"ok": True}, HTTPStatus.OK, {"Set-Cookie": self._cookie_hdr("", clear=True)}); return
        if path == "/api/auth/password":
            def act():
                b = self._read_json()
                ok, msg = panel_db.update_credentials(s["user_id"], str(b.get("current_password", "")), str(b.get("new_username", "")).strip() or None, str(b.get("new_password", "")) or None, s["token_hash"])
                if not ok:
                    raise ValueError(msg)
                panel_db.log_audit(s["user_id"], s["username"], "auth.credentials_updated", "", self._ip())
                return {"ok": True, "message": msg, "must_change_password": False}
            self._exec(act); return
        if path == "/api/auth/sessions/revoke-others":
            cnt = panel_db.revoke_other_sessions(s["user_id"], s["token_hash"])
            panel_db.log_audit(s["user_id"], s["username"], "auth.revoke_other_sessions", "", self._ip(), f"count={cnt}")
            self._json({"ok": True, "revoked": cnt}); return
        if path == "/api/security/2fa/setup":
            sec = generate_totp_secret()
            panel_db.set_totp_pending(s["user_id"], sec)
            self._json({"secret": sec, "otpauth_uri": build_otpauth_uri(sec, s["username"])}); return
        if path == "/api/security/2fa/enable":
            def act():
                b = self._read_json()
                plain_codes, hashed_codes = generate_backup_codes(8)
                ok, msg = panel_db.enable_totp(s["user_id"], str(b.get("code", "")), hashed_codes)
                if not ok:
                    raise ValueError(msg)
                panel_db.log_audit(s["user_id"], s["username"], "security.2fa_enabled", "", self._ip())
                return {"ok": True, "message": msg, "backup_codes": plain_codes}
            self._exec(act); return
        if path == "/api/security/2fa/disable":
            def act():
                b = self._read_json()
                ok, msg = panel_db.disable_totp(s["user_id"], str(b.get("current_password", "")), str(b.get("code", "")))
                if not ok:
                    raise ValueError(msg)
                panel_db.log_audit(s["user_id"], s["username"], "security.2fa_disabled", "", self._ip())
                return {"ok": True, "message": msg}
            self._exec(act); return
        if path == "/api/settings/system/check-updates":
            if not self._require_admin(s):
                return
            def act():
                cur_ver = read_current_version(BASE_DIR)
                repo = get_configured_repo()
                prev_raw = panel_db.get_setting("update_cache_json", "")
                prev = None
                etag = panel_db.get_setting("update_etag", "")
                if prev_raw:
                    try:
                        prev = json.loads(prev_raw)
                    except json.JSONDecodeError:
                        prev = None
                if prev and prev.get("repo") != repo:
                    prev = None
                    etag = ""
                res = check_github_release(cur_ver, repo, cached_etag=etag, cached_payload=prev)
                new_etag = str(res.pop("etag", "") or "")
                panel_db.set_setting("update_etag", new_etag)
                panel_db.set_setting("update_cache_json", json.dumps(res, ensure_ascii=False))
                if res.get("status") == "update_available":
                    notifier.notify(
                        "update",
                        f"update:{res.get('latest_version')}",
                        f"⬆ BotDactyl ({PUBLIC_DOMAIN}): доступно обновление v{res.get('latest_version')} (установлена v{cur_ver}).",
                    )
                return res
            self._exec(act); return
        if path == "/api/settings/system/install-update":
            if not self._require_admin(s):
                return
            def act():
                # Strictly ignore any body parameters — root updater reads config.env itself
                cache_raw = panel_db.get_setting("update_cache_json", "")
                if not cache_raw:
                    raise ValueError("Сначала выполните проверку обновлений")
                try:
                    cached = json.loads(cache_raw)
                except json.JSONDecodeError:
                    raise ValueError("Сначала выполните проверку обновлений")
                if cached.get("status") != "update_available":
                    raise ValueError("Новой версии для установки не найдено")
                return trigger_update_request(DATA_DIR, s["username"])
            self._exec(act); return
        if path == "/api/vps/files/mkdir":
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                res = vps_fs.mkdir(str(b.get("path", "")))
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.mkdir", res.get("path", ""), self._ip())
                return res
            self._exec(act); return
        if path == "/api/vps/files/rename":
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                old_p = str(b.get("old_path", ""))
                new_p = str(b.get("new_path", ""))
                res = vps_fs.rename_entry(old_p, new_p)
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.rename", res.get("path", new_p), self._ip(), old_p)
                return res
            self._exec(act); return
        if path == "/api/vps/files/chmod":
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                res = vps_fs.chmod_entry(str(b.get("path", "")), str(b.get("mode", "")))
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.chmod", res.get("path", ""), self._ip(), res.get("mode", ""))
                return res
            self._exec(act); return
        if path == "/api/vps/files/upload":
            if not self._require_admin(s):
                return
            def act():
                p_raw = unquote((qs.get("path") or [""])[0])
                raw = self._read_body(vps_fs.MAX_VPS_UPLOAD_BYTES)
                res = vps_fs.upload_raw(p_raw, raw)
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.upload", res.get("path", ""), self._ip(), f"{len(raw)}B")
                return res
            self._exec(act); return
        if path == "/api/settings/notifications/test":
            if not self._require_admin(s):
                return
            def act():
                try:
                    body = self._read_json()
                except ValueError:
                    body = {}
                return {"results": notifier.test_dispatch(f"🔔 BotDactyl ({PUBLIC_DOMAIN}): тестовое уведомление.", body)}
            self._exec(act); return
        if path == "/api/backups":
            if not self._require_admin(s):
                return
            def act():
                rec = create_backup(panel_db, DATA_DIR, kind="manual", upload_s3=True)
                panel_db.log_audit(s["user_id"], s["username"], "backup.created", rec.get("id", ""), self._ip())
                return rec
            self._exec(act); return
        m_br = re.fullmatch(r"/api/backups/([a-f0-9]{12})/restore", path)
        if m_br:
            if not self._require_admin(s):
                return
            def act():
                res = restore_backup(panel_db, DATA_DIR, m_br.group(1))
                panel_db.log_audit(s["user_id"], s["username"], "backup.restored", m_br.group(1), self._ip())
                return res
            self._exec(act); return
        if path == "/api/users":
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                u = panel_db.create_user(str(b.get("username", "")), str(b.get("password", "")), str(b.get("role", "operator")), b.get("allowed_instances") or [])
                panel_db.log_audit(s["user_id"], s["username"], "user.created", u["username"], self._ip(), u["role"])
                return u
            self._exec(act); return
        if path == "/api/tokens":
            def act():
                b = self._read_json()
                allowed_scopes = b.get("scopes") or []
                if s.get("role") != "admin":
                    allowed_scopes = [sc for sc in allowed_scopes if not sc.startswith("backups:")]
                if s.get("role") == "viewer":
                    allowed_scopes = [sc for sc in allowed_scopes if sc.endswith(":read")]
                tok = panel_db.create_api_token(s["user_id"], str(b.get("name", "API token")), allowed_scopes, int(b.get("ttl_days") or 0))
                panel_db.log_audit(s["user_id"], s["username"], "api_token.created", tok["name"], self._ip())
                return tok
            self._exec(act); return
        if path == "/api/instances":
            if s.get("role") == "viewer":
                self._json({"error": "Недостаточно прав"}, HTTPStatus.FORBIDDEN); return
            self._exec(lambda: mgr.create_instance(self._read_json(), owner_id=s["user_id"])); return
        if path == "/api/instances/bulk":
            if s.get("role") == "viewer":
                self._json({"error": "Недостаточно прав"}, HTTPStatus.FORBIDDEN); return
            def act():
                b = self._read_json()
                allowed = None if s.get("role") == "admin" else {i["id"] for i in panel_db.list_instances() if panel_db.can_access_instance(s, i)}
                res = mgr.bulk_action(str(b.get("action", "")), allowed_ids=allowed)
                panel_db.log_audit(s["user_id"], s["username"], f"instance.{res['action']}", "", self._ip(), f"count={len(res['affected'])}")
                return res
            self._exec(act); return

        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/clone-bot", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: mgr.clone_instance(m.group(1), str(self._read_json().get("name", "")), owner_id=s["user_id"])); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/git/deploy", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: mgr.git_deploy(m.group(1), str(self._read_json().get("branch", "")).strip() or None)); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/git/rollback", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: mgr.git_rollback(m.group(1))); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/file/check", path)
        if m:
            if not self._require_inst(s, m.group(1)):
                return
            self._exec(lambda: (b := self._read_json(), mgr.check_python_syntax(m.group(1), str(b.get("path", "")), str(b.get("content", ""))))[1]); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/tasks", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: panel_db.create_scheduled_task(m.group(1), self._read_json())); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/upload", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            rel = unquote((qs.get("path") or [""])[0])
            self._exec(lambda: mgr.upload_raw_file(m.group(1), rel, self._read_body(MAX_UPLOAD_BYTES))); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/upload-zip", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            dest = unquote((qs.get("dir") or [""])[0])
            self._exec(lambda: mgr.extract_zip_bytes(m.group(1), self._read_body(MAX_UPLOAD_BYTES), dest)); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/(start|stop|kill|restart|mkdir|rename|clone|packages|venv-reset|logs/clear)", path)
        if m:
            iid, act = m.group(1), m.group(2)
            if not self._require_inst(s, iid, need_write=True):
                return
            if act == "start": self._exec(lambda: mgr.start_instance(iid))
            elif act == "stop": self._exec(lambda: mgr.stop_instance(iid, force=False))
            elif act == "kill": self._exec(lambda: mgr.stop_instance(iid, force=True))
            elif act == "restart": self._exec(lambda: mgr.restart_instance(iid))
            elif act == "mkdir": self._exec(lambda: mgr.mkdir(iid, str(self._read_json().get("path", ""))))
            elif act == "rename": self._exec(lambda: (b := self._read_json(), mgr.rename_entry(iid, str(b.get("old_path", "")), str(b.get("new_path", ""))))[1])
            elif act == "clone": self._exec(lambda: (b := self._read_json(), mgr.clone_repo(iid, str(b.get("git_url", "")), str(b.get("branch", "main"))))[1])
            elif act == "packages": self._exec(lambda: mgr.install_packages(iid, str(self._read_json().get("requirements", ""))))
            elif act == "venv-reset": self._exec(lambda: mgr.reset_venv(iid))
            elif act == "logs/clear": self._exec(lambda: (mgr.clear_logs(iid), {"ok": True})[1])
            return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_PUT(self) -> None:
        s = self._auth(csrf=True)
        if not s:
            return
        path = urlparse(self.path).path
        if path == "/api/settings/general":
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                name = str(b.get("panel_name", "BotDactyl")).strip()[:48] or "BotDactyl"
                lang = str(b.get("language", "ru")).strip()
                if lang not in ("ru", "en"):
                    raise ValueError("Поддерживаются языки: ru, en")
                tz = str(b.get("timezone", "UTC")).strip()[:64] or "UTC"
                if not re.match(r"^[A-Za-z0-9_+\-/]+$", tz):
                    raise ValueError("Некорректный часовой пояс")
                accent = str(b.get("accent", panel_db.get_setting("accent", "mono"))).strip().lower()
                if accent not in ALLOWED_ACCENTS:
                    raise ValueError("Неизвестный оттенок оформления")
                bg_m = str(b.get("bg_intensity", panel_db.get_setting("bg_intensity", "normal"))).strip().lower()
                if bg_m not in ALLOWED_BG_MODES:
                    raise ValueError("Неизвестная интенсивность фона")
                dens = str(b.get("ui_density", panel_db.get_setting("ui_density", "comfortable"))).strip().lower()
                if dens not in ALLOWED_DENSITIES:
                    raise ValueError("Неизвестная плотность интерфейса")
                panel_db.set_setting("panel_name", name)
                panel_db.set_setting("language", lang)
                panel_db.set_setting("timezone", tz)
                panel_db.set_setting("accent", accent)
                panel_db.set_setting("bg_intensity", bg_m)
                panel_db.set_setting("ui_density", dens)
                return {
                    "panel_name": name,
                    "language": lang,
                    "timezone": tz,
                    "accent": accent,
                    "bg_intensity": bg_m,
                    "ui_density": dens,
                }
            self._exec(act); return
        if path == "/api/settings/notifications":
            if not self._require_admin(s):
                return
            self._exec(lambda: notifier.save_config(self._read_json())); return
        if path == "/api/settings/backups":
            if not self._require_admin(s):
                return
            self._exec(lambda: save_backup_settings(panel_db, self._read_json())); return
        if path == "/api/vps/file":
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                res = vps_fs.write_file(str(b.get("path", "")), str(b.get("content", "")))
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.write", res.get("path", ""), self._ip())
                return res
            self._exec(act); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/file", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: (b := self._read_json(), mgr.write_file(m.group(1), str(b.get("path", "")), str(b.get("content", ""))))[1]); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/env", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: mgr.save_env(m.group(1), self._read_json().get("items", []))); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/git", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: (b := self._read_json(), mgr.set_git_config(m.group(1), str(b.get("git_url", "")), str(b.get("git_branch", "main")), bool(b.get("rotate_secret", False))))[1]); return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/v1/"):
            self._handle_v1_patch(path); return
        s = self._auth(csrf=True)
        if not s:
            return
        if path == "/api/vps/file":
            if not self._require_admin(s):
                return
            def act():
                p_raw = unquote((qs.get("path") or [""])[0])
                res = vps_fs.delete_entry(p_raw)
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.delete", res.get("path", p_raw), self._ip())
                return {"ok": True, "path": res.get("path", p_raw)}
            self._exec(act); return
        m_u = re.fullmatch(r"/api/users/([0-9]+)", path)
        if m_u:
            if not self._require_admin(s):
                return
            def act():
                b = self._read_json()
                return panel_db.update_user(
                    int(m_u.group(1)),
                    role=str(b["role"]) if "role" in b else None,
                    allowed_instances=b.get("allowed_instances") if "allowed_instances" in b else None,
                    new_password=str(b["new_password"]) if b.get("new_password") else None,
                )
            self._exec(act); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: mgr.update_instance(m.group(1), self._read_json())); return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        if path.startswith("/api/v1/"):
            self._handle_v1_delete(path); return
        s = self._auth(csrf=True)
        if not s:
            return
        if path == "/api/vps/file":
            if not self._require_admin(s):
                return
            def act():
                p_raw = unquote((qs.get("path") or [""])[0])
                res = vps_fs.delete_entry(p_raw)
                panel_db.log_audit(s["user_id"], s["username"], "vps_fs.delete", res.get("path", p_raw), self._ip())
                return {"ok": True, "path": res.get("path", p_raw)}
            self._exec(act); return
        m_u = re.fullmatch(r"/api/users/([0-9]+)", path)
        if m_u:
            if not self._require_admin(s):
                return
            self._exec(lambda: (panel_db.delete_user(int(m_u.group(1))), {"ok": True})[1]); return
        m_tk = re.fullmatch(r"/api/tokens/([a-f0-9]{12})", path)
        if m_tk:
            uid_f = None if s.get("role") == "admin" else s["user_id"]
            self._json({"ok": panel_db.revoke_api_token(m_tk.group(1), uid_f)}); return
        m_bk = re.fullmatch(r"/api/backups/([a-f0-9]{12})", path)
        if m_bk:
            if not self._require_admin(s):
                return
            def act():
                item = panel_db.get_backup(m_bk.group(1))
                if not item:
                    raise KeyError("Копия не найдена")
                broot = (DATA_DIR / "backups").resolve()
                p = Path(item["path"]).resolve()
                if broot in p.parents and p.is_file():
                    p.unlink()
                panel_db.delete_backup_row(item["id"])
                return {"ok": True}
            self._exec(act); return
        m = re.fullmatch(r"/api/auth/sessions/([a-f0-9]{12,64})", path)
        if m:
            ok = panel_db.revoke_session_prefix(s["user_id"], m.group(1))
            if ok:
                panel_db.log_audit(s["user_id"], s["username"], "auth.session_revoked", m.group(1), self._ip())
                self._json({"ok": True})
            else:
                self._json({"error": "Сессия не найдена"}, HTTPStatus.NOT_FOUND)
            return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: (mgr.delete_instance(m.group(1)), {"ok": True})[1]); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/file", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: (mgr.delete_entry(m.group(1), unquote((qs.get("path") or [""])[0])), {"ok": True})[1]); return
        m = re.fullmatch(r"/api/instances/([a-z0-9]+)/tasks/([0-9]+)", path)
        if m:
            if not self._require_inst(s, m.group(1), need_write=True):
                return
            self._exec(lambda: {"ok": panel_db.delete_scheduled_task(m.group(1), int(m.group(2)))}); return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    # Scoped REST API v1 (Bearer token)
    def _handle_v1_get(self, path: str, qs: dict[str, list[str]]) -> None:
        if path == "/api/v1/vps":
            if not self._auth_v1("vps:read"):
                return
            self._json(collector.get_full()[1]); return
        if path == "/api/v1/instances":
            tok = self._auth_v1("instances:read")
            if not tok:
                return
            raw_list = panel_db.list_instances()
            vis = {i["id"] for i in raw_list if panel_db.can_access_instance(tok, i)}
            self._json({"instances": [x for x in mgr.list_instances() if x["id"] in vis]}); return
        if path == "/api/v1/backups":
            tok = self._auth_v1("backups:read")
            if not tok or not self._require_admin(tok):
                return
            self._json({"backups": panel_db.list_backups()}); return
        m = re.fullmatch(r"/api/v1/instances/([a-z0-9]+)", path)
        if m:
            tok = self._auth_v1("instances:read")
            if not tok or not self._require_inst(tok, m.group(1)):
                return
            self._json(mgr.get_instance(m.group(1))); return
        m = re.fullmatch(r"/api/v1/instances/([a-z0-9]+)/logs", path)
        if m:
            tok = self._auth_v1("instances:read")
            if not tok or not self._require_inst(tok, m.group(1)):
                return
            t = (qs.get("tail") or ["200"])[0]
            lvl = (qs.get("level") or ["ALL"])[0]
            self._exec(lambda: mgr.get_logs(m.group(1), int(t) if t.isdigit() else 200, lvl)); return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _handle_v1_post(self, path: str) -> None:
        if path == "/api/v1/instances":
            tok = self._auth_v1("instances:write")
            if not tok:
                return
            if tok.get("role") == "viewer":
                self._json({"error": "Forbidden for viewer"}, HTTPStatus.FORBIDDEN); return
            self._exec(lambda: mgr.create_instance(self._read_json(), owner_id=tok["user_id"])); return
        if path == "/api/v1/backups":
            tok = self._auth_v1("backups:write")
            if not tok or not self._require_admin(tok):
                return
            self._exec(lambda: create_backup(panel_db, DATA_DIR, kind="api", upload_s3=True)); return
        m = re.fullmatch(r"/api/v1/instances/([a-z0-9]+)/(start|stop|restart|kill)", path)
        if m:
            tok = self._auth_v1("instances:control")
            if not tok or not self._require_inst(tok, m.group(1), need_write=True):
                return
            iid, act = m.group(1), m.group(2)
            if act == "start": self._exec(lambda: mgr.start_instance(iid))
            elif act == "stop": self._exec(lambda: mgr.stop_instance(iid, force=False))
            elif act == "kill": self._exec(lambda: mgr.stop_instance(iid, force=True))
            elif act == "restart": self._exec(lambda: mgr.restart_instance(iid))
            return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _handle_v1_patch(self, path: str) -> None:
        m = re.fullmatch(r"/api/v1/instances/([a-z0-9]+)", path)
        if m:
            tok = self._auth_v1("instances:write")
            if not tok or not self._require_inst(tok, m.group(1), need_write=True):
                return
            self._exec(lambda: mgr.update_instance(m.group(1), self._read_json())); return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _handle_v1_delete(self, path: str) -> None:
        m = re.fullmatch(r"/api/v1/instances/([a-z0-9]+)", path)
        if m:
            tok = self._auth_v1("instances:write")
            if not tok or not self._require_inst(tok, m.group(1), need_write=True):
                return
            self._exec(lambda: (mgr.delete_instance(m.group(1)), {"ok": True})[1]); return
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)


def main() -> None:
    global collector, panel_db, mgr, scheduler, notifier, backup_sched
    panel_db = PanelDB()
    if not panel_db.has_users():
        u = os.environ.get("BOTDACTYL_INIT_USER", "admin")
        p = os.environ.get("BOTDACTYL_INIT_PASS", "") or secrets.token_urlsafe(14)
        panel_db.ensure_user(u, p)
        creds = DATA_DIR / "credentials.txt"
        creds.write_text(f"username={u}\npassword={p}\n", encoding="utf-8")
        try:
            os.chmod(str(creds), 0o600)
        except OSError:
            pass

    notifier = NotificationManager(panel_db)
    collector = MetricsCollector()
    collector.start()
    mgr = InstanceManager(
        panel_db,
        on_crash=lambda iid, name, reason: notifier.notify(
            "crash",
            f"crash:{iid}",
            f"🔴 BotDactyl ({PUBLIC_DOMAIN}): бот «{name}» ({iid}) упал — {reason}",
        ),
    )
    mgr.start_supervisor()
    scheduler = TaskScheduler(panel_db, mgr.run_scheduled_task)
    scheduler.start()
    backup_sched = BackupScheduler(panel_db, DATA_DIR)
    backup_sched.start()

    httpd = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    httpd.daemon_threads = True

    def stop_sig(_s: int, _f: Any) -> None:
        backup_sched.stop()
        scheduler.stop()
        collector.stop()
        mgr.shutdown()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop_sig)
    signal.signal(signal.SIGINT, stop_sig)
    try:
        httpd.serve_forever()
    finally:
        backup_sched.stop()
        scheduler.stop()
        collector.stop()
        mgr.shutdown()
        panel_db.close()
        httpd.server_close()


if __name__ == "__main__":
    main()
