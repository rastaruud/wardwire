"""Per-user preferences kept on the server (0.21.0: the page layout; later palette, density ...).

state/prefs.json = {"<user_id>": {"layout": {...}}}. Every logged-in user may change only their own."""
from __future__ import annotations

import json
import os
import re
import threading

from .config import Config

_lock = threading.Lock()
SPANS = (1, 2, 3, 4, 5, 6)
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
    """{panel: {"order": [id], "span": {id: 1..6}, "hidden": [id], "newrow": [id], "height": {id: px}}}; unknown parts are dropped."""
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
        newrow = [str(x) for x in (v.get("newrow") or []) if ID_RE.match(str(x))][:80]
        if newrow:
            out[panel]["newrow"] = list(dict.fromkeys(newrow))      # widgets that start a new row
        height = {str(k): n for k, n in (v.get("height") or {}).items()
                  if ID_RE.match(str(k)) and isinstance(n, int) and not isinstance(n, bool) and 80 <= n <= 2400}
        if height:
            out[panel]["height"] = dict(list(height.items())[:80])  # fixed height in px (the content scales with it)
    return out


UI_CHOICES = {"theme": ("auto", "light", "dark"), "density": ("comfortable", "compact"), "mapstyle": ("shaded", "radar"),
              "palette": ("red", "amber", "teal", "blue"), "start": PANELS + ("settings",), "radar_live": ("0", "1"), "radar_trails": ("0", "1")}
FIELD_RE = re.compile(r"^(rl|rd|lg)-[a-z0-9-]{1,20}$")


def clean_ui(raw) -> dict:
    """Look and start-up choices; unknown keys and values are dropped."""
    if not isinstance(raw, dict):
        raise PrefsError("Preferences must be an object")
    out: dict = {k: raw[k] for k, allowed in UI_CHOICES.items() if isinstance(raw.get(k), str) and raw[k] in allowed}
    cc = raw.get("radar_countries")
    if isinstance(cc, list):
        out["radar_countries"] = [c for c in cc if isinstance(c, str) and re.match(r"^[A-Z]{2}$", c)][:260]
    return out


def clean_views(raw) -> list:
    """Saved views: [{name, tab, fields: {input id: text or true/false}}]."""
    if not isinstance(raw, list):
        raise PrefsError("Views must be a list")
    out, seen = [], set()
    for v in raw[:30]:
        if not isinstance(v, dict) or v.get("tab") not in PANELS + ("settings",):
            continue
        name = re.sub(r"[\x00-\x1f<>]", "", str(v.get("name", ""))).strip()[:40]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        fields = v.get("fields") if isinstance(v.get("fields"), dict) else {}
        out.append({"name": name, "tab": v["tab"], "fields": {str(k): (x if isinstance(x, bool) else str(x)[:100])
                                                             for k, x in list(fields.items())[:12] if FIELD_RE.match(str(k))}})
    return out


def get(cfg: Config, user_id: str) -> dict:
    return (_load(cfg).get(str(user_id)) or {})


def set_key(cfg: Config, user_id: str, key: str, value) -> dict:
    cleaners = {"layout": clean_layout, "ui": clean_ui, "views": clean_views}
    if key not in cleaners:
        raise PrefsError("Unknown preference")
    val = cleaners[key](value)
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
