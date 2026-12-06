import http.server
import json
import threading
import urllib.error
import urllib.request

import pytest
from pathlib import Path

from wardwire import build, unifi
from wardwire.lookup import Lookup
from wardwire.parse import parse_domains, parse_ips
from wardwire.server import App, make_handler
from http.server import ThreadingHTTPServer


# ------------------------------------------------------------------ Parser
def test_parse_domains_formats():
    text = "\n".join([
        "# comment", "! adblock comment", "[Adblock Plus 2.0]",
        "0.0.0.0 localhost", "0.0.0.0 Ads.Example.COM", "127.0.0.1 b.example.net # trailing",
        "||abp.example^", "||abp2.example^$important", "||nope.example^$third-party",
        "||wild*.example^", "@@||allowed.example^", "plain.example", "1.2.3.4", "not_a_domain",
        "0.0.0.0", "trailing-dot.example.",
    ])
    assert parse_domains(text) == {
        "ads.example.com", "b.example.net", "abp.example", "abp2.example", "plain.example", "trailing-dot.example",
    }


def test_parse_ips_formats():
    text = "# h\n1.2.3.4\n5.6.7.0/24 ; SBL123\n9.9.9.9\t3\n2001:db8::/32\nfoo\n1.2.3.4/32\n300.1.1.1\n"
    assert parse_ips(text) == {"1.2.3.4", "5.6.7.0/24", "9.9.9.9", "2001:db8::/32"}


# ------------------------------------------------------------------ Build
def test_full_build(env):
    data = build.run_build(env.cfg, refresh_geo=False)
    pub = env.cfg.public_dir
    ads = (pub / "domains-ads.txt").read_text().splitlines()
    assert ads[0].startswith("# wardwire")
    ads = set(ads[1:])
    assert "ad1.tracker.example" in ads and "only-b.example.net" in ads
    assert "keep.example.org" in ads
    assert "localhost" not in ads and "ok.example" not in ads
    sec = set((pub / "domains-security.txt").read_text().splitlines()[1:])
    assert sec == {"evil.example", "ad1.tracker.example"}      # safe.example + subdomain removed by the allowlist

    ips = set((pub / "ips.txt").read_text().splitlines()[1:])
    # private and CGNAT are missing; 104.16.0.1 (allowlist feed) and 45.33.33.7 (allowlist file) are missing too
    assert ips == {"1.2.3.4/31", "1.2.3.6", "8.8.4.0/24", "45.9.9.0/24"}
    # UniFi: max. 3 entries before aggregation, highest scores first: 1.2.3.4 (4), 1.2.3.5 (3), 8.8.4.0/24 (3)
    unifi_ips = set((pub / "ips-unifi.txt").read_text().splitlines()[1:])
    assert unifi_ips == {"1.2.3.4/31", "8.8.4.0/24"}

    assert data["ips"]["nonglobal_dropped"] == 3          # 10.0.0.5, 192.168.1.1, 100.64.0.9
    assert data["ips"]["allowlisted"] == 2
    corro = data["ips"]["corroboration"]
    assert corro["2"] == 1                                    # only 1.2.3.4 is in both IP feeds
    names = {f["name"]: f for f in data["feeds"]}
    assert names["off"]["state"] == "disabled"
    assert data["overlap"]["domain"]["feeds"] == ["ads-a", "ads-b", "sec"]
    assert not data["problems"]


def test_min_score_filters(env):
    import yaml
    p = env.cfgdir / "feeds.yaml"
    c = yaml.safe_load(p.read_text())
    c["settings"]["min_score"]["ads"] = 2        # ads-b (weight 1) alone is no longer enough
    p.write_text(yaml.safe_dump(c))
    from wardwire.config import load_config
    cfg = load_config(env.cfgdir)
    build.run_build(cfg, refresh_geo=False)
    ads = set((cfg.public_dir / "domains-ads.txt").read_text().splitlines()[1:])
    assert "only-b.example.net" not in ads and "ad1.tracker.example" in ads


def test_feed_error_uses_cache_and_not_modified(env):
    build.run_build(env.cfg, refresh_geo=False)
    first = (env.cfg.public_dir / "domains-ads.txt").stat().st_mtime_ns
    data = build.run_build(env.cfg, refresh_geo=False)            # second run -> 304, file unchanged
    assert (env.cfg.public_dir / "domains-ads.txt").stat().st_mtime_ns == first
    assert not data["problems"]
    env.handler.fail = {"ads_a.txt"}                              # source goes down
    data = build.run_build(env.cfg, refresh_geo=False)
    assert any("ads-a" in p for p in data["problems"])
    assert "ad1.tracker.example" in (env.cfg.public_dir / "domains-ads.txt").read_text()


def test_shrink_guard_keeps_old_lists(env):
    build.run_build(env.cfg, refresh_geo=False)
    before = (env.cfg.public_dir / "domains-ads.txt").read_text()
    (env.root / "ads_a.txt").write_text("||only.one^\n")           # 300 -> 1 Eintrag
    data = build.run_build(env.cfg, refresh_geo=False)
    feed = next(f for f in data["feeds"] if f["name"] == "ads-a")
    assert feed["state"] == "rejected"
    assert (env.cfg.public_dir / "domains-ads.txt").read_text() == before
    assert any("ads-a" in p for p in data["problems"])


def test_list_guard_when_feed_removed(env):
    """Even when no feed guard triggers, the list guard protects against a suddenly almost empty file."""
    build.run_build(env.cfg, refresh_geo=False)
    before = (env.cfg.public_dir / "domains-ads.txt").read_text()
    import yaml
    from wardwire.config import load_config
    c = yaml.safe_load((env.cfgdir / "feeds.yaml").read_text())
    c["feeds"] = [f for f in c["feeds"] if f["name"] != "ads-a"]   # feed removed from the config
    (env.cfgdir / "feeds.yaml").write_text(yaml.safe_dump(c))
    cfg = load_config(env.cfgdir)
    data = build.run_build(cfg, refresh_geo=False)
    assert (cfg.public_dir / "domains-ads.txt").read_text() == before
    assert any("domains-ads.txt" in p and "shrink sharply" in p for p in data["problems"])


# ------------------------------------------------------------------ Lookup
def test_lookup(env):
    build.run_build(env.cfg, refresh_geo=False)
    lk = Lookup(env.cfg.public_dir, env.cfg.geo_dir)
    r = lk.query("https://Ad1.Tracker.Example/path?x=1")
    assert r["verdict"] == "blocked"
    assert {m["category"] for m in r["matches"]} == {"ads", "security"}
    assert lk.query("deep.sub.evil.example")["verdict"] == "parent_listed"
    assert lk.query("sub.safe.example")["verdict"] == "allowlisted"
    assert lk.query("unknown.example")["verdict"] == "not_listed"
    r = lk.query("1.2.3.4")
    assert r["verdict"] == "blocked" and r["matches"][0]["score"] == 4
    assert lk.query("104.16.0.1")["verdict"] == "allowlisted"
    assert lk.query("10.0.0.5")["verdict"] == "not_public"
    assert lk.query("8.8.4.4")["verdict"] == "blocked"            # lies inside 8.8.4.0/24
    assert "error" in lk.query("")


# ------------------------------------------------------------------ Web server
class _FakeNet:
    """Stands in for live DNS/RDAP so the tests need no network."""
    def inspect_domain(self, host, ip_checker=None):
        return {"kind": "domain", "dns": {"ips": [], "error": None, "sinkhole": False}, "rdap": {"available": False, "note": "fake"}}

    def inspect_ip(self, ip):
        return {"kind": "ip", "ptr": {"names": ["host.example.net"], "error": None}, "domain": None, "network": None}


class Web(str):
    app = None


@pytest.fixture
def web(env):
    build.run_build(env.cfg, refresh_geo=False)
    env.cfg.require_mfa = False
    app = App(env.cfg)
    app.netinfo = _FakeNet()
    app.auth._create_user("admin", "correct horse battery")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    w = Web(f"http://127.0.0.1:{httpd.server_address[1]}")
    w.app = app
    yield w
    httpd.shutdown()


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def _login(web) -> dict:
    req = urllib.request.Request(web + "/auth/login", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"username": "admin", "password": "correct horse battery"}).encode())
    with urllib.request.urlopen(req) as r:
        cookie = r.headers["Set-Cookie"].split(";")[0]
    return {"Cookie": cookie}


def test_web_lists_etag_and_fetch_log(web):
    st, body, h = _get(web + "/lists/domains-ads.txt")          # lists need no login (Pi-hole cannot log in)
    assert st == 200 and b"ad1.tracker.example" in body
    st, _, _ = _get(web + "/lists/domains-ads.txt", {"If-None-Match": h["ETag"]})
    assert st == 304
    st, body, _ = _get(web + "/data.json", _login(web))
    d = json.loads(body)
    assert d["fetches"]["domains-ads.txt"]["127.0.0.1"]["status"] == 304
    assert d["clients"]["127.0.0.1"] == "Test-Client"


def test_web_security(web):
    for bad in ("/lists/../state/state.json", "/lists/%2e%2e/state/state.json", "/lists/lookup.db",
                "/static/../feeds.yaml", "/static/%2e%2e/x", "/lists/data.json", "/lists/auth.db"):
        st, _, _ = _get(web + bad)
        assert st in (404, 401), bad
        assert b"scrypt" not in _get(web + bad)[1]
    ck = _login(web)
    st, body, _ = _get(web + "/api/lookup?q=" + "a" * 400, ck)
    assert st == 400
    st, body, _ = _get(web + "/api/lookup?q=ad1.tracker.example", ck)
    assert st == 200 and json.loads(body)["verdict"] == "blocked"
    assert "intel" in json.loads(body)
    st, body, _ = _get(web + "/api/lookup?q=1.2.3.4", ck)
    assert json.loads(body)["intel"]["ptr"]["names"] == ["host.example.net"]
    assert _get(web + "/healthz")[0] == 200


# ------------------------------------------------------------------ UniFi
class FakeClient:
    def __init__(self, members, gtype="address-group"):
        self.group = {"_id": "g1", "name": "wardwire", "group_type": gtype, "group_members": list(members)}
        self.updated = None

    def groups(self):
        return [self.group]

    def update_group(self, g):
        self.updated = g


def test_unifi_sync(env, monkeypatch):
    build.run_build(env.cfg, refresh_geo=False)
    wanted = unifi.read_list(env.cfg.public_dir / "ips-unifi.txt")
    c = FakeClient(["9.9.9.9"])
    r = unifi.sync(env.cfg, dry_run=True, client=c)
    assert r["dry_run"] and not r["applied"] and c.updated is None and r["add"] == len(wanted)
    r = unifi.sync(env.cfg, dry_run=False, client=c)
    assert r["applied"] and sorted(c.updated["group_members"]) == sorted(wanted)
    assert unifi.sync(env.cfg, dry_run=False, client=FakeClient(wanted))["applied"] is False   # already up to date
    with pytest.raises(unifi.UnifiError):
        unifi.sync(env.cfg, dry_run=False, client=FakeClient([], gtype="ipv6-address-group"))
    big = [f"7.7.{i // 250}.{i % 250 + 1}" for i in range(400)]
    with pytest.raises(unifi.UnifiError, match="less than half"):
        unifi.sync(env.cfg, dry_run=False, client=FakeClient(big))


# ------------------------------------------------------------------ Konfig-Fallback
def test_config_falls_back_to_defaults(tmp_path, monkeypatch):
    from wardwire.config import load_config
    empty = tmp_path / "leer"
    empty.mkdir()
    monkeypatch.setenv("WARDWIRE_DATA", str(tmp_path / "d"))
    cfg = load_config(empty)                        # no feeds.yaml in the folder -> bundled defaults
    assert any(f.name == "hagezi-pro" for f in cfg.feeds)
    (empty / "allowlist.txt").write_text("meine.example\n")   # a single file overrides only that file
    assert load_config(empty).allow_domains == {"meine.example"}


def _fake_smtp():
    """Minimaler SMTP-Server ohne Login/TLS; sammelt empfangene Mails."""
    import socketserver
    mails = []

    class H(socketserver.StreamRequestHandler):
        def handle(self):
            w = lambda s: self.wfile.write((s + "\r\n").encode())
            w("220 fake ESMTP")
            cur = {"to": [], "data": ""}
            while True:
                line = self.rfile.readline().decode(errors="replace")
                if not line:
                    return
                cmd = line[:4].upper()
                if cmd in ("EHLO", "HELO"):
                    w("250 fake")
                elif cmd == "MAIL":
                    cur = {"from": line.split(":", 1)[1].strip(), "to": [], "data": ""}
                    w("250 ok")
                elif cmd == "RCPT":
                    cur["to"].append(line.split(":", 1)[1].strip())
                    w("250 ok")
                elif cmd == "DATA":
                    w("354 go")
                    buf = []
                    while True:
                        l = self.rfile.readline().decode(errors="replace")
                        if l in (".\r\n", ".\n"):
                            break
                        buf.append(l)
                    cur["data"] = "".join(buf)
                    mails.append(cur)
                    w("250 queued")
                elif cmd == "QUIT":
                    w("221 bye")
                    return
                else:
                    w("250 ok")

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, mails


def test_notify_mail(tmp_path, monkeypatch):
    from wardwire import notify
    from wardwire.config import load_config
    srv, mails = _fake_smtp()
    d = tmp_path / "c"
    d.mkdir()
    monkeypatch.setenv("WARDWIRE_DATA", str(tmp_path / "d"))
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", str(srv.server_address[1]))
    monkeypatch.setenv("MAIL_FROM", "hostmaster@jaekle.ch")
    monkeypatch.setenv("MAIL_TO", "yves@jaekle.ch")
    cfg = load_config(d)
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    notify.notify_if_changed(cfg, ["feed x: error"])
    assert len(mails) == 1
    m = mails[0]
    assert "hostmaster@jaekle.ch" in m["from"] and "yves@jaekle.ch" in m["to"][0]
    assert "Subject: wardwire: problems" in m["data"] and "feed x: error" in m["data"]
    notify.notify_if_changed(cfg, ["feed x: error"])        # unchanged -> no second mail
    assert len(mails) == 1
    from wardwire import alerts
    alerts.update(cfg, {"recovery": True})                    # all-clear mails are opt-in
    notify.notify_if_changed(cfg, [])                         # all clear
    assert len(mails) == 2 and "healthy again" in mails[1]["data"]
    # server unreachable: no crash, marker stays -> retry on the next build
    srv.shutdown(); srv.server_close()
    notify.notify_if_changed(cfg, ["neu"])
    assert len(mails) == 2
    monkeypatch.setenv("SMTP_HOST", "-")
    assert load_config(d).smtp_host is None


# ------------------------------------------------------------------ version / update check
def test_version_parse_and_update_check(tmp_path, monkeypatch):
    from wardwire import version as V
    from wardwire.config import load_config
    assert V.parse("0.10.0") > V.parse("0.9.9") and V.parse("v1.2") == (1, 2, 0, 0) and V.parse("junk") is None
    assert V.read_version() == (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    monkeypatch.setenv("WARDWIRE_DATA", str(tmp_path / "d"))
    d = tmp_path / "c"
    d.mkdir()
    cfg = load_config(d)
    served = {"body": b"99.0.0\n", "code": 200}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            self.send_response(served["code"])
            self.end_headers()
            self.wfile.write(served["body"])

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/VERSION"
    st = V.UpdateChecker(cfg, url=url).status()
    assert st["update_available"] is True and st["latest"] == "99.0.0" and st["error"] is None
    served["body"] = V.read_version().encode()
    assert V.UpdateChecker(cfg, url=url).status()["update_available"] is False       # same version
    served["body"] = b"<html>not a version</html>"
    bad = V.UpdateChecker(cfg, url=url).status()
    assert bad["error"] and bad["update_available"] is False                          # garbage is ignored
    served["code"] = 404
    assert V.UpdateChecker(cfg, url=url).status()["error"]
    cfg.update_check = False
    off = V.UpdateChecker(cfg, url=url).status()
    assert off["enabled"] is False and "latest" not in off
    srv.shutdown()


def test_version_endpoint_needs_login(web):
    web.app.updates.enabled = False                          # no network in tests
    assert _get(web + "/api/version")[0] == 401
    st, body, _ = _get(web + "/api/version", _login(web))
    assert st == 200 and json.loads(body)["version"] == (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
