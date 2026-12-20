"""0.14.0: ||domain^ entries from adblock sources stay wildcards (Pi-hole then blocks subdomains too)."""
from wardwire import build
from wardwire.build import Scored, domain_lines
from wardwire.parse import parse_domains


def S(v, wild=False, status="blocked"):
    return Scored(v, 1, ["f"], status, wild=wild)


def test_parse_marks_wildcards():
    wild = set()
    out = parse_domains("||ads.example^\nplain.example\n0.0.0.0 hosts.example\n||x.example^$important\n", wild)
    assert out == {"ads.example", "plain.example", "hosts.example", "x.example"}
    assert wild == {"ads.example", "x.example"}


def test_wildcard_lines_and_dedup():
    rows = [S("applovin.com", True), S("ads.applovin.com"), S("a.b.applovin.com", True), S("moloco.example"), S("x.moloco.example", True)]
    lines = set(domain_lines(rows, set(), True))
    assert lines == {"||applovin.com^", "moloco.example", "||x.moloco.example^"}   # children of a wildcard are dropped


def test_plain_mode_keeps_every_entry():
    rows = [S("applovin.com", True), S("ads.applovin.com")]
    assert set(domain_lines(rows, set(), False)) == {"applovin.com", "ads.applovin.com"}


def test_allowlisted_subdomain_downgrades_wildcard():
    rows = [S("cdn.example", True), S("t.cdn.example")]
    lines = set(domain_lines(rows, {"ok.cdn.example"}, True))
    assert lines == {"cdn.example", "t.cdn.example"}          # no wildcard: ok.cdn.example must stay reachable


def test_non_blocked_rows_are_ignored():
    rows = [S("a.example", True), S("b.example", True, "allowlisted"), S("c.example", False, "below_min")]
    assert domain_lines(rows, set(), True) == ["||a.example^"]


def test_full_build_writes_wildcards(env, monkeypatch):
    monkeypatch.setenv("LIST_WILDCARD", "true")
    from wardwire.config import load_config
    cfg = load_config(env.cfgdir)
    build.run_build(cfg, refresh_geo=False)
    lines = (cfg.public_dir / "domains-ads.txt").read_text().splitlines()[1:]
    assert any(ln.startswith("||") and ln.endswith("^") for ln in lines), lines[:5]
    assert all(ln.endswith("^") for ln in lines if ln.startswith("||"))


def test_security_panel_understands_wildcards():
    from wardwire.pihole import Cluster
    assert Cluster._is_security("a.b.evil.example", set(), {"evil.example"})
    assert not Cluster._is_security("a.b.evil.example", {"evil.example"}, set())
    assert Cluster._is_security("evil.example", {"evil.example"}, set())


# ------------------------------------------------------------------ own block lists (socialmedia)
def test_parse_local_entries_and_tlds():
    from wardwire.parse import parse_local
    e, w, bad = parse_local("# c\nfacebook.com\n||x.com^\n*.t.co\n.tracker\n.com\nnot a domain\nplain # note\n")
    assert e == {"facebook.com", "x.com", "t.co", "tracker"}
    assert w == e
    assert bad == [".com", "not a domain", "plain # note"]


def test_parse_local_rejects_common_tlds():
    from wardwire.parse import parse_local
    e, _, bad = parse_local(".com\n.ch\n.net\n.duolingo\n")
    assert e == {"duolingo"} and len(bad) == 3


def test_shipped_socialmedia_list_is_valid():
    from pathlib import Path
    from wardwire.parse import parse_local
    e, _, bad = parse_local((Path(__file__).resolve().parents[1] / "config" / "block-socialmedia.txt").read_text())
    assert not bad, bad
    assert {"facebook.com", "periscope.tv", "tracker", "duolingo", "microsoft", "dns.google", "adobe.com"} <= e
    assert len(e) > 100


def test_tld_wildcard_line_and_dedup():
    rows = [S("tracker", True), S("a.tracker", True), S("facebook.com", True), S("m.facebook.com", True)]
    assert set(domain_lines(rows, set(), True)) == {"||tracker^", "||facebook.com^"}
    assert set(domain_lines(rows, set(), False)) == {"a.tracker", "facebook.com", "m.facebook.com"}   # no bare TLD without wildcards


def test_local_list_builds_domains_socialmedia(env):
    from wardwire.config import load_config
    (env.cfgdir / "block-socialmedia.txt").write_text("facebook.com\nsub.facebook.com\n.tracker\n")
    import os
    os.environ["LIST_WILDCARD"] = "true"
    try:
        cfg = load_config(env.cfgdir)
        build.run_build(cfg, refresh_geo=False)
    finally:
        os.environ["LIST_WILDCARD"] = "false"
    lines = set((cfg.public_dir / "domains-socialmedia.txt").read_text().splitlines()[1:])
    assert lines == {"||facebook.com^", "||tracker^"}


def test_allowlist_beats_local_list(env):
    from wardwire.config import load_config
    (env.cfgdir / "block-socialmedia.txt").write_text("facebook.com\n")
    (env.cfgdir / "allowlist.txt").write_text((env.cfgdir / "allowlist.txt").read_text() + "\nfacebook.com\n")
    cfg = load_config(env.cfgdir)
    build.run_build(cfg, refresh_geo=False)
    txt = (cfg.public_dir / "domains-socialmedia.txt").read_text().splitlines()[1:] if (cfg.public_dir / "domains-socialmedia.txt").exists() else []
    assert "facebook.com" not in txt and "||facebook.com^" not in txt
