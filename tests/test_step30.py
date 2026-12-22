"""0.19.0: every feed (built-in ones too) can be edited; overrides survive and can be reset."""
import pytest

from wardwire import settings


def test_builtin_feed_url_kind_category_override(env):
    cfg = env.cfg
    new = f"{env.base}/sec.txt"
    settings.update(cfg, "edit_feed", {"name": "ads-b", "url": new, "category": "security", "weight": 3})
    d = {f["name"]: f for f in settings.describe(cfg)["feeds"]}
    assert d["ads-b"]["url"] == new and d["ads-b"]["category"] == "security" and d["ads-b"]["weight"] == 3 and d["ads-b"]["edited"]
    assert d["ads-b"]["shipped"]["category"] == "ads"
    eff = {f.name: f for f in settings.effective(cfg).feeds}
    assert eff["ads-b"].url == new and eff["ads-b"].category == "security" and eff["ads-b"].weight == 3
    assert {f.name: f for f in cfg.feeds}["ads-b"].category == "ads"            # the shipped config object is untouched


def test_changing_kind_fixes_category_and_validates(env):
    cfg = env.cfg
    settings.update(cfg, "edit_feed", {"name": "ads-b", "kind": "ip"})
    eff = {f.name: f for f in settings.effective(cfg).feeds}
    assert eff["ads-b"].kind == "ip" and eff["ads-b"].category == "ips"
    with pytest.raises(settings.SettingsError):
        settings.update(cfg, "edit_feed", {"name": "ads-b", "kind": "nope"})
    with pytest.raises(settings.SettingsError):
        settings.update(cfg, "edit_feed", {"name": "ads-b", "url": "ftp://x"})
    with pytest.raises(settings.SettingsError):
        settings.update(cfg, "edit_feed", {"name": "ads-b", "kind": "domain", "category": "Bad Cat!"})


def test_reset_and_same_values_leave_no_override(env):
    cfg = env.cfg
    base = {f.name: f for f in cfg.feeds}["ads-a"]
    settings.update(cfg, "edit_feed", {"name": "ads-a", "url": base.url, "kind": base.kind, "category": base.category})
    assert not {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]["edited"]
    settings.update(cfg, "edit_feed", {"name": "ads-a", "category": "other"})
    assert {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]["edited"]
    settings.update(cfg, "reset_feed", {"name": "ads-a"})
    d = {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]
    assert d["category"] == "ads" and not d["edited"]
    with pytest.raises(settings.SettingsError):
        settings.update(cfg, "reset_feed", {"name": "does-not-exist"})


def test_custom_feed_edit_delete_and_export_import(env):
    cfg = env.cfg
    settings.update(cfg, "add_feed", {"name": "mine", "url": f"{env.base}/sec.txt", "kind": "domain", "category": "custom2"})
    settings.update(cfg, "edit_feed", {"name": "mine", "category": "custom3", "url": f"{env.base}/ads_b.txt"})
    settings.update(cfg, "edit_feed", {"name": "ads-b", "category": "kids"})
    exp = settings.export_json(cfg)
    settings.update(cfg, "delete_feed", {"name": "mine"})
    settings.update(cfg, "reset_feed", {"name": "ads-b"})
    assert "mine" not in {f["name"] for f in settings.describe(cfg)["feeds"]}
    settings.import_json(cfg, exp)
    d = {f["name"]: f for f in settings.describe(cfg)["feeds"]}
    assert d["mine"]["category"] == "custom3" and d["ads-b"]["category"] == "kids"


def test_ui_has_the_feed_editor():
    from pathlib import Path
    web = Path(__file__).resolve().parents[1] / "web"
    assert 'id="fe-edit"' in (web / "index.html").read_text(encoding="utf-8")
    js = (web / "panels.js").read_text(encoding="utf-8")
    assert "openFeedEdit" in js and "reset_feed" in js and "runTest" in js


def test_weight_only_edit_counts_as_edited_and_reset_clears_it(env):
    cfg = env.cfg
    settings.update(cfg, "edit_feed", {"name": "ads-a", "weight": 5})
    assert {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]["edited"]
    settings.update(cfg, "edit_feed", {"name": "ads-a", "weight": 2})            # shipped weight again
    assert not {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]["edited"]
    settings.update(cfg, "edit_feed", {"name": "ads-a", "enabled": False})
    assert {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]["edited"]
    settings.update(cfg, "reset_feed", {"name": "ads-a"})
    assert {f["name"]: f for f in settings.describe(cfg)["feeds"]}["ads-a"]["enabled"]
