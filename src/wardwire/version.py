"""Version shown in the dashboard footer, plus an optional "is there a newer version on GitHub?" check.

The running version is the VERSION file (bundled in the image; the build commit comes from WARDWIRE_COMMIT).
The check reads VERSION on the main branch of the repository, so it works with plain pushes - no GitHub
release needed. It runs on the server (one small request every 6 hours at most, results cached) and sends nothing
but a User-Agent. Turn it off with UPDATE_CHECK=false.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

from .config import Config

log = logging.getLogger("wardwire.version")
VERSION_RE = re.compile(r"^v?(\d+(?:\.\d+){0,3})(?:[-+][0-9A-Za-z.-]+)?$")
OK_TTL = 6 * 3600
FAIL_TTL = 30 * 60


def read_version() -> str:
    for p in (os.environ.get("WARDWIRE_VERSION_FILE"), Path(__file__).resolve().parents[2] / "VERSION"):
        if p and Path(p).is_file():
            v = Path(p).read_text().strip()
            if VERSION_RE.match(v):
                return v.lstrip("v")
    return "dev"


def parse(v: str) -> tuple[int, ...] | None:
    m = VERSION_RE.match((v or "").strip())
    if not m:
        return None
    nums = [int(x) for x in m.group(1).split(".")]
    return tuple(nums + [0] * (4 - len(nums)))


class UpdateChecker:
    def __init__(self, cfg: Config, url: str | None = None):
        self.enabled = cfg.update_check
        self.repo = cfg.update_repo
        self.url = url or f"https://raw.githubusercontent.com/{self.repo}/main/VERSION"
        self.ua = cfg.user_agent
        self.version = read_version()
        self.commit = (os.environ.get("WARDWIRE_COMMIT") or "")[:7] or None
        self._lock = threading.Lock()
        self._latest: str | None = None
        self._error: str | None = None
        self._at = 0.0

    def _fetch(self) -> None:
        try:
            req = urllib.request.Request(self.url, headers={"User-Agent": self.ua})
            with urllib.request.urlopen(req, timeout=6) as r:
                raw = r.read(64).decode("utf-8", "replace").strip()
            if not VERSION_RE.match(raw):
                raise ValueError("unexpected content")
            self._latest, self._error = raw.lstrip("v"), None
        except Exception as e:
            self._error = f"{type(e).__name__}"
            log.info("update check failed: %s", e)
        self._at = time.time()

    def status(self) -> dict:
        out = {"version": self.version, "commit": self.commit, "enabled": self.enabled,
               "repo": self.repo, "url": f"https://github.com/{self.repo}"}
        if not self.enabled:
            return out
        with self._lock:
            ttl = FAIL_TTL if self._error else OK_TTL
            if not self._at or time.time() - self._at > ttl:
                self._fetch()
            latest, err = self._latest, self._error
        mine, theirs = parse(self.version), parse(latest or "")
        out.update(latest=latest, error=err,
                   update_available=bool(mine and theirs and theirs > mine),
                   checked=self._at or None)
        return out
