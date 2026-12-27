"""0.20.0: own block lists with an overlay; the shipped file is never touched."""
import json

import pytest

from wardwire import build, ownlists, settings


def _cfg_with_list(env, entries):
    (env.cfg.config_dir).mkdir(parents=True, exist_ok=True)
    f = env.cfg.config_dir / "block-social.txt"
    f.write_text("# test\n" + "\n".join(entries) + "\nnot a domain!!\n", encoding="utf-8")
    return f


def _entries(cfg):
    return {r.feed.category: r.entries for r in build.local_block_results(cfg)}


def test_overlay_add_toggle_reset_and_file_untouched(env):
    cfg = env.cfg
    f = _cfg_with_list(env, ["a.example", "b.example", ".zzz"])
    before = f.read_text()
    assert _entries(cfg)["social"] == {"a.example", "b.example", "zzz"}
    r = ownlists.update(cfg, "add", {"category": "social", "text": "c.example\nA.example\nbad line!\n||d.example^"})
    assert r["new"] == ["c.example", "d.example"] and r["duplicate"] == ["a.example"] and len(r["bad"]) == 1
    ownlists.update(cfg, "toggle", {"category": "social", "entry": "b.example", "on": False})
    ownlists.update(cfg, "toggle", {"category": "social", "entry": "d.example", "on": False})
    assert _entries(cfg)["social"] == {"a.example", "c.example", "zzz"}
    v = {x["category"]: x for x in ownlists.view(cfg)["lists"]}["social"]
    assert v["edited"] and any(e["entry"] == "b.example" and e["src"] == "shipped" and not e["on"] for e in v["entries"])
    assert v["bad"]                                                           # the unusable line in the file is reported
    with pytest.raises(settings.SettingsError):
        ownlists.update(cfg, "delete", {"category": "social", "entry": "a.example"})   # shipped entry: switch off instead
    ownlists.update(cfg, "delete", {"category": "social", "entry": "c.example"})
    ownlists.update(cfg, "reset", {"category": "social"})
    assert _entries(cfg)["social"] == {"a.example", "b.example", "zzz"}
    assert f.read_text() == before


def test_create_list_and_delete(env):
    cfg = env.cfg
    ownlists.update(cfg, "create", {"category": "kids"})
    with pytest.raises(settings.SettingsError):
        ownlists.update(cfg, "create", {"category": "kids"})
    ownlists.update(cfg, "add", {"category": "kids", "text": "x.example\ny.example"})
    assert _entries(cfg)["kids"] == {"x.example", "y.example"}
    ownlists.update(cfg, "delete", {"category": "kids", "entry": "x.example"})
    assert _entries(cfg)["kids"] == {"y.example"}
    ownlists.update(cfg, "delete_list", {"category": "kids"})
    assert "kids" not in _entries(cfg)


def test_check_only_and_limits_and_bad_input(env):
    cfg = env.cfg
    ownlists.update(cfg, "create", {"category": "t1"})
    r = ownlists.update(cfg, "add", {"category": "t1", "text": "q.example\nnonsense!", "check_only": True})
    assert r["new"] == ["q.example"] and r["bad"]
    assert _entries(cfg)["t1"] == set()                                        # nothing saved
    with pytest.raises(settings.SettingsError):
        ownlists.update(cfg, "add", {"category": "t1", "text": "no good!!"})
    with pytest.raises(settings.SettingsError):
        ownlists.update(cfg, "create", {"category": "Bad Name"})
    with pytest.raises(settings.SettingsError):
        ownlists.update(cfg, "create", {"category": "custom"})
    with pytest.raises(settings.SettingsError):
        ownlists.update(cfg, "toggle", {"category": "nolist", "entry": "x", "on": True})


def test_export_import_keeps_overlay_and_endpoint(env):
    cfg = env.cfg
    _cfg_with_list(env, ["a.example"])
    ownlists.update(cfg, "add", {"category": "social", "text": "z.example"})
    ownlists.update(cfg, "toggle", {"category": "social", "entry": "a.example", "on": False})
    exp = settings.export_json(cfg)
    ownlists.update(cfg, "reset", {"category": "social"})
    settings.import_json(cfg, json.loads(json.dumps(exp)))
    assert _entries(cfg)["social"] == {"z.example"}


def test_ui_has_own_lists_card():
    from pathlib import Path
    web = Path(__file__).resolve().parents[1] / "web"
    assert 'id="ol-card"' in (web / "index.html").read_text(encoding="utf-8")
    js = (web / "panels6.js").read_text(encoding="utf-8")
    assert "/api/own" in js and "check_only" in js


# ------------------------------------------------------------------ 0.21.0: per-user layout
def test_prefs_layout_roundtrip_and_cleaning(env):
    from wardwire import prefs
    cfg = env.cfg
    raw = {"overview": {"order": ["kpis", "banner", "bad id!", "kpis"], "hidden": ["lookup"], "span": {"kpis": 3, "x": 9, "y": True}},
           "nope": {"order": ["a"]}}
    u = prefs.set_key(cfg, "u1", "layout", raw)
    assert u["layout"] == {"overview": {"order": ["kpis", "banner"], "hidden": ["lookup"], "span": {"kpis": 3}}}
    assert prefs.get(cfg, "u2") == {}                                  # every user has their own
    assert prefs.get(cfg, "u1")["layout"]["overview"]["hidden"] == ["lookup"]
    with pytest.raises(prefs.PrefsError):
        prefs.set_key(cfg, "u1", "other", {})
    with pytest.raises(prefs.PrefsError):
        prefs.set_key(cfg, "u1", "layout", ["x"])


def test_layout_ui_files():
    from pathlib import Path
    web = Path(__file__).resolve().parents[1] / "web"
    assert '/static/layout.js' in (web / "index.html").read_text(encoding="utf-8")
    js = (web / "layout.js").read_text(encoding="utf-8")
    assert "/api/prefs" in js and "wl-tools" in js and "dragover" in js


def test_layout_newrow_height_cleaned(env):
    from wardwire import prefs
    u = prefs.set_key(env.cfg, "u1", "layout", {"overview": {"order": ["a", "b"], "newrow": ["b", "b", "bad id!"], "height": {"a": 300, "b": 5, "c": "x"}, "span": {"a": 1, "b": 5, "c": 7}}})
    o = u["layout"]["overview"]
    assert o["newrow"] == ["b"] and o["height"] == {"a": 300} and o["span"] == {"a": 1, "b": 5}


def test_prefs_ui_and_views_cleaned(env):
    from wardwire import prefs
    u = prefs.set_key(env.cfg, "u1", "ui", {"theme": "dark", "palette": "pink", "start": "rules", "radar_countries": ["CH", "x<"], "evil": 1})
    assert u["ui"] == {"theme": "dark", "start": "rules", "radar_countries": ["CH"]}
    v = prefs.set_key(env.cfg, "u1", "views", [{"name": "A<b>", "tab": "rules", "fields": {"rl-q": "x", "nu-pass": "secret"}}, {"name": "ab", "tab": "rules"}, {"name": "z", "tab": "nope"}])
    assert v["views"] == [{"name": "Ab", "tab": "rules", "fields": {"rl-q": "x"}}]
    with pytest.raises(prefs.PrefsError):
        prefs.set_key(env.cfg, "u1", "views", {})
