"""0.19.4: an intended shrink can be approved once (button or feed edit); otherwise the guard keeps the old list."""
import datetime as dt

from wardwire import build, settings


def _lines(n, p="a"):
    return [f"{p}{i}.example" for i in range(n)]


def test_guard_holds_then_accepted_once(env):
    cfg = env.cfg
    now = dt.datetime.now(dt.timezone.utc)
    build.publish(cfg, "domains-x.txt", _lines(1000), now, "x")
    held = build.publish(cfg, "domains-x.txt", _lines(100), now, "x")
    assert held["held"]
    build.accept_shrink(cfg, ["domains-x.txt"])
    build._ACCEPT = build._load_accept(cfg)
    ok = build.publish(cfg, "domains-x.txt", _lines(100), now, "x")
    assert not ok["held"] and ok["entries"] == 100
    build._ACCEPT = set()


def test_feed_edit_requests_acceptance_and_build_consumes_it(env):
    cfg = env.cfg
    settings.update(cfg, "edit_feed", {"name": "ads-b", "category": "kids"})
    assert build.accept_path(cfg).exists()
    build.run_build(cfg, refresh_geo=False)
    assert not build.accept_path(cfg).exists()
    settings.update(cfg, "edit_feed", {"name": "ads-b", "weight": 4})          # weight only: no approval needed
    assert not build.accept_path(cfg).exists()
