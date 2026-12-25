"""Build pipeline: download, parse, score, apply allowlist, publish, statistics."""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import re
import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import fetch, geo as geomod, notify, settings as settingsmod, stats
from .config import Config, Feed, IP_CATEGORY
from .parse import parse_feed, parse_local

log = logging.getLogger("wardwire.build")

TREND_LEN = 14


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(ts: dt.datetime) -> str:
    return ts.isoformat(timespec="seconds")


@dataclass
class FeedResult:
    feed: Feed
    entries: set = field(default_factory=set)
    state: str = "ok"          # ok | cached | rejected | error | disabled
    detail: str = ""
    unique: int = 0            # entries that no other feed of the same kind contains
    pending: tuple | None = None   # (data, etag, last_modified) of a fresh download, committed to the cache after the checks
    allow_hits: int = 0
    wild: set = field(default_factory=set)   # domains that came as ||domain^ (wildcard) from this feed

    @property
    def problem(self) -> bool:
        return self.state in ("cached", "rejected", "error", "quarantined")


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def load_state(cfg: Config) -> dict:
    p = cfg.state_dir / "state.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            log.warning("state.json is corrupt, starting fresh")
    return {"feeds": {}, "builds": 0}


# --------------------------------------------------------------------------- Loading feeds

def collect_feed(cfg: Config, feed: Feed, state: dict) -> FeedResult:
    if not feed.enabled:
        return FeedResult(feed, state="disabled")
    prev = (state.get("feeds", {}).get(feed.name) or {}).get("last_count")
    dl = fetch.download(cfg, feed)

    def from_cache(state_name: str, detail: str) -> FeedResult:
        text = fetch.read_cache(cfg, feed)
        if text is None:
            return FeedResult(feed, state="error", detail=detail + " (no cache available)")
        wild: set = set()
        return FeedResult(feed, parse_feed(text, feed.is_ip, wild), state=state_name, detail=detail, wild=wild)

    if dl.error:
        return from_cache("cached", f"Download failed ({dl.error}), using cache")
    if dl.not_modified:
        res = from_cache("ok", "unchanged")
        return res
    text = dl.data.decode("utf-8", errors="replace")
    wild: set = set()
    entries = parse_feed(text, feed.is_ip, wild)
    if not entries:
        return from_cache("rejected", "Response contained no valid entries, using cache")
    if prev and prev >= cfg.guard_min_entries and len(entries) < prev * (1 - cfg.shrink_guard):
        return from_cache("rejected", f"only {len(entries)} instead of {prev} entries, using cache")
    res = FeedResult(feed, entries, wild=wild)
    res.pending = (dl.data, dl.etag, dl.last_modified)    # written to the cache once the quarantine checks passed
    return res


# --------------------------------------------------------------------------- Scoring

def domain_allowed(d: str, allow: set) -> str | None:
    p = d
    while True:
        if p in allow:
            return p
        i = p.find(".")
        if i < 0:
            return None
        p = p[i + 1:]


@dataclass
class Scored:
    value: str
    score: int
    feeds: list
    status: str            # blocked | allowlisted | below_min
    note: str = ""
    wild: bool = False     # at least one feed lists it as ||domain^ (wildcard)


def score_domains(cfg: Config, results: list[FeedResult], allow: dict[str, str]) -> dict[str, list[Scored]]:
    weights = {r.feed.name: r.feed.weight for r in results}
    per_cat: dict[str, dict[str, list[str]]] = {}
    wild_cat: dict[str, set] = {}
    for r in results:
        if r.feed.kind != "domain":
            continue
        idx = per_cat.setdefault(r.feed.category, {})
        wild_cat.setdefault(r.feed.category, set()).update(r.wild)
        for d in r.entries:
            idx.setdefault(d, []).append(r.feed.name)
    out: dict[str, list[Scored]] = {}
    for cat, idx in per_cat.items():
        min_score = cfg.min_score.get(cat, 1)
        wild = wild_cat.get(cat, set())
        rows = []
        for d, feeds in idx.items():
            score = sum(weights[f] for f in feeds)
            hit = domain_allowed(d, allow)
            if hit:
                rows.append(Scored(d, score, feeds, "allowlisted", hit))
            elif score < min_score:
                rows.append(Scored(d, score, feeds, "below_min"))
            else:
                rows.append(Scored(d, score, feeds, "blocked", wild=d in wild))
        out[cat] = rows
    return out


def score_ips(cfg: Config, results: list[FeedResult], allow_nets: list) -> tuple[list[Scored], int]:
    weights = {r.feed.name: r.feed.weight for r in results}
    idx: dict[str, list[str]] = {}
    for r in results:
        if r.feed.kind != "ip":
            continue
        for e in r.entries:
            idx.setdefault(e, []).append(r.feed.name)
    min_score = cfg.min_score.get(IP_CATEGORY, 1)
    rows: list[Scored] = []
    nonglobal = 0
    allow4 = [a for a in allow_nets if a.version == 4]
    allow6 = [a for a in allow_nets if a.version == 6]
    for e, feeds in idx.items():
        net = ipaddress.ip_network(e, strict=False)
        if not net.is_global:      # never block private, loopback, CGNAT etc.
            nonglobal += 1
            continue
        score = sum(weights[f] for f in feeds)
        hit = next((str(a) for a in (allow4 if net.version == 4 else allow6) if net.overlaps(a)), None)
        if hit:
            rows.append(Scored(e, score, feeds, "allowlisted", hit))
        elif score < min_score:
            rows.append(Scored(e, score, feeds, "below_min"))
        else:
            rows.append(Scored(e, score, feeds, "blocked"))
    return rows, nonglobal


# --------------------------------------------------------------------------- Publishing

def local_block_results(cfg: Config) -> list[FeedResult]:
    """Own block lists: block-<category>.txt in the config folder (else the bundled one) -> category <category>.
    Every entry includes its subdomains; `.tld` blocks a whole top-level domain."""
    found: dict[str, Path] = {}
    for d in (cfg.defaults_dir, cfg.config_dir):          # the config folder wins over the bundled file
        if d and Path(d).is_dir():
            for p in sorted(Path(d).glob("block-*.txt")):
                found[p.stem[len("block-"):]] = p
    out = []
    for cat, p in sorted(found.items()):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", cat):
            continue
        entries, wild, bad = parse_local(p.read_text(encoding="utf-8", errors="replace"))
        if bad:
            log.warning("%s: %d unusable lines ignored (first: %s)", p.name, len(bad), bad[0][:60])
        out.append(FeedResult(Feed(f"local-{cat}", "-", "domain", cat, weight=1), entries=entries, wild=wild,
                              detail=f"{len(bad)} unusable lines ignored" if bad else "own list"))
    return out


def effective_wilds(rows: list[Scored], allow: dict | set, wildcard: bool = True) -> set:
    """The blocked domains that really end up as wildcards (||domain^): wildcard mode on, listed as a
    wildcard by a feed, and no allowlisted subdomain below them."""
    if not wildcard:
        return set()
    wilds = {s.value for s in rows if s.status == "blocked" and s.wild}
    for a in allow:                       # never let a wildcard cover something the allowlist wants to keep
        p = a
        while "." in p:
            p = p[p.index(".") + 1:]
            if p in wilds:
                wilds.discard(p)
    return wilds


def domain_lines(rows: list[Scored], allow: dict | set, wildcard: bool = True) -> list[str]:
    """Lines of a domain list. Wildcard entries become ||domain^ (Pi-hole then blocks subdomains too);
    anything a wildcard parent already covers is dropped. A wildcard that would swallow an allowlisted
    subdomain is written as a plain (exact) entry instead."""
    blocked = {s.value: s.wild for s in rows if s.status == "blocked"}
    if not wildcard:
        return [d for d in blocked if "." in d]          # a bare top-level domain only exists as a wildcard
    wilds = effective_wilds(rows, allow, wildcard)
    out = []
    for d in blocked:
        p, covered = d, False
        while "." in p:
            p = p[p.index(".") + 1:]
            if p in wilds:
                covered = True
                break
        if not covered:
            out.append(f"||{d}^" if d in wilds else d)
    return out


def _read_entries(path: Path) -> set | None:
    if not path.exists():
        return None
    return {ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")}


_ACCEPT: set = set()      # list files whose shrink was approved for this build ("*" = all)


def accept_path(cfg: Config) -> Path:
    return cfg.state_dir / "accept_shrink.json"


def accept_shrink(cfg: Config, names) -> None:
    """The user (or a feed edit) says: the next build may publish a much smaller list."""
    p = accept_path(cfg)
    cfg.ensure_dirs()
    cur = set()
    if p.exists():
        try:
            cur = set(json.loads(p.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            pass
    atomic_write(p, json.dumps(sorted(cur | set(names))))


def _load_accept(cfg: Config) -> set:
    try:
        return set(json.loads(accept_path(cfg).read_text(encoding="utf-8")))
    except (ValueError, OSError):
        return set()


def publish(cfg: Config, filename: str, lines: list[str], when: dt.datetime, desc: str, dry: bool = False) -> dict:
    """Write a list file atomically. Keeps the old file if the new one shrinks too much."""
    path = cfg.public_dir / filename
    prev = _read_entries(path)
    new = set(lines)
    info = {"file": filename, "desc": desc, "computed": len(new), "held": False,
            "added": 0, "removed": 0, "added_sample": [], "removed_sample": [], "changed": False}
    if prev is not None and len(prev) >= cfg.guard_min_entries and len(new) < len(prev) * (1 - cfg.shrink_guard) and not ({"*", filename} & _ACCEPT):
        info.update(held=True, entries=len(prev), changed=False)
        log.warning("%s: new list has %d instead of %d entries - keeping the old file", filename, len(new), len(prev))
    elif prev is not None and prev == new:
        info["entries"] = len(new)
    else:
        header = f"# wardwire | {desc} | {len(new)} entries | generated {iso(when)} UTC\n"
        if not dry:
            atomic_write(path, header + "\n".join(sorted(lines)) + ("\n" if lines else ""))
        info["entries"] = len(new)
        info["changed"] = True
        if prev is not None:
            add, rem = sorted(new - prev), sorted(prev - new)
            info.update(added=len(add), removed=len(rem), added_sample=add[:50], removed_sample=rem[:50])
        else:
            info["added"] = len(new)
            info["added_sample"] = sorted(new)[:50]
    st = path.stat() if path.exists() else None
    info["bytes"] = st.st_size if st else 0
    info["mtime"] = iso(dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc)) if st else None
    return info


def collapse(nets: list) -> list:
    v4 = [n for n in nets if n.version == 4]
    v6 = [n for n in nets if n.version == 6]
    return sorted(ipaddress.collapse_addresses(v4)) + sorted(ipaddress.collapse_addresses(v6))


def ip_lines(nets: list) -> list[str]:
    from .parse import canon_net
    return [canon_net(n) for n in nets]


# --------------------------------------------------------------------------- Quarantine

GROWTH_GUARD = 1.0          # a feed that more than doubles in one step is held back until approved


def _approvals_path(cfg: Config) -> Path:
    return cfg.state_dir / "approvals.json"


def read_approvals(cfg: Config) -> set:
    try:
        return set(json.loads(_approvals_path(cfg).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def approve_feed(cfg: Config, name: str) -> None:
    cfg.ensure_dirs()
    atomic_write(_approvals_path(cfg), json.dumps(sorted(read_approvals(cfg) | {name})))


def quarantine_reason(cfg: Config, r: FeedResult, state: dict, allow_domains: dict) -> str | None:
    """Why a freshly downloaded feed should be held back (None = fine). Also records r.allow_hits."""
    if r.pending is None or r.feed.is_allow:
        return None
    fs = state.get("feeds", {}).get(r.feed.name) or {}
    if r.feed.kind == "domain" and allow_domains:
        r.allow_hits = sum(1 for d in r.entries if domain_allowed(d, allow_domains))
    if fetch.read_cache(cfg, r.feed) is None:
        return None                                   # the very first import has nothing to compare with
    prev = fs.get("last_count")
    if prev and prev >= cfg.guard_min_entries and len(r.entries) > prev * (1 + GROWTH_GUARD):
        return f"grew from {prev:,} to {len(r.entries):,} entries in one step"
    before = fs.get("allow_hits", 0)
    if r.allow_hits >= 200 and r.allow_hits > 3 * before + 100:
        return f"{r.allow_hits:,} entries are on your allowlist (before: {before:,})"
    return None


# --------------------------------------------------------------------------- History (last 7 days panel)

HISTORY_KEEP = 600


def record_history(cfg: Config, files: list[dict], when: dt.datetime) -> None:
    p = cfg.state_dir / "history.jsonl"
    row = {"t": iso(when), "files": {f["file"]: {"entries": f.get("entries", 0), "added": f.get("added", 0),
                                                  "removed": f.get("removed", 0), "sample": f.get("added_sample", [])[:30]}
                                      for f in files}}
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    lines.append(json.dumps(row, separators=(",", ":")))
    atomic_write(p, "\n".join(lines[-HISTORY_KEEP:]) + "\n")


def read_history(cfg: Config, days: int = 7) -> dict:
    p = cfg.state_dir / "history.jsonl"
    cutoff = (utcnow() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    rows = []
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r["t"] >= cutoff:
                rows.append(r)
    per_day: dict = {}
    newest: list = []
    series: dict = {}
    for r in rows:
        day = r["t"][:10]
        d = per_day.setdefault(day, {"added": 0, "removed": 0})
        for name, f in r["files"].items():
            d["added"] += f["added"]
            d["removed"] += f["removed"]
            series.setdefault(name, []).append([r["t"], f["entries"]])
            for s in f["sample"]:
                newest.append({"t": r["t"], "file": name, "entry": s})
    newest.sort(key=lambda x: x["t"], reverse=True)
    return {"days": [{"day": k, **v} for k, v in sorted(per_day.items())], "series": series,
            "newest": newest[:150], "builds": len(rows)}


# --------------------------------------------------------------------------- Rating / first-seen

def compute_unique(results: list[FeedResult]) -> None:
    """Rating: how many entries does each feed contribute that no other feed has?"""
    for kind in ("domain", "ip"):
        sel = [r for r in results if r.feed.kind == kind and r.entries]
        counts: dict[str, int] = {}
        for r in sel:
            for e in r.entries:
                counts[e] = counts.get(e, 0) + 1
        for r in sel:
            r.unique = sum(1 for e in r.entries if counts[e] == 1)


SEEN_KEEP_DAYS = 90


def update_seen(cfg: Config, current: list[str], now: dt.datetime, write: bool = True) -> dict:
    """first/last time each blocked IP entry was in the feeds (kept 90 days after it vanished)."""
    p = cfg.state_dir / "ip_seen.json"
    seen: dict = {}
    if p.exists():
        try:
            seen = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            seen = {}
    stamp = now.strftime("%Y-%m-%d")
    for e in current:
        rec = seen.get(e)
        if rec:
            rec[1] = stamp
        else:
            seen[e] = [stamp, stamp]
    cutoff = (now - dt.timedelta(days=SEEN_KEEP_DAYS)).strftime("%Y-%m-%d")
    seen = {k: v for k, v in seen.items() if v[1] >= cutoff}
    if write:
        atomic_write(p, json.dumps(seen, separators=(",", ":")))
    return seen


# --------------------------------------------------------------------------- SQLite for lookup

def write_lookup_db(cfg: Config, domains: dict[str, list[Scored]], ips: list[Scored],
                    geo: geomod.Geo, allow_domains: dict[str, str], allow_nets: list, seen: dict | None = None) -> None:
    tmp = cfg.public_dir / "lookup.db.tmp"
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    con.executescript(
        """
        CREATE TABLE domains(value TEXT, category TEXT, score INT, feeds TEXT, status TEXT, note TEXT, wild INT DEFAULT 0);
        CREATE TABLE ips(network TEXT, version INT, score INT, feeds TEXT, status TEXT, note TEXT,
                         cc TEXT, asn INT, org TEXT, first_seen TEXT, last_seen TEXT);
        CREATE TABLE allow_domains(value TEXT, source TEXT);
        CREATE TABLE allow_nets(network TEXT, source TEXT);
        """
    )
    for cat, rows in domains.items():
        ew = effective_wilds(rows, allow_domains, cfg.wildcard)       # same rule as the published list
        con.executemany(
            "INSERT INTO domains VALUES (?,?,?,?,?,?,?)",
            ((s.value, cat, s.score, ",".join(sorted(s.feeds)), s.status, s.note, 1 if s.value in ew else 0)
             for s in rows),
        )
    ip_rows = []
    for s in ips:
        net = ipaddress.ip_network(s.value, strict=False)
        g = geo.lookup(str(net.network_address)) if geo.available else {"cc": None, "asn": None, "org": None}
        fs, ls = (seen or {}).get(s.value, (None, None))
        ip_rows.append((s.value, net.version, s.score, ",".join(sorted(s.feeds)), s.status, s.note,
                        g["cc"], g["asn"], g["org"], fs, ls))
    con.executemany("INSERT INTO ips VALUES (?,?,?,?,?,?,?,?,?,?,?)", ip_rows)
    con.executemany("INSERT INTO allow_domains VALUES (?,?)", allow_domains.items())
    con.executemany("INSERT INTO allow_nets VALUES (?,?)", ((str(n), src) for n, src in allow_nets))
    con.execute("CREATE INDEX i_domains ON domains(value)")
    con.commit()
    con.close()
    os.replace(tmp, cfg.public_dir / "lookup.db")


# --------------------------------------------------------------------------- Main flow

def run_build(cfg: Config, refresh_geo: bool = True, preview: bool = False) -> dict:
    """preview=True: compute everything but write nothing (cache, lists, state stay untouched)."""
    started = utcnow()
    t0 = time.monotonic()
    cfg.ensure_dirs()
    refresh_geo = refresh_geo and not preview
    cfg = settingsmod.effective(cfg)          # dashboard overlay (extra feeds, allow/block, weights)
    state = load_state(cfg)
    global _ACCEPT
    _ACCEPT = _load_accept(cfg) if not preview else set()

    geo_status: dict = {}
    if refresh_geo:
        try:
            geo_status = geomod.update_geo(cfg.geo_dir, cfg.user_agent)
        except Exception as e:  # geo is optional
            log.warning("Geo update failed: %s", e)
    geo = geomod.Geo(cfg.geo_dir)

    results = [collect_feed(cfg, f, state) for f in cfg.feeds]
    results += local_block_results(cfg)
    if cfg.extra_block:                       # manual blocks behave like a feed with a high weight
        results.append(FeedResult(Feed("manual-block", "-", "domain", settingsmod.CUSTOM_CATEGORY, weight=50),
                                  entries=set(cfg.extra_block), wild=set(cfg.extra_block)))   # always incl. subdomains

    # allowlist from file + allow feeds
    allow_domains: dict[str, str] = {d: "allowlist.txt" for d in cfg.allow_domains}
    allow_nets: list[tuple] = [(n, "allowlist.txt") for n in cfg.allow_nets]
    for r in results:
        if r.feed.kind == "allow_domain":
            allow_domains.update({d: r.feed.name for d in r.entries})
        elif r.feed.kind == "allow_ip":
            for e in r.entries:
                allow_nets.append((ipaddress.ip_network(e, strict=False), r.feed.name))

    # quarantine: hold back a changed feed that suddenly grew a lot or swallowed many allowlisted domains
    approvals = read_approvals(cfg)
    quarantine = state.setdefault("quarantine", {})
    for r in results:
        if r.pending is None:
            continue
        reason = None if r.feed.name in approvals else quarantine_reason(cfg, r, state, allow_domains)
        if reason:
            old = fetch.read_cache(cfg, r.feed) or ""
            q = quarantine.setdefault(r.feed.name, {"since": iso(started)})
            q.update(reason=reason, count=len(r.entries))
            r.wild = set()
            r.entries, r.state = parse_feed(old, r.feed.is_ip, r.wild), "quarantined"
            r.detail = f"held back ({reason}); approve it in the Feeds tab to use the new version"
            r.pending = None
        else:
            quarantine.pop(r.feed.name, None)
            if not preview:
                data, etag, lm = r.pending
                fetch.write_cache(cfg, r.feed, data, etag, lm)
    problems = [f"Feed {r.feed.name}: {r.detail}" for r in results if r.problem]

    compute_unique(results)
    domains = score_domains(cfg, results, allow_domains)
    ips, nonglobal = score_ips(cfg, results, [n for n, _ in allow_nets])
    seen = update_seen(cfg, [s.value for s in ips], started, write=not preview)

    files: list[dict] = []
    for cat, rows in sorted(domains.items()):
        blocked = domain_lines(rows, allow_domains, cfg.wildcard)
        files.append(publish(cfg, f"domains-{cat}.txt", blocked, started, f"Domains {cat}", dry=preview))
        files[-1].update(kind="domain", category=cat)

    blocked_ips = [s for s in ips if s.status == "blocked"]
    nets = [ipaddress.ip_network(s.value, strict=False) for s in blocked_ips]
    files.append(publish(cfg, "ips.txt", ip_lines(collapse(nets)), started, "IPs (v4+v6, collapsed)", dry=preview))
    files[-1].update(kind="ip", category=IP_CATEGORY)

    # highest score first; among equals the most recently first-seen (fresh threats) come first
    def rank(s):
        return (-s.score, "".join(str(9 - int(c)) if c.isdigit() else c for c in (seen.get(s.value) or ["0000-00-00"])[0]), s.value)

    v4 = sorted((s for s in blocked_ips if ":" not in s.value), key=rank)
    capped = [ipaddress.ip_network(s.value, strict=False) for s in v4[: cfg.unifi_max_entries]]
    files.append(publish(cfg, "ips-unifi.txt", ip_lines(collapse(capped)), started,
                         f"IPv4 for UniFi (max. {cfg.unifi_max_entries}, highest scores first)", dry=preview))
    files[-1].update(kind="ip", category=IP_CATEGORY)

    v6 = [ipaddress.ip_network(s.value, strict=False) for s in blocked_ips if ":" in s.value]
    files.append(publish(cfg, "ips-unifi6.txt", ip_lines(collapse(v6[: cfg.unifi_max_entries])), started,
                         f"IPv6 for UniFi (max. {cfg.unifi_max_entries})", dry=preview))
    files[-1].update(kind="ip", category=IP_CATEGORY)

    # DoH/encrypted-DNS server IPs: no scoring, own file and own UniFi group (blocked from every client except the Pi-holes)
    doh_nets = []
    for r in results:
        if r.feed.kind == "doh_ip":
            for e in r.entries:
                try:
                    n = ipaddress.ip_network(e, strict=False)
                except ValueError:
                    continue
                if n.version == 4 and n.is_global:
                    doh_nets.append(n)
    if any(r.feed.kind == "doh_ip" for r in results):
        files.append(publish(cfg, "ips-doh.txt", ip_lines(collapse(doh_nets)), started, "DoH / encrypted DNS server IPs (IPv4)", dry=preview))
        files[-1].update(kind="ip", category="doh")

    for f in files:
        if f["held"]:
            problems.append(f"{f['file']}: list would shrink sharply ({f['computed']} instead of {f['entries']}), keeping the old version")

    if preview:
        geo.close()
        return {"preview": True, "files": files, "problems": problems,
                "quarantined": {k: v for k, v in quarantine.items()}}

    if _ACCEPT:                                                   # one-time approval, used up by this build
        try:
            accept_path(cfg).unlink()
        except OSError:
            pass
        _ACCEPT = set()
    write_lookup_db(cfg, domains, ips, geo, allow_domains, allow_nets, seen)

    # update trend per feed
    for r in results:
        if r.state == "disabled":
            continue
        fs = state["feeds"].setdefault(r.feed.name, {"counts": []})
        if r.state == "ok" and r.entries:
            fs["last_count"] = len(r.entries)
            if r.allow_hits or r.feed.kind == "domain":
                fs["allow_hits"] = r.allow_hits or fs.get("allow_hits", 0)
        fs["counts"] = (fs.get("counts", []) + [len(r.entries)])[-TREND_LEN:]

    duration = time.monotonic() - t0
    data = stats.compute(cfg, results, domains, ips, nonglobal, files, geo, geo_status, state,
                         started, duration, problems)
    atomic_write(cfg.public_dir / "data.json", json.dumps(data, separators=(",", ":")))
    state["builds"] = state.get("builds", 0) + 1
    state["last_build"] = iso(started)
    atomic_write(cfg.state_dir / "state.json", json.dumps(state))
    if approvals:                                           # approvals are single-use
        atomic_write(_approvals_path(cfg), json.dumps(sorted(read_approvals(cfg) - approvals)))
    record_history(cfg, files, started)
    geo.close()
    notify.notify_if_changed(cfg, problems)
    log.info("Build finished in %.1fs, %d problems", duration, len(problems))
    return data
