import hashlib
import http.server
import threading
from pathlib import Path

import pytest
import yaml

from wardwire.config import load_config


class _Handler(http.server.BaseHTTPRequestHandler):
    root: Path = Path(".")
    fail: set = set()

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        name = self.path.lstrip("/")
        if name in self.fail:
            self.send_response(503)
            self.end_headers()
            return
        p = self.root / name
        if not p.exists():
            self.send_response(404)
            self.end_headers()
            return
        body = p.read_bytes()
        etag = '"' + hashlib.md5(body).hexdigest() + '"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fixture feeds served by a local HTTP server + matching config."""
    monkeypatch.setenv("WARDWIRE_DEFAULTS", str(tmp_path / "no-bundled-defaults"))   # tests must not pick up the shipped block-*.txt
    monkeypatch.setenv("LIST_WILDCARD", "false")      # the older tests expect plain domains; wildcard output is tested in test_step17
    root = tmp_path / "feeds"
    root.mkdir()
    big = "\n".join(f"||ad{i}.tracker.example^" for i in range(300))
    (root / "ads_a.txt").write_text("! Adblock\n" + big + "\n||keep.example.org^\n||wild*.example^\n@@||ok.example^\n")
    (root / "ads_b.txt").write_text("0.0.0.0 localhost\n0.0.0.0 ad1.tracker.example\n127.0.0.1 only-b.example.net\n# c\n")
    (root / "sec.txt").write_text("evil.example\nad1.tracker.example\nsub.safe.example\nsafe.example\n")
    (root / "ips_a.txt").write_text("# hdr\n1.2.3.4\n1.2.3.5\n8.8.4.0/24 ; SBL1\n10.0.0.5\n192.168.1.1\n104.16.0.1\n100.64.0.9\n")
    (root / "ips_b.txt").write_text("1.2.3.4\t3\n1.2.3.6\n45.9.9.0/24\n45.33.33.7\n")
    (root / "allow_ip.txt").write_text("104.16.0.0/13\n")

    _Handler.root = root
    _Handler.fail = set()
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    cfgdir = tmp_path / "config"
    cfgdir.mkdir()
    (cfgdir / "feeds.yaml").write_text(yaml.safe_dump({
        "settings": {"interval_hours": 6, "shrink_guard": 0.5, "guard_min_entries": 100,
                     "min_score": {"security": 1, "ads": 1, "ips": 1},
                     "clients": {"127.0.0.1": "Test-Client"}},
        "unifi": {"max_entries": 3},
        "feeds": [
            {"name": "ads-a", "kind": "domain", "category": "ads", "weight": 2, "url": f"{base}/ads_a.txt"},
            {"name": "ads-b", "kind": "domain", "category": "ads", "weight": 1, "url": f"{base}/ads_b.txt"},
            {"name": "sec", "kind": "domain", "category": "security", "weight": 1, "url": f"{base}/sec.txt"},
            {"name": "off", "kind": "domain", "category": "ads", "enabled": False, "url": f"{base}/none.txt"},
            {"name": "ip-a", "kind": "ip", "weight": 3, "url": f"{base}/ips_a.txt"},
            {"name": "ip-b", "kind": "ip", "weight": 1, "url": f"{base}/ips_b.txt"},
            {"name": "allow-cf", "kind": "allow_ip", "url": f"{base}/allow_ip.txt"},
        ],
    }))
    (cfgdir / "allowlist.txt").write_text("safe.example  # incl. subdomains\n45.33.33.0/24\n")
    monkeypatch.setenv("WARDWIRE_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("WARDWIRE_WEB", str(Path(__file__).resolve().parents[1] / "web"))
    cfg = load_config(cfgdir)
    cfg.ensure_dirs()
    yield type("Env", (), {"cfg": cfg, "root": root, "handler": _Handler, "base": base, "cfgdir": cfgdir})
    httpd.shutdown()
