"""Step 8: roles, quarantine, preview, history, Pi-hole groups, destinations, export, replica sync."""
import json
import os
import urllib.error
import urllib.request

import pytest

from wardwire import build, settings, sync
from wardwire.config import load_config
from test_wardwire import _get, _login, web  # noqa: F401
from test_step6 import _post, cluster, _isolate_env  # noqa: F401


def _login_as(web, user, pw):
    req = urllib.request.Request(web + "/auth/login", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"username": user, "password": pw}).encode())
    with urllib.request.urlopen(req) as r:
        return {"Cookie": r.headers["Set-Cookie"].split(";")[0]}


# ---------------------------------------------------------------- roles

def test_roles_viewer_is_read_only_and_last_admin_is_protected(web):
    h = _login(web)
    st, res = _post(web, "/api/users", {"op": "create", "username": "guest", "password": "another long passphrase", "role": "viewer"}, h)
    assert st == 200 and {u["username"] for u in res["users"]} == {"admin", "guest"}
    guest = _login_as(web, "guest", "another long passphrase")
    assert json.loads(_get(web + "/api/config", guest)[1])["role"] == "viewer"
    assert _get(web + "/api/settings", guest)[0] == 200 and _get(web + "/api/pihole", guest)[0] == 200
    assert _get(web + "/api/users", guest)[0] == 403 and _get(web + "/api/audit", guest)[0] == 403
    assert _get(web + "/api/connections", guest)[0] == 403
    assert _post(web, "/api/rebuild", {}, guest)[0] == 403
    assert _post(web, "/api/settings", {"op": "add_block", "items": ["x.example"]}, guest)[0] == 403
    assert _post(web, "/api/users", {"op": "create", "username": "x", "password": "another long passphrase", "role": "admin"}, guest)[0] == 403
    users = {u["username"]: u["id"] for u in res["users"]}
    assert _post(web, "/api/users", {"op": "role", "id": users["admin"], "role": "viewer"}, h)[0] == 409      # not yourself
    assert _post(web, "/api/users", {"op": "delete", "id": users["admin"]}, h)[0] == 409
    assert _post(web, "/api/users", {"op": "role", "id": users["guest"], "role": "admin"}, h)[0] == 200
    assert _post(web, "/api/users", {"op": "role", "id": users["guest"], "role": "viewer"}, h)[0] == 200
    web.app.auth.set_role(users["guest"], "viewer")
    from wardwire.auth import AuthError
    with pytest.raises(AuthError):
        web.app.auth.set_role(users["admin"], "viewer")                                                  # would leave no admin
    st, res = _post(web, "/api/users", {"op": "reset", "id": users["guest"], "password": "a third long passphrase", "reset_mfa": True}, h)
    assert st == 200
    assert _get(web + "/api/config", guest)[0] == 401                                                       # sessions were dropped
    assert _post(web, "/api/users", {"op": "delete", "id": users["guest"]}, h)[0] == 200


# ---------------------------------------------------------------- quarantine, preview, history

def _grow_ads_a(env, n=900):
    big = "\n".join(f"||new{i}.tracker.example^" for i in range(n))
    (env.root / "ads_a.txt").write_text("! Adblock\n" + big + "\n")


def test_quarantine_holds_a_feed_that_explodes_until_approved(env):
    cfg = env.cfg
    build.run_build(cfg, refresh_geo=False)
    before = (cfg.public_dir / "domains-ads.txt").read_text()
    _grow_ads_a(env)
    data = build.run_build(cfg, refresh_geo=False)
    f = {x["name"]: x for x in data["feeds"]}["ads-a"]
    assert f["state"] == "quarantined" and "grew from" in f["detail"]
    assert (cfg.public_dir / "domains-ads.txt").read_text() == before            # old version stays active
    assert any("held back" in p for p in data["problems"])
    data = build.run_build(cfg, refresh_geo=False)                                # still held without approval
    assert {x["name"]: x for x in data["feeds"]}["ads-a"]["state"] == "quarantined"
    build.approve_feed(cfg, "ads-a")
    data = build.run_build(cfg, refresh_geo=False)
    assert {x["name"]: x for x in data["feeds"]}["ads-a"]["state"] == "ok"
    assert "new5.tracker.example" in (cfg.public_dir / "domains-ads.txt").read_text()
    assert build.read_approvals(cfg) == set()                                     # approval is single use


def test_quarantine_on_allowlist_hits(env):
    cfg = env.cfg
    allow = "\n".join(f"safe{i}.example" for i in range(400))
    (cfg.config_dir / "allowlist.txt").write_text(allow + "\n")
    cfg2 = load_config(cfg.config_dir)
    cfg2.ensure_dirs()
    build.run_build(cfg2, refresh_geo=False)
    (env.root / "ads_a.txt").write_text("! Adblock\n" + "\n".join(f"||ad{i}.tracker.example^" for i in range(300)) + "\n"
                                        + "\n".join(f"||safe{i}.example^" for i in range(300)) + "\n")
    data = build.run_build(cfg2, refresh_geo=False)
    f = {x["name"]: x for x in data["feeds"]}["ads-a"]
    assert f["state"] == "quarantined" and "allowlist" in f["detail"]


def test_preview_writes_nothing_and_reports_diff(env):
    cfg = env.cfg
    build.run_build(cfg, refresh_geo=False)
    snap = {p.name: p.read_bytes() for p in cfg.public_dir.iterdir()}
    state = (cfg.state_dir / "state.json").read_bytes()
    settings.update(cfg, "add_block", {"items": ["preview-only.example"]})
    res = build.run_build(cfg, refresh_geo=False, preview=True)
    custom = next(f for f in res["files"] if f["file"] == "domains-custom.txt")
    assert res["preview"] and custom["added"] == 1 and custom["added_sample"] == ["preview-only.example"]
    assert {p.name: p.read_bytes() for p in cfg.public_dir.iterdir()} == snap
    assert (cfg.state_dir / "state.json").read_bytes() == state
    assert not (cfg.public_dir / "domains-custom.txt").exists()


def test_history_and_web_preview(web, env):
    h = _login(web)
    st, body, _ = _get(web + "/api/history", h)
    hist = json.loads(body)
    assert st == 200 and hist["builds"] >= 1 and hist["days"][0]["added"] > 0 and hist["newest"]
    st, res = _post(web, "/api/preview", {}, h)
    assert st == 200
    import time
    for _ in range(100):
        r = json.loads(_get(web + "/api/preview", h)[1])
        if not r["running"]:
            break
        time.sleep(0.2)
    assert r["result"]["preview"] is True and r["error"] is None


def test_quarantine_approve_endpoint(web, env):
    h = _login(web)
    assert _post(web, "/api/quarantine/approve", {"name": "Bad Name"}, h)[0] == 400
    assert _post(web, "/api/quarantine/approve", {"name": "ads-a"}, h)[0] == 200
    assert build.read_approvals(env.cfg) == {"ads-a"}
    from wardwire import control
    control.rebuild.clear()


# ---------------------------------------------------------------- Pi-hole groups, destinations

def test_pihole_groups_view_and_set(cluster):
    g = cluster.groups()
    assert g["pi1"]["clients"][0]["client"] == "10.0.0.50" and g["pi1"]["groups"][1]["name"] == "Security"
    res = cluster.set_groups("client", "all", "10.0.0.50", ["Security"])
    assert res == {"pi1": "ok", "pi2": "ok"} and cluster.n1["clients"][0]["groups"] == [5]
    assert cluster.n1["puts"][-1][0] == "/api/clients/10.0.0.50"
    assert cluster.set_groups("client", "pi1", "10.0.0.50", ["Nope"])["pi1"].startswith("group missing")
    assert cluster.set_groups("client", "pi1", "1.1.1.1", ["Security"])["pi1"] == "client not found"
    res = cluster.set_groups("list", "pi2", "http://a", ["Default", "Security"])
    assert res == {"pi2": "ok"} and "type=block" in cluster.n2["puts"][-1][0] and cluster.n2["puts"][-1][1]["groups"] == [0, 5]


def test_destinations(cluster, monkeypatch, tmp_path):
    import socket
    from wardwire import geo as geomod
    real = socket.getaddrinfo
    fake = {"good.example": "93.184.216.34", "cdn.example": "1.1.1.1"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", (fake[host], 0))] if host in fake else real(host, *a, **k))

    class FakeGeo:
        available = True
        def __init__(self, d): pass
        def lookup(self, ip): return {"cc": "US" if ip.startswith("93") else "AU"}
        def close(self): pass
    monkeypatch.setattr(geomod, "Geo", FakeGeo)
    cluster.geo_dir = tmp_path
    d = cluster.destinations(force=True)
    assert d["geo"] and d["resolved"] == 2
    assert d["countries"][0] == {"cc": "US", "count": 80, "domains": ["good.example"], "list": [{"domain": "good.example", "count": 80}]}      # 40 per node x 2 nodes


# ---------------------------------------------------------------- export, replica sync

def test_export_csv_and_json(web):
    h = _login(web)
    st, body, hd = _get(web + "/api/export?kind=domains&category=ads&format=csv", h)
    lines = body.decode().splitlines()
    assert st == 200 and lines[0] == "domain,category,score,feeds" and any(l.startswith("ad5.tracker.example,ads,2") for l in lines)
    st, body, _ = _get(web + "/api/export?kind=ips&format=json", h)
    rows = [json.loads(l) for l in body.decode().splitlines()]
    assert st == 200 and any(r["network"] == "1.2.3.4" and r["first_seen"] for r in rows)
    assert _get(web + "/api/export?kind=nope", h)[0] == 400
    assert _get(web + "/api/export?kind=domains&category=../x", h)[0] == 400
    assert _get(web + "/api/export?kind=ips")[0] == 401


def test_replica_pulls_settings_from_primary(web, env, tmp_path, monkeypatch):
    settings.update(env.cfg, "add_block", {"items": ["from-primary.example"]})
    settings.update(env.cfg, "set_min_score", {"category": "ads", "value": 4})
    assert _get(web + "/api/sync/settings")[0] == 404                           # disabled without a token
    monkeypatch.setenv("SYNC_TOKEN", "s3cr3t")
    assert _get(web + "/api/sync/settings")[0] == 401
    assert _get(web + "/api/sync/settings", {"Authorization": "Bearer s3cr3t"})[0] == 200
    # a second instance with its own data dir
    monkeypatch.setenv("WARDWIRE_DATA", str(tmp_path / "replica"))
    cfg2 = load_config(env.cfgdir)
    cfg2.ensure_dirs()
    monkeypatch.setenv("SYNC_FROM", str(web))
    monkeypatch.setenv("SYNC_FROM_TOKEN", "wrong")
    r = sync.pull(cfg2)
    assert r["ok"] is False and "token rejected" in r["error"]
    monkeypatch.setenv("SYNC_FROM_TOKEN", "s3cr3t")
    r = sync.pull(cfg2)
    assert r["ok"] and r["changed"]
    assert settings.load(cfg2)["block"] == ["from-primary.example"] and settings.load(cfg2)["min_score"]["ads"] == 4
    assert sync.pull(cfg2)["changed"] is False
    assert sync.status(cfg2)["replica"] is True


def test_replica_settings_are_read_only(web, monkeypatch):
    h = _login(web)
    monkeypatch.setenv("SYNC_FROM", "http://127.0.0.1:9")
    st, res = _post(web, "/api/settings", {"op": "add_block", "items": ["x.example"]}, h)
    assert st == 409 and "primary" in res["error"]


# ---------------------------------------------------------------- alert settings / de-duplication
def test_monitor_debounce_cooldown_and_categories(cluster, env, monkeypatch):
    import json as _j
    from wardwire import alerts, notify, pihole
    cfg = env.cfg
    sent = []
    monkeypatch.setattr(notify, "send_mail", lambda c, s, b: sent.append((s, b)))
    monkeypatch.setattr(notify, "send_webhook", lambda *a, **k: True)
    cfg.smtp_host, cfg.mail_from, cfg.mail_to = "x", "a@b.c", ["d@e.f"]
    alerts.update(cfg, {"checks_needed": 2, "cooldown_min": 60, "recovery": True})
    mon = pihole.Monitor(cfg, lambda: cluster)
    cluster.nodes[1].url = "http://127.0.0.1:1"                      # node 2 is down
    mon.check_once(); assert not sent                                   # first sighting: wait
    mon.check_once(); assert len(sent) == 1 and "not reachable" in sent[0][1]
    mon.check_once(); mon.check_once(); assert len(sent) == 1          # same problem: no repeat
    snap = {"enabled": True, "nodes": [], "drift": {"comparable": True, "in_sync": False, "lists_only_a": [], "lists_only_b": [], "gravity_diff": 50}}
    assert not pihole.problem_items(snap, 5, 1000)                       # below tolerance
    assert pihole.problem_items(snap, 5, 10)
    alerts.update(cfg, {"pihole_down": False})
    mon.check_once(); assert len(sent) == 1                             # category off: silent, no 'clear' spam
    alerts.update(cfg, {"mute_hours": 1})
    assert alerts.muted(alerts.load(cfg))
    import pytest
    with pytest.raises(Exception):
        alerts.update(cfg, {"checks_needed": 0})


def test_unifi_split_and_create(env):
    from wardwire import build, unifi
    build.run_build(env.cfg, refresh_geo=False)
    env.cfg.unifi_max_entries = 100000
    lines = [f"10.{i // 250}.{i % 250}.0/24" for i in range(450)]
    (env.cfg.public_dir / "ips-unifi.txt").write_text("\n".join(lines) + "\n")
    env.cfg.unifi_group_size = 200

    class C:
        def __init__(self):
            self.g = [{"_id": "x", "name": "wardwire", "group_type": "address-group", "group_members": []},
                      {"_id": "y", "name": "wardwire-5", "group_type": "address-group", "group_members": ["1.1.1.1/32"]}]
            self.created = []
        def groups(self): return self.g
        def update_group(self, g): self.updated = g
        def create_group(self, n, t, m): self.created.append((n, len(m)))
    c = C()
    r = unifi.sync(env.cfg, dry_run=True, client=c)
    assert [x["group"] for x in r["groups"]][:3] == ["wardwire", "wardwire-2", "wardwire-3"] and r["entries"] == 450 and not c.created
    r = unifi.sync(env.cfg, dry_run=False, client=c)
    assert c.created == [("wardwire-2", 200), ("wardwire-3", 50)] and r["applied"]
    assert unifi.group_names("w", 3) == ["w", "w-2", "w-3"]


def test_cmd_run_does_not_crash_before_the_build(env, monkeypatch, caplog):
    """Regression: cmd_run used `sync` without importing it, so every build failed after step 8."""
    import logging
    from wardwire import __main__ as m, build as buildmod, control
    calls = []
    monkeypatch.setattr(buildmod, "run_build", lambda cfg, **k: calls.append(1))
    monkeypatch.setattr(control, "wait", lambda stop, s: (_ for _ in ()).throw(KeyboardInterrupt()))
    with caplog.at_level(logging.ERROR):
        with pytest.raises(KeyboardInterrupt):
            m.cmd_run(env.cfg)
    assert calls == [1] and "Build failed" not in caplog.text


def test_log_buffer_filters_and_redacts(tmp_path, monkeypatch):
    import logging
    from wardwire import logbuf
    monkeypatch.setenv("UNIFI_PASS", "supersecret99")
    b = logbuf.Buffer(tmp_path / "l.jsonl")
    lg = logging.getLogger("wardwire.t"); lg.propagate = False; lg.addHandler(b); lg.setLevel(logging.INFO)
    lg.info("login with supersecret99 and token=abc123 ok")
    lg.error("boom")
    r = b.query(level="ERROR")
    assert [e["m"] for e in r["entries"]] == ["boom"]
    first = b.query()["entries"][0]["m"]
    assert "supersecret99" not in first and "abc123" not in first
    b2 = logbuf.Buffer(tmp_path / "l.jsonl")                              # survives a restart
    assert len(b2.query()["entries"]) == 2
    assert b.query(since=r["last_id"])["entries"] == []


def test_ntfy_and_telegram(monkeypatch):
    import json as _j
    from wardwire import notify
    seen = []

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
    def fake(req, timeout=0):
        seen.append((req.full_url, dict(req.header_items()), req.data))
        return R()
    monkeypatch.setattr(notify.urllib.request, "urlopen", fake)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic"); monkeypatch.setenv("NTFY_TOKEN", "tk_1")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:ABC"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    assert notify.send_ntfy("wardwire: problems", "- feed x", urgent=True) and notify.send_telegram("t", "m")
    (u1, h1, d1), (u2, h2, d2) = seen
    assert u1 == "https://ntfy.example/topic" and h1["Authorization"] == "Bearer tk_1" and h1["Priority"] == "high" and d1 == b"- feed x"
    assert u2 == "https://api.telegram.org/bot123:ABC/sendMessage" and _j.loads(d2)["chat_id"] == "42"
    monkeypatch.delenv("NTFY_URL"); monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    seen.clear(); assert notify.send_ntfy("a", "b") and notify.send_telegram("a", "b") and not seen   # unset = silently skipped


def test_hourly_previous(tmp_path, monkeypatch):
    import time as _t
    from wardwire import pihole
    c = pihole.Cluster.__new__(pihole.Cluster)
    c.state_dir = tmp_path
    now_h = int(_t.time()) // 3600 * 3600
    hist = {"n1": [{"hour": now_h - h * 3600, "total": 10, "blocked": h} for h in (0, 30, 60)]}
    prev = c._remember(hist)
    assert [r["blocked"] for r in prev["n1"]] == [30]           # only the 24..47 h window
    assert (tmp_path / "ph_hourly.json").exists()


def test_doh_ip_list_and_group(env, monkeypatch):
    """Step 13: doh_ip feeds -> ips-doh.txt (IPv4, global only, no scoring/allowlist) -> own UniFi group."""
    import yaml
    from wardwire import build, unifi
    from wardwire.config import load_config
    (env.root / "doh.txt").write_text("# doh\n1.1.1.1\n1.0.0.1\n8.8.8.8\n10.1.1.1\n2606:4700:4700::1111\n104.16.0.5\n")
    raw = yaml.safe_load((env.cfgdir / "feeds.yaml").read_text())
    raw["feeds"].append({"name": "doh", "kind": "doh_ip", "weight": 1, "url": f"{env.base}/doh.txt"})
    (env.cfgdir / "feeds.yaml").write_text(yaml.safe_dump(raw))
    cfg = load_config(env.cfgdir)
    cfg.ensure_dirs()
    build.run_build(cfg, refresh_geo=False)
    got = set((cfg.public_dir / "ips-doh.txt").read_text().splitlines()[1:])
    # 104.16.0.5 is in the Cloudflare allowlist feed, but the DoH list is for blocking DoH servers, so it stays; private + IPv6 are dropped
    assert got == {"1.0.0.1/32", "1.1.1.1/32", "8.8.8.8/32", "104.16.0.5/32"} or got == {"1.0.0.1", "1.1.1.1", "8.8.8.8", "104.16.0.5"}
    assert "1.1.1.1" not in (cfg.public_dir / "ips.txt").read_text()    # not mixed into the security IP list

    class C:
        def __init__(self):
            self.g = []; self.created = []
        def groups(self): return self.g
        def update_group(self, g): pass
        def create_group(self, n, t, m): self.created.append((n, t, len(m)))
    cfg.unifi_max_entries = 100
    monkeypatch.setenv("UNIFI_GROUP_DOH", "wardwire-doh")
    c = C()
    r = unifi.sync(cfg, dry_run=False, client=c)
    assert ("wardwire-doh", "address-group", 4) in c.created and r["doh"]["applied"]
    monkeypatch.delenv("UNIFI_GROUP_DOH")
    c2 = C()
    unifi.sync(cfg, dry_run=False, client=c2)
    assert all(n != "wardwire-doh" for n, _, _ in c2.created)             # not configured = not touched
