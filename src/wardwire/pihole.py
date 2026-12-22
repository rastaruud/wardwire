"""Read-only status of the Pi-hole nodes (v6 API) plus the keepalived VIP holder.

Env:
  PIHOLE_1_URL, PIHOLE_2_URL   e.g. http://10.0.0.29   (names via PIHOLE_1_NAME / PIHOLE_2_NAME)
  PIHOLE_VIP_URL               e.g. http://10.0.0.8
  PIHOLE_PASSWORD              web/API password (PIHOLE_1_PASSWORD / PIHOLE_2_PASSWORD override per node).
                               Use an *app password* (Settings > Web interface / API > Configure app password).

Reads only, except for the explicit actions (blocking on/off, gravity, group assignment, wardwire-tagged domain rules).
"""
from __future__ import annotations

import json
import logging
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

from . import rules as rulesmod

log = logging.getLogger("wardwire.pihole")
CACHE_SECONDS = 20
TIMEOUT = 6


def _ctx(verify: bool) -> ssl.SSLContext | None:
    if verify:
        return None
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


class PiholeError(Exception):
    pass


class Node:
    def __init__(self, name: str, url: str, password, verify_tls: bool = True, desc: str = ""):
        self.name, self.url, self.password = name, url.rstrip("/"), password
        self.desc = desc
        self._ctx = _ctx(verify_tls)
        self._sid: str | None = None
        self._lock = threading.Lock()

    def _open(self, method: str, path: str, body: dict | None = None, sid: str | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data:
            req.add_header("Content-Type", "application/json")
        if sid:
            req.add_header("sid", sid)
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=self._ctx) as r:
            raw = r.read(4_000_000)
            return json.loads(raw) if raw else {}

    def _login(self) -> None:
        if not self.password or (isinstance(self.password, (list, tuple)) and not any(self.password)):   # no password: no sid needed
            self._sid = ""
            return
        # the VIP may land on either node, so it tries the password of each node
        pws = self.password if isinstance(self.password, (list, tuple)) else [self.password]
        for pw in pws:
            try:
                res = self._open("POST", "/api/auth", {"password": pw})
            except urllib.error.HTTPError as e:
                if e.code in (400, 401, 403):
                    continue
                raise PiholeError(f"login failed: HTTP {e.code}") from e
            sess = res.get("session") or {}
            if sess.get("valid") and sess.get("sid"):
                self._sid = sess["sid"]
                return
        raise PiholeError("login rejected (wrong password? 2FA enabled? use an app password)")

    def get(self, path: str):
        with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    self._login()
                try:
                    return self._open("GET", path, sid=self._sid or None)
                except urllib.error.HTTPError as e:
                    if e.code == 401 and attempt == 1:
                        self._sid = None
                        continue
                    raise PiholeError(f"HTTP {e.code} on {path}") from e
        raise PiholeError("unreachable")

    def close(self) -> None:
        with self._lock:
            if self._sid:
                try:
                    self._open("DELETE", "/api/auth", sid=self._sid)
                except Exception:
                    pass
            self._sid = None

    # ---- one node
    def status(self, top: int = 10) -> dict:
        out: dict = {"name": self.name, "desc": self.desc, "url": self.url, "online": False}
        t0 = time.monotonic()
        try:
            summ = self.get("/api/stats/summary")
            blocking = self.get("/api/dns/blocking")
            ver = self.get("/api/info/version")
            host = self.get("/api/info/host")
            lists = self.get("/api/lists")
            topd = self.get(f"/api/stats/top_domains?blocked=true&count={top}")
            topc = self.get(f"/api/stats/top_clients?blocked=true&count={top}")
        except (PiholeError, urllib.error.URLError, OSError, ValueError) as e:
            out["error"] = str(getattr(e, "reason", e))[:200]
            return out
        q = summ.get("queries") or {}
        g = summ.get("gravity") or {}
        v = (ver.get("version") or {})
        out.update(
            online=True,
            latency_ms=round((time.monotonic() - t0) * 1000),
            blocking=blocking.get("blocking"),
            blocking_timer=blocking.get("timer"),
            queries=q.get("total", 0), blocked=q.get("blocked", 0),
            percent_blocked=round(float(q.get("percent_blocked") or 0), 1),
            unique_domains=q.get("unique_domains", 0), cached=q.get("cached", 0), forwarded=q.get("forwarded", 0),
            clients_active=(summ.get("clients") or {}).get("active", 0),
            gravity=g.get("domains_being_blocked", 0), gravity_updated=g.get("last_update", 0),
            version={"core": ((v.get("core") or {}).get("local") or {}).get("version"),
                     "ftl": ((v.get("ftl") or {}).get("local") or {}).get("version"),
                     "web": ((v.get("web") or {}).get("local") or {}).get("version")},
            hostname=(((host.get("host") or {}).get("uname")) or {}).get("nodename"),
            lists=sorted(item.get("address", "") for item in lists.get("lists", []) if item.get("enabled", True)),
            top_domains=[{"domain": d.get("domain"), "count": d.get("count", 0)} for d in topd.get("domains", [])],
            top_clients=[{"name": c.get("name") or c.get("ip"), "ip": c.get("ip"), "count": c.get("count", 0)}
                         for c in topc.get("clients", [])],
        )
        return out

    def security_hits(self, domains: list[str], since: float, per_domain: int = 100) -> Counter:
        """Count queries per client for the given (security-list) domains since a timestamp."""
        hits: Counter = Counter()
        for d in domains:
            try:
                res = self.get(f"/api/queries?domain={urllib.request.quote(d, safe='.-')}&from={int(since)}&length={per_domain}")
            except (PiholeError, urllib.error.URLError, OSError, ValueError):
                continue
            for item in res.get("queries", []):
                c = item.get("client") or {}
                hits[(c.get("name") or c.get("ip") or "?")] += 1
        return hits


    # ---- actions (write) and extra data
    def post(self, path: str, body: dict | None = None):
        with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    self._login()
                try:
                    return self._open("POST", path, body if body is not None else {}, sid=self._sid or None)
                except urllib.error.HTTPError as e:
                    if e.code == 401 and attempt == 1:
                        self._sid = None
                        continue
                    raise PiholeError(f"HTTP {e.code} on {path}") from e
        raise PiholeError("unreachable")

    def set_blocking(self, enabled: bool, minutes: int | None = None) -> dict:
        body: dict = {"blocking": bool(enabled)}
        if not enabled and minutes:
            body["timer"] = int(minutes) * 60
        return self.post("/api/dns/blocking", body)

    def run_gravity(self, timeout: int = 900) -> str:
        """Runs `pihole -g` (streamed text). Returns the last lines of the output."""
        with self._lock:
            if self._sid is None:
                self._login()
            req = urllib.request.Request(self.url + "/api/action/gravity", data=b"", method="POST")
            if self._sid:
                req.add_header("sid", self._sid)
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as r:
                    text = r.read(2_000_000).decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                raise PiholeError("a gravity run is already in progress" if e.code == 409 else f"HTTP {e.code}") from e
        return "\n".join(text.strip().splitlines()[-12:])

    def put(self, path: str, body: dict):
        with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    self._login()
                try:
                    return self._open("PUT", path, body, sid=self._sid or None)
                except urllib.error.HTTPError as e:
                    if e.code == 401 and attempt == 1:
                        self._sid = None
                        continue
                    raise PiholeError(f"HTTP {e.code} on {path}") from e
        raise PiholeError("unreachable")

    def groups_view(self) -> dict:
        g = self.get("/api/groups").get("groups", [])
        c = self.get("/api/clients").get("clients", [])
        lists = self.get("/api/lists").get("lists", [])
        return {"groups": [{"id": x["id"], "name": x["name"], "enabled": x.get("enabled", True)} for x in g],
                "clients": [{"client": x["client"], "name": x.get("name"), "comment": x.get("comment"), "groups": x.get("groups", [])} for x in c],
                "lists": [{"address": x["address"], "comment": x.get("comment"), "groups": x.get("groups", []),
                           "enabled": x.get("enabled", True), "type": x.get("type", "block")} for x in lists]}

    def set_client_groups(self, client: str, group_ids: list[int], comment) -> None:
        self.put("/api/clients/" + urllib.request.quote(client, safe=""), {"comment": comment, "groups": group_ids})

    def set_list_groups(self, address: str, group_ids: list[int], comment, enabled: bool, ltype: str) -> None:
        self.put("/api/lists/" + urllib.request.quote(address, safe="") + "?type=" + ltype,
                 {"comment": comment, "type": ltype, "groups": group_ids, "enabled": enabled})

    def top_permitted(self, n: int = 100) -> list[dict]:
        return self.get(f"/api/stats/top_domains?blocked=false&count={n}").get("domains", [])

    def history(self) -> list[dict]:
        return self.get("/api/history").get("history", [])

    def gravity_domains(self, since: float, n: int = 5000) -> set[str]:
        res = self.get(f"/api/queries?status=GRAVITY&from={int(since)}&length={n}")
        return {q.get("domain") for q in res.get("queries", []) if q.get("domain")}


    # ---- domain rules (allow/deny x exact/regex) and query counts
    def delete(self, path: str):
        with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    self._login()
                try:
                    return self._open("DELETE", path, sid=self._sid or None)
                except urllib.error.HTTPError as e:
                    if e.code == 401 and attempt == 1:
                        self._sid = None
                        continue
                    raise PiholeError(f"HTTP {e.code} on {path}") from e
        raise PiholeError("unreachable")

    def rules_list(self) -> list[dict]:
        out = []
        for d in self.get("/api/domains").get("domains", []):
            out.append({"id": d.get("id"), "type": d.get("type"), "kind": d.get("kind"), "domain": d.get("domain"),
                        "comment": d.get("comment"), "groups": d.get("groups", []), "enabled": d.get("enabled", True)})
        return out

    def rule_add(self, rtype: str, kind: str, domain: str, comment: str, group_ids: list[int]) -> None:
        self.post(f"/api/domains/{rtype}/{kind}", {"domain": [domain], "comment": comment, "groups": group_ids, "enabled": True})

    def rule_delete(self, rtype: str, kind: str, domain: str) -> None:
        self.delete(f"/api/domains/{rtype}/{kind}/" + urllib.request.quote(domain, safe=""))

    def rule_update(self, rtype: str, kind: str, domain: str, body: dict) -> None:
        """PUT /api/domains/{type}/{kind}/{domain}: comment, groups, enabled, and (optionally) type/kind to move the entry."""
        self.put(f"/api/domains/{rtype}/{kind}/" + urllib.request.quote(domain, safe=""), body)

    def count_queries(self, pattern: str, since: int, until: int | None = None) -> int | None:
        """Number of logged queries for a domain (wildcards * allowed) in a time window, or None if unknown."""
        path = f"/api/queries?domain={urllib.request.quote(pattern, safe='.-*_')}&from={int(since)}&length=1"
        if until:
            path += f"&until={int(until)}"
        res = self.get(path)
        n = res.get("recordsFiltered")
        return int(n) if isinstance(n, int) else None

    def scan_queries(self, since: int, pages: int = 10, length: int = 1000):
        """Yields the domains of the logged queries since a timestamp, newest first (bounded by pages x length)."""
        cursor = None
        for _ in range(pages):
            path = f"/api/queries?from={int(since)}&length={length}" + (f"&cursor={cursor}" if cursor else "")
            res = self.get(path)
            qs = res.get("queries", [])
            for q in qs:
                if q.get("domain"):
                    yield q["domain"]
            cursor = res.get("cursor")
            if not qs or not cursor or len(qs) < length:
                return

    def retention_days(self) -> int | None:
        try:
            v = (self.get("/api/config/database").get("config", {}).get("database", {}) or {}).get("maxDBdays")
            return int(v) if v is not None else None
        except (PiholeError, urllib.error.URLError, OSError, ValueError, TypeError):
            return None


def nodes_from_env(env=None) -> tuple[list[Node], Node | None]:
    env = os.environ if env is None else env
    verify = env.get("PIHOLE_VERIFY_TLS", "true").lower() not in ("0", "false", "no")
    common = env.get("PIHOLE_PASSWORD", "")
    nodes = []
    for i in (1, 2):
        url = env.get(f"PIHOLE_{i}_URL", "").strip()
        if url:
            nodes.append(Node(env.get(f"PIHOLE_{i}_NAME", f"pihole{i}"), url, env.get(f"PIHOLE_{i}_PASSWORD", common), verify, env.get(f"PIHOLE_{i}_DESC", "").strip()))
    vip_url = env.get("PIHOLE_VIP_URL", "").strip()
    vip = None
    if vip_url:       # the VIP sits on one of the nodes: start with the first node's password, fall back to the others
        pw = env.get("PIHOLE_VIP_PASSWORD") or next((n.password for n in nodes if n.password), common)
        vip = Node("vip", vip_url, pw, verify)
    return nodes, vip


class Cluster:
    def __init__(self, nodes: list[Node], vip: Node | None, public_dir: Path):
        self.nodes, self.vip, self.public_dir = nodes, vip, public_dir
        self._cache: tuple[float, dict] | None = None
        self._lock = threading.Lock()
        self._rm: tuple[float, dict] | None = None      # merged rules view (short cache, cleared by every change)

    @property
    def enabled(self) -> bool:
        return bool(self.nodes)

    def _security_domains(self, limit: int = 15) -> tuple[set[str], set[str]]:
        """(exact domains, wildcard domains) of domains-security.txt; wildcards are written as ||domain^."""
        p = self.public_dir / "domains-security.txt"
        exact: set[str] = set()
        wild: set[str] = set()
        if not p.exists():
            return exact, wild
        for ln in p.read_text(encoding="utf-8").splitlines():
            if not ln or ln.startswith("#"):
                continue
            if ln.startswith("||") and ln.endswith("^"):
                wild.add(ln[2:-1])
            else:
                exact.add(ln)
        return exact, wild

    @staticmethod
    def _is_security(d: str, exact: set, wild: set) -> bool:
        if d in exact or d in wild:
            return True
        while "." in d:
            d = d[d.index(".") + 1:]
            if d in wild:
                return True
        return False

    # ---- actions
    def node(self, name: str) -> Node:
        for n in self.nodes:
            if n.name == name:
                return n
        raise PiholeError(f"unknown node {name}")

    def set_blocking(self, name: str, enabled: bool, minutes: int | None) -> dict:
        targets = self.nodes if name == "all" else [self.node(name)]
        out = {}
        for n in targets:
            try:
                n.set_blocking(enabled, minutes)
                out[n.name] = "ok"
            except (PiholeError, urllib.error.URLError, OSError) as e:
                out[n.name] = str(getattr(e, "reason", e))[:120]
        self._cache = None
        return out

    gravity_state: dict = {}

    def start_gravity(self, name: str) -> bool:
        node = self.node(name)
        st = self.gravity_state.get(name)
        if st and st.get("running"):
            return False
        self.gravity_state[name] = {"running": True, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "output": "", "error": None}

        def work():
            try:
                self.gravity_state[name]["output"] = node.run_gravity()
            except (PiholeError, urllib.error.URLError, OSError) as e:
                self.gravity_state[name]["error"] = str(getattr(e, "reason", e))[:200]
            finally:
                self.gravity_state[name]["running"] = False
                self._cache = None
        threading.Thread(target=work, daemon=True, name=f"gravity-{name}").start()
        return True

    # ---- groups / clients (read from every node, write to the chosen nodes)
    def groups(self) -> dict:
        out = {}
        for n in self.nodes:
            try:
                out[n.name] = {"online": True, **n.groups_view()}
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError) as e:
                out[n.name] = {"online": False, "error": str(getattr(e, "reason", e))[:120]}
        return out

    def set_groups(self, kind: str, node: str, key: str, group_names: list[str]) -> dict:
        targets = self.nodes if node == "all" else [self.node(node)]
        res = {}
        for n in targets:
            try:
                view = n.groups_view()
                ids = {g["name"]: g["id"] for g in view["groups"]}
                missing = [g for g in group_names if g not in ids]
                if missing:
                    res[n.name] = "group missing: " + ", ".join(missing)
                    continue
                gids = [ids[g] for g in group_names]
                if kind == "client":
                    cur = next((c for c in view["clients"] if c["client"] == key), None)
                    if cur is None:
                        res[n.name] = "client not found"
                        continue
                    n.set_client_groups(key, gids, cur.get("comment"))
                else:
                    cur = next((x for x in view["lists"] if x["address"] == key), None)
                    if cur is None:
                        res[n.name] = "adlist not found"
                        continue
                    n.set_list_groups(key, gids, cur.get("comment"), cur["enabled"], cur["type"])
                res[n.name] = "ok"
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError) as e:
                res[n.name] = str(getattr(e, "reason", e))[:120]
        return res

    # ---- domain rules (only rules tagged "wardwire" are ever changed)
    def rules_view(self) -> dict:
        out = {}
        for n in self.nodes:
            try:
                allr = n.rules_list()
                out[n.name] = {"online": True,
                               "rules": [r for r in allr if rulesmod.is_ours(r["comment"])],
                               "foreign": sum(1 for r in allr if not rulesmod.is_ours(r["comment"]))}
            except (PiholeError, urllib.error.URLError, OSError, ValueError) as e:
                out[n.name] = {"online": False, "error": str(getattr(e, "reason", e))[:120]}
        return out

    def _group_ids(self, n: Node, names: list[str]) -> list[int]:
        ids = {g["name"]: g["id"] for g in n.get("/api/groups").get("groups", [])}
        missing = [g for g in names if g not in ids]
        if missing:
            raise PiholeError("group missing: " + ", ".join(missing))
        return [ids[g] for g in names]

    def add_rule(self, pl: dict, groups: list[str], note: str, node: str = "all") -> dict:
        self._rm = None
        targets = self.nodes if node == "all" else [self.node(node)]
        res = {}
        for n in targets:
            try:
                gids = self._group_ids(n, groups or ["Default"])
                same = [r for r in n.rules_list() if r["type"] == pl["type"] and r["kind"] == pl["kind"] and (r["domain"] or "").lower() == pl["sent"].lower()]
                if same:
                    res[n.name] = "exists" if rulesmod.is_ours(same[0]["comment"]) else "exists (created by hand, left alone)"
                    continue
                n.rule_add(pl["type"], pl["kind"], pl["sent"], rulesmod.comment_for(note), gids)
                res[n.name] = "ok"
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError) as e:
                res[n.name] = str(getattr(e, "reason", e))[:120]
        return res

    def remove_rule(self, rtype: str, kind: str, sent: str, node: str = "all", allow_hand: bool = False) -> dict:
        """Deletes a rule. Only wardwire-tagged rules unless allow_hand (the caller has the user's confirmation)."""
        self._rm = None
        targets = self.nodes if node == "all" else [self.node(node)]
        res = {}
        for n in targets:
            try:
                same = [r for r in n.rules_list() if r["type"] == rtype and r["kind"] == kind and (r["domain"] or "").lower() == sent.lower()]
                if not same:
                    res[n.name] = "not found"
                elif not allow_hand and not rulesmod.is_ours(same[0]["comment"]):
                    res[n.name] = "not created by wardwire, left alone"
                else:
                    n.rule_delete(rtype, kind, same[0]["domain"])
                    res[n.name] = "ok"
            except (PiholeError, urllib.error.URLError, OSError, ValueError) as e:
                res[n.name] = str(getattr(e, "reason", e))[:120]
        return res

    @property
    def radar(self):
        """0.18.0: shared buffer of the newest queries (see radar.py)."""
        if getattr(self, "_radar", None) is None:
            from .radar import Radar
            self._radar = Radar(self)
        return self._radar

    # ---- 0.17.0: all rules of all nodes as one merged list, edit, match
    def rules_merged(self, force: bool = False) -> dict:
        """One row per rule over all online nodes (hand-made rules included). Cached for a few seconds."""
        now = time.time()
        if not force and self._rm and now - self._rm[0] < 10:
            return self._rm[1]
        per: dict[str, dict] = {}
        offline = []
        for n in self.nodes:
            try:
                gmap = {g["id"]: g["name"] for g in n.get("/api/groups").get("groups", [])}
                rows = n.rules_list()
            except (PiholeError, urllib.error.URLError, OSError, ValueError) as e:
                offline.append({"node": n.name, "error": str(getattr(e, "reason", e))[:120]})
                continue
            per[n.name] = {}
            for r in rows:
                key = (r["type"], r["kind"], (r["domain"] or "").lower())
                per[n.name][key] = {"domain": r["domain"], "comment": r["comment"] or "", "enabled": bool(r["enabled"]),
                                    "groups": sorted(gmap.get(g, f"#{g}") for g in r["groups"])}
        online = list(per)
        keys = sorted({k for v in per.values() for k in v}, key=lambda k: (k[2], k[0], k[1]))
        out = []
        for k in keys:
            have = {nm: per[nm][k] for nm in online if k in per[nm]}
            first = next(iter(have.values()))
            why = []
            if len(have) != len(online):
                why.append("missing on " + ", ".join(nm for nm in online if nm not in have))
            for fld in ("enabled", "groups", "comment"):
                if len({json.dumps(v[fld]) for v in have.values()}) > 1:
                    why.append(f"{fld} differs")
            out.append({"id": "|".join(k), "type": k[0], "kind": k[1], "domain": first["domain"], "comment": first["comment"],
                        "groups": first["groups"], "enabled": first["enabled"], "ours": rulesmod.is_ours(first["comment"]),
                        "on": list(have), "drift": bool(why), "drift_why": "; ".join(why)})
        res = {"rules": out, "nodes": online, "offline": offline, "total": len(out)}
        self._rm = (now, res)
        return res

    def rules_matching(self, domain: str, limit: int = 12) -> list[dict]:
        """The rules (allow first) that match a domain: exact equality or a regex hit. Regex is Python's approximation of POSIX ERE."""
        hits = [r for r in self.rules_merged()["rules"] if rulesmod.rule_matches(r["kind"], r["domain"], domain)]
        hits.sort(key=lambda r: (r["type"] != "allow", not r["enabled"]))
        return hits[:limit]

    def update_rule(self, rtype: str, kind: str, domain: str, ch: dict, node: str = "all", allow_hand: bool = False) -> dict:
        """Edits one rule on the chosen nodes: enabled, comment, groups and (new_type/new_kind) the action or match kind.
        Hand-made rules only with allow_hand. If Pi-hole refuses to move an entry by PUT, it is deleted and added again."""
        self._rm = None
        targets = self.nodes if node == "all" else [self.node(node)]
        res = {}
        new_type = ch.get("new_type") or rtype
        new_kind = ch.get("new_kind") or kind
        for n in targets:
            try:
                rows = n.rules_list()
                same = [r for r in rows if r["type"] == rtype and r["kind"] == kind and (r["domain"] or "").lower() == domain.lower()]
                if not same:
                    res[n.name] = "not found"
                    continue
                cur = same[0]
                ours = rulesmod.is_ours(cur["comment"])
                if not ours and not allow_hand:
                    res[n.name] = "made by hand, confirmation required"
                    continue
                moved = (new_type, new_kind) != (rtype, kind)
                if moved and any(r["type"] == new_type and r["kind"] == new_kind and (r["domain"] or "").lower() == domain.lower() for r in rows):
                    res[n.name] = "a rule with this text already exists at the new type/match"
                    continue
                gids = self._group_ids(n, ch["groups"]) if ch.get("groups") is not None else list(cur["groups"])
                note = ch.get("comment")
                if note is None:
                    comment = cur["comment"] or ""
                elif ours:
                    comment = rulesmod.comment_for(re.sub(r"^wardwire:?\s*", "", note))
                else:
                    comment = note[:200]
                enabled = cur["enabled"] if ch.get("enabled") is None else bool(ch["enabled"])
                body = {"comment": comment, "groups": gids, "enabled": enabled}
                if moved:
                    body.update({"type": new_type, "kind": new_kind})
                n.rule_update(rtype, kind, cur["domain"], body)
                if moved:
                    after = n.rules_list()
                    at_new = any(r["type"] == new_type and r["kind"] == new_kind and (r["domain"] or "").lower() == domain.lower() for r in after)
                    at_old = any(r["type"] == rtype and r["kind"] == kind and (r["domain"] or "").lower() == domain.lower() for r in after)
                    if not at_new or at_old:                    # PUT did not move it: delete + add
                        n.rule_add(new_type, new_kind, cur["domain"], comment, gids)
                        if at_old:
                            n.rule_delete(rtype, kind, cur["domain"])
                        if not enabled:
                            n.rule_update(new_type, new_kind, cur["domain"], {"comment": comment, "groups": gids, "enabled": False})
                res[n.name] = "ok"
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError) as e:
                res[n.name] = str(getattr(e, "reason", e))[:120]
        return res

    def query_counts(self, pl: dict) -> dict:
        """Queries in the last 24 h and 30 days, summed over all nodes (exact for domains, a capped scan for regexes)."""
        now = int(time.time())
        wins = {"h24": now - 86400, "d30": now - 30 * 86400}
        out: dict = {"h24": 0, "d30": 0, "exact": True, "nodes": {}, "retention_days": None, "errors": []}
        for n in self.nodes:
            per: dict = {}
            try:
                ret = n.retention_days()
                if ret is not None:
                    out["retention_days"] = ret if out["retention_days"] is None else min(out["retention_days"], ret)
                if pl["kind"] == "regex" and pl["mode"] == "regex":
                    rx = re.compile(pl["value"])
                    seen = 0
                    cnt = {"h24": 0, "d30": 0}
                    for d in n.scan_queries(wins["d30"]):
                        seen += 1
                        if rx.search(d):
                            cnt["d30"] += 1
                    for d in n.scan_queries(wins["h24"]):
                        if rx.search(d):
                            cnt["h24"] += 1
                    per = dict(cnt)
                    if seen >= 10000:
                        out["exact"] = False            # scan was capped: the numbers are lower bounds
                else:
                    per = {"h24": 0, "d30": 0}
                    for g in rulesmod.globs(pl):
                        for k, since in wins.items():
                            c = n.count_queries(g, since)
                            if c is None:
                                raise PiholeError("this Pi-hole did not return a count")
                            per[k] += c
            except (PiholeError, urllib.error.URLError, OSError, ValueError, re.error) as e:
                out["errors"].append(f"{n.name}: {str(getattr(e, 'reason', e))[:100]}")
                out["exact"] = False
                continue
            out["nodes"][n.name] = per
            out["h24"] += per.get("h24", 0)
            out["d30"] += per.get("d30", 0)
        if out["retention_days"] is not None and out["retention_days"] < 30:
            out["exact"] = False
        return out

    # ---- where do the clients really connect? (top permitted domains -> IPs -> countries)
    geo_dir = None
    state_dir = None

    def destinations(self, force: bool = False) -> dict:
        with self._lock:
            c = getattr(self, "_dest", None)
            if not force and c and time.monotonic() - c[0] < 3600:
                return c[1]
        import socket
        from concurrent.futures import ThreadPoolExecutor, as_completed
        counts: Counter = Counter()
        for n in self.nodes:
            try:
                for d in n.top_permitted(100):
                    counts[d["domain"]] += d.get("count", 0)
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError):
                pass

        def resolve(dom):
            try:
                info = socket.getaddrinfo(dom, None, socket.AF_INET, socket.SOCK_STREAM)
                return dom, info[0][4][0]
            except OSError:
                return dom, None
        ips: dict = {}
        with ThreadPoolExecutor(max_workers=16) as ex:
            futs = [ex.submit(resolve, d) for d in counts]
            try:
                for f in as_completed(futs, timeout=20):
                    d, ip = f.result()
                    ips[d] = ip
            except Exception:
                pass
        from . import geo as geomod
        by_cc: dict = {}
        geo = geomod.Geo(self.geo_dir) if self.geo_dir else None
        try:
            for dom, ip in ips.items():
                if not ip or ip.startswith(("0.", "127.", "10.", "192.168.")) or not geo or not geo.available:
                    continue
                cc = (geo.lookup(ip) or {}).get("cc")
                if cc:
                    e = by_cc.setdefault(cc, {"cc": cc, "count": 0, "domains": []})
                    e["count"] += counts[dom]
                    e["domains"].append((counts[dom], dom))
        finally:
            if geo:
                geo.close()
        out = sorted(by_cc.values(), key=lambda e: -e["count"])
        for e in out:
            ranked = sorted(e["domains"], reverse=True)
            e["domains"] = [d for _, d in ranked[:4]]
            e["list"] = [{"domain": d, "count": c} for c, d in ranked[:25]]          # 0.18.0: for the click on a country
        res = {"countries": out, "domains": len(counts), "resolved": sum(1 for v in ips.values() if v),
               "geo": bool(geo and geo.available)}
        with self._lock:
            self._dest = (time.monotonic(), res)
        return res

    # ---- extra: 24 h history per node and dead-list detection
    def extra(self, force: bool = False) -> dict:
        with self._lock:
            if not force and getattr(self, "_extra", None) and time.monotonic() - self._extra[0] < 300:
                return self._extra[1]
        hist: dict = {}
        domains: set[str] = set()
        for n in self.nodes:
            try:
                rows = n.history()
                hours: dict = {}
                for r in rows:
                    h = int(r["timestamp"]) // 3600 * 3600
                    b = hours.setdefault(h, {"hour": h, "total": 0, "blocked": 0})
                    b["total"] += r.get("total", 0)
                    b["blocked"] += r.get("blocked", 0)
                hist[n.name] = sorted(hours.values(), key=lambda x: x["hour"])
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError):
                hist[n.name] = []
            try:
                domains |= n.gravity_domains(time.time() - 86400)
            except (PiholeError, urllib.error.URLError, OSError, ValueError):
                pass
        res = {"history": hist, "previous": self._remember(hist), "sample_domains": len(domains), "feed_hits": self._feed_hits(domains)}
        with self._lock:
            self._extra = (time.monotonic(), res)
        return res

    def _remember(self, hist: dict) -> dict:
        """Keep hourly numbers for 9 days (state/ph_hourly.json) so the dashboard can draw the 24 h before as a dashed line."""
        if not self.state_dir:
            return {}
        path = self.state_dir / "ph_hourly.json"
        try:
            store = json.loads(path.read_text())
        except (OSError, ValueError):
            store = {}
        now_h = int(time.time()) // 3600 * 3600
        for name, rows in hist.items():
            s = store.setdefault(name, {})
            for r in rows:
                s[str(r["hour"])] = {"total": r["total"], "blocked": r["blocked"]}
            for k in [k for k in s if int(k) < now_h - 9 * 86400]:
                del s[k]
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(store))
            tmp.replace(path)
        except OSError:
            pass
        return {name: [{"hour": int(k), **v} for k, v in s.items() if now_h - 47 * 3600 <= int(k) <= now_h - 24 * 3600]
                for name, s in store.items()}

    def record_hourly(self) -> None:
        """Light call for the monitor: remember the hourly numbers even when nobody has the dashboard open."""
        hist = {}
        for n in self.nodes:
            try:
                hours: dict = {}
                for r in n.history():
                    h = int(r["timestamp"]) // 3600 * 3600
                    b = hours.setdefault(h, {"hour": h, "total": 0, "blocked": 0})
                    b["total"] += r.get("total", 0)
                    b["blocked"] += r.get("blocked", 0)
                hist[n.name] = list(hours.values())
            except (PiholeError, urllib.error.URLError, OSError, ValueError, KeyError):
                pass
        self._remember(hist)

    def _feed_hits(self, domains: set[str]) -> dict:
        db = self.public_dir / "lookup.db"
        if not domains or not db.exists():
            return {}
        import sqlite3
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        hits: Counter = Counter()
        try:
            dl = list(domains)
            for i in range(0, len(dl), 500):
                chunk = dl[i:i + 500]
                ph = ",".join("?" * len(chunk))
                for (feeds,) in con.execute(f"SELECT feeds FROM domains WHERE status='blocked' AND value IN ({ph})", chunk):
                    for f in feeds.split(","):
                        hits[f] += 1
        finally:
            con.close()
        return dict(hits)

    def snapshot(self, force: bool = False) -> dict:
        if not self.enabled:
            return {"enabled": False}
        with self._lock:
            if not force and self._cache and time.monotonic() - self._cache[0] < CACHE_SECONDS:
                return self._cache[1]
            snap = self._collect()
            self._cache = (time.monotonic(), snap)
            return snap

    def _collect(self) -> dict:
        nodes = [n.status() for n in self.nodes]
        vip_info: dict = {"configured": bool(self.vip), "holder": None}
        if self.vip:
            vs = self.vip.status(top=1)
            if not vs["online"] and "login" in str(vs.get("error", "")):
                for cand in {n.password for n in self.nodes if n.password and n.password != self.vip.password}:
                    self.vip.password, self.vip._sid = cand, None
                    vs = self.vip.status(top=1)
                    if vs["online"]:
                        break
            vip_info.update(url=self.vip.url, online=vs["online"], error=vs.get("error"), hostname=vs.get("hostname"))
            if vs["online"] and vs.get("hostname"):
                same = [n["name"] for n in nodes if n["online"] and n.get("hostname") == vs["hostname"]]
                vip_info["holder"] = same[0] if len(same) == 1 else None
                if len(same) != 1:
                    vip_info["note"] = "hostnames of the nodes are identical or unknown - cannot tell who holds the VIP"
        drift = self._drift(nodes)
        sec = self._security(nodes)
        return {"enabled": True, "nodes": nodes, "vip": vip_info, "drift": drift, "security": sec,
                "checked": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())}

    @staticmethod
    def _drift(nodes: list[dict]) -> dict:
        on = [n for n in nodes if n["online"]]
        if len(on) < 2:
            return {"comparable": False}
        a, b = on[0], on[1]
        la, lb = set(a["lists"]), set(b["lists"])
        return {"comparable": True, "nodes": [a["name"], b["name"]],
                "lists_only_a": sorted(la - lb), "lists_only_b": sorted(lb - la),
                "gravity_a": a["gravity"], "gravity_b": b["gravity"],
                "gravity_diff": abs(a["gravity"] - b["gravity"]),
                "version_mismatch": a["version"] != b["version"],
                "in_sync": la == lb and abs(a["gravity"] - b["gravity"]) <= max(50, int(0.01 * max(a["gravity"], b["gravity"], 1)))}

    def _security(self, nodes: list[dict]) -> dict:
        exact, wild = self._security_domains()
        if not exact and not wild:
            return {"available": False, "clients": [], "domains": []}
        dom_count: Counter = Counter()
        for n in nodes:
            for d in n.get("top_domains", []):
                if self._is_security(d["domain"], exact, wild):
                    dom_count[d["domain"]] += d["count"]
        top = [d for d, _ in dom_count.most_common(8)]
        clients: Counter = Counter()
        since = time.time() - 86400
        for node in self.nodes:
            if top:
                clients.update(node.security_hits(top, since))
        return {"available": True,
                "domains": [{"domain": d, "count": c} for d, c in dom_count.most_common(8)],
                "clients": [{"client": c, "count": n} for c, n in clients.most_common(8)]}


# --------------------------------------------------------------------------- alerts

def problem_items(snap: dict, hits_threshold: int = 5, drift_tolerance: int = 0) -> list[dict]:
    """Problems with a stable key (no numbers in it) and a category, so alerts can be filtered and de-duplicated."""
    out: list[dict] = []

    def add(key, cat, text):
        out.append({"key": key, "cat": cat, "text": text})
    if not snap.get("enabled"):
        return out
    for n in snap["nodes"]:
        if not n["online"]:
            add(f"down:{n['name']}", "pihole_down", f"Pi-hole {n['name']} is not reachable ({n.get('error', 'unknown error')})")
        elif n.get("blocking") not in ("enabled", None):
            add(f"blocking:{n['name']}", "blocking_off", f"Blocking is {n['blocking']} on Pi-hole {n['name']}")
    vip = snap.get("vip") or {}
    if vip.get("configured"):
        if not vip.get("online"):
            add("vip-down", "pihole_down", f"The VIP {vip.get('url')} does not answer ({vip.get('error', 'unknown error')})")
        elif vip.get("holder") is None and not vip.get("note"):
            add("vip-holder", "vip", "The VIP answers, but no node could be matched as its holder")
    d = snap.get("drift") or {}
    if d.get("comparable") and not d.get("in_sync"):
        lists = len(d["lists_only_a"]) + len(d["lists_only_b"])
        if lists or d["gravity_diff"] > drift_tolerance:
            add("drift", "drift", f"Pi-holes are out of sync: {lists} different adlists, gravity differs by {d['gravity_diff']} domains")
    for c in (snap.get("security") or {}).get("clients", []):
        if c["count"] >= hits_threshold:
            add(f"sec:{c['client']}", "security", f"Client {c['client']}: {c['count']} queries to security-listed domains in the last 24 h")
    return out


def problems_from(snap: dict, hits_threshold: int = 5) -> list[str]:
    return [i["text"] for i in problem_items(snap, hits_threshold)]


class Monitor(threading.Thread):
    """Checks the Pi-holes every few minutes and mails (and calls the webhook) when the set of problems changes."""

    def __init__(self, cfg, get_cluster, interval: int = 300):
        super().__init__(daemon=True, name="pihole-monitor")
        self.cfg, self.get_cluster, self.interval = cfg, get_cluster, interval
        self.marker = cfg.state_dir / "pihole_alerts.json"

    def check_once(self) -> list[str]:
        from . import alerts, notify
        cluster = self.get_cluster()
        if not cluster.enabled:
            return []
        a = alerts.load(self.cfg)
        snap = cluster.snapshot(force=True)
        try:
            cluster.record_hourly()
        except Exception:
            pass
        items = problem_items(snap, a["security_hits"], a["drift_tolerance"])
        try:
            st = json.loads(self.marker.read_text())
            if "keys" not in st:
                st = {}
        except (ValueError, OSError):
            st = {}
        old = st.get("keys", {})
        keys: dict = {}
        for i in items:
            if a.get(i["cat"], True):
                e = old.get(i["key"], {"n": 0, "notified": False})
                keys[i["key"]] = {"n": e["n"] + 1, "notified": e["notified"], "text": i["text"]}
        need, now = a["checks_needed"], time.time()
        due = [e for e in keys.values() if e["n"] >= need and not e["notified"]]
        active = [e["text"] for e in keys.values() if e["n"] >= need]
        send = None
        if due and not alerts.muted(a) and now - st.get("last_mail", 0) >= a["cooldown_min"] * 60:
            send = ("wardwire: Pi-hole problems", "\n".join(f"- {t}" for t in active), active)
            for e in keys.values():
                if e["n"] >= need:
                    e["notified"] = True
            st["had_alert"] = True
            st["last_mail"] = now
        elif not active and st.get("had_alert") and not alerts.muted(a):
            st["had_alert"] = False
            raw = {i["key"] for i in items}
            fixed = not any(k in raw for k, e in old.items() if e.get("notified"))     # not merely switched off
            if a["recovery"] and fixed:
                send = ("wardwire: Pi-hole all clear", "All Pi-hole checks are healthy again.", [])
        if send:
            subject, body, probs = send
            notify.dispatch(self.cfg, a, subject, body, probs)
        st["keys"] = keys
        st["active"] = active
        self.marker.write_text(json.dumps(st))
        return [i["text"] for i in items]

    def run(self) -> None:
        while True:
            try:
                self.check_once()
            except Exception:
                log.exception("Pi-hole monitor failed")
            time.sleep(self.interval)
