"""0.13.1: list index, list base address on the Overview."""
import json

from test_wardwire import _get, web  # noqa: F401  (fixture)


def test_lists_index_is_open_and_names_files(web):
    st, body, _ = _get(web + "/lists")
    d = json.loads(body)
    assert st == 200 and "domains-ads.txt" in d["files"] and d["example"].startswith("/lists/")
    assert "data.json" not in d["files"]                                  # only the list files
    assert _get(web + "/lists/")[0] == 200


def test_lists_index_respects_the_token(web):
    web.app.list_token = "t0k"
    assert _get(web + "/lists")[0] == 401 and _get(web + "/lists?token=t0k")[0] == 200


def test_list_base_is_published(web, monkeypatch):
    monkeypatch.setenv("LIST_BASE_URL", "http://10.0.0.102:8078/")
    d = json.loads(web.app.status_json())
    assert d["list_base"] == "http://10.0.0.102:8078" and d["lists_token"] is False
    monkeypatch.delenv("LIST_BASE_URL")
    assert json.loads(web.app.status_json())["list_base"] == ""


def test_list_base_is_validated(env):
    import pytest
    from wardwire import connections
    connections.update(env.cfg, {"LIST_BASE_URL": "http://10.0.0.102:8078"})
    with pytest.raises(connections.ConnectionsError):
        connections.update(env.cfg, {"LIST_BASE_URL": "10.0.0.102:8078"})
