"""Dashboard statistics (data.json)."""
from __future__ import annotations

import datetime as dt
import ipaddress
from collections import Counter

from . import __version__
from .config import Config


def _overlap(results, is_ip: bool) -> dict:
    sel = [r for r in results if r.feed.kind == ("ip" if is_ip else "domain") and r.entries]
    names = [r.feed.name for r in sel]
    matrix = []
    for a in sel:
        row = []
        for b in sel:
            if a is b:
                row.append(None)
                continue
            inter = len(a.entries & b.entries) if len(a.entries) <= len(b.entries) else len(b.entries & a.entries)
            row.append(round(100 * inter / len(a.entries), 1))
        matrix.append(row)
    return {"feeds": names, "matrix": matrix}


def _top(counter: Counter, n: int) -> list[tuple]:
    return counter.most_common(n)


def compute(cfg, results, domains, ips, nonglobal, files, geo, geo_status, state, started, duration, problems) -> dict:
    now = started
    nxt = now + dt.timedelta(hours=cfg.interval_hours)

    # --- IPs
    ip_status = Counter(s.status for s in ips)
    blocked_ips = [s for s in ips if s.status == "blocked"]
    cc_counter: Counter = Counter()
    asn_counter: Counter = Counter()
    asn_meta: dict = {}
    cc_asn: dict = {}
    cc_feed: dict = {}
    if geo.available:
        for s in blocked_ips:
            first = str(ipaddress.ip_network(s.value, strict=False).network_address)
            g = geo.lookup(first)
            if g["cc"]:
                cc_counter[g["cc"]] += 1
                for fn in s.feeds:
                    cc_feed.setdefault(g["cc"], Counter())[fn] += 1
                if g["asn"]:
                    cc_asn.setdefault(g["cc"], Counter())[(g["asn"], g["org"])] += 1
            if g["asn"]:
                asn_counter[g["asn"]] += 1
                asn_meta[g["asn"]] = (g["org"], g["cc"])
    corro = Counter(min(len(s.feeds), 4) for s in blocked_ips)

    # --- Domains
    cat_stats = {}
    all_blocked: set = set()
    dom_corro: Counter = Counter()
    for cat, rows in domains.items():
        c = Counter(s.status for s in rows)
        cat_stats[cat] = {"blocked": c["blocked"], "allowlisted": c["allowlisted"], "below_min": c["below_min"]}
        for s in rows:
            if s.status == "blocked":
                all_blocked.add(s.value)
                dom_corro[min(len(s.feeds), 4)] += 1
    tld = Counter(d.rsplit(".", 1)[-1] for d in all_blocked)

    feeds = []
    for r in results:
        hist = (state.get("feeds", {}).get(r.feed.name) or {}).get("counts", [])
        feeds.append({
            "name": r.feed.name, "kind": r.feed.kind, "category": r.feed.category,
            "weight": r.feed.weight, "enabled": r.feed.enabled, "state": r.state, "detail": r.detail,
            "entries": len(r.entries), "unique": getattr(r, "unique", 0), "trend": hist,
        })

    return {
        "version": __version__,
        "generated": now.isoformat(timespec="seconds"),
        "next_build": nxt.isoformat(timespec="seconds"),
        "interval_hours": cfg.interval_hours,
        "duration_s": round(duration, 1),
        "geo": {"available": geo.available, "status": geo_status},
        "totals": {
            "ip_indicators": ip_status["blocked"],
            "domains": len(all_blocked),
            "countries": len(cc_counter),
            "networks": len(asn_counter),
        },
        "ips": {
            "blocked": ip_status["blocked"], "allowlisted": ip_status["allowlisted"],
            "below_min": ip_status["below_min"], "nonglobal_dropped": nonglobal,
            "countries": [{"cc": k, "count": v} for k, v in cc_counter.most_common()],
            # 0.18.0: what is behind a country (top networks and feeds), for the click on the map
            "by_country": {cc: {"asns": [{"asn": a, "org": o, "count": n} for (a, o), n in cc_asn.get(cc, Counter()).most_common(6)],
                                "feeds": [{"name": f, "count": n} for f, n in cc_feed.get(cc, Counter()).most_common(6)]}
                           for cc, _ in cc_counter.most_common(60)},
            "asns": [{"asn": a, "org": asn_meta[a][0], "cc": asn_meta[a][1], "count": n}
                     for a, n in asn_counter.most_common(10)],
            "corroboration": {str(k): corro.get(k, 0) for k in (1, 2, 3, 4)},
        },
        "domains": {
            "categories": cat_stats,
            "corroboration": {str(k): dom_corro.get(k, 0) for k in (1, 2, 3, 4)},
            "tlds": [{"tld": k, "count": v} for k, v in tld.most_common(10)],
        },
        "feeds": feeds,
        "min_score": dict(cfg.min_score),
        "overlap": {"ip": _overlap(results, True), "domain": _overlap(results, False)},
        "files": files,
        "clients": cfg.clients,
        "problems": problems,
    }
