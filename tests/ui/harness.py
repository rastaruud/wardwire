"""Runs the real wardwire server against two fake Pi-holes so the UI can be tested in a real browser.
Everything is local (127.0.0.1) and temporary; no real Pi-hole, feed or secret is used."""
from __future__ import annotations

import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
USER, PASSWORD = "admin", "ui-test-only-password-123"


class FakePi(http.server.BaseHTTPRequestHandler):
    delay = 0.0
    host = "PIHOLE"
    feed = ""

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None, raw=None):
        body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/api/auth":
            return self._send(200, {"session": {"valid": True, "sid": "s"}})
        return self._send(201, {"processed": {"success": [], "errors": []}})

    def do_DELETE(self):  # noqa: N802
        self._send(204)

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        p = u.path
        now = int(time.time())
        if p == "/ips.txt":
            return self._send(200, raw="".join(f"{a}.1.{i}.7\n" for a in (8, 46, 85, 36) for i in range(a // 4)).encode())
        if p == "/feed.txt":
            return self._send(200, raw="".join(f"ad{i}.example\n" for i in range(200)).encode())
        time.sleep(self.delay)
        r = {
            "/api/stats/summary": {"queries": {"total": 63390, "blocked": 21990, "percent_blocked": 34.7, "unique_domains": 900, "cached": 2590, "forwarded": 100},
                                   "clients": {"active": 23}, "gravity": {"domains_being_blocked": 1407668, "last_update": now - 3600}},
            "/api/dns/blocking": {"blocking": "enabled", "timer": None},
            "/api/info/version": {"version": {k: {"local": {"version": "v6.7"}} for k in ("core", "ftl", "web")}},
            "/api/info/host": {"host": {"uname": {"nodename": self.host}}},
            "/api/lists": {"lists": [{"id": 1, "address": "https://example.invalid/a.txt", "enabled": True, "groups": [0]}]},
            "/api/groups": {"groups": [{"id": 0, "name": "Default"}]},
            "/api/clients": {"clients": []},
            "/api/domains": {"domains": [{"id": 1, "type": "allow", "kind": "exact", "domain": "ok.example", "comment": "Apple", "groups": [0], "enabled": True},
                                         {"id": 2, "type": "deny", "kind": "exact", "domain": "bad.example", "comment": "wardwire: Hotjar", "groups": [0], "enabled": True}]},
            "/api/config/database": {"config": {"database": {"maxDBdays": 91}}},
            "/api/history": {"history": [{"timestamp": now - 3600 * i, "total": 1000 + i * 10, "blocked": 200 + i} for i in range(23, -1, -1)]},
        }.get(p)
        if r is not None:
            return self._send(200, r)
        if p.startswith("/api/stats/top_domains"):
            return self._send(200, {"domains": [{"domain": "www.microsoft.com", "count": 50}, {"domain": "tracker.example", "count": 20}]})
        if p.startswith("/api/stats/top_clients"):
            return self._send(200, {"clients": [{"name": "laptop", "ip": "10.0.0.50", "count": 30}]})
        if p == "/api/queries":
            q = [{"id": now * 10 + i, "time": now - i, "domain": ["www.microsoft.com", "bad.example", "api.apple.com"][i % 3],
                  "status": ["FORWARDED", "DENYLIST", "CACHE"][i % 3], "type": "A", "client": {"ip": "10.0.0.50", "name": "laptop"}} for i in range(12)]
            return self._send(200, {"queries": q, "recordsFiltered": len(q)})
        self._send(404, {})


def _serve(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class App:
    def __init__(self, delay: float = 0.0):
        self.tmp = Path(tempfile.mkdtemp(prefix="ww-ui-"))
        self.pis = []
        urls = []
        for n in (1, 2):
            h = type(f"Pi{n}", (FakePi,), {"host": f"PIHOLE0{n}", "delay": delay})
            srv, url = _serve(h)
            self.pis.append((srv, h))
            urls.append(url)
        cfg = self.tmp / "config"
        cfg.mkdir()
        (cfg / "feeds.yaml").write_text(yaml.safe_dump({"settings": {"interval_hours": 6},
                                                         "feeds": [{"name": "test-ads", "kind": "domain", "category": "ads", "url": urls[0] + "/feed.txt"},
                                                                   {"name": "test-ips", "kind": "ip", "url": urls[0] + "/ips.txt"}]}))
        (cfg / "allowlist.txt").write_text("")
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
        env.update(PYTHONPATH=str(ROOT / "src"), WARDWIRE_CONFIG=str(cfg), WARDWIRE_DATA=str(self.tmp / "data"), WARDWIRE_WEB=str(ROOT / "web"),
                   WARDWIRE_DEFAULTS=str(self.tmp / "none"), PORT=str(self.port), REQUIRE_MFA="false", UPDATE_CHECK="false", NO_PROXY="127.0.0.1,localhost",
                   PIHOLE_1_URL=urls[0], PIHOLE_2_URL=urls[1], PIHOLE_1_PASSWORD="x", PIHOLE_2_PASSWORD="x", PIHOLE_VIP_URL=urls[0], RDAP_URL="http://127.0.0.1:9/none")
        sys.path.insert(0, str(ROOT / "src"))
        from wardwire.auth import Auth
        state = self.tmp / "data" / "state"
        state.mkdir(parents=True)
        Auth(state / "auth.db").set_password_cli(USER, PASSWORD, False)
        (self.tmp / "data" / "geo").mkdir(parents=True)        # small made-up country database (tests/ui/country.mmdb)
        shutil.copy(Path(__file__).parent / "country.mmdb", self.tmp / "data" / "geo" / "country.mmdb")
        self.log = open(self.tmp / "server.log", "w")
        self.proc = subprocess.Popen([sys.executable, "-m", "wardwire", "all"], env=env, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(self.url + "/healthz", timeout=1)
                break
            except urllib.error.HTTPError:
                break
            except OSError:
                time.sleep(0.2)
        time.sleep(1.5)

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        self.log.close()
        for srv, _ in self.pis:
            srv.shutdown()
        shutil.rmtree(self.tmp, ignore_errors=True)


def login(page, app):
    page.goto(app.url + "/login")
    page.fill("#username, input[name=username], form input[type=text]", USER)
    page.fill("input[type=password]", PASSWORD)
    page.keyboard.press("Enter")
    page.wait_for_url(app.url + "/**", timeout=10000)
    page.wait_for_selector("#tabs a", timeout=10000)
