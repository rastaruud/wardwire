"""Step 13: UniFi DoH group - only that group, buttons (preview / sync), auto switch, last status, guards."""
import json

import pytest

from wardwire import build, unifi


class Fake:
    def __init__(self, groups=None):
        self.g = groups or []
        self.created, self.updated = [], []

    def groups(self): return self.g
    def create_group(self, n, t, m): self.created.append((n, t, sorted(m)))
    def update_group(self, g): self.updated.append(g)


def _doh(env, lines):
    (env.cfg.public_dir / "ips-doh.txt").write_text("\n".join(["# doh"] + lines) + "\n")


def test_only_doh_group_when_main_is_off(env, monkeypatch):
    build.run_build(env.cfg, refresh_geo=False)
    _doh(env, ["1.1.1.1/32", "8.8.8.8/32"])
    monkeypatch.setenv("UNIFI_GROUP", "-")
    monkeypatch.setenv("UNIFI_GROUP_DOH", "wardwire-doh-ips")
    c = Fake()
    r = unifi.sync(env.cfg, dry_run=False, client=c)
    assert c.created == [("wardwire-doh-ips", "address-group", ["1.1.1.1/32", "8.8.8.8/32"])]
    assert r["doh"]["applied"] and "group" not in {k: 1 for k in r if k != "doh"}   # nothing else was touched


def test_nothing_configured_is_an_error(env, monkeypatch):
    monkeypatch.setenv("UNIFI_GROUP", "off")
    monkeypatch.delenv("UNIFI_GROUP_DOH", raising=False)
    monkeypatch.delenv("UNIFI_GROUP6", raising=False)
    with pytest.raises(unifi.UnifiError, match="No group"):
        unifi.sync(env.cfg, dry_run=True, client=Fake())


def test_other_groups_are_never_touched(env, monkeypatch):
    build.run_build(env.cfg, refresh_geo=False)
    _doh(env, ["1.1.1.1/32"])
    monkeypatch.setenv("UNIFI_GROUP", "-")
    monkeypatch.setenv("UNIFI_GROUP_DOH", "wardwire-doh-ips")
    mine = {"_id": "a", "name": "DNS Server", "group_type": "address-group", "group_members": ["10.0.0.8"]}
    cf = {"_id": "b", "name": "Cloudflare IPv4", "group_type": "address-group", "group_members": ["104.16.0.0/13"]}
    c = Fake([mine, cf])
    unifi.sync(env.cfg, dry_run=False, client=c)
    assert [g["name"] for g in c.updated] == []                      # nothing updated
    assert [n for n, _, _ in c.created] == ["wardwire-doh-ips"]
    assert mine["group_members"] == ["10.0.0.8"] and cf["group_members"] == ["104.16.0.0/13"]


def test_guard_against_a_broken_list(env, monkeypatch):
    build.run_build(env.cfg, refresh_geo=False)
    monkeypatch.setenv("UNIFI_GROUP", "-")
    monkeypatch.setenv("UNIFI_GROUP_DOH", "wardwire-doh-ips")
    old = [f"9.9.{i // 250}.{i % 250 + 1}/32" for i in range(1300)]
    _doh(env, ["1.1.1.1/32"])                                          # list shrinks from 1300 to 1
    c = Fake([{"_id": "z", "name": "wardwire-doh-ips", "group_type": "address-group", "group_members": old}])
    r = unifi.sync(env.cfg, dry_run=False, client=c)
    assert "less than half" in r["doh"]["error"] and not c.updated    # group stays as it was


def test_run_records_status_and_modes(env, monkeypatch):
    build.run_build(env.cfg, refresh_geo=False)
    _doh(env, ["1.1.1.1/32", "1.0.0.1/32"])
    monkeypatch.setenv("UNIFI_GROUP", "-")
    monkeypatch.setenv("UNIFI_GROUP_DOH", "wardwire-doh-ips")
    c = Fake()
    p = unifi.run(env.cfg, "preview", client=c)
    assert p["ok"] and p["mode"] == "preview" and p["dry_run"] and not c.created
    assert p["groups"][0]["group"] == "wardwire-doh-ips" and p["groups"][0]["add"] == 2
    s = unifi.run(env.cfg, "sync", client=c)                            # button: really writes, even though DRY_RUN is default true
    assert c.created and not s["dry_run"] and s["groups"][0]["applied"]
    assert unifi.last(env.cfg)["mode"] == "sync"
    saved = json.loads((env.cfg.state_dir / "unifi-last.json").read_text())
    assert "key" not in json.dumps(saved).lower()                        # no secret in the status file


def test_error_is_recorded(env, monkeypatch):
    build.run_build(env.cfg, refresh_geo=False)
    _doh(env, ["1.1.1.1/32"])
    monkeypatch.setenv("UNIFI_GROUP", "-")
    monkeypatch.setenv("UNIFI_GROUP_DOH", "x")
    class Bad:
        def groups(self): raise OSError("connection refused")
    with pytest.raises(OSError):
        unifi.run(env.cfg, "sync", client=Bad())
    l = unifi.last(env.cfg)
    assert l and not l["ok"] and "connection refused" in l["error"]


def test_auto_switch(monkeypatch):
    monkeypatch.delenv("UNIFI_URL", raising=False)
    monkeypatch.setenv("UNIFI_AUTO", "true")
    assert not unifi.auto_enabled()                                      # no URL, no sync
    monkeypatch.setenv("UNIFI_URL", "https://10.0.0.1")
    assert unifi.auto_enabled()
    monkeypatch.setenv("UNIFI_AUTO", "false")
    assert not unifi.auto_enabled()
    monkeypatch.delenv("UNIFI_AUTO")
    assert not unifi.auto_enabled()                                      # default: buttons only


def test_connection_values_are_checked(env):
    from wardwire import connections
    connections.update(env.cfg, {"UNIFI_AUTO": "true", "UNIFI_VERIFY_TLS": "false", "UNIFI_GROUP_DOH": "wardwire-doh-ips"})
    with pytest.raises(connections.ConnectionsError):
        connections.update(env.cfg, {"UNIFI_AUTO": "maybe"})
    with pytest.raises(connections.ConnectionsError):
        connections.update(env.cfg, {"UNIFI_VERIFY_TLS": "nein"})
