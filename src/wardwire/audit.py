"""Tiny append-only audit log (JSON lines, capped) for logins and settings changes."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

MAX_LINES = 2000


class Audit:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def log(self, event: str, user: str = "", ip: str = "", detail: str = "", ok: bool = True) -> None:
        row = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event, "user": user,
               "ip": ip, "ok": ok, "detail": detail[:300]}
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
                lines.append(json.dumps(row, separators=(",", ":")))
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text("\n".join(lines[-MAX_LINES:]) + "\n", encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass

    def recent(self, n: int = 200) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for ln in self.path.read_text(encoding="utf-8").splitlines()[-n:]:
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return list(reversed(out))
