"""0.17.0: merged rules list, editing (also rules made by hand), lookup matches, page-size dropdown (fake Pi-hole)."""
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from test_step22 import FakePihole, _full_login, pihole  # noqa: F401  (pihole is a fixture)
from wardwire import rules as R

WEB = Path(__file__).resolve().parent.parent / "web"


def hand(domain, kind="regex", rtype="deny", comment="by hand", groups=(0,), enabled=True):
    FakePihole.domains.append({"id": len(FakePihole.domains) + 1, "type": rtype, "kind": kind, "domain": domain,
                               "comment": comment, "groups": list(groups), "enabled": enabled})


def test_rule_matches_exact_and_regex():
    assert R.rule_matches("exact", "a.example", "A.example.")
    assert not R.rule_matches("exact", "a.example", "b.a.example")
    assert R.rule_matches("regex", r"(\.|^)cloud\.microsoft$", "teams.cloud.microsoft")
    assert not R.rule_matches("regex", r"(\.|^)cloud\.microsoft$", "cloud.microsoft.evil.com")
    assert not R.rule_matches("regex", "(broken", "x.example")


def test_merged_list_includes_hand_made_rules_and_marks_drift(pihole):
    hand(r"(\.|^)tiktok\.com$", comment="social")
    pihole.add_rule(R.plan("allow", "domain", "cloud.microsoft"), ["Default"], "teams", "all")
    m = pihole.rules_merged(force=True)
    assert m["total"] == 2 and m["nodes"] == ["p1", "p2"] and m["offline"] == []
    by = {r["domain"]: r for r in m["rules"]}
    assert by[r"(\.|^)tiktok\.com$"]["ours"] is False and by[r"(\.|^)cloud\.microsoft$"]["ours"] is True
    assert by[r"(\.|^)tiktok\.com$"]["groups"] == ["Default"] and not by[r"(\.|^)tiktok\.com$"]["drift"]
    assert by[r"(\.|^)tiktok\.com$"]["on"] == ["p1", "p2"]


def test_merged_view_flags_a_rule_missing_on_one_node(pihole):
    hand("only-here.example", kind="exact")
    # a second node with its own (empty) store: a rule on p1 only
    FakePihole2 = type("FakePihole2", (FakePihole,), {"domains": []})
    import http.server
    srv2 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePihole2)
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    try:
        from wardwire.pihole import Cluster, Node
        url1 = pihole.nodes[0].url
        cl = Cluster([Node("p1", url1, "pw"), Node("p2", f"http://127.0.0.1:{srv2.server_address[1]}", "pw")], None, None)
        r = cl.rules_merged(force=True)["rules"][0]
        assert r["drift"] and r["on"] == ["p1"] and "missing on p2" in r["drift_why"]
    finally:
        srv2.shutdown()


def test_offline_node_is_reported_but_list_still_works(pihole):
    from wardwire.pihole import Cluster, Node
    hand("x.example", kind="exact")
    cl = Cluster([pihole.nodes[0], Node("dead", "http://127.0.0.1:1", "pw")], None, None)
    m = cl.rules_merged(force=True)
    assert m["total"] == 1 and m["offline"][0]["node"] == "dead" and m["nodes"] == ["p1"]


def test_matching_rules_for_lookup_allow_first(pihole):
    hand(r"(\.|^)microsoft$", comment="tld block")
    hand(r"(\.|^)cloud\.microsoft$", rtype="allow", comment="teams")
    hand("other.example", kind="exact")
    hits = pihole.rules_matching("teams.cloud.microsoft")
    assert [h["type"] for h in hits] == ["allow", "deny"] and hits[0]["comment"] == "teams"
    assert pihole.rules_matching("unrelated.example") == []


def test_update_wardwire_rule_keeps_tag_and_changes_groups_and_enabled(pihole):
    pl = R.plan("allow", "domain", "cloud.microsoft")
    pihole.add_rule(pl, ["Default"], "teams", "p1")
    res = pihole.update_rule("allow", "regex", pl["sent"], {"enabled": False, "comment": "new note", "groups": ["Kids"]}, "p1")
    assert res == {"p1": "ok"}
    d = FakePihole.domains[0]
    assert d["enabled"] is False and d["groups"] == [1] and d["comment"] == "wardwire: new note"


def test_hand_made_rule_needs_allow_hand(pihole):
    hand("log.tv.example", kind="exact")
    assert pihole.update_rule("deny", "exact", "log.tv.example", {"enabled": False}, "p1")["p1"].startswith("made by hand")
    assert FakePihole.domains[0]["enabled"] is True
    assert pihole.update_rule("deny", "exact", "log.tv.example", {"enabled": False, "comment": "tv"}, "p1", allow_hand=True) == {"p1": "ok"}
    assert FakePihole.domains[0]["enabled"] is False and FakePihole.domains[0]["comment"] == "tv"     # hand-made stays untagged


def test_move_between_allow_and_block_and_kinds(pihole):
    hand("a.example", kind="exact", rtype="deny")
    assert pihole.update_rule("deny", "exact", "a.example", {"new_type": "allow"}, "p1", allow_hand=True) == {"p1": "ok"}
    assert (FakePihole.domains[0]["type"], FakePihole.domains[0]["kind"]) == ("allow", "exact")
    assert pihole.update_rule("allow", "exact", "a.example", {"new_kind": "regex"}, "p1", allow_hand=True) == {"p1": "ok"}
    assert FakePihole.domains[0]["kind"] == "regex" and len(FakePihole.domains) == 1


def test_move_falls_back_to_delete_and_add_when_put_does_not_move(pihole):
    FakePihole.move_ok = False
    hand("b.example", kind="exact", rtype="deny", enabled=False, comment="keep me")
    assert pihole.update_rule("deny", "exact", "b.example", {"new_type": "allow"}, "p1", allow_hand=True) == {"p1": "ok"}
    assert len(FakePihole.domains) == 1
    d = FakePihole.domains[0]
    assert d["type"] == "allow" and d["comment"] == "keep me" and d["enabled"] is False


def test_move_refuses_when_target_exists(pihole):
    hand("c.example", kind="exact", rtype="deny")
    hand("c.example", kind="exact", rtype="allow")
    assert "already exists" in pihole.update_rule("deny", "exact", "c.example", {"new_type": "allow"}, "p1", allow_hand=True)["p1"]
    assert len(FakePihole.domains) == 2


def test_delete_hand_made_only_when_allowed(pihole):
    hand("d.example", kind="exact")
    assert pihole.remove_rule("deny", "exact", "d.example", "p1")["p1"].startswith("not created by wardwire")
    assert pihole.remove_rule("deny", "exact", "d.example", "p1", allow_hand=True) == {"p1": "ok"} and FakePihole.domains == []


def test_state_retype_follows_a_move(tmp_path):
    R.remember(tmp_path, R.plan("deny", "exact", "a.example"), ["Default"], "", "me")
    R.retype(tmp_path, "deny", "exact", "a.example", "allow", "regex")
    st = R.load_state(tmp_path)[0]
    assert (st["type"], st["kind"], st["mode"]) == ("allow", "regex", "regex")
    with pytest.raises(R.RuleError):
        R.check_target("regex", "(unclosed")
    with pytest.raises(R.RuleError):
        R.check_target("exact", "microsoft")


def test_endpoints_edit_flow_and_lookup(pihole, env):
    from wardwire import build
    from wardwire.server import App, make_handler
    build.run_build(env.cfg, refresh_geo=False)
    app = App(env.cfg)
    app.pihole = pihole
    app.pihole.state_dir = env.cfg.state_dir
    hand(r"(\.|^)tiktok\.com$", comment="social")
    hand(r"(\.|^)cloud\.microsoft$", rtype="allow", comment="teams")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.port = httpd.server_address[1]
    try:
        c = _full_login(app)
        st, j, _ = c.req("GET", "/api/rules")
        assert st == 200 and j["merged"]["total"] == 2 and j["merged"]["rules"][0]["on"] == ["p1", "p2"]
        rule = {"type": "deny", "kind": "regex", "domain": r"(\.|^)tiktok\.com$", "node": "p1"}
        # hand-made: asks first, nothing changed
        st, j, _ = c.req("POST", "/api/rules", {"op": "update", **rule, "enabled": False})
        assert st == 200 and j["needs_confirm"] and j["reason"] == "hand" and FakePihole.domains[0]["enabled"] is True
        st, j, _ = c.req("POST", "/api/rules", {"op": "update", **rule, "enabled": False, "comment": "off for now", "confirmed": True})
        assert j["ok"] and FakePihole.domains[0]["enabled"] is False and FakePihole.domains[0]["comment"] == "off for now"
        # enabling a regex block again after a move asks as well (reason block) for wardwire-owned rules
        pihole.add_rule(R.plan("allow", "exact", "x.example"), ["Default"], "", "p1")
        own = {"type": "allow", "kind": "exact", "domain": "x.example", "node": "p1"}
        st, j, _ = c.req("POST", "/api/rules", {"op": "update", **own, "new_type": "deny", "new_kind": "regex"})
        assert j["needs_confirm"] and j["reason"] == "block"
        st, j, _ = c.req("POST", "/api/rules", {"op": "update", **own, "new_type": "deny", "new_kind": "regex", "confirmed": True})
        assert j["ok"] and any(d["domain"] == "x.example" and d["type"] == "deny" and d["kind"] == "regex" for d in FakePihole.domains)
        # bad input
        assert c.req("POST", "/api/rules", {"op": "update", "type": "nope", "kind": "regex", "domain": "a"})[0] == 400
        assert c.req("POST", "/api/rules", {"op": "update", "type": "deny", "kind": "regex", "domain": "missing"})[0] == 404
        assert c.req("POST", "/api/rules", {"op": "update", **rule, "new_kind": "exact", "confirmed": True, "node": "p1"})[0] == 400   # regex text is not a domain
        # lookup shows the matching rules (admin) including the hand-made allow rule
        st, j, _ = c.req("GET", "/api/lookup?q=teams.cloud.microsoft")
        assert [x["type"] for x in j["pihole_rules"]] == ["allow"] and j["pihole_rules"][0]["ours"] is False
        # delete a hand-made rule: needs confirmation
        st, j, _ = c.req("POST", "/api/rules", {"op": "delete", **rule})
        assert j["needs_confirm"] and any(d["domain"] == rule["domain"] for d in FakePihole.domains)
        st, j, _ = c.req("POST", "/api/rules", {"op": "delete", **rule, "confirmed": True})
        assert j["ok"] and not any(d["domain"] == rule["domain"] for d in FakePihole.domains)
    finally:
        httpd.shutdown()


def test_ui_has_page_size_dropdown_and_lookup_link():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="rl-size"' in html and "<option>10</option>" in html and '<option selected>25</option>' in html and "<option>100</option>" in html
    assert 'id="rl-q"' in html and 'id="rl-edit"' in html and 'id="rle-del"' in html
    js = (WEB / "panels4.js").read_text(encoding="utf-8")
    assert "window.WW.openRules" in js and "data-gorule" in js and 'const SIZES = [10, 25, 100]' in js
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "data-gorule" in app and "pihole_rules" in app


def test_ui_uses_own_confirm_dialog_and_reloads_tab_after_f5():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    js = (WEB / "panels4.js").read_text(encoding="utf-8")
    assert 'id="rl-ask"' in html and 'id="ask-yes"' in html
    assert "confirm(" not in js.replace("needs_confirm", "").replace("-confirm", "").replace("rl-confirm", "")   # no browser pop-ups left
    assert "await ask(" in js and "quickToggle" in js
    assert 'new CustomEvent("ww:tab", { detail: t0 })' in js


def test_dialog_buttons_share_one_size():
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert "dialog#rl-ask .formbtns .btn" in css and "min-width: 104px" in css
