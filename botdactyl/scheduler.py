#!/usr/bin/env python3
"""Lightweight built-in scheduler for bot restarts and script executions."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable


def is_task_due(task: dict[str, Any], now_ts: float) -> bool:
    if not task.get("enabled"):
        return False
    mode = task.get("schedule_type", "interval")
    last_run = float(task.get("last_run_at") or 0.0)
    if mode == "interval":
        interval_sec = max(60, int(task.get("interval_minutes") or 60) * 60)
        return (now_ts - last_run) >= interval_sec
    if mode == "daily":
        target = str(task.get("daily_time") or "03:00").strip()
        if len(target) != 5 or target[2] != ":":
            return False
        cur_hm = time.strftime("%H:%M", time.gmtime(now_ts))
        last_day = time.strftime("%Y-%m-%d", time.gmtime(last_run)) if last_run > 0 else ""
        cur_day = time.strftime("%Y-%m-%d", time.gmtime(now_ts))
        return cur_hm == target and last_day != cur_day
    return False


class TaskScheduler:
    def __init__(self, db: Any, execute_fn: Callable[[dict[str, Any]], str], tick_sec: float = 20.0) -> None:
        self.db = db
        self.execute_fn = execute_fn
        self.tick_sec = tick_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="bd-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def run_pending(self, now_ts: float | None = None) -> int:
        ts = time.time() if now_ts is None else now_ts
        ran = 0
        for task in self.db.list_all_scheduled_tasks():
            if not is_task_due(task, ts):
                continue
            try:
                status = self.execute_fn(task)
            except Exception as err:
                status = f"error: {err}"
            self.db.mark_task_run(task["id"], ts, str(status)[:200])
            ran += 1
        return ran

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_sec):
            try:
                self.run_pending()
            except Exception:
                continue
