"""Settings sync between two wardwire instances (primary -> replica).

Primary: set SYNC_TOKEN. It then serves GET /api/sync/settings (Authorization: Bearer <token>).
Replica: set SYNC_FROM (primary URL) and SYNC_FROM_TOKEN. The replica pulls before every build and
treats the dashboard settings as read-only. Pi-hole/mail/UniFi connections stay local on each instance.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request

from . import settings as settingsmod
from .config import Config

log = logging.getLogger("wardwire.sync")


def is_replica() -> bool:
    return bool(os.environ.get("SYNC_FROM", "").strip())


def _status_path(cfg: Config):
    return cfg.state_dir / "sync_status.json"


def status(cfg: Config) -> dict:
    s = {"replica": is_replica(), "primary": os.environ.get("SYNC_FROM", "").strip() or None, "serving": bool(os.environ.get("SYNC_TOKEN", "").strip())}
    try:
        s.update(json.loads(_status_path(cfg).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def pull(cfg: Config) -> dict:
    """Fetch the primary's settings and store them locally. Never raises."""
    src = os.environ.get("SYNC_FROM", "").strip().rstrip("/")
    if not src:
        return {"ok": False, "error": "SYNC_FROM is not set"}
    token = os.environ.get("SYNC_FROM_TOKEN", "").strip()
    res: dict = {"checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        req = urllib.request.Request(src + "/api/sync/settings", headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read(2_000_000))
        before = settingsmod.load(cfg)
        settingsmod.import_json(cfg, data)
        res.update(ok=True, changed=settingsmod.load(cfg) != before)
    except urllib.error.HTTPError as e:
        res.update(ok=False, error="token rejected" if e.code == 401 else f"HTTP {e.code}")
    except Exception as e:
        res.update(ok=False, error=str(getattr(e, "reason", e))[:160])
    try:
        cfg.ensure_dirs()
        _status_path(cfg).write_text(json.dumps(res), encoding="utf-8")
    except OSError:
        pass
    if not res.get("ok"):
        log.warning("Settings sync failed: %s", res.get("error"))
    return res
