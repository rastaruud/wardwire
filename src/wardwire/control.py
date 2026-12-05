"""Shared run control between the build loop and the web server (same process)."""
from __future__ import annotations

import threading
import time

rebuild = threading.Event()          # set by the dashboard ("Rebuild now")
state = {"running": False, "last_start": None, "last_end": None, "queued": False}
_lock = threading.Lock()


def request_rebuild() -> bool:
    with _lock:
        if state["running"] or rebuild.is_set():
            state["queued"] = True
        rebuild.set()
        return True


def mark(running: bool) -> None:
    with _lock:
        state["running"] = running
        key = "last_start" if running else "last_end"
        state[key] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if running:
            state["queued"] = False


def wait(stop: threading.Event, seconds: float) -> None:
    """Sleep until `seconds` passed, a stop was requested or a rebuild was requested."""
    end = time.monotonic() + seconds
    while not stop.is_set() and time.monotonic() < end:
        if rebuild.wait(timeout=1.0):
            rebuild.clear()
            return


def snapshot() -> dict:
    with _lock:
        return dict(state)
