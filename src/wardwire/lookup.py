"""Lookup in the SQLite database written by build.py (domain or IP/CIDR)."""
from __future__ import annotations

import ipaddress
import re
import sqlite3
import threading
from pathlib import Path
from urllib.parse import urlparse

from .geo import Geo

MAX_QUERY_LEN = 300


def normalize(q: str) -> str:
    q = q.strip().lower()
    if "://" in q:
        q = urlparse(q).hostname or q
    elif "/" in q and not _is_net(q):
        q = q.split("/", 1)[0]
    return q.strip().rstrip(".")


def _is_net(q: str) -> bool:
    try:
        ipaddress.ip_network(q, strict=False)
        return True
    except ValueError:
        return False


class Lookup:
    def __init__(self, public_dir: Path, geo_dir: Path):
        self.db_path = public_dir / "lookup.db"
        self.geo_dir = geo_dir
        self._lock = threading.Lock()
        self._mtime = 0.0
        self._nets: list = []
        self._allow_nets: list = []
        self._geo: Geo | None = None

    def _reload_if_needed(self) -> bool:
        if not self.db_path.exists():
            return False
        m = self.db_path.stat().st_mtime
        if m == self._mtime:
            return True
        with self._lock:
            if m == self._mtime:
                return True
            con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            try:
                rows = con.execute("SELECT network, score, feeds, status, note, cc, asn, org, first_seen, last_seen FROM ips").fetchall()
            except sqlite3.OperationalError:          # database written by an older version: no first/last seen yet
                rows = [r + (None, None) for r in con.execute("SELECT network, score, feeds, status, note, cc, asn, org FROM ips")]
            self._nets = [(ipaddress.ip_network(r[0], strict=False), r) for r in rows]
            self._allow_nets = [(ipaddress.ip_network(n, strict=False), s)
                                for n, s in con.execute("SELECT network, source FROM allow_nets")]
            con.close()
            if self._geo:
                self._geo.close()
            self._geo = Geo(self.geo_dir)
            self._mtime = m
        return True

    def query(self, raw: str) -> dict:
        if len(raw) > MAX_QUERY_LEN:
            return {"error": "Input too long"}
        q = normalize(raw)
        if not q:
            return {"error": "Please enter an IP address or domain"}
        if not self._reload_if_needed():
            return {"error": "No build available yet"}
        if not _is_net(q):
            if re.fullmatch(r"[0-9.]+", q) or ":" in q:   # looks like an IP but is not a valid one
                return {"error": f"'{q}' is not a valid IP address"}
            return self._domain(q)
        return self._ip(q)

    # -- domain
    def _domain(self, d: str) -> dict:
        parts = d.split(".")
        cands = [".".join(parts[i:]) for i in range(len(parts) - 1)] or [d]
        if len(parts) > 1 and parts[-1] not in cands:
            cands.append(parts[-1])                     # a whole top-level domain can be blocked as a wildcard (||tld^)
        con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        try:
            ph = ",".join("?" * len(cands))
            try:
                rows = con.execute(
                    f"SELECT value, category, score, feeds, status, note, wild FROM domains WHERE value IN ({ph})", cands
                ).fetchall()
            except sqlite3.OperationalError:            # database written by an older version: no wildcard flag yet
                rows = [r + (0,) for r in con.execute(
                    f"SELECT value, category, score, feeds, status, note FROM domains WHERE value IN ({ph})", cands)]
            allow = con.execute(f"SELECT value, source FROM allow_domains WHERE value IN ({ph})", cands).fetchall()
        finally:
            con.close()
        matches = [{"value": v, "exact": v == d, "category": c, "score": s, "feeds": f.split(","),
                    "status": st, "note": n, "wild": bool(w)} for v, c, s, f, st, n, w in rows]
        via = next((m["value"] for m in sorted(matches, key=lambda m: -len(m["value"]))
                    if not m["exact"] and m["status"] == "blocked" and m["wild"]), None)
        statuses = {m["status"] for m in matches if m["exact"]}
        if "blocked" in statuses:
            verdict = "blocked"
        elif "allowlisted" in statuses or allow:
            verdict = "allowlisted"
        elif via:                           # a wildcard parent (||parent^) blocks every subdomain
            verdict = "blocked"
        elif "below_min" in statuses:
            verdict = "below_min"
        elif any(m["status"] == "blocked" for m in matches):
            verdict = "parent_listed"           # parent is listed as an exact entry only: subdomains are not covered
        else:
            verdict = "not_listed"
        res = {"query": d, "type": "domain", "verdict": verdict, "matches": matches,
               "allow": [{"value": v, "source": s} for v, s in allow]}
        if verdict == "blocked" and via and "blocked" not in statuses:
            res["via"] = via
        return res

    # -- IP
    def _ip(self, q: str) -> dict:
        net = ipaddress.ip_network(q, strict=False)
        hits = []
        for n, r in self._nets:
            if n.version == net.version and n.overlaps(net):
                hits.append({"network": r[0], "score": r[1], "feeds": r[2].split(","), "status": r[3],
                             "note": r[4], "cc": r[5], "asn": r[6], "org": r[7],
                             "first_seen": r[8], "last_seen": r[9]})
        allow = [{"network": str(a), "source": s} for a, s in self._allow_nets
                 if a.version == net.version and a.overlaps(net)]
        statuses = {h["status"] for h in hits}
        if "blocked" in statuses:
            verdict = "blocked"
        elif "allowlisted" in statuses or allow:
            verdict = "allowlisted"
        elif "below_min" in statuses:
            verdict = "below_min"
        elif not net.is_global:
            verdict = "not_public"
        else:
            verdict = "not_listed"
        geo = {"cc": None, "asn": None, "org": None}
        if net.num_addresses == 1 or net.prefixlen < net.max_prefixlen:
            geo = (self._geo.lookup(str(net.network_address)) if self._geo and self._geo.available else geo)
        return {"query": q, "type": "ip", "verdict": verdict, "matches": hits[:50],
                "truncated": len(hits) > 50, "allow": allow, "geo": geo}
