"""Small HTTP server (LAN only): dashboard with login, lists for Pi-hole/UniFi, look-up API.

Public (no login):  /lists/*.txt, /healthz, /static/*, /login, /setup, /auth/* (the login flow itself)
Needs a login:      /, /account, /data.json, /api/*  (lookup, pihole, settings, audit, sessions, ...)
Optional tokens:    LIST_TOKEN protects /lists/*, METRICS_TOKEN enables /metrics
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

import hmac
import os
import time

from . import ownlists as ownlistsmod, prefs as prefsmod, alerts as alertsmod, audit as auditmod, build as buildmod, connections, sync as syncmod, control, dnsprobe, feedtest, notify as notifymod, pihole as piholemod, rules as rulesmod, settings as settingsmod
from .auth import SESSION_TTL, Auth, AuthError
from .config import Config
from .lookup import Lookup
from .netinfo import NetInfo
from .version import UpdateChecker

log = logging.getLogger("wardwire.web")
LIST_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*\.txt$")
STATIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
COOKIE = "wardwire_session"
DOMAIN_OK = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9-]{2,63}$")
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
        self.audit = auditmod.Audit(cfg.state_dir / "audit.jsonl")
        self._monitor = None
        self.preview = {"running": False, "result": None, "error": None, "started": None}
        self._preview_lock = threading.Lock()
        self.reload_connections()
        self.changelog_file = Path(os.environ.get("WARDWIRE_CHANGELOG", Path(__file__).resolve().parents[2] / "CHANGELOG.md"))
        self._fetch_lock = threading.Lock()
        self._fetch_file = cfg.state_dir / "fetches.json"

    def start_preview(self) -> bool:
        with self._preview_lock:
            if self.preview["running"]:
                return False
            self.preview = {"running": True, "result": None, "error": None, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

        def work():
            try:
                res = buildmod.run_build(self.cfg, refresh_geo=False, preview=True)
                self.preview.update(result=res)
            except Exception as e:
                log.exception("preview failed")
                self.preview.update(error=str(e)[:200])
            finally:
                self.preview["running"] = False
        threading.Thread(target=work, daemon=True, name="preview").start()
        return True

    def reload_connections(self) -> None:
        """(Re)read Pi-hole / token settings after the dashboard changed them."""
        connections.apply(self.cfg)
        nodes, vip = piholemod.nodes_from_env()
        self.pihole = piholemod.Cluster(nodes, vip, self.cfg.public_dir)
        self.pihole.geo_dir = self.cfg.geo_dir
        self.pihole.state_dir = self.cfg.state_dir
        self.list_token = os.environ.get("LIST_TOKEN", "").strip()
        self.metrics_token = os.environ.get("METRICS_TOKEN", "").strip()
        if os.environ.get("PIHOLE_MONITOR", "true").lower() not in ("0", "false", "no") and self._monitor is None:
            self._monitor = piholemod.Monitor(self.cfg, lambda: self.pihole)
            self._monitor.start()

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
        data["list_base"] = os.environ.get("LIST_BASE_URL", "").strip().rstrip("/")
        data["lists_token"] = bool(self.list_token)
        return json.dumps(data, separators=(",", ":")).encode()

    def metrics_text(self) -> str:
        p = self.cfg.public_dir / "data.json"
        out = ["# HELP wardwire_info Build information", "# TYPE wardwire_info gauge"]
        from . import __version__
        out.append(f'wardwire_info{{version="{__version__}"}} 1')
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            try:
                gen = dt.datetime.fromisoformat(d["generated"]).timestamp()
                out += ["# TYPE wardwire_last_build_timestamp_seconds gauge", f"wardwire_last_build_timestamp_seconds {gen:.0f}",
                        "# TYPE wardwire_build_duration_seconds gauge", f"wardwire_build_duration_seconds {d.get('duration_s', 0)}"]
            except (KeyError, ValueError):
                pass
            out.append("# TYPE wardwire_list_entries gauge")
            for f in d.get("files", []):
                out.append(f'wardwire_list_entries{{file="{f["file"]}"}} {f.get("entries", 0)}')
            out.append("# TYPE wardwire_feed_entries gauge")
            out.append("# TYPE wardwire_feed_ok gauge")
            for f in d.get("feeds", []):
                if not f.get("enabled", True):
                    continue
                out.append(f'wardwire_feed_entries{{feed="{f["name"]}"}} {f.get("entries", 0)}')
                out.append(f'wardwire_feed_ok{{feed="{f["name"]}"}} {1 if f.get("state") in ("ok",) else 0}')
            out += ["# TYPE wardwire_problems gauge", f"wardwire_problems {len(d.get('problems', []))}"]
        if self.pihole.enabled:
            snap = self.pihole.snapshot()
            out.append("# TYPE wardwire_pihole_up gauge")
            for n in snap.get("nodes", []):
                out.append(f'wardwire_pihole_up{{node="{n["name"]}"}} {1 if n["online"] else 0}')
                if n["online"]:
                    out.append(f'wardwire_pihole_blocked_percent{{node="{n["name"]}"}} {n["percent_blocked"]}')
                    out.append(f'wardwire_pihole_gravity_domains{{node="{n["name"]}"}} {n["gravity"]}')
            holder = (snap.get("vip") or {}).get("holder")
            for n in snap.get("nodes", []):
                out.append(f'wardwire_pihole_vip_holder{{node="{n["name"]}"}} {1 if n["name"] == holder else 0}')
        return "\n".join(out) + "\n"

    def ip_brief(self, ip: str) -> dict:
        r = self.lookup.query(ip)
        g = r.get("geo") or {}
        return {"verdict": r.get("verdict"), "cc": g.get("cc"), "asn": g.get("asn"), "org": g.get("org")}

    def full_lookup(self, raw: str, admin: bool = False) -> dict:
        """Blocklist verdict (from the last build) plus live DNS / registrar data."""
        res = self.lookup.query(raw)
        if "error" in res:
            return res
        if res["type"] == "domain":
            rule = rulesmod.covering(self.cfg.state_dir, res["query"])
            if rule:
                res["pihole_rule"] = rule
            if admin and self.pihole.enabled:
                try:
                    res["pihole_rules"] = self.pihole.rules_matching(res["query"])
                except Exception:      # a Pi-hole being offline must not break the lookup
                    log.debug("rule match failed", exc_info=True)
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
            if path == "/metrics":
                return self._metrics(url)
            if path == "/api/sync/settings":
                tok = os.environ.get("SYNC_TOKEN", "").strip()
                if not tok:
                    return self._send(404, b"not found", "text/plain")
                if not self._token_ok(tok, url):
                    return self._send(401, b"token required", "text/plain")
                return self._json(200, settingsmod.export_json(cfg))
            if path in ("/lists", "/lists/"):                   # index: names only (the same ones the dashboard shows)
                if app.list_token and not self._token_ok(app.list_token, url):
                    return self._send(401, b"token required", "text/plain")
                files = sorted(f.name for f in cfg.public_dir.iterdir() if f.is_file() and LIST_RE.match(f.name))
                return self._json(200, {"files": files, "example": "/lists/" + (files[0] if files else "domains-ads.txt")})
            if path.startswith("/lists/"):
                if app.list_token and not self._token_ok(app.list_token, url):
                    return self._send(401, b"token required", "text/plain")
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
            if path.startswith("/api/") and self._api_get(path, url):
                return
            if path == "/api/lookup":
                q = (parse_qs(url.query).get("q") or [""])[0]
                res = app.full_lookup(q, admin=s.get("role") == "admin")
                return self._json(200 if "error" not in res else 400, res)
            self._send(404, b"not found", "text/plain")

        do_HEAD = do_GET  # noqa: N815

        def _token_ok(self, want: str, url) -> bool:
            got = (parse_qs(url.query).get("token") or [""])[0]
            hdr = self.headers.get("Authorization") or ""
            if hdr.lower().startswith("bearer "):
                got = got or hdr[7:].strip()
            return bool(got) and hmac.compare_digest(got, want)

        def _metrics(self, url):
            if not app.metrics_token:
                return self._send(404, b"not found", "text/plain")
            if not self._token_ok(app.metrics_token, url):
                return self._send(401, b"token required", "text/plain")
            self._send(200, app.metrics_text().encode(), "text/plain; version=0.0.4", {"Cache-Control": "no-store"})

        def _api_get(self, path: str, url) -> bool:
            s = self._session()
            q = parse_qs(url.query)
            admin_only = ("/api/audit", "/api/logs", "/api/alerts", "/api/connections", "/api/users", "/api/settings/export", "/api/unifi", "/api/backup", "/api/rules", "/api/radar", "/api/own")
            if path in admin_only and s.get("role") != "admin":
                self._json(403, {"error": "Admin role required"})
                return True
            if path == "/api/backup/download":
                if s.get("role") != "admin":
                    self._json(403, {"error": "Admin role required"})
                    return True
                from . import backup as backupmod
                key = (q.get("key") or [""])[0]
                if not key.startswith(backupmod.PREFIX) or ".." in key:
                    self._json(400, {"error": "Not a wardwire backup key"})
                    return True
                try:
                    blob = backupmod.R2.from_env().get(key)
                except backupmod.BackupError as e:
                    self._json(502, {"error": str(e)})
                    return True
                app.audit.log("backup-download", s["username"], self.client_address[0], key)
                self._send(200, blob, "application/octet-stream", {"Content-Disposition": f'attachment; filename="{key.rsplit("/", 1)[-1]}"', "Cache-Control": "no-store"})
                return True
            if path == "/api/users":
                self._json(200, {"users": auth.users(), "me": s["user_id"]})
                return True
            if path == "/api/rules":
                if not app.pihole.enabled:
                    self._json(200, {"enabled": False, "nodes": {}, "state": [], "groups": []})
                    return True
                view = app.pihole.rules_view()
                gnames = sorted({g["name"] for v in app.pihole.groups().values() for g in v.get("groups", [])}) or ["Default"]
                self._json(200, {"enabled": True, "nodes": view, "state": rulesmod.load_state(cfg.state_dir), "groups": gnames,
                                 "merged": app.pihole.rules_merged(force=bool(q.get("refresh")))})
                return True
            if path == "/api/prefs":
                self._json(200, prefsmod.get(cfg, s["user_id"]))
                return True
            if path == "/api/own":
                self._json(200, ownlistsmod.view(cfg))
                return True
            if path == "/api/rules/count":
                pl = rulesmod.plan((q.get("type") or ["deny"])[0], (q.get("mode") or ["domain"])[0], (q.get("value") or [""])[0])
                self._json(200, {"plan": pl, "counts": app.pihole.query_counts(pl) if app.pihole.enabled else None})
                return True
            if path == "/api/pihole/groups":
                self._json(200, app.pihole.groups() if app.pihole.enabled else {})
                return True
            if path == "/api/radar":
                if not app.pihole.enabled:
                    self._json(200, {"enabled": False})
                    return True
                try:
                    after = max(0, int((q.get("after") or ["0"])[0] or 0))
                except ValueError:
                    after = 0
                self._json(200, {"enabled": True, **app.pihole.radar.events(after)})
                return True
            if path == "/api/pihole/destinations":
                self._json(200, app.pihole.destinations(force=bool(q.get("refresh"))) if app.pihole.enabled else {"countries": [], "domains": 0, "resolved": 0, "geo": False})
                return True
            if path == "/api/history":
                self._json(200, buildmod.read_history(cfg, 7))
                return True
            if path == "/api/preview":
                self._json(200, app.preview)
                return True
            if path == "/api/sync/status":
                self._json(200, syncmod.status(cfg))
                return True
            if path == "/api/export":
                self._export(q)
                return True
            if path == "/api/pihole":
                snap = app.pihole.snapshot(force=bool(q.get("refresh")))
                self._json(200, snap)
            elif path == "/api/pihole/extra":
                self._json(200, app.pihole.extra(force=bool(q.get("refresh"))) if app.pihole.enabled else {"history": {}, "feed_hits": {}, "sample_domains": 0})
            elif path == "/api/pihole/gravity":
                self._json(200, dict(app.pihole.gravity_state))
            elif path == "/api/backup":
                self._json(200, self._backup_view())
            elif path == "/api/unifi":
                from . import unifi as unifimod
                env = os.environ
                self._json(200, {"configured": bool(env.get("UNIFI_URL")), "auto": unifimod.auto_enabled(),
                                        "dry_run": env.get("UNIFI_DRY_RUN", "true").lower() != "false",
                                        "groups": [g for g in (unifimod.main_group(), env.get("UNIFI_GROUP_DOH", "").strip(), env.get("UNIFI_GROUP6", "").strip()) if g],
                                        "last": unifimod.last(cfg)})
            elif path == "/api/connections":
                self._json(200, connections.describe(cfg))
            elif path == "/api/logs":
                from . import logbuf
                b = logbuf.get()
                if b is None:
                    self._json(200, {"entries": [], "last_id": 0, "areas": []})
                else:
                    try:
                        since, limit = int(q.get("since", ["0"])[0]), min(2000, int(q.get("limit", ["500"])[0]))
                    except ValueError:
                        since, limit = 0, 500
                    self._json(200, b.query(q.get("level", [""])[0], q.get("q", [""])[0], q.get("area", [""])[0], since, limit))
            elif path == "/api/alerts":
                self._json(200, self._alerts_view())
            elif path == "/api/settings":
                self._json(200, settingsmod.describe(cfg))
            elif path == "/api/settings/export":
                self._json(200, settingsmod.export_json(cfg), extra={"Content-Disposition": 'attachment; filename="wardwire-settings.json"'})
            elif path == "/api/audit":
                self._json(200, {"events": app.audit.recent(200)})
            elif path == "/api/sessions":
                self._json(200, {"sessions": auth.sessions(s["user_id"], self._token())})
            elif path == "/api/changelog":
                try:
                    txt = app.changelog_file.read_text(encoding="utf-8")
                except OSError:
                    txt = ""
                self._json(200, {"text": txt})
            elif path == "/api/control":
                self._json(200, control.snapshot())
            elif path == "/api/config":
                self._json(200, {"pihole": app.pihole.enabled, "lists_token": bool(app.list_token),
                                 "metrics": bool(app.metrics_token), "mail": bool(cfg.smtp_host and cfg.mail_to),
                                 "unifi": bool(os.environ.get("UNIFI_URL")), "user": s["username"], "role": s.get("role", "admin")})
            else:
                return False
            return True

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
                return self._index(web / "index.html", s["user_id"])
            return self._redirect("/account" if s and s["state"] == "enroll" else "/login")

        def _index(self, p: Path, user_id) -> None:
            """The dashboard, with the user's start page written in so it is chosen before anything is drawn."""
            start = (prefsmod.get(cfg, user_id).get("ui") or {}).get("start")
            if start not in prefsmod.UI_CHOICES["start"] or not p.is_file():
                return self._static(p)
            body = p.read_bytes().replace(b'<html lang="en">', f'<html lang="en" data-start="{start}">'.encode(), 1)
            self._send(200, body, "text/html; charset=utf-8", {"Cache-Control": "no-store"})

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
            ip = self.client_address[0]
            if path.startswith("/api/"):
                return self._api_post(path, ip)
            if not path.startswith("/auth/"):
                return self._send(404, b"not found", "text/plain")
            try:
                body = self._body()
                name = path[len("/auth/"):]
                self._auth_post(name, body, ip)
                if name in ("login", "login/totp", "passkey/verify", "logout", "setup", "password", "totp/disable"):
                    app.audit.log(name, str(body.get("username", "")), ip)
            except AuthError as e:
                if path in ("/auth/login", "/auth/login/totp", "/auth/passkey/verify", "/auth/setup", "/auth/password"):
                    app.audit.log(path[len("/auth/"):], str(body.get("username", "")) if isinstance(locals().get("body"), dict) else "", ip, e.message, ok=False)
                extra = {"Retry-After": str(e.retry_after)} if e.retry_after else None
                self._json(e.status, {"error": e.message}, extra=extra)
            except Exception:
                log.exception("auth endpoint failed: %s", path)
                self._json(500, {"error": "Internal error"})

        def _api_post(self, path: str, ip: str) -> None:
            try:
                s = self._need("full")
                b = self._body()
                user = s["username"]
                if s.get("role") != "admin" and path not in ("/api/dnstest", "/api/prefs"):
                    return self._json(403, {"error": "Admin role required"})
                if path == "/api/users":
                    return self._users_op(s, b, ip)
                if path in ("/api/settings", "/api/settings/import") and syncmod.is_replica():
                    return self._json(409, {"error": "These settings are managed by the primary instance (SYNC_FROM)."})
                if path == "/api/rules":
                    return self._rules_op(b, user, ip)
                if path == "/api/prefs":
                    try:
                        u = prefsmod.set_key(cfg, s["user_id"], str(b.get("key", "")), b.get("value"))
                    except prefsmod.PrefsError as e:
                        return self._json(400, {"error": str(e)})
                    return self._json(200, {"ok": True, **u})
                if path == "/api/own":
                    if syncmod.is_replica():
                        return self._json(409, {"error": "These settings are managed by the primary instance (SYNC_FROM)."})
                    op = str(b.get("op", ""))
                    res = ownlistsmod.update(cfg, op, b)
                    if not b.get("check_only"):
                        app.audit.log("own-list", user, ip, f"{op} {b.get('category')} {str(b.get('entry') or '')[:80]}")
                        if b.get("rebuild"):
                            control.request_rebuild()
                    return self._json(200, {"ok": True, **res})
                if path == "/api/pihole/groups":
                    res = app.pihole.set_groups(str(b.get("kind", "")), str(b.get("node", "all")), str(b.get("key", "")), [str(x) for x in b.get("groups", [])])
                    app.audit.log("pihole-groups", user, ip, f"{b.get('kind')} {b.get('key')} -> {b.get('groups')} on {b.get('node')}", ok=all(v == "ok" for v in res.values()))
                    return self._json(200, {"ok": True, "result": res})
                if path == "/api/preview":
                    started = app.start_preview()
                    return self._json(200, {"ok": started, **app.preview})
                if path == "/api/shrink/accept":
                    name = str(b.get("file", "*"))
                    if name != "*" and not re.match(r"^[a-z0-9_.-]{1,60}$", name):
                        raise settingsmod.SettingsError("Invalid file name")
                    buildmod.accept_shrink(cfg, [name])
                    app.audit.log("shrink-accept", user, ip, name)
                    control.request_rebuild()
                    return self._json(200, {"ok": True})
                if path == "/api/quarantine/approve":
                    name = str(b.get("name", ""))
                    if not settingsmod.NAME_RE.match(name):
                        raise settingsmod.SettingsError("Invalid feed name")
                    buildmod.approve_feed(cfg, name)
                    app.audit.log("quarantine-approve", user, ip, name)
                    control.request_rebuild()
                    return self._json(200, {"ok": True})
                if path == "/api/sync/pull":
                    return self._json(200, syncmod.pull(cfg))
                if path == "/api/settings":
                    op = str(b.get("op", ""))
                    res = settingsmod.update(cfg, op, b)
                    app.audit.log("settings", user, ip, f"{op} {(', '.join(map(str, b['items'])) if isinstance(b.get('items'), list) else str(b.get('name') or b.get('category') or ''))[:120]}")
                    if b.get("rebuild"):
                        control.request_rebuild()
                    return self._json(200, {"ok": True, "settings": settingsmod.describe(cfg)})
                if path == "/api/settings/import":
                    settingsmod.import_json(cfg, b.get("data"))
                    app.audit.log("settings", user, ip, "import")
                    return self._json(200, {"ok": True, "settings": settingsmod.describe(cfg)})
                if path == "/api/rebuild":
                    app.audit.log("rebuild", user, ip)
                    control.request_rebuild()
                    return self._json(200, {"ok": True, **control.snapshot()})
                if path == "/api/feedtest":
                    url = settingsmod.check_url(str(b.get("url", "")))
                    kind = str(b.get("kind", "domain"))
                    return self._json(200, feedtest.test_feed(cfg, url, kind))
                if path == "/api/alerts":
                    vals = b.get("values")
                    if not isinstance(vals, dict):
                        raise connections.ConnectionsError("values missing")
                    alertsmod.update(cfg, vals)
                    app.audit.log("alerts", user, ip, "changed: " + ", ".join(sorted(vals)))
                    return self._json(200, {"ok": True, **self._alerts_view()})
                if path == "/api/connections":
                    vals = b.get("values")
                    if not isinstance(vals, dict):
                        raise connections.ConnectionsError("values missing")
                    connections.update(cfg, vals)
                    app.reload_connections()
                    app.audit.log("connections", user, ip, "changed: " + ", ".join(sorted(k for k, v in vals.items() if v != "")))
                    return self._json(200, {"ok": True, "connections": connections.describe(cfg)})
                if path == "/api/unifi/sync":
                    from . import unifi as unifimod
                    mode = "preview" if b.get("preview") else "sync"
                    try:
                        res = unifimod.run(cfg, mode)
                    except Exception as e:
                        app.audit.log("unifi-" + mode, user, ip, str(e)[:200], ok=False)
                        return self._json(200, {"ok": False, "error": str(getattr(e, "reason", e))[:300]})
                    app.audit.log("unifi-" + mode, user, ip, ", ".join(f"{g.get('group')}: +{g.get('add')}/-{g.get('remove')}" for g in res["groups"] if "error" not in g)[:300])
                    return self._json(200, {"ok": True, "result": res})
                if path in ("/api/backup/run", "/api/backup/verify"):
                    from . import backup as backupmod
                    what = path.rsplit("/", 1)[-1]
                    try:
                        res = backupmod.run_backup(cfg, "manual") if what == "run" else backupmod.verify(cfg, str(b.get("key") or "") or None)
                    except Exception as e:                       # a button must show the reason, not crash
                        app.audit.log("backup-" + what, user, ip, str(e)[:200], ok=False)
                        return self._json(200, {"ok": False, "error": str(getattr(e, "reason", e))[:300]})
                    app.audit.log("backup-" + what, user, ip, str(res.get("key", ""))[:200])
                    return self._json(200, {"ok": True, "result": res, **self._backup_view()})
                if path == "/api/connections/test":
                    return self._json(200, self._conn_test(str(b.get("what", ""))))
                if path == "/api/pihole/blocking":
                    mins = int(b.get("minutes") or 0) or None
                    res = app.pihole.set_blocking(str(b.get("node", "all")), bool(b.get("enabled")), mins)
                    app.audit.log("pihole-blocking", user, ip, f"{b.get('node')} enabled={bool(b.get('enabled'))} minutes={mins}")
                    return self._json(200, {"ok": True, "result": res})
                if path == "/api/pihole/gravity":
                    started = app.pihole.start_gravity(str(b.get("node", "")))
                    app.audit.log("pihole-gravity", user, ip, str(b.get("node")), ok=started)
                    return self._json(200 if started else 409, {"ok": started, "error": None if started else "already running"})
                if path == "/api/dnstest":
                    return self._json(200, self._dnstest(str(b.get("name", ""))))
                if path == "/api/sessions/revoke":
                    ok = auth.revoke(s["user_id"], str(b.get("id", "")), self._token())
                    app.audit.log("session-revoke", user, ip, ok=ok)
                    return self._json(200 if ok else 404, {"ok": ok})
                return self._json(404, {"error": "Unknown endpoint"})
            except (settingsmod.SettingsError, connections.ConnectionsError, piholemod.PiholeError) as e:
                return self._json(400, {"error": str(e)})
            except AuthError as e:
                return self._json(e.status, {"error": e.message})
            except Exception:
                log.exception("api endpoint failed: %s", path)
                return self._json(500, {"error": "Internal error"})

        def _rules_edit(self, op: str, b: dict, user: str, ip: str) -> None:
            """0.17.0: edit or delete any rule of the merged list. Rules made by hand need confirmed=true."""
            node = str(b.get("node", "all"))
            rtype, kind, domain = str(b.get("type", "")), str(b.get("kind", "")), str(b.get("domain", ""))
            if rtype not in rulesmod.TYPES or kind not in ("exact", "regex") or not domain or len(domain) > 500:
                return self._json(400, {"error": "type, kind and domain of the rule are required"})
            names = [n.name for n in app.pihole.nodes if node in ("all", n.name)]
            if not names:
                return self._json(400, {"error": "unknown Pi-hole"})
            merged = {r["id"]: r for r in app.pihole.rules_merged(force=True)["rules"]}
            cur = merged.get("|".join((rtype, kind, domain.lower())))
            if not cur:
                return self._json(404, {"error": "rule not found"})
            hand = not cur["ours"]
            if op == "delete":
                if hand and not b.get("confirmed"):
                    return self._json(200, {"ok": False, "needs_confirm": True, "reason": "hand", "rule": cur})
                res = app.pihole.remove_rule(rtype, kind, cur["domain"], node, allow_hand=True)
                ok = all(v in ("ok", "not found") for v in res.values())
                if ok:
                    rulesmod.forget(cfg.state_dir, rtype, kind, cur["domain"])
                app.audit.log("rules-delete", user, ip, f"{rtype} {kind} {cur['domain']} node={node}{' (made by hand)' if hand else ''}", ok=ok)
                return self._json(200, {"ok": ok, "result": res})
            ch = {}
            for k in ("enabled", "comment", "groups", "new_type", "new_kind"):
                if k in b and b[k] is not None:
                    ch[k] = b[k]
            if "enabled" in ch:
                ch["enabled"] = bool(ch["enabled"])
            if "comment" in ch:
                ch["comment"] = str(ch["comment"])[:200]
            if "groups" in ch:
                if not isinstance(ch["groups"], list) or not ch["groups"] or not all(isinstance(x, str) for x in ch["groups"]):
                    return self._json(400, {"error": "choose at least one group"})
            nt, nk = ch.get("new_type", rtype), ch.get("new_kind", kind)
            if nt not in rulesmod.TYPES or nk not in ("exact", "regex"):
                return self._json(400, {"error": "new type or match is invalid"})
            moved = (nt, nk) != (rtype, kind)
            if moved:
                try:
                    rulesmod.check_target(nk, cur["domain"])
                except rulesmod.RuleError as e:
                    return self._json(400, {"error": str(e)})
            risky = nt == "deny" and nk == "regex" and (moved or ch.get("enabled") is True and not cur["enabled"])
            if (hand or risky) and not b.get("confirmed"):
                return self._json(200, {"ok": False, "needs_confirm": True, "reason": "hand" if hand else "block", "rule": cur})
            res = app.pihole.update_rule(rtype, kind, cur["domain"], ch, node, allow_hand=True)
            ok = all(v == "ok" for v in res.values())
            if ok and moved and not hand:
                rulesmod.retype(cfg.state_dir, rtype, kind, cur["domain"], nt, nk)
            app.audit.log("rules-update", user, ip, f"{rtype} {kind} {cur['domain']} -> {nt} {nk} {sorted(ch)} node={node}{' (made by hand)' if hand else ''}", ok=ok)
            return self._json(200, {"ok": ok, "result": res})

        def _rules_op(self, b: dict, user: str, ip: str) -> None:
            """Add or remove a wardwire-managed Pi-hole domain rule. Regex blocks and TLD blocks need confirmed=true."""
            if not app.pihole.enabled:
                raise piholemod.PiholeError("Pi-hole is not connected")
            op = str(b.get("op", ""))
            node = str(b.get("node", "all"))
            if op in ("update", "delete"):
                return self._rules_edit(op, b, user, ip)
            try:
                pl = rulesmod.plan(str(b.get("type", "")), str(b.get("mode", "domain")), str(b.get("value", "")))
            except rulesmod.RuleError as e:
                return self._json(400, {"error": str(e)})
            if op == "add":
                if pl["needs_confirm"] and not b.get("confirmed"):
                    return self._json(200, {"ok": False, "needs_confirm": True, "plan": pl, "counts": app.pihole.query_counts(pl)})
                groups = [str(x) for x in b.get("groups") or ["Default"]]
                note = str(b.get("note", ""))
                res = app.pihole.add_rule(pl, groups, note, node)
                good = [k for k, v in res.items() if v in ("ok", "exists")]
                if good:
                    rulesmod.remember(cfg.state_dir, pl, groups, note, user)
                app.audit.log("rules-add", user, ip, f"{pl['type']} {pl['kind']} {pl['sent']} groups={groups} node={node}", ok=len(good) == len(res))
                return self._json(200, {"ok": bool(good), "result": res, "plan": pl})
            if op == "remove":
                res = app.pihole.remove_rule(pl["type"], pl["kind"], pl["sent"], node)
                if all(v in ("ok", "not found") for v in res.values()):
                    rulesmod.forget(cfg.state_dir, pl["type"], pl["kind"], pl["sent"])
                app.audit.log("rules-remove", user, ip, f"{pl['type']} {pl['kind']} {pl['sent']} node={node}", ok=all(v in ("ok", "not found") for v in res.values()))
                return self._json(200, {"ok": True, "result": res})
            return self._json(400, {"error": "unknown op"})

        def _export(self, q: dict) -> None:
            """CSV/JSON export of the blocked entries from the last build (domains or IPs)."""
            import csv
            import io
            import sqlite3
            kind = (q.get("kind") or ["domains"])[0]
            fmt = (q.get("format") or ["csv"])[0]
            cat = (q.get("category") or [""])[0]
            db = cfg.public_dir / "lookup.db"
            if kind not in ("domains", "ips") or fmt not in ("csv", "json") or not db.exists() or (cat and not re.match(r"^[a-z0-9_-]{1,24}$", cat)):
                return self._json(400, {"error": "kind=domains|ips, format=csv|json, optional category"})
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                if kind == "domains":
                    cols = ["domain", "category", "score", "feeds"]
                    sql, args = "SELECT value, category, score, feeds FROM domains WHERE status='blocked'" + (" AND category=?" if cat else ""), ([cat] if cat else [])
                else:
                    cols = ["network", "score", "feeds", "country", "asn", "org", "first_seen", "last_seen"]
                    try:
                        sql = "SELECT network, score, feeds, cc, asn, org, first_seen, last_seen FROM ips WHERE status='blocked'"
                        con.execute(sql + " LIMIT 1")
                    except sqlite3.OperationalError:
                        sql = "SELECT network, score, feeds, cc, asn, org, NULL, NULL FROM ips WHERE status='blocked'"
                    args = []
                name = f"wardwire-{kind}{'-' + cat if cat else ''}.{fmt}"
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8" if fmt == "csv" else "application/x-ndjson")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if fmt == "csv":
                    buf = io.StringIO()
                    w = csv.writer(buf)
                    w.writerow(cols)
                    self.wfile.write(buf.getvalue().encode())
                n = 0
                for row in con.execute(sql, args):
                    if fmt == "csv":
                        buf = io.StringIO()
                        csv.writer(buf).writerow(row)
                        self.wfile.write(buf.getvalue().encode())
                    else:
                        self.wfile.write((json.dumps(dict(zip(cols, row)), separators=(",", ":")) + "\n").encode())
                    n += 1
            finally:
                con.close()

        def _alerts_view(self) -> dict:
            try:
                st = json.loads((cfg.state_dir / "pihole_alerts.json").read_text())
            except (OSError, ValueError):
                st = {}
            a = alertsmod.load(cfg)
            return {"settings": a, "categories": alertsmod.CATEGORIES, "channels": alertsmod.CHANNELS, "muted": alertsmod.muted(a),
                    "active": st.get("active", []), "last_mail": st.get("last_mail", 0),
                    "mail_configured": bool(cfg.smtp_host and cfg.mail_from and cfg.mail_to)}

        def _users_op(self, s: dict, b: dict, ip: str) -> None:
            op, uid = str(b.get("op", "")), int(b.get("id") or 0)
            if op == "create":
                auth.create_user(str(b.get("username", "")), str(b.get("password", "")), str(b.get("role", "viewer")))
                app.audit.log("user-create", s["username"], ip, f"{b.get('username')} ({b.get('role', 'viewer')})")
            elif op == "role":
                if uid == s["user_id"]:
                    raise AuthError("You cannot change your own role.", 409)
                auth.set_role(uid, str(b.get("role", "")))
                app.audit.log("user-role", s["username"], ip, f"id {uid} -> {b.get('role')}")
            elif op == "delete":
                if uid == s["user_id"]:
                    raise AuthError("You cannot delete yourself.", 409)
                auth.delete_user(uid)
                app.audit.log("user-delete", s["username"], ip, f"id {uid}")
            elif op == "reset":
                auth.admin_reset(uid, str(b.get("password", "")) or None, bool(b.get("reset_mfa")))
                app.audit.log("user-reset", s["username"], ip, f"id {uid} password={bool(b.get('password'))} mfa={bool(b.get('reset_mfa'))}")
            else:
                raise AuthError("Unknown operation", 400)
            self._json(200, {"ok": True, "users": auth.users(), "me": s["user_id"]})

        def _conn_test(self, what: str) -> dict:
            try:
                if what in ("pihole1", "pihole2", "vip"):
                    nodes, vip = piholemod.nodes_from_env()
                    node = vip if what == "vip" else (nodes[int(what[-1]) - 1] if len(nodes) >= int(what[-1]) and nodes[int(what[-1]) - 1].url else None)
                    if what == "pihole2" and len(nodes) == 1:
                        node = None
                    if node is None:
                        return {"ok": False, "error": "not configured"}
                    if what == "vip":                        # the VIP may sit on either node: try each password
                        cands = [node.password] + [n.password for n in nodes if n.password != node.password]
                        for pw in dict.fromkeys(cands):
                            node.password, node._sid = pw, None
                            st = node.status(top=1)
                            if st["online"]:
                                break
                    else:
                        st = node.status(top=1)
                    if not st["online"]:
                        return {"ok": False, "error": st.get("error", "offline")}
                    return {"ok": True, "message": f"{st.get('hostname')} · Pi-hole {st['version']['core']} · blocking {st['blocking']}"}
                if what == "mail":
                    if not (cfg.smtp_host and cfg.mail_from and cfg.mail_to):
                        return {"ok": False, "error": "SMTP host, sender and recipient are required"}
                    notifymod.send_mail(cfg, "wardwire: test mail", "This is a test message from the wardwire dashboard.")
                    return {"ok": True, "message": f"sent to {', '.join(cfg.mail_to)}"}
                if what == "unifi":
                    from . import unifi as unifimod
                    env = os.environ
                    if not env.get("UNIFI_URL"):
                        return {"ok": False, "error": "not configured"}
                    c = unifimod.make_client(env)
                    names = {g.get("name"): g.get("group_type") for g in c.groups()}
                    want = [g for g in (unifimod.main_group(env), env.get("UNIFI_GROUP6", "").strip(), env.get("UNIFI_GROUP_DOH", "").strip()) if g]
                    missing = [g for g in want if g not in names]
                    note = f" Missing groups are created on the first real sync: {', '.join(missing)}." if missing else ""
                    if not want:
                        note = " No group is configured yet (set the DoH group)."
                    via = f" Reached via the fallback address ({c.url})." if c.using_fallback else ""
                    return {"ok": True, "message": f"connected, {len(names)} firewall groups found." + via + note}
                if what == "backup":
                    from . import backup as backupmod
                    u = backupmod.usage(backupmod.R2.from_env())
                    st = backupmod.settings()
                    pw = "" if st["password"] else " Backup password is NOT set yet."
                    return {"ok": True, "message": f"connected, {len(u['backups'])} backups, {u['total_bytes'] / 1024 ** 2:.1f} MB of {st['max_bytes'] / 1024 ** 3:.1f} GB used." + pw}
                if what == "webhook":
                    env = os.environ
                    res = []
                    if env.get("WEBHOOK_URL"):
                        res.append("webhook " + ("ok" if notifymod.send_webhook("wardwire: test", "Test message from the dashboard") else "failed"))
                    if env.get("NTFY_URL"):
                        res.append("ntfy " + ("ok" if notifymod.send_ntfy("wardwire: test", "Test message from the dashboard") else "failed"))
                    if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
                        res.append("Telegram " + ("ok" if notifymod.send_telegram("wardwire: test", "Test message from the dashboard") else "failed"))
                    if env.get("UPTIME_KUMA_URL"):
                        res.append("Uptime Kuma " + ("ok" if notifymod.kuma_heartbeat(True, "test") else "failed"))
                    if not res:
                        return {"ok": False, "error": "nothing configured yet (webhook, ntfy, Telegram or Uptime Kuma)"}
                    return {"ok": all(x.endswith("ok") for x in res), "message": ", ".join(res)}
            except Exception as e:                           # a test must never crash the server
                log.exception("connection test failed: %s", what)
                return {"ok": False, "error": str(getattr(e, "reason", e))[:200]}
            return {"ok": False, "error": "unknown test"}

        def _backup_view(self) -> dict:
            from . import backup as backupmod
            st = backupmod.settings()
            out = {"configured": backupmod.configured(), "password_set": bool(st["password"]), "auto": st["auto"], "keep": st["keep"],
                   "max_gb": round(st["max_bytes"] / 1024 ** 3, 2), "last": backupmod.last(cfg), "items": [], "total_bytes": None, "error": None}
            if out["configured"]:
                try:
                    u = backupmod.usage(backupmod.R2.from_env())
                    out["items"] = list(reversed(u["backups"]))
                    out["total_bytes"] = u["total_bytes"]
                except Exception as e:                           # noqa: BLE001 - show it, do not fail the whole page
                    out["error"] = str(e)[:200]
            return out

        def _dnstest(self, name: str) -> dict:
            name = name.strip().lower().rstrip(".")
            if not DOMAIN_OK.match(name):
                raise connections.ConnectionsError("Enter a domain name")
            servers = []
            nodes, vip = piholemod.nodes_from_env()
            for n in nodes + ([vip] if vip else []):
                host = urlparse(n.url).hostname
                if host:
                    servers.append((n.name, host))
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=max(1, len(servers))) as ex:
                res = list(ex.map(lambda s: dnsprobe.probe(s[1], name, timeout=2.0), servers))
            out = [{"name": nm, **r} for (nm, _), r in zip(servers, res)]
            return {"name": name, "results": out}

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
