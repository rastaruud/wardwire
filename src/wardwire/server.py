"""Kleiner HTTP-Server (nur LAN): Dashboard, Listen für Pi-hole/UniFi, Lookup-API."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import mimetypes
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import Config
from .lookup import Lookup

log = logging.getLogger("wardwire.web")
LIST_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*\.txt$")
STATIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.lookup = Lookup(cfg.public_dir, cfg.geo_dir)
        self._fetch_lock = threading.Lock()
        self._fetch_file = cfg.state_dir / "fetches.json"

    def record_fetch(self, filename: str, client: str, status: int) -> None:
        with self._fetch_lock:
            try:
                data = json.loads(self._fetch_file.read_text()) if self._fetch_file.exists() else {}
            except ValueError:
                data = {}
            entry = data.setdefault(filename, {}).setdefault(client, {})
            entry["last"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            entry["status"] = status
            tmp = self._fetch_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.replace(self._fetch_file)

    def status_json(self) -> bytes:
        p = self.cfg.public_dir / "data.json"
        if not p.exists():
            return json.dumps({"error": "Noch kein Build vorhanden"}).encode()
        data = json.loads(p.read_text(encoding="utf-8"))
        fetches = {}
        if self._fetch_file.exists():
            try:
                fetches = json.loads(self._fetch_file.read_text())
            except ValueError:
                pass
        data["fetches"] = fetches
        return json.dumps(data, separators=(",", ":")).encode()


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "wardwire"

        def log_message(self, fmt, *args):  # ruhiger als der Standard
            log.info("%s %s", self.client_address[0], fmt % args)

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            path = url.path
            if path in ("/", "/index.html"):
                return self._static(app.cfg.web_dir / "index.html")
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if path == "/healthz":
                return self._healthz()
            if path == "/data.json":
                return self._send(200, app.status_json(), "application/json", {"Cache-Control": "no-store"})
            if path == "/api/lookup":
                q = (parse_qs(url.query).get("q") or [""])[0]
                res = app.lookup.query(q)
                return self._send(200 if "error" not in res else 400,
                                  json.dumps(res).encode(), "application/json", {"Cache-Control": "no-store"})
            if path.startswith("/lists/"):
                return self._list(path[len("/lists/"):])
            if path.startswith("/static/"):
                return self._static_file(path[len("/static/"):])
            self._send(404, b"not found", "text/plain")

        do_HEAD = do_GET  # noqa: N815

        def _static_file(self, rel: str) -> None:
            parts = rel.split("/")
            if len(parts) > 2 or not all(STATIC_RE.match(p) for p in parts):
                return self._send(404, b"not found", "text/plain")
            self._static(app.cfg.web_dir.joinpath(*parts))

        def _static(self, p: Path) -> None:
            if not p.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, p.read_bytes(), ctype, {"Cache-Control": "no-cache"})

        def _list(self, name: str) -> None:
            if not LIST_RE.match(name):
                return self._send(404, b"not found", "text/plain")
            p = app.cfg.public_dir / name
            if not p.is_file():
                return self._send(404, b"not found", "text/plain")
            body = p.read_bytes()
            etag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
            client = self.client_address[0]
            if self.headers.get("If-None-Match") == etag:
                app.record_fetch(name, client, 304)
                return self._send(304, b"", "text/plain; charset=utf-8", {"ETag": etag})
            app.record_fetch(name, client, 200)
            self._send(200, body, "text/plain; charset=utf-8", {"ETag": etag})

        def _healthz(self) -> None:
            p = app.cfg.public_dir / "data.json"
            if not p.exists():
                return self._send(503, b"no build yet", "text/plain")
            age = dt.datetime.now().timestamp() - p.stat().st_mtime
            limit = app.cfg.interval_hours * 3600 * 2 + 600
            if age > limit:
                return self._send(503, b"build too old", "text/plain")
            self._send(200, b"ok", "text/plain")

    return Handler


def serve(cfg: Config, host: str = "0.0.0.0", port: int = 8080) -> None:
    cfg.ensure_dirs()
    app = App(cfg)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    log.info("Web auf %s:%d (nur für das LAN gedacht)", host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
