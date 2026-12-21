"""0.15.0: manual 'Always block' entries are wildcards, and the lookup understands wildcard parents."""
from wardwire import build, settings
from wardwire.build import Scored, domain_lines, effective_wilds
from wardwire.config import load_config
from wardwire.lookup import Lookup


def S(v, wild=False, status="blocked"):
    return Scored(v, 1, ["f"], status, wild=wild)


def _wild_cfg(env, monkeypatch):
    monkeypatch.setenv("LIST_WILDCARD", "true")
    return load_config(env.cfgdir)


def test_effective_wilds_follows_the_published_rules():
    rows = [S("a.example", True), S("b.example", True), S("c.example"), S("x.b.example"), S("d.example", True, "below_min")]
    assert effective_wilds(rows, set(), True) == {"a.example", "b.example"}
    assert effective_wilds(rows, {"ok.b.example"}, True) == {"a.example"}        # allowlisted subdomain downgrades b.example
    assert effective_wilds(rows, set(), False) == set()                            # plain mode: no wildcards at all


def test_manual_block_is_published_as_wildcard(env, monkeypatch):
    cfg = _wild_cfg(env, monkeypatch)
    settings.update(cfg, "add_block", {"items": ["manual-bad.example"]})
    cfg = _wild_cfg(env, monkeypatch)
    build.run_build(cfg, refresh_geo=False)
    lines = (cfg.public_dir / "domains-custom.txt").read_text().splitlines()
    assert "||manual-bad.example^" in lines


def test_manual_block_stays_plain_in_plain_mode(env):
    settings.update(env.cfg, "add_block", {"items": ["manual-bad.example"]})
    cfg = load_config(env.cfgdir)                              # the env fixture runs with LIST_WILDCARD=false
    build.run_build(cfg, refresh_geo=False)
    lines = (cfg.public_dir / "domains-custom.txt").read_text().splitlines()
    assert "manual-bad.example" in lines and not any(ln.startswith("||") for ln in lines)


def test_lookup_sees_subdomain_of_wildcard_parent(env, monkeypatch):
    cfg = _wild_cfg(env, monkeypatch)
    settings.update(cfg, "add_block", {"items": ["manual-bad.example"]})
    cfg = _wild_cfg(env, monkeypatch)
    build.run_build(cfg, refresh_geo=False)
    lk = Lookup(cfg.public_dir, cfg.geo_dir)
    r = lk.query("deep.sub.manual-bad.example")
    assert r["verdict"] == "blocked" and r["via"] == "manual-bad.example"
    assert any(m["wild"] and not m["exact"] for m in r["matches"])
    r = lk.query("manual-bad.example")                         # the entry itself: exact hit, no 'via'
    assert r["verdict"] == "blocked" and "via" not in r


def test_lookup_exact_parent_does_not_cover_subdomains(env):
    build.run_build(env.cfg, refresh_geo=False)                # plain mode: parents are exact entries only
    lk = Lookup(env.cfg.public_dir, env.cfg.geo_dir)
    r = lk.query("deep.sub.evil.example")
    assert r["verdict"] == "parent_listed" and "via" not in r


def test_lookup_allowlisted_subdomain_beats_wildcard_parent(env, monkeypatch):
    cfg = _wild_cfg(env, monkeypatch)
    settings.update(cfg, "add_block", {"items": ["cdn-test.example"]})
    settings.update(cfg, "add_allow", {"items": ["ok.cdn-test.example"]})
    cfg = _wild_cfg(env, monkeypatch)
    build.run_build(cfg, refresh_geo=False)
    lk = Lookup(cfg.public_dir, cfg.geo_dir)
    assert lk.query("ok.cdn-test.example")["verdict"] == "allowlisted"
    assert "cdn-test.example" in (cfg.public_dir / "domains-custom.txt").read_text().splitlines()   # downgraded: plain entry
    assert lk.query("other.cdn-test.example")["verdict"] == "parent_listed"


def test_lookup_whole_tld_wildcard(env, monkeypatch, tmp_path):
    cfg = _wild_cfg(env, monkeypatch)
    (cfg.config_dir / "block-tldtest.txt").write_text(".trackertld\n")
    cfg = _wild_cfg(env, monkeypatch)
    build.run_build(cfg, refresh_geo=False)
    assert "||trackertld^" in (cfg.public_dir / "domains-tldtest.txt").read_text().splitlines()
    lk = Lookup(cfg.public_dir, cfg.geo_dir)
    r = lk.query("anything.trackertld")
    assert r["verdict"] == "blocked" and r["via"] == "trackertld"


def test_lookup_reads_a_database_without_wildcard_column(env):
    """A lookup.db written by 0.14.x has no 'wild' column; the lookup must still work."""
    import sqlite3
    build.run_build(env.cfg, refresh_geo=False)
    db = env.cfg.public_dir / "lookup.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE d2 AS SELECT value, category, score, feeds, status, note FROM domains; "
                      "DROP TABLE domains; ALTER TABLE d2 RENAME TO domains;")
    con.commit(); con.close()
    lk = Lookup(env.cfg.public_dir, env.cfg.geo_dir)
    assert lk.query("deep.sub.evil.example")["verdict"] == "parent_listed"
    assert lk.query("ad1.tracker.example")["verdict"] == "blocked"
