"""Runtime settings edited in the dashboard (overlay on top of feeds.yaml).

Stored in <data>/state/settings.json. The build applies the overlay on every run, so
changes take effect on the next build (or immediately with "Rebuild now").

Layout:
{
  "feeds":   {"<name>": {"enabled": bool, "weight": int}},      # overrides for YAML feeds
  "custom":  [{"name","url","kind","category","weight","enabled"}],   # feeds added in the UI
  "hidden":  ["<name>"],                                        # YAML feeds removed from view
  "allow":   ["example.com", "203.0.113.0/24"],                 # extra allowlist
  "block":   ["bad.example"],                                   # extra blocked domains (category "custom")
  "min_score": {"security": 2},
  "own":     {"<category>": {"created", "add": [{"entry","on"}], "off": ["entry"]}}   # 0.20.0 own-list overlay
}
"""
from __future__ import annotations

import copy
import dataclasses
import ipaddress
import json
import os
import re
import threading
from pathlib import Path

from .config import DOMAIN_KINDS, IP_CATEGORY, IP_KINDS, KINDS, Config, Feed

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
CAT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9-]{2,63}$")
CUSTOM_CATEGORY = "custom"
MAX_ITEMS = 5000

_lock = threading.Lock()


class SettingsError(ValueError):
    pass


def path(cfg: Config) -> Path:
    return cfg.state_dir / "settings.json"


def empty() -> dict:
    return {"feeds": {}, "custom": [], "hidden": [], "allow": [], "block": [], "min_score": {}, "own": {}}


def load(cfg: Config) -> dict:
    p = path(cfg)
    s = empty()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                s.update({k: raw[k] for k in s if k in raw})
        except (ValueError, OSError):
            pass
    return s


def save(cfg: Config, s: dict) -> None:
    cfg.ensure_dirs()
    p = path(cfg)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


# --------------------------------------------------------------------------- validation

def check_url(url: str) -> str:
    url = (url or "").strip()
    if not re.match(r"^https?://[^\s/]+", url) or len(url) > 2000:
        raise SettingsError("URL must start with http:// or https://")
    return url


def clean_feed(raw: dict, existing_names: set[str]) -> dict:
    name = str(raw.get("name", "")).strip().lower()
    if not NAME_RE.match(name):
        raise SettingsError("Name: 1-40 chars, a-z 0-9 _ - (start with a letter or digit)")
    if name in existing_names:
        raise SettingsError(f"A feed named '{name}' already exists")
    kind = str(raw.get("kind", "domain"))
    if kind not in KINDS:
        raise SettingsError(f"Kind must be one of {sorted(KINDS)}")
    category = IP_CATEGORY if kind in IP_KINDS else ("allow" if kind == "allow_domain" else str(raw.get("category", "")).strip().lower())
    if kind == "domain" and not CAT_RE.match(category):
        raise SettingsError("Category: 1-24 chars, a-z 0-9 _ -")
    try:
        weight = int(raw.get("weight", 1))
    except (TypeError, ValueError):
        raise SettingsError("Weight must be a number") from None
    if not 1 <= weight <= 10:
        raise SettingsError("Weight must be between 1 and 10")
    return {"name": name, "url": check_url(raw.get("url", "")), "kind": kind, "category": category,
            "weight": weight, "enabled": bool(raw.get("enabled", True))}


def _kind_cat(kind: str, category: str) -> str:
    """The category a feed of this kind ends up with (same rules as config.load_config)."""
    if kind not in KINDS:
        raise SettingsError(f"Kind must be one of {sorted(KINDS)}")
    if kind in IP_KINDS:
        return IP_CATEGORY
    if kind == "allow_domain":
        return "allow"
    category = str(category or "").strip().lower()
    if not CAT_RE.match(category):
        raise SettingsError("Category: 1-24 chars, a-z 0-9 _ -")
    return category


def _weight(v) -> int:
    try:
        w = int(v)
    except (TypeError, ValueError):
        raise SettingsError("Weight must be a number") from None
    if not 1 <= w <= 10:
        raise SettingsError("Weight must be between 1 and 10")
    return w


def clean_allow(items) -> list[str]:
    out: list[str] = []
    for raw in items or []:
        v = str(raw).split("#", 1)[0].strip().lower().rstrip(".")
        if not v:
            continue
        try:
            out.append(str(ipaddress.ip_network(v, strict=False)))
            continue
        except ValueError:
            pass
        if not DOMAIN_RE.match(v):
            raise SettingsError(f"Not a domain or network: {v}")
        out.append(v)
    if len(out) > MAX_ITEMS:
        raise SettingsError(f"Too many entries (max {MAX_ITEMS})")
    return sorted(set(out))


def clean_block(items) -> list[str]:
    out = []
    for raw in items or []:
        v = str(raw).split("#", 1)[0].strip().lower().rstrip(".")
        if not v:
            continue
        if not DOMAIN_RE.match(v):
            raise SettingsError(f"Not a domain: {v}")
        out.append(v)
    if len(out) > MAX_ITEMS:
        raise SettingsError(f"Too many entries (max {MAX_ITEMS})")
    return sorted(set(out))


# --------------------------------------------------------------------------- mutations

def update(cfg: Config, op: str, data: dict) -> dict:
    """Apply one change and persist it. Returns the new settings."""
    with _lock:
        s = load(cfg)
        yaml_names = {f.name for f in cfg.feeds}
        custom_names = {c["name"] for c in s["custom"]}
        if op == "add_feed":
            s["custom"].append(clean_feed(data, yaml_names | custom_names))
        elif op == "edit_feed":
            name = str(data.get("name", ""))
            if name in custom_names:
                i = next(i for i, c in enumerate(s["custom"]) if c["name"] == name)
                merged = {**s["custom"][i], **{k: v for k, v in data.items() if k in ("url", "kind", "category", "weight", "enabled")}}
                s["custom"][i] = clean_feed(merged, (yaml_names | custom_names) - {name})
            elif name in yaml_names:
                base = next(f for f in cfg.feeds if f.name == name)
                ov = dict(s["feeds"].get(name) or {})
                if "enabled" in data:
                    ov["enabled"] = bool(data["enabled"])
                if "weight" in data:
                    ov["weight"] = _weight(data["weight"])
                if any(k in data for k in ("url", "kind", "category")):      # 0.19.0: built-in feeds are fully editable
                    url = check_url(data.get("url", ov.get("url", base.url)))
                    kind = str(data.get("kind", ov.get("kind", base.kind)))
                    cat = _kind_cat(kind, data.get("category", ov.get("category", base.category)))
                    ov.update({"url": url, "kind": kind, "category": cat})
                for k, shipped in (("url", base.url), ("kind", base.kind), ("category", base.category), ("weight", base.weight), ("enabled", base.enabled)):
                    if k in ov and ov[k] == shipped:
                        ov.pop(k)                                             # back to the shipped value: no override
                s["feeds"][name] = ov
            else:
                raise SettingsError("Unknown feed")
        elif op == "reset_feed":
            name = str(data.get("name", ""))
            if name not in yaml_names:
                raise SettingsError("Only built-in feeds can be reset")
            s["feeds"].pop(name, None)
        elif op == "delete_feed":
            name = str(data.get("name", ""))
            if name in custom_names:
                s["custom"] = [c for c in s["custom"] if c["name"] != name]
            elif name in yaml_names:
                s["feeds"].setdefault(name, {})["enabled"] = False     # YAML feeds are disabled, not deleted
            else:
                raise SettingsError("Unknown feed")
        elif op == "set_allow":
            s["allow"] = clean_allow(data.get("items"))
        elif op == "set_block":
            s["block"] = clean_block(data.get("items"))
        elif op == "add_allow":
            s["allow"] = clean_allow(s["allow"] + list(data.get("items") or []))
        elif op == "add_block":
            s["block"] = clean_block(s["block"] + list(data.get("items") or []))
        elif op == "set_min_score":
            cat = str(data.get("category", ""))
            if not CAT_RE.match(cat):
                raise SettingsError("Invalid category")
            v = int(data.get("value", 1))
            if not 1 <= v <= 50:
                raise SettingsError("Min score must be between 1 and 50")
            s["min_score"][cat] = v
        else:
            raise SettingsError("Unknown operation")
        save(cfg, s)
        if op in ("add_feed", "delete_feed", "reset_feed") or (op == "edit_feed" and any(k in data for k in ("url", "kind", "category", "enabled"))):
            from . import build as _b          # a feed change is intended: lists may legitimately shrink once
            _b.accept_shrink(cfg, ["*"])
        return s


def export_json(cfg: Config) -> dict:
    return {"wardwire_settings": 1, **load(cfg)}


def _clean_own(raw) -> dict:
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    from .parse import parse_local
    for cat, ov in list(raw.items())[:40]:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", str(cat)) or not isinstance(ov, dict):
            continue
        add = []
        for a in (ov.get("add") or [])[:MAX_ITEMS]:
            e, _w, bad = parse_local(str(a.get("entry", "") if isinstance(a, dict) else a))
            if len(e) == 1 and not bad:
                add.append({"entry": next(iter(e)), "on": bool(a.get("on", True)) if isinstance(a, dict) else True})
        off = []
        for x in (ov.get("off") or [])[:MAX_ITEMS]:
            e, _w, bad = parse_local(str(x))
            if len(e) == 1 and not bad:
                off.append(next(iter(e)))
        out[str(cat)] = {"created": bool(ov.get("created")), "add": add, "off": off}
    return out


def import_json(cfg: Config, raw: dict) -> dict:
    if not isinstance(raw, dict) or raw.get("wardwire_settings") != 1:
        raise SettingsError("Not a wardwire settings export")
    with _lock:
        s = empty()
        names: set[str] = {f.name for f in cfg.feeds}
        for c in raw.get("custom") or []:
            clean = clean_feed(c, names)
            names.add(clean["name"])
            s["custom"].append(clean)
        for name, ov in (raw.get("feeds") or {}).items():
            if name in {f.name for f in cfg.feeds}:
                o = {}
                if "enabled" in ov:
                    o["enabled"] = bool(ov["enabled"])
                if "weight" in ov and 1 <= int(ov["weight"]) <= 10:
                    o["weight"] = int(ov["weight"])
                if ov.get("url") or ov.get("kind") or ov.get("category"):
                    base = next(f for f in cfg.feeds if f.name == name)
                    kind = str(ov.get("kind", base.kind))
                    o.update({"url": check_url(ov.get("url", base.url)), "kind": kind,
                              "category": _kind_cat(kind, ov.get("category", base.category))})
                s["feeds"][name] = o
        s["own"] = _clean_own(raw.get("own"))
        s["allow"] = clean_allow(raw.get("allow"))
        s["block"] = clean_block(raw.get("block"))
        for cat, v in (raw.get("min_score") or {}).items():
            if CAT_RE.match(str(cat)) and 1 <= int(v) <= 50:
                s["min_score"][str(cat)] = int(v)
        save(cfg, s)
        return s


# --------------------------------------------------------------------------- applying

def effective(cfg: Config) -> Config:
    """Config with the dashboard overlay applied (a copy; the original stays untouched)."""
    s = load(cfg)
    feeds: list[Feed] = []
    for f in cfg.feeds:
        ov = s["feeds"].get(f.name) or {}
        feeds.append(dataclasses.replace(f, enabled=ov.get("enabled", f.enabled), weight=ov.get("weight", f.weight),
                                         url=ov.get("url", f.url), kind=ov.get("kind", f.kind), category=ov.get("category", f.category)))
    taken = {f.name for f in feeds}
    for c in s["custom"]:
        if c["name"] not in taken:
            feeds.append(Feed(name=c["name"], url=c["url"], kind=c["kind"], category=c["category"],
                              weight=c["weight"], enabled=c["enabled"]))
    out = dataclasses.replace(cfg, feeds=feeds)
    out.min_score = {**cfg.min_score, **s["min_score"]}
    allow_d = set(cfg.allow_domains)
    allow_n = list(cfg.allow_nets)
    for a in s["allow"]:
        try:
            allow_n.append(ipaddress.ip_network(a, strict=False))
        except ValueError:
            allow_d.add(a)
    out.allow_domains = allow_d
    out.allow_nets = allow_n
    out.extra_block = list(s["block"])
    return out


def describe(cfg: Config) -> dict:
    """What the settings page shows."""
    s = load(cfg)
    yaml_feeds = []
    for f in cfg.feeds:
        ov = s["feeds"].get(f.name) or {}
        yaml_feeds.append({"name": f.name, "url": ov.get("url", f.url), "kind": ov.get("kind", f.kind),
                           "category": ov.get("category", f.category), "weight": ov.get("weight", f.weight),
                           "enabled": ov.get("enabled", f.enabled), "source": "yaml",
                           "edited": bool(ov),
                           "shipped": {"url": f.url, "kind": f.kind, "category": f.category, "weight": f.weight}})
    custom = [{**c, "source": "custom"} for c in s["custom"]]
    cats = sorted({f["category"] for f in yaml_feeds + custom if f["kind"] == "domain"} | ({CUSTOM_CATEGORY} if s["block"] else set()))
    return {"feeds": yaml_feeds + custom, "allow": s["allow"], "block": s["block"],
            "min_score": {**cfg.min_score, **s["min_score"]}, "categories": cats,
            "kinds": sorted(KINDS), "domain_kinds": sorted(DOMAIN_KINDS)}
