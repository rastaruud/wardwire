"""Keeps the last log lines in memory and in state/wardwire-log.jsonl so the dashboard can show them (admins only)."""
from __future__ import annotations

import collections
import json
import logging
import os
import re
import threading
import time
import traceback
from pathlib import Path

MAX_LINES = 2000
MAX_FILE = 1_500_000
_SECRET_KEYS = ("PIHOLE_1_PASSWORD", "PIHOLE_2_PASSWORD", "PIHOLE_PASSWORD", "PIHOLE_VIP_PASSWORD", "UNIFI_PASS", "UNIFI_API_KEY",
                "LIST_TOKEN", "METRICS_TOKEN", "SYNC_TOKEN", "SYNC_FROM_TOKEN", "WEBHOOK_URL", "UPTIME_KUMA_URL",
                "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "BACKUP_PASSWORD", "NTFY_TOKEN", "TELEGRAM_BOT_TOKEN")
_PATTERN = re.compile(r"(?i)\b(token|password|passwd|secret|api[_-]?key|sid)=\S+|bearer\s+[A-Za-z0-9._~+/=-]{8,}")


_OK_GET = re.compile(r'"GET [^"]* HTTP/1\.\d" (200|304)')


def redact(text: str) -> str:
    for k in _SECRET_KEYS:
        v = os.environ.get(k, "")
        if len(v) >= 6:
            text = text.replace(v, "***")
    return _PATTERN.sub(lambda m: (m.group(0).split("=")[0] + "=***") if "=" in m.group(0) else "Bearer ***", text)


class Buffer(logging.Handler):
    def __init__(self, path: Path | None = None):
        super().__init__(level=logging.INFO)
        self.path = path
        self.lines: collections.deque = collections.deque(maxlen=MAX_LINES)
        self.n = 0
        self._lock2 = threading.Lock()
        if path:
            self._load()

    def _load(self) -> None:
        try:
            for ln in self.path.read_text(encoding="utf-8").splitlines()[-MAX_LINES:]:
                try:
                    e = json.loads(ln)
                    self.n += 1
                    e["id"] = self.n
                    self.lines.append(e)
                except ValueError:
                    pass
        except OSError:
            pass

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.name == "wardwire.web" and _OK_GET.search(msg):     # page and API polling would drown everything else
                return
            if record.exc_info:
                msg += "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
            e = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)), "l": record.levelname,
                 "n": record.name, "m": redact(msg)}
            with self._lock2:
                self.n += 1
                self.lines.append({**e, "id": self.n})
                if self.path:
                    try:
                        if self.path.exists() and self.path.stat().st_size > MAX_FILE:
                            self.path.replace(self.path.with_suffix(".old"))
                        with self.path.open("a", encoding="utf-8") as f:
                            f.write(json.dumps(e, ensure_ascii=False) + "\n")
                    except OSError:
                        pass
        except Exception:                                     # logging must never break the app
            pass

    def query(self, level: str = "", q: str = "", area: str = "", since: int = 0, limit: int = 500) -> dict:
        order = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}
        floor = order.get(level.upper(), 0) if level else 0
        q = q.lower()
        with self._lock2:
            items = list(self.lines)
        out = [e for e in items if e["id"] > since and order.get(e["l"], 1) >= floor
               and (not area or e["n"] == area or e["n"].startswith(area + "."))
               and (not q or q in e["m"].lower())]
        return {"entries": out[-limit:], "last_id": self.n, "areas": sorted({e["n"] for e in items})}


_buffer: Buffer | None = None


def install(state_dir: Path) -> Buffer:
    global _buffer
    if _buffer is None:
        state_dir.mkdir(parents=True, exist_ok=True)
        _buffer = Buffer(state_dir / "wardwire-log.jsonl")
        logging.getLogger().addHandler(_buffer)
    return _buffer


def get() -> Buffer | None:
    return _buffer
