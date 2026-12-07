"""Try a feed URL before adding it: download, parse, compare with what is already blocked."""
from __future__ import annotations

import random
import sqlite3
import time

from . import fetch
from .config import Config, Feed
from .parse import parse_feed


def test_feed(cfg: Config, url: str, kind: str) -> dict:
    is_ip = kind in ("ip", "allow_ip", "doh_ip")
    feed = Feed("_test", url, kind, "test")
    t0 = time.monotonic()
    dl = fetch.download(cfg, feed.__class__("_test-nocache-" + str(int(t0)), url, kind, "test"))
    if dl.error:
        return {"ok": False, "error": dl.error}
    text = (dl.data or b"").decode("utf-8", errors="replace")
    entries = parse_feed(text, is_ip)
    res = {"ok": bool(entries), "bytes": len(dl.data or b""), "entries": len(entries),
           "seconds": round(time.monotonic() - t0, 1), "sample": sorted(entries)[:8]}
    if not entries:
        res["error"] = "No valid entries found (wrong format or an HTML page?)"
        return res
    db = cfg.public_dir / "lookup.db"
    if db.exists() and not is_ip:
        pool = list(entries)
        sample = random.sample(pool, min(len(pool), 2000))
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            ph = ",".join("?" * len(sample))
            known = {r[0] for r in con.execute(f"SELECT DISTINCT value FROM domains WHERE status='blocked' AND value IN ({ph})", sample)}
        finally:
            con.close()
        res["already_blocked_pct"] = round(100 * len(known) / len(sample), 1)
        res["new_estimate"] = int(len(entries) * (1 - len(known) / len(sample)))
    return res
