"""Per-user preferences kept on the server (0.21.0: the page layout; later palette, density ...).

state/prefs.json = {"<user_id>": {"layout": {...}}}. Every logged-in user may change only their own."""
from __future__ import annotations

import json
import os
import re
import threading

from .config import Config

_lock = threading.Lock()
SPANS = (2, 3, 4, 6)
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
PANELS = ("overview", "pihole", "radar", "feeds", "lists", "rules", "logs")
MAX_BYTES = 60000


class PrefsError(ValueError):
    pass


def _path(cfg: Config):
    return cfg.state_dir / "prefs.json"


def _load(cfg: Config) -> dict:
    try:
        d = json.loads(_path(cfg).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def clean_layout(raw) -> dict:
    """{panel: {"order": [id], "span": {id: 2|3|4|6}, "hidden": [id]}}; unknown parts are dropped."""
    out: dict = {}
    if not isinstance(raw, dict):
        raise PrefsError("Layout must be an object")
    for panel, v in raw.items():
        if panel not in PANELS or not isinstance(v, dict):
            continue
        order = [str(x) for x in (v.get("order") or []) if ID_RE.match(str(x))][:80]
        hidden = [str(x) for x in (v.get("hidden") or []) if ID_RE.match(str(x))][:80]
        span = {str(k): int(n) for k, n in (v.get("span") or {}).items()
                if ID_RE.match(str(k)) and isinstance(n, int) and not isinstance(n, bool) and n in SPANS}
        out[panel] = {"order": list(dict.fromkeys(order)), "hidden": list(dict.fromkeys(hidden)), "span": dict(list(span.items())[:80])}
    return out


def get(cfg: Config, user_id: str) -> dict:
    return (_load(cfg).get(str(user_id)) or {})


def set_key(cfg: Config, user_id: str, key: str, value) -> dict:
    if key != "layout":
        raise PrefsError("Unknown preference")
    val = clean_layout(value)
    if len(json.dumps(val)) > MAX_BYTES:
        raise PrefsError("Too large")
    with _lock:
        d = _load(cfg)
        u = d.setdefault(str(user_id), {})
        u[key] = val
        cfg.ensure_dirs()
        p = _path(cfg)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, p)
        return u
