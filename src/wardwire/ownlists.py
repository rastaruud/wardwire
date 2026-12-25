"""Own block lists (block-<category>.txt) with a dashboard overlay (0.20.0).

The shipped/config file is never changed. Your changes are stored in settings.json under "own":
  own[category] = {"created": bool,           # a list without a file, made in the dashboard
                   "add": [{"entry", "on"}],   # entries you added (on=false: kept but not used)
                   "off": ["entry"]}           # entries of the file that you switched off
The build applies the overlay (build.local_block_results).
"""
from __future__ import annotations

import re
from pathlib import Path

from . import settings as sm
from .config import Config
from .parse import parse_local

MAX_ENTRIES = 5000
LIST_CAT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")      # same rule as the file names block-<category>.txt


def shipped_files(cfg: Config) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for d in (cfg.defaults_dir, cfg.config_dir):              # the config folder wins over the bundled file
        if d and Path(d).is_dir():
            for p in sorted(Path(d).glob("block-*.txt")):
                cat = p.stem[len("block-"):]
                if LIST_CAT_RE.fullmatch(cat):
                    found[cat] = p
    return found


def shipped_entries(path: Path) -> tuple[list[str], list[str]]:
    """(sorted entries, unusable lines) of a block file."""
    entries, _w, bad = parse_local(path.read_text(encoding="utf-8", errors="replace"))
    return sorted(entries), bad


def effective_entries(cfg: Config, cat: str, path: Path | None, own: dict) -> tuple[set[str], list[str]]:
    """Entries of the list after the overlay, and the unusable lines of the file."""
    ov = own.get(cat) or {}
    entries: set[str] = set()
    bad: list[str] = []
    if path is not None:
        e, bad = shipped_entries(path)
        entries = set(e) - set(ov.get("off") or [])
    entries |= {a["entry"] for a in ov.get("add") or [] if a.get("on", True)}
    return entries, bad


def view(cfg: Config) -> dict:
    s = sm.load(cfg)
    own = s.get("own") or {}
    files = shipped_files(cfg)
    lists = []
    for cat in sorted(set(files) | set(own)):
        path = files.get(cat)
        ov = own.get(cat) or {}
        off = set(ov.get("off") or [])
        rows, bad = [], []
        shipped: set[str] = set()
        if path is not None:
            e, bad = shipped_entries(path)
            shipped = set(e)
            rows += [{"entry": x, "src": "shipped", "on": x not in off} for x in e]
        for a in ov.get("add") or []:
            rows.append({"entry": a["entry"], "src": "own", "on": bool(a.get("on", True)), "dup": a["entry"] in shipped})
        rows.sort(key=lambda r: r["entry"])
        lists.append({"category": cat, "file": f"domains-{cat}.txt", "shipped": path is not None, "created": bool(ov.get("created")),
                      "entries": rows, "active": sum(1 for r in rows if r["on"]), "bad": bad[:20],
                      "edited": bool(ov.get("add") or ov.get("off"))})
    return {"lists": lists, "max": MAX_ENTRIES}


def check_lines(text: str, existing: set[str]) -> dict:
    """Check pasted text: which entries are new, duplicates, or unusable."""
    new, dup, bad = [], [], []
    seen: set[str] = set()
    for raw in str(text or "").splitlines():
        if not raw.split("#", 1)[0].strip():
            continue
        e, _w, b = parse_local(raw)
        if b or len(e) != 1:
            bad.append(raw.strip()[:80])
            continue
        x = next(iter(e))
        if x in existing or x in seen:
            dup.append(x)
        else:
            new.append(x)
        seen.add(x)
    return {"new": new, "duplicate": dup, "bad": bad}


def update(cfg: Config, op: str, data: dict) -> dict:
    cat = str(data.get("category", "")).strip().lower()
    if not LIST_CAT_RE.fullmatch(cat):
        raise sm.SettingsError("Category: 1-31 chars, a-z 0-9 and -")
    with sm._lock:
        s = sm.load(cfg)
        own = s.setdefault("own", {})
        files = shipped_files(cfg)
        ov = own.get(cat)
        if op == "create":
            if cat in files or ov:
                raise sm.SettingsError("A list with this name exists already")
            if cat == sm.CUSTOM_CATEGORY:
                raise sm.SettingsError("'custom' is used by the manual block list")
            own[cat] = {"created": True, "add": [], "off": []}
            out = {"created": cat}
        else:
            if cat not in files and not ov:
                raise sm.SettingsError("No such list")
            ov = own.setdefault(cat, {"created": False, "add": [], "off": []})
            ov.setdefault("add", [])
            ov.setdefault("off", [])
            path = files.get(cat)
            shipped = set(shipped_entries(path)[0]) if path else set()
            if op == "add":
                have = shipped | {a["entry"] for a in ov["add"]}
                chk = check_lines(data.get("text", ""), have)
                if not chk["new"] and chk["bad"]:
                    raise sm.SettingsError(f"No usable line. First problem: {chk['bad'][0]}")
                if len(have) + len(chk["new"]) > MAX_ENTRIES:
                    raise sm.SettingsError(f"At most {MAX_ENTRIES} entries per list")
                if not data.get("check_only"):
                    ov["add"] += [{"entry": x, "on": True} for x in chk["new"]]
                out = chk
            elif op == "toggle":
                entry = str(data.get("entry", ""))
                on = bool(data.get("on"))
                hit = next((a for a in ov["add"] if a["entry"] == entry), None)
                if hit is not None:
                    hit["on"] = on
                elif entry in shipped:
                    if on and entry in ov["off"]:
                        ov["off"].remove(entry)
                    elif not on and entry not in ov["off"]:
                        ov["off"].append(entry)
                else:
                    raise sm.SettingsError("No such entry")
                out = {}
            elif op == "delete":
                entry = str(data.get("entry", ""))
                if entry in {a["entry"] for a in ov["add"]}:
                    ov["add"] = [a for a in ov["add"] if a["entry"] != entry]
                elif entry in shipped:
                    raise sm.SettingsError("Entries of the shipped file cannot be deleted; switch them off instead")
                else:
                    raise sm.SettingsError("No such entry")
                out = {}
            elif op == "reset":
                if not path:
                    raise sm.SettingsError("Only lists with a file can be reset; delete the list instead")
                ov["add"], ov["off"] = [], []
                out = {}
            elif op == "delete_list":
                if path:
                    raise sm.SettingsError("A list that comes from a file cannot be deleted; reset it instead")
                own.pop(cat, None)
                out = {}
            else:
                raise sm.SettingsError("Unknown operation")
            if cat in own and not path and not own[cat].get("created"):
                own.pop(cat)
        sm.save(cfg, s)
    return out
