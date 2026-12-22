"""0.18.0: radar backend (shared buffer, status -> allowed/blocked + reason), endpoint, static checks of the map/radar UI."""
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from test_step22 import FakePihole, _full_login, pihole  # noqa: F401
from wardwire import radar as radarmod

WEB = Path(__file__).resolve().parent.parent / "web"


def q(i, domain, status, age=5, client="tv", **kw):
    d = {"id": i, "time": time.time() - age, "domain": domain, "status": status, "type": "A",
         "client": {"ip": "10.0.0.7", "name": client}}
    d.update(kw)
    return d


def hand(domain, kind="regex", rtype="deny", enabled=True):
    FakePihole.domains.append({"id": len(FakePihole.domains) + 1, "type": rtype, "kind": kind, "domain": domain,
                               "comment": "by hand", "groups": [0], "enabled": enabled})


def test_classify():
    assert radarmod.classify("FORWARDED") == ("allowed", "")
    assert radarmod.classify("CACHE") == ("allowed", "")
    assert radarmod.classify("GRAVITY") == ("blocked", "list")
    assert radarmod.classify("GRAVITY_CNAME") == ("blocked", "list")
    assert radarmod.classify("REGEX") == ("blocked", "regex")
    assert radarmod.classify("DENYLIST") == ("blocked", "exact")
    assert radarmod.classify("EXTERNAL_BLOCKED_IP") == ("blocked", "upstream")
    assert radarmod.classify("IN_PROGRESS")[0] == "skip" and radarmod.classify("UNKNOWN")[0] == "skip"


def test_events_reasons_and_rules(pihole, monkeypatch):
    monkeypatch.setattr(radarmod, "MIN_GAP", 0)
    hand(r"(\.|^)tiktok\.com$")
    hand("log.tv.example", kind="exact")
    hand(r"(\.|^)cloud\.microsoft$", rtype="allow")
    FakePihole.qlog = [
        q(1, "t.tiktok.com", "REGEX"),
        q(2, "log.tv.example", "DENYLIST"),
        q(3, "ads.example.net", "GRAVITY", list_id=3),
        q(4, "teams.cloud.microsoft", "FORWARDED"),
        q(5, "plain.example.org", "CACHE"),
        q(6, "pending.example", "IN_PROGRESS"),
    ]
    r = pihole.radar.events(0)
    by = {e["domain"]: e for e in r["events"] if e["node"] == "PIHOLE01" or e["node"] == "p1"}
    assert len(by) == 5                                           # IN_PROGRESS is skipped
    assert by["t.tiktok.com"]["s"] == "b" and by["t.tiktok.com"]["rule"]["kind"] == "regex" and by["t.tiktok.com"]["rule"]["ours"] is False
    assert by["log.tv.example"]["how"] == "exact" and by["log.tv.example"]["rule"]["domain"] == "log.tv.example"
    assert by["ads.example.net"]["why"] == {"list_id": 3, "list": "https://example.invalid/hosts.txt"} and by["ads.example.net"]["rule"] is None
    assert by["teams.cloud.microsoft"]["s"] == "a" and by["teams.cloud.microsoft"]["rule"]["type"] == "allow"
    assert by["plain.example.org"]["s"] == "a" and by["plain.example.org"]["rule"] is None and by["plain.example.org"]["client"] == "tv"


def test_no_duplicates_and_only_new_after_seq(pihole, monkeypatch):
    monkeypatch.setattr(radarmod, "MIN_GAP", 0)
    FakePihole.qlog = [q(1, "a.example", "FORWARDED"), q(2, "b.example", "GRAVITY")]
    first = pihole.radar.events(0)
    n = len(first["events"])
    assert n == 4                                                 # two nodes with identical data
    again = pihole.radar.events(first["seq"])
    assert again["events"] == []                                  # nothing new, nothing repeated
    FakePihole.qlog.append(q(3, "c.example", "FORWARDED", age=0))
    new = pihole.radar.events(first["seq"])
    assert {e["domain"] for e in new["events"]} == {"c.example"} and len(new["events"]) == 2 and new["seq"] == first["seq"] + 2


def test_min_gap_protects_the_pi_holes(pihole):
    FakePihole.qlog = [q(1, "a.example", "FORWARDED")]
    r1 = pihole.radar.events(0)
    FakePihole.qlog.append(q(2, "b.example", "FORWARDED", age=0))
    r2 = pihole.radar.events(r1["seq"])                           # within MIN_GAP: served from the buffer, no new read
    assert r2["events"] == []


def test_offline_node_is_reported(pihole, monkeypatch):
    from wardwire.pihole import Cluster, Node
    monkeypatch.setattr(radarmod, "MIN_GAP", 0)
    FakePihole.qlog = [q(1, "a.example", "FORWARDED")]
    cl = Cluster([pihole.nodes[0], Node("dead", "http://127.0.0.1:1", "pw")], None, None)
    r = cl.radar.events(0)
    assert len(r["events"]) == 1 and r["errors"] and r["errors"][0].startswith("dead")


def test_endpoint_admin_only_and_after(pihole, env, monkeypatch):
    from wardwire import build
    from wardwire.server import App, make_handler
    monkeypatch.setattr(radarmod, "MIN_GAP", 0)
    build.run_build(env.cfg, refresh_geo=False)
    app = App(env.cfg)
    app.pihole = pihole
    FakePihole.qlog = [q(1, "a.example", "FORWARDED"), q(2, "b.example", "REGEX")]
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.port = httpd.server_address[1]
    try:
        c = _full_login(app)
        st, j, _ = c.req("GET", "/api/radar")
        assert st == 200 and j["enabled"] and len(j["events"]) == 4 and j["nodes"]
        st, j2, _ = c.req("GET", f"/api/radar?after={j['seq']}")
        assert st == 200 and j2["events"] == []
        st, j3, _ = c.req("GET", "/api/radar?after=junk")
        assert st == 200
        st, data, _ = c.req("GET", "/data.json")
        assert "by_country" in data["ips"]
    finally:
        httpd.shutdown()


def test_ui_has_map_styles_country_panel_and_radar_tab():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="radar"' in html and 'data-panel="radar"' in html and 'id="rd-log"' in html
    assert 'id="rd-live"' in html and 'id="cpanel"' in html
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "geoEqualEarth" in app and "\"radar\"" in app and "ww-mapstyle" in app
    js = (WEB / "panels5.js").read_text(encoding="utf-8")
    assert "radarOverlay" in js and "/api/radar" in js and "openRuleEditor" in js
