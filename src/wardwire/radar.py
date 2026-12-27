"""Live radar (0.18.0): the newest DNS queries of all Pi-holes, with allowed/blocked, the reason and the country.

One shared buffer: no matter how many browsers watch, the Pi-holes are asked at most once every MIN_GAP seconds.
Browsers ask for `after=<seq>` and get only what is new. Needs the admin role (client names are in the data).
"""
from __future__ import annotations

import collections
import socket
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from . import geo as geomod
from . import rules as rulesmod
from .pihole import PiholeError

MIN_GAP = 4.0               # seconds between two reads of the Pi-holes, whatever the number of browsers
PAGE = 500                  # queries per node and read; more than that in one gap is reported as "truncated"
KEEP = 1500                 # events kept
SEED = 300                  # first read: the last 5 minutes
RESOLVE_PER_READ = 30       # new domains looked up per read
CC_TTL, MISS_TTL = 6 * 3600, 600

BLOCKED = ("GRAVITY", "REGEX", "DENYLIST", "EXTERNAL_BLOCKED", "SPECIAL_DOMAIN")
SKIP = ("UNKNOWN", "IN_PROGRESS")


def classify(status: str) -> tuple[str, str]:
    """(allowed|blocked|skip, how): how is list, regex, exact, upstream, special or ''."""
    st = (status or "").upper()
    if st in SKIP:
        return "skip", ""
    if st.startswith("GRAVITY"):
        return "blocked", "list"
    if st.startswith("REGEX"):
        return "blocked", "regex"
    if st.startswith("DENYLIST"):
        return "blocked", "exact"
    if st.startswith("EXTERNAL_BLOCKED"):
        return "blocked", "upstream"
    if st.startswith("SPECIAL_DOMAIN"):
        return "blocked", "special"
    return "allowed", ""


def _client(c) -> str:
    if isinstance(c, dict):
        return str(c.get("name") or c.get("ip") or "")[:80]
    return str(c or "")[:80]


class Radar:
    def __init__(self, cluster):
        self.cl = cluster
        self.lock = threading.Lock()
        self.buf: collections.deque = collections.deque(maxlen=KEEP)
        self.seq = 0
        self.last = 0.0                  # monotonic time of the last read
        self.cursor: dict[str, float] = {}
        self.seen: collections.deque = collections.deque(maxlen=4000)
        self.seen_set: set = set()
        self.cc: dict[str, tuple[float, str | None]] = {}
        self.lists: dict[str, tuple[float, dict]] = {}
        self.errors: list[str] = []
        self.truncated = False

    # ---- helpers
    def _list_names(self, node) -> dict:
        c = self.lists.get(node.name)
        if c and time.monotonic() - c[0] < 600:
            return c[1]
        names: dict = {}
        try:
            for it in node.get("/api/lists").get("lists", []):
                if it.get("id") is not None:
                    names[it["id"]] = str(it.get("address") or "")[:120]
        except (PiholeError, urllib.error.URLError, OSError, ValueError):
            pass
        self.lists[node.name] = (time.monotonic(), names)
        return names

    def _resolve(self, domains: list[str]) -> None:
        """Country of a domain (first IPv4 address, DB-IP). New names only, capped, short timeout."""
        geo = geomod.Geo(self.cl.geo_dir) if getattr(self.cl, "geo_dir", None) else None
        if not geo or not geo.available:
            if geo:
                geo.close()
            return
        now = time.monotonic()
        todo = [d for d in dict.fromkeys(domains)
                if d not in self.cc or now - self.cc[d][0] > (CC_TTL if self.cc[d][1] else MISS_TTL)][:RESOLVE_PER_READ]

        def one(dom):
            try:
                ip = socket.getaddrinfo(dom, None, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
            except OSError:
                return dom, None
            if ip.startswith(("0.", "127.", "10.", "192.168.")):
                return dom, None
            return dom, (geo.lookup(ip) or {}).get("cc")
        try:
            if todo:
                with ThreadPoolExecutor(max_workers=12) as ex:
                    futs = [ex.submit(one, d) for d in todo]
                    t_end = time.monotonic() + 4
                    for f in futs:
                        try:
                            dom, cc = f.result(timeout=max(0.1, t_end - time.monotonic()))
                            self.cc[dom] = (now, cc)
                        except Exception:
                            pass
                if len(self.cc) > 5000:
                    for k in list(self.cc)[:1000]:
                        self.cc.pop(k, None)
        finally:
            geo.close()

    def _rule_ref(self, r: dict) -> dict:
        return {"type": r["type"], "kind": r["kind"], "domain": r["domain"], "enabled": r["enabled"], "ours": r["ours"], "comment": r["comment"]}

    # ---- one read of all Pi-holes
    def refresh(self, force: bool = False) -> None:
        with self.lock:
            if not force and time.monotonic() - self.last < MIN_GAP:
                return
            self.last = time.monotonic()
        now = time.time()
        try:
            rules = self.cl.rules_merged()["rules"]
        except Exception:
            rules = []
        raw = []
        errors = []
        truncated = False
        for n in self.cl.nodes:
            since = self.cursor.get(n.name) or now - SEED
            try:
                res = n.get(f"/api/queries?from={int(since) - 1}&length={PAGE}")
            except (PiholeError, urllib.error.URLError, OSError, ValueError) as e:
                errors.append(f"{n.name}: {str(getattr(e, 'reason', e))[:100]}")
                continue
            qs = res.get("queries", []) or []
            if len(qs) >= PAGE:
                truncated = True
            newest = since
            names = self._list_names(n)
            for q in qs:
                try:
                    t = float(q.get("time"))
                except (TypeError, ValueError):
                    continue
                key = (n.name, q.get("id"), t, q.get("domain"))
                newest = max(newest, t)
                if key in self.seen_set:
                    continue
                self.seen.append(key)
                self.seen_set.add(key)
                if len(self.seen_set) > 4200:
                    self.seen_set = set(self.seen)
                raw.append((t, n.name, q, names))
            self.cursor[n.name] = newest
        raw.sort(key=lambda x: x[0])
        allowed_domains = []
        evs = []
        for t, node, q, names in raw:
            kind, how = classify(q.get("status"))
            dom = str(q.get("domain") or "").lower().rstrip(".")
            if kind == "skip" or not dom:
                continue
            ev = {"t": round(t, 3), "node": node, "domain": dom, "client": _client(q.get("client")), "status": str(q.get("status") or ""),
                  "s": "b" if kind == "blocked" else "a", "how": how, "why": None, "rule": None, "cc": None, "type": q.get("type")}
            hit_name = str(q.get("cname") or dom).lower().rstrip(".")
            if kind == "blocked":
                if how == "list":
                    lid = q.get("list_id")
                    ev["why"] = {"list_id": lid, "list": names.get(lid) if lid is not None else None}
                elif how in ("regex", "exact"):
                    for r in rules:
                        if r["type"] == "deny" and r["kind"] == how and r["enabled"] and rulesmod.rule_matches(r["kind"], r["domain"], hit_name):
                            ev["rule"] = self._rule_ref(r)
                            break
            else:
                allowed_domains.append(dom)
                for r in rules:
                    if r["type"] == "allow" and r["enabled"] and rulesmod.rule_matches(r["kind"], r["domain"], dom):
                        ev["rule"] = self._rule_ref(r)
                        break
            evs.append(ev)
        if allowed_domains:
            self._resolve(allowed_domains)
        with self.lock:
            for ev in evs:
                if ev["s"] == "a":
                    c = self.cc.get(ev["domain"])
                    ev["cc"] = c[1] if c else None
                self.seq += 1
                ev["seq"] = self.seq
                self.buf.append(ev)
            self.errors = errors
            self.truncated = truncated

    def events(self, after: int = 0, limit: int = 1000) -> dict:
        self.refresh()
        with self.lock:
            evs = [e for e in self.buf if e["seq"] > after]
            if after <= 0:
                evs = evs[-80:]                    # first call: a short replay, not 5 minutes at once
            evs = evs[-limit:]
            return {"seq": self.seq, "events": evs, "errors": list(self.errors), "truncated": self.truncated,
                    "nodes": [n.name for n in self.cl.nodes], "server_time": time.time(), "geo": self._geo_ok()}

    def _geo_ok(self) -> bool:
        if not getattr(self.cl, "geo_dir", None):
            return False
        g = geomod.Geo(self.cl.geo_dir)
        try:
            return bool(g.available)
        finally:
            g.close()
