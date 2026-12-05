"""Small HTTP server (LAN only): dashboard with login, lists for Pi-hole/UniFi, look-up API.

Public (no login):  /lists/*.txt, /healthz, /static/*, /login, /setup, /auth/* (the login flow itself)
Needs a login:      /, /account, /data.json, /api/lookup
"""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import logging
import mimetypes
import re
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .auth import SESSION_TTL, Auth, AuthError
from .config import Config
from .lookup import Lookup
from .netinfo import NetInfo
from .version import UpdateChecker

log = logging.getLogger("wardwire.web")
LIST_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*\.txt$")
STATIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
COOKIE = "wardwire_session"
MAX_BODY = 64 * 1024
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.lookup = Lookup(cfg.public_dir, cfg.geo_dir)
        self.netinfo = NetInfo(cfg.rdap_url, cfg.user_agent)
        self.updates = UpdateChecker(cfg)
        self.auth = Auth(cfg.state_dir / "auth.db", require_mfa=cfg.require_mfa)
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
            return json.dumps({"error": "No build yet"}).encode()
        data = json.loads(p.read_text(encoding="utf-8"))
        fetches = {}
        if self._fetch_file.exists():
            try:
                fetches = json.loads(self._fetch_file.read_text())
            except ValueError:
                pass
        data["fetches"] = fetches
        return json.dumps(data, separators=(",", ":")).encode()

    def ip_brief(self, ip: str) -> dict:
        r = self.lookup.query(ip)
        g = r.get("geo") or {}
        return {"verdict": r.get("verdict"), "cc": g.get("cc"), "asn": g.get("asn"), "org": g.get("org")}

    def full_lookup(self, raw: str) -> dict:
        """Blocklist verdict (from the last build) plus live DNS / registrar data."""
        res = self.lookup.query(raw)
        if "error" in res:
            return res
        try:
            if res["type"] == "domain":
                res["intel"] = self.netinfo.inspect_domain(res["query"], ip_checker=self.ip_brief)
            else:
                net = ipaddress.ip_network(res["query"], strict=False)
                if net.num_addresses == 1:
                    res["intel"] = self.netinfo.inspect_ip(str(net.network_address))
        except Exception:                                   # live data is a bonus, never break the lookup
            log.exception("live lookup failed for %s", res.get("query"))
            res["intel"] = {"error": "Live lookup failed"}
        return res


def make_handler(app: App):
    cfg = app.cfg
    auth = app.auth

    class Handler(BaseHTTPRequestHandler):
        server_version = "wardwire"

        def log_message(self, fmt, *args):
            log.info("%s %s", self.client_address[0], fmt % args)

        # ------------------------------------------------------------ plumbing
        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None, cookies: list | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            for c in cookies or []:
                self.send_header("Set-Cookie", c)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj, cookies: list | None = None, extra: dict | None = None):
            self._send(code, json.dumps(obj).encode(), "application/json",
                       {"Cache-Control": "no-store", **(extra or {})}, cookies)

        def _redirect(self, where: str):
            self._send(302, b"", "text/plain", {"Location": where, "Cache-Control": "no-store"})

        def _token(self) -> str | None:
            raw = self.headers.get("Cookie")
            if not raw:
                return None
            try:
                c = SimpleCookie(raw)
            except Exception:
                return None
            return c[COOKIE].value if COOKIE in c else None

        def _session(self) -> dict | None:
            return auth.session(self._token())

        def _scheme(self) -> str:
            p = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            return p if p in ("http", "https") else "http"

        def _origin(self) -> tuple[str, str]:
            """(origin, rp_id) used for passkeys. PUBLIC_URL wins; otherwise derived from the request."""
            if cfg.public_url:
                u = urlparse(cfg.public_url)
                return cfg.public_url, u.hostname or ""
            host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
            name = host.split("]")[0].lstrip("[") if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
            return f"{self._scheme()}://{host}", name

        def _passkeys_supported(self) -> tuple[bool, str]:
            origin, rp = self._origin()
            if rp in ("localhost", "127.0.0.1", "::1") or (rp and urlparse(origin).scheme == "https"):
                try:
                    ipaddress.ip_address(rp)
                    if rp not in ("127.0.0.1", "::1"):
                        return False, "Passkeys need a host name, not an IP address."
                except ValueError:
                    pass
                return True, ""
            return False, "Passkeys need HTTPS (or localhost). Open wardwire through your HTTPS reverse proxy."

        def _cookie(self, token: str, state: str) -> str:
            secure = "; Secure" if self._scheme() == "https" else ""
            return f"{COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_TTL[state]}{secure}"

        def _clear_cookie(self) -> str:
            return f"{COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"

        def _body(self) -> dict:
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                raise AuthError("JSON required", 415)
            origin = self.headers.get("Origin")
            if origin:                                       # CSRF: browsers always send Origin on POST
                want = urlparse(self._origin()[0]).netloc
                if urlparse(origin).netloc != want:
                    raise AuthError("Cross-origin request refused", 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_BODY:
                raise AuthError("Bad request size", 413)
            try:
                obj = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise AuthError("Invalid JSON", 400)
            if not isinstance(obj, dict):
                raise AuthError("Invalid JSON", 400)
            return obj

        # ------------------------------------------------------------ GET
        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            path = url.path
            if path == "/healthz":
                return self._healthz()
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if path.startswith("/lists/"):
                return self._list(path[len("/lists/"):])
            if path.startswith("/static/"):
                return self._static_file(path[len("/static/"):])
            if path == "/auth/status":
                return self._auth_status()
            if path in ("/", "/index.html", "/login", "/setup", "/account"):
                return self._page(path)
            s = self._session()
            if not s or s["state"] != "full":
                return self._json(401, {"error": "Authentication required"})
            if path == "/data.json":
                return self._send(200, app.status_json(), "application/json", {"Cache-Control": "no-store"})
            if path == "/api/version":
                return self._json(200, app.updates.status())
            if path == "/api/lookup":
                q = (parse_qs(url.query).get("q") or [""])[0]
                res = app.full_lookup(q)
                return self._json(200 if "error" not in res else 400, res)
            self._send(404, b"not found", "text/plain")

        do_HEAD = do_GET  # noqa: N815

        def _page(self, path: str):
            s = self._session()
            setup = auth.needs_setup()
            web = cfg.web_dir
            if setup:
                return self._static(web / "setup.html") if path == "/setup" else self._redirect("/setup")
            if path == "/setup":
                return self._redirect("/login")
            if path == "/login":
                return self._redirect("/") if s and s["state"] == "full" else self._static(web / "login.html")
            if path == "/account":
                if s and s["state"] in ("full", "enroll"):
                    return self._static(web / "account.html")
                return self._redirect("/login")
            if s and s["state"] == "full":
                return self._static(web / "index.html")
            return self._redirect("/account" if s and s["state"] == "enroll" else "/login")

        def _auth_status(self):
            s = self._session()
            ok, why = self._passkeys_supported()
            out = {"setup_required": auth.needs_setup(), "state": s["state"] if s else None,
                   "username": s["username"] if s else None, "passkeys_supported": ok, "passkeys_note": why,
                   "require_mfa": cfg.require_mfa}
            if s and s["state"] in ("full", "enroll"):
                out.update(auth.account(s["user_id"]))
            self._json(200, out)

        def _static_file(self, rel: str) -> None:
            parts = rel.split("/")
            if len(parts) > 2 or not all(STATIC_RE.match(p) for p in parts):
                return self._send(404, b"not found", "text/plain")
            self._static(cfg.web_dir.joinpath(*parts))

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
            p = cfg.public_dir / name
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
            p = cfg.public_dir / "data.json"
            if not p.exists():
                return self._send(503, b"no build yet", "text/plain")
            age = dt.datetime.now().timestamp() - p.stat().st_mtime
            if age > cfg.interval_hours * 3600 * 2 + 600:
                return self._send(503, b"build too old", "text/plain")
            self._send(200, b"ok", "text/plain")

        # ------------------------------------------------------------ POST (auth API only)
        def do_POST(self):  # noqa: N802
            path = urlparse(self.path).path
            if not path.startswith("/auth/"):
                return self._send(404, b"not found", "text/plain")
            ip = self.client_address[0]
            try:
                body = self._body()
                self._auth_post(path[len("/auth/"):], body, ip)
            except AuthError as e:
                extra = {"Retry-After": str(e.retry_after)} if e.retry_after else None
                self._json(e.status, {"error": e.message}, extra=extra)
            except Exception:
                log.exception("auth endpoint failed: %s", path)
                self._json(500, {"error": "Internal error"})

        def _need(self, *states: str) -> dict:
            s = self._session()
            if not s or s["state"] not in states:
                raise AuthError("Authentication required", 401)
            return s

        def _after_enroll(self, s: dict) -> None:
            if s["state"] == "enroll":                      # first second factor done -> full access
                auth.set_state(self._token(), "full")

        def _auth_post(self, name: str, b: dict, ip: str) -> None:
            origin, rp_id = self._origin()
            if name == "setup":
                auth.setup(str(b.get("username", "")), str(b.get("password", "")), str(b.get("code", "")), ip)
                return self._json(200, {"ok": True})
            if name == "login":
                if auth.needs_setup():
                    raise AuthError("Setup required", 409)
                old = self._token()
                token, info = auth.login_password(str(b.get("username", "")), str(b.get("password", "")), ip)
                auth.logout(old)
                return self._json(200, info, cookies=[self._cookie(token, info["state"])])
            if name == "login/totp":
                auth.login_totp(self._token(), str(b.get("code", "")), ip)
                return self._json(200, {"state": "full"}, cookies=[self._cookie(self._token(), "full")])
            if name == "logout":
                auth.logout(self._token())
                return self._json(200, {"ok": True}, cookies=[self._clear_cookie()])
            if name == "passkey/options":
                ok, why = self._passkeys_supported()
                if not ok:
                    raise AuthError(why, 400)
                s = self._session()
                return self._json(200, auth.passkey_login_options(rp_id, self._token() if s and s["state"] == "pending" else None))
            if name == "passkey/verify":
                s = self._session()
                pend = self._token() if s and s["state"] == "pending" else None
                token = auth.passkey_login_verify(str(b.get("challenge_id", "")), b.get("credential") or {}, rp_id, origin, pend, ip)
                return self._json(200, {"state": "full"}, cookies=[self._cookie(token, "full")])

            if name == "totp/begin":
                s = self._need("full", "enroll")
                return self._json(200, auth.totp_begin(s["user_id"]))
            if name == "totp/confirm":
                s = self._need("full", "enroll")
                auth.totp_confirm(s["user_id"], str(b.get("code", "")), ip)
                self._after_enroll(s)
                return self._json(200, {"ok": True})
            if name == "totp/disable":
                s = self._need("full")
                auth.totp_disable(s["user_id"], str(b.get("password", "")))
                return self._json(200, {"ok": True})
            if name == "passkey/register/options":
                s = self._need("full", "enroll")
                ok, why = self._passkeys_supported()
                if not ok:
                    raise AuthError(why, 400)
                return self._json(200, auth.passkey_register_options(s["user_id"], rp_id))
            if name == "passkey/register/verify":
                s = self._need("full", "enroll")
                auth.passkey_register_verify(s["user_id"], str(b.get("challenge_id", "")), b.get("credential") or {},
                                             str(b.get("name", "")), rp_id, origin)
                self._after_enroll(s)
                return self._json(200, {"ok": True})
            if name == "passkey/delete":
                s = self._need("full")
                auth.passkey_delete(s["user_id"], str(b.get("id", "")))
                return self._json(200, {"ok": True})
            if name == "password":
                s = self._need("full")
                auth.change_password(s["user_id"], str(b.get("current", "")), str(b.get("new", "")), self._token())
                return self._json(200, {"ok": True})
            raise AuthError("Unknown endpoint", 404)

    return Handler


def serve(cfg: Config, host: str = "0.0.0.0", port: int = 8080) -> None:
    cfg.ensure_dirs()
    app = App(cfg)
    if app.auth.needs_setup():
        log.warning("FIRST START: open /setup in your browser and create the admin user. "
                    "Setup code: %s", app.auth.setup_code())
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    log.info("wardwire %s - web on %s:%d", app.updates.version, host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
