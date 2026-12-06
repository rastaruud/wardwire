"""Alert settings (which mails, how often). Stored in state/alerts.json, editable in the dashboard."""
from __future__ import annotations

import json
import os
import time

from .config import Config
from .connections import ConnectionsError

CATEGORIES = {
    "pihole_down": "A Pi-hole or the VIP is not reachable",
    "blocking_off": "Blocking is paused or disabled",
    "vip": "VIP holder cannot be determined",
    "drift": "Pi-holes are out of sync (adlists / gravity)",
    "security": "Clients query security-listed domains",
    "feeds": "Feed or build problems",
}
CHANNELS = {"mail": "Send e-mails", "ntfy": "Send to ntfy", "telegram": "Send to Telegram", "webhook": "Call the webhook", "recovery": "Also tell me when everything is fine again"}
DEFAULTS: dict = {
    "pihole_down": True, "blocking_off": True, "vip": True, "drift": False, "security": False, "feeds": True,
    "mail": True, "ntfy": True, "telegram": True, "webhook": True, "recovery": False,
    "checks_needed": 3,       # a problem must be seen on this many checks in a row (5 min apart)
    "cooldown_min": 120,      # at most one mail per this many minutes
    "drift_tolerance": 1000,  # gravity may differ by this many domains before it counts as drift
    "security_hits": 20,      # queries to security-listed domains per client in 24 h
    "mute_until": 0,
}
LIMITS = {"checks_needed": (1, 60), "cooldown_min": (0, 10080), "drift_tolerance": (0, 10_000_000), "security_hits": (1, 1_000_000)}


def _path(cfg: Config):
    return cfg.state_dir / "alerts.json"


def load(cfg: Config) -> dict:
    out = dict(DEFAULTS)
    env_hits = os.environ.get("PIHOLE_ALERT_HITS", "").strip()
    if env_hits.isdigit():
        out["security_hits"] = int(env_hits)
    try:
        raw = json.loads(_path(cfg).read_text(encoding="utf-8"))
        for k, v in raw.items():
            if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                out[k] = v
    except (OSError, ValueError):
        pass
    return out


def update(cfg: Config, vals: dict) -> dict:
    cur = load(cfg)
    for k, v in vals.items():
        if k == "mute_hours":
            try:
                h = float(v)
            except (TypeError, ValueError):
                raise ConnectionsError("mute_hours must be a number") from None
            if not 0 <= h <= 24 * 30:
                raise ConnectionsError("mute_hours: 0 to 720")
            cur["mute_until"] = int(time.time() + h * 3600) if h > 0 else 0
        elif k in LIMITS:
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise ConnectionsError(f"{k} must be a whole number") from None
            lo, hi = LIMITS[k]
            if not lo <= n <= hi:
                raise ConnectionsError(f"{k}: {lo} to {hi}")
            cur[k] = n
        elif k in DEFAULTS and isinstance(DEFAULTS[k], bool):
            cur[k] = bool(v)
        else:
            raise ConnectionsError(f"unknown setting: {k}")
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    tmp = _path(cfg).with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
    tmp.replace(_path(cfg))
    return cur


def muted(a: dict) -> bool:
    return time.time() < a.get("mute_until", 0)


def category_on(cfg: Config, cat: str) -> bool:
    return bool(load(cfg).get(cat, True))
