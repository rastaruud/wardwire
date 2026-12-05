"""Dashboard settings, Pi-hole status, audit, metrics, list token, rebuild control."""
import http.server
import json
import threading
import urllib.error
import urllib.request

import pytest

from wardwire import build, control, pihole, settings
from wardwire.server import App, make_handler
from http.server import ThreadingHTTPServer
from test_wardwire import _get, _login, web  # noqa: F401  (web is a fixture)


@pytest.fixture(autouse=True)
def _isolate_env():
    import os
    from wardwire import connections
    saved = dict(os.environ)
    connections._env_before.clear()
    yield
    os.environ.clear()
    os.environ.update(saved)
    connections._env_before.clear()


def _post(web, path, body, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(web + path, method="POST", headers=h, data=json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


# ---------------------------------------------------------------- settings overlay

def test_settings_overlay_changes_build(env):
    cfg = env.cfg
    settings.update(cfg, "add_block", {"items": ["manual-bad.example"]})
    settings.update(cfg, "add_allow", {"items": ["keep.example.org"]})
    settings.update(cfg, "edit_feed", {"name": "ads-b", "enabled": False})
    settings.update(cfg, "add_feed", {"name": "extra", "url": cfg.feeds[0].url.rsplit("/", 1)[0] + "/sec.txt",
                                      "kind": "domain", "category": "extra", "weight": 2})
    data = build.run_build(cfg, refresh_geo=False)
    names = {f["name"]: f for f in data["feeds"]}
    assert names["ads-b"]["state"] == "disabled"
    assert names["extra"]["entries"] > 0
    assert (cfg.public_dir / "domains-custom.txt").read_text().count("manual-bad.example") == 1
    assert "keep.example.org" not in (cfg.public_dir / "domains-ads.txt").read_text()
    assert (cfg.public_dir / "domains-extra.txt").exists()


def test_settings_validation(env):
    cfg = env.cfg
    for bad in ({"name": "Bad Name", "url": "http://x", "kind": "domain", "category": "a"},
                {"name": "ok", "url": "ftp://x", "kind": "domain", "category": "a"},
                {"name": "ok", "url": "http://x", "kind": "nope", "category": "a"},
                {"name": "ok", "url": "http://x", "kind": "domain", "category": "A B"},
                {"name": "ok", "url": "http://x", "kind": "domain", "category": "a", "weight": 99},
                {"name": "ads-a", "url": "http://x", "kind": "domain", "category": "a"}):
        with pytest.raises(settings.SettingsError):
            settings.update(cfg, "add_feed", bad)
    with pytest.raises(settings.SettingsError):
        settings.update(cfg, "add_block", {"items": ["not a domain"]})
    with pytest.raises(settings.SettingsError):
        settings.update(cfg, "nope", {})


def test_settings_export_import_roundtrip(env):
    cfg = env.cfg
    settings.update(cfg, "add_block", {"items": ["a.example", "b.example"]})
    settings.update(cfg, "set_min_score", {"category": "ads", "value": 3})
    exp = settings.export_json(cfg)
    settings.save(cfg, settings.empty())
    settings.import_json(cfg, exp)
    assert settings.load(cfg)["block"] == ["a.example", "b.example"]
    assert settings.load(cfg)["min_score"]["ads"] == 3
    with pytest.raises(settings.SettingsError):
        settings.import_json(cfg, {"foo": 1})


def test_ip_first_seen_and_v6_list_and_unique(env):
    data = build.run_build(env.cfg, refresh_geo=False)
    seen = json.loads((env.cfg.state_dir / "ip_seen.json").read_text())
    assert seen["1.2.3.4"][0] == seen["1.2.3.4"][1]
    assert (env.cfg.public_dir / "ips-unifi6.txt").exists()
    uniq = {f["name"]: f["unique"] for f in data["feeds"]}
    assert uniq["sec"] >= 1 and uniq["ads-a"] >= 1


# ---------------------------------------------------------------- fake Pi-hole

class _FakePihole(http.server.BaseHTTPRequestHandler):
    node = {}

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        raw = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/dns/blocking":
            if self.headers.get("sid") != "SID1":
                return self._send(401, {})
            self.node["blocking"] = "enabled" if raw.get("blocking") else "disabled"
            self.node["timer_seen"] = raw.get("timer")
            return self._send(200, {"blocking": self.node["blocking"], "timer": raw.get("timer")})
        if self.path.startswith("/api/action/gravity"):
            if self.node.get("gravity_busy"):
                return self._send(409, {})
            body = b"[i] Neutrino emissions detected...\n[i] Number of gravity domains: 5\n"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.node["gravity_ran"] = True
            return
        pw = raw.get("password")
        if pw == self.node.get("password"):
            return self._send(200, {"session": {"valid": True, "sid": "SID1", "validity": 300}})
        self._send(401, {"session": {"valid": False, "sid": None}})

    def do_PUT(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.headers.get("sid") != "SID1":
            return self._send(401, {})
        self.node.setdefault("puts", []).append((self.path, body))
        if self.path.startswith("/api/clients/"):
            for c in self.node["clients"]:
                if self.path.endswith(c["client"].replace(":", "%3A")):
                    c["groups"] = body["groups"]
        if self.path.startswith("/api/lists/"):
            for x in self.node.setdefault("adlists", []):
                x["groups"] = body["groups"]
        self._send(200, {})

    def do_DELETE(self):  # noqa: N802
        self._send(204, {})

    def do_GET(self):  # noqa: N802
        if self.headers.get("sid") != "SID1":
            return self._send(401, {"error": {"key": "unauthorized"}})
        p, nd = self.path, self.node
        if p.startswith("/api/stats/summary"):
            return self._send(200, {"queries": {"total": 1000, "blocked": 250, "percent_blocked": 25.0, "unique_domains": 80,
                                                "forwarded": 300, "cached": 450},
                                    "clients": {"active": 7}, "gravity": {"domains_being_blocked": nd["gravity"], "last_update": 1}})
        if p.startswith("/api/dns/blocking"):
            return self._send(200, {"blocking": nd.get("blocking", "enabled"), "timer": None})
        if p.startswith("/api/info/version"):
            return self._send(200, {"version": {"core": {"local": {"version": "v6.6"}}, "ftl": {"local": {"version": "v6.6"}},
                                                "web": {"local": {"version": "v6.6"}}}})
        if p.startswith("/api/info/host"):
            return self._send(200, {"host": {"uname": {"nodename": nd["host"]}}})
        if p.startswith("/api/groups"):
            return self._send(200, {"groups": [{"id": 0, "name": "Default", "enabled": True}, {"id": 5, "name": "Security", "enabled": True}]})
        if p.startswith("/api/clients"):
            nd.setdefault("clients", [{"client": "10.0.0.50", "name": "laptop", "comment": None, "groups": [0]}])
            return self._send(200, {"clients": nd["clients"]})
        if p.startswith("/api/lists"):
            return self._send(200, {"lists": [{"address": a, "enabled": True, "groups": [0], "type": "block", "comment": None} for a in nd["lists"]]})
        if p.startswith("/api/stats/top_domains") and "blocked=false" in p:
            return self._send(200, {"domains": [{"domain": "good.example", "count": 40}, {"domain": "cdn.example", "count": 10}]})
        if p.startswith("/api/stats/top_domains") and "blocked=false" not in p:
            return self._send(200, {"domains": [{"domain": "evil.example", "count": 12}, {"domain": "ads.example", "count": 3}]})
        if p.startswith("/api/stats/top_clients"):
            return self._send(200, {"clients": [{"ip": "10.0.0.50", "name": "laptop", "count": 9}]})
        if p.startswith("/api/history"):
            return self._send(200, {"history": [{"timestamp": 3600 * 100 + i * 600, "total": 10, "blocked": i % 4} for i in range(12)]})
        if p.startswith("/api/queries") and "status=GRAVITY" in p:
            return self._send(200, {"queries": [{"domain": "ad1.tracker.example"}, {"domain": "evil.example"}]})
        if p.startswith("/api/queries"):
            return self._send(200, {"queries": [{"domain": "evil.example", "client": {"ip": "10.0.0.50", "name": "laptop"}}] * 6})
        self._send(404, {})


def _start(node):
    h = type("H", (_FakePihole,), {"node": node})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture
def cluster(tmp_path):
    n1 = {"password": "pw", "gravity": 1000, "host": "pi1", "lists": ["http://a", "http://b"]}
    n2 = {"password": "pw", "gravity": 1000, "host": "pi2", "lists": ["http://a", "http://b"]}
    s1, u1 = _start(n1)
    s2, u2 = _start(n2)
    vip_node = dict(n1)                     # the VIP currently answers from pi1
    s3, u3 = _start(vip_node)
    pub = tmp_path / "public"
    pub.mkdir()
    (pub / "domains-security.txt").write_text("evil.example\n")
    c = pihole.Cluster([pihole.Node("pi1", u1, "pw"), pihole.Node("pi2", u2, "pw")], pihole.Node("vip", u3, "pw"), pub)
    c.n1, c.n2 = n1, n2
    yield c
    for s in (s1, s2, s3):
        s.shutdown()


def test_pihole_snapshot_vip_drift_security(cluster):
    snap = cluster.snapshot(force=True)
    assert [n["online"] for n in snap["nodes"]] == [True, True]
    assert snap["nodes"][0]["percent_blocked"] == 25.0 and snap["nodes"][0]["version"]["core"] == "v6.6"
    assert snap["vip"]["holder"] == "pi1"
    assert snap["drift"]["in_sync"] is True
    assert snap["security"]["domains"][0]["domain"] == "evil.example"
    assert snap["security"]["clients"][0]["client"] == "laptop"
    assert pihole.problems_from(snap, hits_threshold=5)           # laptop hits >= 5
    assert not pihole.problems_from(snap, hits_threshold=10_000)


def test_pihole_drift_and_offline(cluster):
    cluster.n2["lists"] = ["http://a", "http://c"]
    cluster.n2["gravity"] = 5000
    snap = cluster.snapshot(force=True)
    assert snap["drift"]["in_sync"] is False
    assert snap["drift"]["lists_only_a"] == ["http://b"] and snap["drift"]["lists_only_b"] == ["http://c"]
    cluster.nodes[1].url = "http://127.0.0.1:9"
    snap = cluster.snapshot(force=True)
    assert snap["nodes"][1]["online"] is False
    assert any("not reachable" in p for p in pihole.problems_from(snap))


def test_pihole_wrong_password(cluster):
    cluster.nodes[0].password = "nope"
    snap = cluster.snapshot(force=True)
    assert snap["nodes"][0]["online"] is False and "login" in snap["nodes"][0]["error"]


# ---------------------------------------------------------------- web API

def test_api_requires_login_and_csrf(web):
    assert _get(web + "/api/settings")[0] == 401
    assert _get(web + "/api/pihole")[0] == 401
    assert _post(web, "/api/rebuild", {})[0] == 401
    h = _login(web)
    assert _post(web, "/api/rebuild", {}, {**h, "Origin": "http://evil.example"})[0] == 403
    st, res = _post(web, "/api/rebuild", {}, h)
    assert st == 200 and control.rebuild.is_set()
    control.rebuild.clear()


def test_api_settings_audit_sessions(web):
    h = _login(web)
    st, res = _post(web, "/api/settings", {"op": "add_block", "items": ["x-bad.example"], "rebuild": False}, h)
    assert st == 200 and res["settings"]["block"] == ["x-bad.example"]
    st, res = _post(web, "/api/settings", {"op": "add_block", "items": ["no way"]}, h)
    assert st == 400
    st, body, _ = _get(web + "/api/settings", h)
    assert json.loads(body)["block"] == ["x-bad.example"]
    st, body, _ = _get(web + "/api/audit", h)
    ev = json.loads(body)["events"]
    assert any(e["event"] == "settings" for e in ev) and any(e["event"] == "login" for e in ev)
    st, body, _ = _get(web + "/api/sessions", h)
    assert json.loads(body)["sessions"][0]["current"] is True
    st, body, _ = _get(web + "/api/settings/export", h)
    assert json.loads(body)["wardwire_settings"] == 1
    assert _get(web + "/api/pihole", h)[0] == 200 and json.loads(_get(web + "/api/pihole", h)[1]) == {"enabled": False}


def test_feedtest_endpoint(web, env):
    h = _login(web)
    url = env.cfg.feeds[0].url.rsplit("/", 1)[0] + "/sec.txt"
    st, res = _post(web, "/api/feedtest", {"url": url, "kind": "domain"}, h)
    assert st == 200 and res["ok"] and res["entries"] == 4 and "already_blocked_pct" in res
    st, res = _post(web, "/api/feedtest", {"url": url.replace("sec.txt", "missing.txt"), "kind": "domain"}, h)
    assert res["ok"] is False and "404" in res["error"]
    assert _post(web, "/api/feedtest", {"url": "file:///etc/passwd", "kind": "domain"}, h)[0] == 400


def test_metrics_and_list_token(web):
    assert _get(web + "/metrics")[0] == 404                       # disabled without token
    web.app.metrics_token = "m3tr1c"
    assert _get(web + "/metrics")[0] == 401
    st, body, _ = _get(web + "/metrics", {"Authorization": "Bearer m3tr1c"})
    assert st == 200 and b"wardwire_list_entries" in body and b"wardwire_feed_ok" in body
    web.app.list_token = "t0k"
    assert _get(web + "/lists/domains-ads.txt")[0] == 401
    assert _get(web + "/lists/domains-ads.txt?token=t0k")[0] == 200
    assert _get(web + "/healthz")[0] == 200


def test_lookup_reads_database_from_older_version(web, env):
    import sqlite3
    db = env.cfg.public_dir / "lookup.db"
    con = sqlite3.connect(db)
    con.executescript("ALTER TABLE ips RENAME TO ips_new; CREATE TABLE ips(network TEXT, version INT, score INT, feeds TEXT, status TEXT, note TEXT, cc TEXT, asn INT, org TEXT);"
                      "INSERT INTO ips SELECT network, version, score, feeds, status, note, cc, asn, org FROM ips_new; DROP TABLE ips_new;")
    con.commit()
    con.close()
    h = _login(web)
    st, body, _ = _get(web + "/api/lookup?q=1.2.3.4", h)
    assert st == 200 and json.loads(body)["verdict"] == "blocked"


# ---------------------------------------------------------------- step 7

def test_pihole_actions_extra_and_vip_password_fallback(cluster):
    res = cluster.set_blocking("pi1", False, 5)
    assert res == {"pi1": "ok"} and cluster.n1["blocking"] == "disabled" and cluster.n1["timer_seen"] == 300
    assert cluster.set_blocking("all", True, None) == {"pi1": "ok", "pi2": "ok"} and cluster.n2["blocking"] == "enabled"
    assert cluster.start_gravity("pi2") is True
    for _ in range(50):
        if not cluster.gravity_state["pi2"]["running"]:
            break
        import time; time.sleep(0.1)
    assert "gravity domains" in cluster.gravity_state["pi2"]["output"] and cluster.n2["gravity_ran"]
    cluster.n1["gravity_busy"] = True
    cluster.start_gravity("pi1")
    for _ in range(50):
        if not cluster.gravity_state["pi1"]["running"]:
            break
        time.sleep(0.1)
    assert "already in progress" in cluster.gravity_state["pi1"]["error"]
    ex = cluster.extra(force=True)
    assert len(ex["history"]["pi1"]) >= 1 and ex["history"]["pi1"][0]["total"] == 60
    assert ex["sample_domains"] == 2
    # VIP with a wrong password falls back to the node passwords
    cluster.vip.password, cluster.vip._sid = "wrong", None
    assert cluster.snapshot(force=True)["vip"]["holder"] == "pi1"


def test_dnsprobe_with_fake_resolver():
    import socket, struct
    from wardwire import dnsprobe
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

    def serve():
        for _ in range(4):
            data, addr = sock.recvfrom(512)
            qtype = struct.unpack(">H", data[-4:-2])[0]
            qname_end = data.index(b"\x00", 12) + 1
            question = data[12:qname_end + 4]
            blocked = b"blocked" in data
            ans = b""
            if blocked and qtype == 1:
                ans = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + bytes(4)
            elif not blocked and qtype == 1:
                ans = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + bytes([93, 184, 216, 34])
            head = data[:2] + struct.pack(">HHHHH", 0x8180, 1, 1 if ans else 0, 0, 0)
            sock.sendto(head + question + ans, addr)

    threading.Thread(target=serve, daemon=True).start()
    dnsprobe.PORT = port
    try:
        assert dnsprobe.probe("127.0.0.1", "blocked.example")["status"] == "blocked"
        r = dnsprobe.probe("127.0.0.1", "fine.example")
        assert r["status"] == "answer" and r["answers"] == ["93.184.216.34"]
        dnsprobe.PORT = 9
        assert dnsprobe.probe("127.0.0.1", "x.example", timeout=0.3)["status"] == "error"
    finally:
        dnsprobe.PORT = 53
        sock.close()


def test_connections_override_env_and_hide_secrets(env, monkeypatch):
    from wardwire import connections
    monkeypatch.setenv("PIHOLE_1_URL", "http://10.0.0.1")
    monkeypatch.delenv("UNIFI_PASS", raising=False)
    cfg = env.cfg
    connections.update(cfg, {"PIHOLE_1_URL": "http://10.0.0.28", "UNIFI_PASS": "s3cret", "MAIL_TO": "a@example.org, b@example.org"})
    import os
    assert os.environ["PIHOLE_1_URL"] == "http://10.0.0.28" and os.environ["UNIFI_PASS"] == "s3cret"
    assert cfg.mail_to == ["a@example.org", "b@example.org"]
    d = connections.describe(cfg)
    assert d["UNIFI_PASS"] == {"set": True, "source": "dashboard"} and "s3cret" not in json.dumps(d)
    assert (cfg.state_dir / "connections.json").stat().st_mode & 0o077 == 0
    connections.update(cfg, {"UNIFI_PASS": ""})                       # empty = unchanged
    assert os.environ["UNIFI_PASS"] == "s3cret"
    connections.update(cfg, {"UNIFI_PASS": "__clear__", "PIHOLE_1_URL": ""})
    assert "UNIFI_PASS" not in os.environ and os.environ["PIHOLE_1_URL"] == "http://10.0.0.1"   # falls back to Portainer value
    for bad in ({"PIHOLE_1_URL": "ftp://x"}, {"SMTP_PORT": "99999"}, {"MAIL_FROM": "nope"}, {"NOPE": "1"}):
        with pytest.raises(connections.ConnectionsError):
            connections.update(cfg, bad)


def test_api_connections_blocking_dnstest(web, cluster):
    h = _login(web)
    web.app.pihole = cluster
    st, res = _post(web, "/api/connections", {"values": {"LIST_TOKEN": "abc123", "PIHOLE_1_NAME": "main"}}, h)
    assert st == 200 and res["connections"]["LIST_TOKEN"]["set"] is True
    assert web.app.list_token == "abc123"
    assert _get(web + "/lists/domains-ads.txt")[0] == 401
    _post(web, "/api/connections", {"values": {"LIST_TOKEN": "__clear__"}}, h)
    assert web.app.list_token == ""
    assert _post(web, "/api/connections", {"values": {"SMTP_PORT": "x"}}, h)[0] == 400
    web.app.pihole = cluster                                       # reload replaced it; restore the fake
    st, res = _post(web, "/api/pihole/blocking", {"node": "all", "enabled": False, "minutes": 5}, h)
    assert st == 200 and cluster.n1["blocking"] == "disabled"
    st, res = _post(web, "/api/pihole/gravity", {"node": "pi1"}, h)
    assert st == 200
    st, res = _post(web, "/api/dnstest", {"name": "not a domain"}, h)
    assert st == 400
    st, body, _ = _get(web + "/api/pihole/extra", h)
    assert st == 200 and "history" in json.loads(body)
    st, res = _post(web, "/api/connections/test", {"what": "mail"}, h)
    assert st == 200 and res["ok"] is False


def test_webhook_and_kuma(monkeypatch):
    from wardwire import notify
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):  # noqa: N802
            got.append(("POST", self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200); self.end_headers()
        def do_GET(self):  # noqa: N802
            got.append(("GET", self.path, None))
            self.send_response(200); self.end_headers()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("WEBHOOK_URL", base + "/hook")
    monkeypatch.setenv("UPTIME_KUMA_URL", base + "/api/push/xyz?x=1")
    assert notify.send_webhook("t", "m", ["p1"]) is True
    assert notify.kuma_heartbeat(False, "bad thing") is True
    assert got[0][2]["problems"] == ["p1"]
    assert got[1][1].startswith("/api/push/xyz?x=1&status=down&msg=bad%20thing")
    srv.shutdown()
