"""0.16.0: Pi-hole domain rules (fake Pi-hole v6 API)."""
import http.server
import json
import re
import threading
import urllib.parse

import pytest

from wardwire import rules as R
from wardwire.pihole import Cluster, Node, PiholeError


class FakePihole(http.server.BaseHTTPRequestHandler):
    domains: list = []
    queries: list = []          # (domain, age_seconds)
    retention = 91
    move_ok = True              # 0.17.0: does the fake accept a type/kind move by PUT?
    qlog: list = []             # 0.18.0: full query records for the radar (time, domain, status, client, list_id ...)

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_POST(self):  # noqa: N802
        if self.path == "/api/auth":
            return self._send(200, {"session": {"valid": True, "sid": "s"}})
        m = re.match(r"^/api/domains/(allow|deny)/(exact|regex)$", self.path)
        if m:
            b = self._body()
            for d in b["domain"]:
                self.domains.append({"id": len(self.domains) + 1, "type": m[1], "kind": m[2], "domain": d,
                                     "comment": b.get("comment"), "groups": b.get("groups", [0]), "enabled": True})
            return self._send(201, {"processed": {"success": [{"item": d} for d in b["domain"]], "errors": []}})
        self._send(404, {})

    def do_PUT(self):  # noqa: N802
        m = re.match(r"^/api/domains/(allow|deny)/(exact|regex)/(.+)$", self.path)
        if not m:
            return self._send(404, {})
        dom = urllib.parse.unquote(m[3])
        b = self._body()
        for d in self.domains:
            if d["type"] == m[1] and d["kind"] == m[2] and d["domain"] == dom:
                for k in ("comment", "groups", "enabled"):
                    if k in b:
                        d[k] = b[k]
                if self.move_ok:
                    d["type"], d["kind"] = b.get("type", d["type"]), b.get("kind", d["kind"])
                return self._send(200, {"processed": {"success": [{"item": dom}], "errors": []}})
        self._send(404, {})

    def do_DELETE(self):  # noqa: N802
        if self.path == "/api/auth":
            return self._send(204)
        m = re.match(r"^/api/domains/(allow|deny)/(exact|regex)/(.+)$", self.path)
        if m:
            dom = urllib.parse.unquote(m[3])
            before = len(self.domains)
            self.domains[:] = [d for d in self.domains if not (d["type"] == m[1] and d["kind"] == m[2] and d["domain"] == dom)]
            return self._send(204 if len(self.domains) < before else 404, None if len(self.domains) < before else {})
        self._send(404, {})

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api/groups":
            return self._send(200, {"groups": [{"id": 0, "name": "Default"}, {"id": 1, "name": "Kids"}]})
        if u.path == "/api/domains":
            return self._send(200, {"domains": self.domains})
        if u.path == "/api/config/database":
            return self._send(200, {"config": {"database": {"maxDBdays": self.retention}}})
        if u.path == "/api/lists":
            return self._send(200, {"lists": [{"id": 3, "address": "https://example.invalid/hosts.txt"}]})
        if u.path == "/api/queries" and self.qlog and "domain" not in q:
            since = float(q.get("from", ["0"])[0])
            length = int(q.get("length", ["100"])[0])
            return self._send(200, {"queries": [x for x in self.qlog if x["time"] >= since][:length]})
        if u.path == "/api/queries":
            pat = (q.get("domain") or ["*"])[0]
            since = int(q.get("from", ["0"])[0])
            import time
            now = time.time()
            rx = re.compile("^" + re.escape(pat).replace(r"\*", ".*") + "$")
            hit = [d for d, age in self.queries if now - age >= since and rx.match(d)]
            length = int(q.get("length", ["100"])[0])
            return self._send(200, {"queries": [{"domain": d} for d in hit[:length]], "recordsFiltered": len(hit)})
        self._send(404, {})


@pytest.fixture
def pihole():
    FakePihole.domains = []
    FakePihole.queries = [("teams.cloud.microsoft", 100), ("a.cloud.microsoft", 3 * 86400), ("cloud.microsoft", 40 * 86400),
                          ("example.org", 50), ("x.microsoft", 2 * 86400)]
    FakePihole.retention = 91
    FakePihole.move_ok = True
    FakePihole.qlog = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePihole)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    cl = Cluster([Node("p1", url, "pw"), Node("p2", url, "pw")], None, None)
    yield cl
    srv.shutdown()


def test_plan_generates_regex_and_asks_only_for_risky_blocks():
    p = R.plan("allow", "domain", "Cloud.Microsoft")
    assert p["kind"] == "regex" and p["sent"] == r"(\.|^)cloud\.microsoft$" and not p["needs_confirm"]
    p = R.plan("deny", "domain", "tracker.example")
    assert not p["needs_confirm"]                                   # plain domain block: no question
    p = R.plan("deny", "domain", ".microsoft")
    assert p["tld"] and p["needs_confirm"] and p["sent"] == r"(\.|^)microsoft$"
    assert R.plan("deny", "regex", r"^ads[0-9]+\.")["needs_confirm"]
    assert not R.plan("allow", "regex", r"^ads[0-9]+\.")["needs_confirm"]
    assert R.plan("deny", "exact", "a.example")["kind"] == "exact"


def test_plan_rejects_bad_input():
    for args in (("deny", "domain", "not a domain"), ("deny", "domain", ""), ("deny", "regex", "(unclosed"),
                 ("deny", "exact", "microsoft"), ("nope", "domain", "a.b"), ("deny", "weird", "a.b")):
        with pytest.raises(R.RuleError):
            R.plan(*args)


def test_broad_regex_is_flagged():
    assert R.plan("deny", "regex", ".*")["broad"]
    assert not R.plan("deny", "regex", r"^ads\.")["broad"]


def test_generated_regex_matches_domain_and_subdomains_only():
    rx = re.compile(R.make_regex("cloud.microsoft"))
    assert rx.search("cloud.microsoft") and rx.search("teamstmc.anc.tm.svc.cloud.microsoft")
    assert not rx.search("notcloud.microsoft") and not rx.search("cloud.microsoft.evil.com") and not rx.search("cloudxmicrosoft")


def test_add_is_tagged_idempotent_and_removable(pihole):
    pl = R.plan("allow", "domain", "cloud.microsoft")
    res = pihole.add_rule(pl, ["Default"], "teams", "all")
    assert res == {"p1": "ok", "p2": "exists"}                      # both fake nodes share one store
    assert FakePihole.domains[0]["comment"] == "wardwire: teams" and FakePihole.domains[0]["groups"] == [0]
    v = pihole.rules_view()["p1"]
    assert [r["domain"] for r in v["rules"]] == [pl["sent"]] and v["foreign"] == 0
    assert pihole.remove_rule("allow", "regex", pl["sent"], "p1") == {"p1": "ok"}
    assert FakePihole.domains == []


def test_foreign_rules_are_never_touched(pihole):
    FakePihole.domains.append({"id": 9, "type": "deny", "kind": "regex", "domain": r"(\.|^)microsoft$", "comment": "by hand", "groups": [0], "enabled": True})
    pl = R.plan("deny", "domain", ".microsoft")
    assert pihole.add_rule(pl, ["Default"], "", "p1")["p1"].startswith("exists (created by hand")
    assert pihole.remove_rule("deny", "regex", pl["sent"], "p1")["p1"].startswith("not created by wardwire")
    assert len(FakePihole.domains) == 1
    assert pihole.rules_view()["p1"]["foreign"] == 1 and pihole.rules_view()["p1"]["rules"] == []


def test_unknown_group_is_reported(pihole):
    res = pihole.add_rule(R.plan("allow", "domain", "a.example"), ["Nope"], "", "p1")
    assert "group missing" in res["p1"] and FakePihole.domains == []


def test_counts_for_domain_sum_both_nodes_and_cover_subdomains(pihole):
    c = pihole.query_counts(R.plan("deny", "domain", "cloud.microsoft"))
    assert c["h24"] == 2 * 1 and c["d30"] == 2 * 2 and c["exact"] and set(c["nodes"]) == {"p1", "p2"}
    assert c["retention_days"] == 91


def test_counts_for_tld_and_short_retention_mark_lower_bound(pihole):
    FakePihole.retention = 7
    c = pihole.query_counts(R.plan("deny", "domain", ".microsoft"))
    assert c["d30"] == 2 * 3 and c["exact"] is False and c["retention_days"] == 7


def test_counts_for_raw_regex_scan(pihole):
    c = pihole.query_counts(R.plan("deny", "regex", r"\.microsoft$"))
    assert c["h24"] == 2 * 1 and c["d30"] == 2 * 3


def test_state_and_covering(tmp_path):
    R.remember(tmp_path, R.plan("allow", "domain", "cloud.microsoft"), ["Default"], "", "me")
    assert R.covering(tmp_path, "teams.cloud.microsoft")["type"] == "allow"
    assert R.covering(tmp_path, "cloud.microsoft.evil.com") is None
    R.forget(tmp_path, "allow", "regex", R.make_regex("cloud.microsoft"))
    assert R.covering(tmp_path, "teams.cloud.microsoft") is None


def test_unreachable_node_does_not_break_the_view():
    cl = Cluster([Node("dead", "http://127.0.0.1:1", "pw")], None, None)
    assert cl.rules_view()["dead"]["online"] is False


# ------------------------------------------------------------------ over real HTTP (login, confirmation flow)
def _full_login(srv):
    import time
    from test_auth import _setup_and_login
    from wardwire import auth as authmod
    c, _ = _setup_and_login(srv)
    secret = c.req("POST", "/auth/totp/begin", {})[1]["secret"]
    assert c.req("POST", "/auth/totp/confirm", {"code": authmod.totp_code(secret, int(time.time() // 30))})[0] == 200
    return c


def test_endpoints_confirmation_flow(pihole, env):
    import threading
    from http.server import ThreadingHTTPServer
    from wardwire import build
    from wardwire.server import App, make_handler
    build.run_build(env.cfg, refresh_geo=False)
    app = App(env.cfg)
    app.pihole = pihole
    app.pihole.state_dir = env.cfg.state_dir
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.port = httpd.server_address[1]
    try:
        c = _full_login(app)
        st, j, _ = c.req("POST", "/api/rules", {"op": "add", "type": "deny", "mode": "domain", "value": ".microsoft", "node": "p1"})
        assert st == 200 and j["needs_confirm"] and j["counts"]["d30"] >= 1 and FakePihole.domains == []     # nothing written yet
        st, j, _ = c.req("POST", "/api/rules", {"op": "add", "type": "deny", "mode": "domain", "value": ".microsoft", "node": "p1", "confirmed": True})
        assert j["ok"] and len(FakePihole.domains) == 1 and FakePihole.domains[0]["comment"] == "wardwire"
        st, j, _ = c.req("POST", "/api/rules", {"op": "add", "type": "allow", "mode": "domain", "value": "cloud.microsoft", "node": "p1"})
        assert j["ok"] and "needs_confirm" not in j                                                           # allow: no question
        st, j, _ = c.req("GET", "/api/rules")
        assert st == 200 and len(j["nodes"]["p1"]["rules"]) == 2 and len(j["state"]) == 2 and "Default" in j["groups"]
        st, j, _ = c.req("GET", "/api/lookup?q=teams.cloud.microsoft")
        assert j["pihole_rule"]["type"] == "allow"
        st, j, _ = c.req("POST", "/api/rules", {"op": "remove", "type": "deny", "mode": "domain", "value": ".microsoft", "node": "p1"})
        assert j["result"] == {"p1": "ok"} and len(FakePihole.domains) == 1
        assert c.req("POST", "/api/rules", {"op": "add", "type": "deny", "mode": "domain", "value": "bad value"})[0] == 400
    finally:
        httpd.shutdown()
