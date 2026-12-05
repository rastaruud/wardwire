"""Build-Pipeline: laden, parsen, bewerten, Allowlist anwenden, veröffentlichen, Statistik."""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import fetch, geo as geomod, notify, stats
from .config import Config, Feed, IP_CATEGORY
from .parse import parse_feed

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

    @property
    def problem(self) -> bool:
        return self.state in ("cached", "rejected", "error")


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
            log.warning("state.json defekt, starte neu")
    return {"feeds": {}, "builds": 0}


# --------------------------------------------------------------------------- Feeds laden

def collect_feed(cfg: Config, feed: Feed, state: dict) -> FeedResult:
    if not feed.enabled:
        return FeedResult(feed, state="disabled")
    prev = (state.get("feeds", {}).get(feed.name) or {}).get("last_count")
    dl = fetch.download(cfg, feed)

    def from_cache(state_name: str, detail: str) -> FeedResult:
        text = fetch.read_cache(cfg, feed)
        if text is None:
            return FeedResult(feed, state="error", detail=detail + " (kein Cache vorhanden)")
        return FeedResult(feed, parse_feed(text, feed.is_ip), state=state_name, detail=detail)

    if dl.error:
        return from_cache("cached", f"Download fehlgeschlagen ({dl.error}), nutze Cache")
    if dl.not_modified:
        res = from_cache("ok", "unverändert")
        return res
    text = dl.data.decode("utf-8", errors="replace")
    entries = parse_feed(text, feed.is_ip)
    if not entries:
        return from_cache("rejected", "Antwort enthielt keine gültigen Einträge, nutze Cache")
    if prev and prev >= cfg.guard_min_entries and len(entries) < prev * (1 - cfg.shrink_guard):
        return from_cache("rejected", f"nur {len(entries)} statt {prev} Einträge, nutze Cache")
    fetch.write_cache(cfg, feed, dl.data, dl.etag, dl.last_modified)
    return FeedResult(feed, entries)


# --------------------------------------------------------------------------- Bewertung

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


def score_domains(cfg: Config, results: list[FeedResult], allow: dict[str, str]) -> dict[str, list[Scored]]:
    weights = {r.feed.name: r.feed.weight for r in results}
    per_cat: dict[str, dict[str, list[str]]] = {}
    for r in results:
        if r.feed.kind != "domain":
            continue
        idx = per_cat.setdefault(r.feed.category, {})
        for d in r.entries:
            idx.setdefault(d, []).append(r.feed.name)
    out: dict[str, list[Scored]] = {}
    for cat, idx in per_cat.items():
        min_score = cfg.min_score.get(cat, 1)
        rows = []
        for d, feeds in idx.items():
            score = sum(weights[f] for f in feeds)
            hit = domain_allowed(d, allow)
            if hit:
                rows.append(Scored(d, score, feeds, "allowlisted", hit))
            elif score < min_score:
                rows.append(Scored(d, score, feeds, "below_min"))
            else:
                rows.append(Scored(d, score, feeds, "blocked"))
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
        if not net.is_global:      # private, Loopback, CGNAT usw. nie sperren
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


# --------------------------------------------------------------------------- Veröffentlichen

def _read_entries(path: Path) -> set | None:
    if not path.exists():
        return None
    return {ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")}


def publish(cfg: Config, filename: str, lines: list[str], when: dt.datetime, desc: str) -> dict:
    """Schreibt eine Listen-Datei atomar. Bricht bei starkem Schrumpfen ab (behält die alte Datei)."""
    path = cfg.public_dir / filename
    prev = _read_entries(path)
    new = set(lines)
    info = {"file": filename, "desc": desc, "computed": len(new), "held": False,
            "added": 0, "removed": 0, "added_sample": [], "removed_sample": [], "changed": False}
    if prev is not None and len(prev) >= cfg.guard_min_entries and len(new) < len(prev) * (1 - cfg.shrink_guard):
        info.update(held=True, entries=len(prev), changed=False)
        log.warning("%s: neue Liste hat %d statt %d Einträge – alte Datei bleibt", filename, len(new), len(prev))
    elif prev is not None and prev == new:
        info["entries"] = len(new)
    else:
        header = f"# wardwire | {desc} | {len(new)} Einträge | erzeugt {iso(when)} UTC\n"
        atomic_write(path, header + "\n".join(sorted(lines)) + ("\n" if lines else ""))
        info["entries"] = len(new)
        info["changed"] = True
        if prev is not None:
            add, rem = sorted(new - prev), sorted(prev - new)
            info.update(added=len(add), removed=len(rem), added_sample=add[:50], removed_sample=rem[:50])
        else:
            info["added"] = len(new)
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


# --------------------------------------------------------------------------- SQLite für Lookup

def write_lookup_db(cfg: Config, domains: dict[str, list[Scored]], ips: list[Scored],
                    geo: geomod.Geo, allow_domains: dict[str, str], allow_nets: list) -> None:
    tmp = cfg.public_dir / "lookup.db.tmp"
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    con.executescript(
        """
        CREATE TABLE domains(value TEXT, category TEXT, score INT, feeds TEXT, status TEXT, note TEXT);
        CREATE TABLE ips(network TEXT, version INT, score INT, feeds TEXT, status TEXT, note TEXT,
                         cc TEXT, asn INT, org TEXT);
        CREATE TABLE allow_domains(value TEXT, source TEXT);
        CREATE TABLE allow_nets(network TEXT, source TEXT);
        """
    )
    for cat, rows in domains.items():
        con.executemany(
            "INSERT INTO domains VALUES (?,?,?,?,?,?)",
            ((s.value, cat, s.score, ",".join(sorted(s.feeds)), s.status, s.note) for s in rows),
        )
    ip_rows = []
    for s in ips:
        net = ipaddress.ip_network(s.value, strict=False)
        g = geo.lookup(str(net.network_address)) if geo.available else {"cc": None, "asn": None, "org": None}
        ip_rows.append((s.value, net.version, s.score, ",".join(sorted(s.feeds)), s.status, s.note,
                        g["cc"], g["asn"], g["org"]))
    con.executemany("INSERT INTO ips VALUES (?,?,?,?,?,?,?,?,?)", ip_rows)
    con.executemany("INSERT INTO allow_domains VALUES (?,?)", allow_domains.items())
    con.executemany("INSERT INTO allow_nets VALUES (?,?)", ((str(n), src) for n, src in allow_nets))
    con.execute("CREATE INDEX i_domains ON domains(value)")
    con.commit()
    con.close()
    os.replace(tmp, cfg.public_dir / "lookup.db")


# --------------------------------------------------------------------------- Hauptablauf

def run_build(cfg: Config, refresh_geo: bool = True) -> dict:
    started = utcnow()
    t0 = time.monotonic()
    cfg.ensure_dirs()
    state = load_state(cfg)

    geo_status: dict = {}
    if refresh_geo:
        try:
            geo_status = geomod.update_geo(cfg.geo_dir, cfg.user_agent)
        except Exception as e:  # Geo ist optional
            log.warning("Geo-Update fehlgeschlagen: %s", e)
    geo = geomod.Geo(cfg.geo_dir)

    results = [collect_feed(cfg, f, state) for f in cfg.feeds]
    problems = [f"Feed {r.feed.name}: {r.detail}" for r in results if r.problem]

    # Allowlist aus Datei + Allow-Feeds
    allow_domains: dict[str, str] = {d: "allowlist.txt" for d in cfg.allow_domains}
    allow_nets: list[tuple] = [(n, "allowlist.txt") for n in cfg.allow_nets]
    for r in results:
        if r.feed.kind == "allow_domain":
            allow_domains.update({d: r.feed.name for d in r.entries})
        elif r.feed.kind == "allow_ip":
            for e in r.entries:
                allow_nets.append((ipaddress.ip_network(e, strict=False), r.feed.name))

    domains = score_domains(cfg, results, allow_domains)
    ips, nonglobal = score_ips(cfg, results, [n for n, _ in allow_nets])

    files: list[dict] = []
    for cat, rows in sorted(domains.items()):
        blocked = [s.value for s in rows if s.status == "blocked"]
        files.append(publish(cfg, f"domains-{cat}.txt", blocked, started, f"Domains {cat}"))
        files[-1].update(kind="domain", category=cat)

    blocked_ips = [s for s in ips if s.status == "blocked"]
    nets = [ipaddress.ip_network(s.value, strict=False) for s in blocked_ips]
    files.append(publish(cfg, "ips.txt", ip_lines(collapse(nets)), started, "IPs (v4+v6, zusammengefasst)"))
    files[-1].update(kind="ip", category=IP_CATEGORY)

    v4 = sorted((s for s in blocked_ips if ":" not in s.value), key=lambda s: (-s.score, s.value))
    capped = [ipaddress.ip_network(s.value, strict=False) for s in v4[: cfg.unifi_max_entries]]
    files.append(publish(cfg, "ips-unifi.txt", ip_lines(collapse(capped)), started,
                         f"IPv4 für UniFi (max. {cfg.unifi_max_entries}, höchste Scores zuerst)"))
    files[-1].update(kind="ip", category=IP_CATEGORY)

    write_lookup_db(cfg, domains, ips, geo, allow_domains, allow_nets)

    for f in files:
        if f["held"]:
            problems.append(f"{f['file']}: Liste würde stark schrumpfen ({f['computed']} statt {f['entries']}), alte Version bleibt")

    # Trend je Feed fortschreiben
    for r in results:
        if r.state == "disabled":
            continue
        fs = state["feeds"].setdefault(r.feed.name, {"counts": []})
        if r.state == "ok" and r.entries:
            fs["last_count"] = len(r.entries)
        fs["counts"] = (fs.get("counts", []) + [len(r.entries)])[-TREND_LEN:]

    duration = time.monotonic() - t0
    data = stats.compute(cfg, results, domains, ips, nonglobal, files, geo, geo_status, state,
                         started, duration, problems)
    atomic_write(cfg.public_dir / "data.json", json.dumps(data, separators=(",", ":")))
    state["builds"] = state.get("builds", 0) + 1
    state["last_build"] = iso(started)
    atomic_write(cfg.state_dir / "state.json", json.dumps(state))
    geo.close()
    notify.notify_if_changed(cfg, problems)
    log.info("Build fertig in %.1fs, %d Probleme", duration, len(problems))
    return data
