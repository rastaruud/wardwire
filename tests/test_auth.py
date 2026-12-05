"""Login flow over real HTTP: setup, password, TOTP, passkeys (with a software authenticator), CSRF, rate limit."""
import base64
import hashlib
import http.client
import http.server
import json
import os
import socket
import struct
import threading
import time
import urllib.parse

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from wardwire import auth as authmod
from wardwire import build
from wardwire.netinfo import NetInfo
from wardwire.server import App, make_handler
from http.server import ThreadingHTTPServer

PW = "correct horse battery"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ------------------------------------------------------------------ pure functions
def test_totp_rfc6238_vector():
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert authmod.totp_code(secret, 59 // 30) == "287082"            # RFC 6238 appendix B (T=59, last 6 digits)
    assert authmod.totp_match(secret, "287082", 0, now=59) == 1
    assert authmod.totp_match(secret, "287082", 1, now=59) is None     # a step can be used only once
    assert authmod.totp_match(secret, "287082", 0, now=89) == 1   # +-1 step tolerance (clock drift)
    assert authmod.totp_match(secret, "287082", 0, now=59 + 95) is None
    assert authmod.totp_match(secret, "abc123", 0, now=59) is None


def test_password_hash():
    h = authmod.hash_password(PW)
    assert authmod.verify_password(PW, h) and not authmod.verify_password(PW + "x", h)
    assert not authmod.verify_password(PW, "garbage")
    assert authmod.hash_password(PW) != h                              # random salt


# ------------------------------------------------------------------ software authenticator
class Authenticator:
    def __init__(self, rp_id: str, origin: str):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.rp_id, self.origin, self.count = rp_id, origin, 0

    def _client(self, typ: str, challenge: str, origin: str | None = None) -> bytes:
        return json.dumps({"type": typ, "challenge": challenge, "origin": origin or self.origin,
                           "crossOrigin": False}).encode()

    def create(self, options: dict) -> dict:
        nums = self.key.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        auth_data = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x45]) + struct.pack(">I", 0)
                     + bytes(16) + struct.pack(">H", len(self.cred_id)) + self.cred_id + cbor2.dumps(cose))
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {"id": b64u(self.cred_id), "rawId": b64u(self.cred_id), "type": "public-key",
                "clientExtensionResults": {},
                "response": {"clientDataJSON": b64u(self._client("webauthn.create", options["challenge"])),
                             "attestationObject": b64u(att), "transports": ["internal"]}}

    def get(self, options: dict, origin: str | None = None, uv: bool = True) -> dict:
        self.count += 1
        auth_data = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x05 if uv else 0x01])
                     + struct.pack(">I", self.count))
        cdj = self._client("webauthn.get", options["challenge"], origin)
        sig = self.key.sign(auth_data + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64u(self.cred_id), "rawId": b64u(self.cred_id), "type": "public-key",
                "clientExtensionResults": {},
                "response": {"clientDataJSON": b64u(cdj), "authenticatorData": b64u(auth_data),
                             "signature": b64u(sig), "userHandle": b64u(b"x")}}


# ------------------------------------------------------------------ HTTP client with a cookie
class Client:
    def __init__(self, port: int):
        self.port, self.cookie = port, None

    def req(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Origin": f"http://127.0.0.1:{self.port}"} if method == "POST" else {}
        if body is not None:
            h["Content-Type"] = "application/json"
        if self.cookie:
            h["Cookie"] = self.cookie
        h.update(headers or {})
        c.request(method, path, body=raw if raw is not None else (json.dumps(body) if body is not None else None), headers=h)
        r = c.getresponse()
        data = r.read()
        sc = r.getheader("Set-Cookie")
        if sc:
            v = sc.split(";")[0]
            self.cookie = None if v.endswith("=") else v
        try:
            j = json.loads(data)
        except ValueError:
            j = None
        out = (r.status, j, r)
        c.close()
        return out


@pytest.fixture
def srv(env):
    build.run_build(env.cfg, refresh_geo=False)
    app = App(env.cfg)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.port = httpd.server_address[1]
    yield app
    httpd.shutdown()


def _setup_and_login(srv):
    c = Client(srv.port)
    code = srv.auth.setup_code()
    assert c.req("POST", "/auth/setup", {"username": "admin", "password": PW, "code": code})[0] == 200
    st, j, _ = c.req("POST", "/auth/login", {"username": "admin", "password": PW})
    assert st == 200
    return c, j


def test_gating_and_setup(srv):
    c = Client(srv.port)
    assert c.req("GET", "/")[0] == 302 and c.req("GET", "/")[2].getheader("Location") == "/setup"
    assert c.req("GET", "/setup")[0] == 200
    assert c.req("GET", "/lists/domains-ads.txt")[0] == 200                 # lists stay open
    assert c.req("GET", "/healthz")[0] == 200
    assert c.req("POST", "/auth/login", {"username": "a", "password": "b"})[0] == 409     # setup first
    code = srv.auth.setup_code()
    assert c.req("POST", "/auth/setup", {"username": "admin", "password": PW, "code": "wrong"})[0] == 403
    assert c.req("POST", "/auth/setup", {"username": "admin", "password": "short", "code": code})[0] == 400
    assert c.req("POST", "/auth/setup", {"username": "admin", "password": PW, "code": code})[0] == 200
    assert c.req("POST", "/auth/setup", {"username": "x", "password": PW, "code": code})[0] == 409   # only once
    assert c.req("GET", "/")[2].getheader("Location") == "/login"
    assert c.req("GET", "/login")[0] == 200
    assert c.req("GET", "/data.json")[0] == 401 and c.req("GET", "/api/lookup?q=1.2.3.4")[0] == 401
    hdr = c.req("GET", "/login")[2]
    assert "frame-ancestors 'none'" in hdr.getheader("Content-Security-Policy")
    assert hdr.getheader("X-Frame-Options") == "DENY"


def test_totp_enrolment_and_login(srv):
    c, j = _setup_and_login(srv)
    assert j["state"] == "enroll"                                          # MFA is required before any access
    assert c.req("GET", "/")[2].getheader("Location") == "/account"
    assert c.req("GET", "/data.json")[0] == 401
    assert c.req("GET", "/account")[0] == 200
    assert c.req("POST", "/auth/password", {"current": PW, "new": "another long password"})[0] == 401   # needs full
    secret = c.req("POST", "/auth/totp/begin", {})[1]["secret"]
    assert c.req("POST", "/auth/totp/confirm", {"code": "000000"})[0] == 400
    step = int(time.time() // 30)
    assert c.req("POST", "/auth/totp/confirm", {"code": authmod.totp_code(secret, step)})[0] == 200
    assert c.req("GET", "/data.json")[0] == 200                            # upgraded to full
    assert c.req("GET", "/api/lookup?q=1.2.3.4")[0] in (200, 400)
    st = c.req("GET", "/auth/status")[1]
    assert st["state"] == "full" and st["totp"] is True
    c.req("POST", "/auth/logout", {})
    assert c.req("GET", "/data.json")[0] == 401
    # second login: password -> pending -> code
    j = c.req("POST", "/auth/login", {"username": "admin", "password": PW})[1]
    assert j["state"] == "pending" and j["methods"] == ["totp"]
    assert c.req("GET", "/data.json")[0] == 401
    assert c.req("POST", "/auth/login/totp", {"code": "123456"})[0] == 401
    assert c.req("POST", "/auth/login/totp", {"code": authmod.totp_code(secret, step)})[0] == 401   # replay of the enrolment code
    assert c.req("POST", "/auth/login/totp", {"code": authmod.totp_code(secret, step + 1)})[0] == 200
    assert c.req("GET", "/data.json")[0] == 200
    # password change signs out other sessions, not this one
    other = Client(srv.port)
    other.req("POST", "/auth/login", {"username": "admin", "password": PW})
    assert c.req("POST", "/auth/password", {"current": "nope", "new": "another long password"})[0] == 403
    assert c.req("POST", "/auth/password", {"current": PW, "new": "another long password"})[0] == 200
    assert c.req("GET", "/data.json")[0] == 200
    assert other.req("GET", "/auth/status")[1]["state"] is None
    # last second factor cannot be removed while MFA is required
    assert c.req("POST", "/auth/totp/disable", {"password": "another long password"})[0] == 409


def test_passkey_flow(srv):
    origin = f"http://127.0.0.1:{srv.port}"
    dev = Authenticator("127.0.0.1", origin)
    c, j = _setup_and_login(srv)
    assert j["state"] == "enroll"
    st = c.req("GET", "/auth/status")[1]
    assert st["passkeys_supported"] is True                                # localhost counts as a secure context
    # registration
    r = c.req("POST", "/auth/passkey/register/options", {})[1]
    assert r["options"]["authenticatorSelection"]["userVerification"] == "required"
    assert r["options"]["authenticatorSelection"]["residentKey"] == "required"
    bad = dev.create(r["options"])
    bad["response"]["clientDataJSON"] = b64u(dev._client("webauthn.create", r["options"]["challenge"], "https://evil.example"))
    assert c.req("POST", "/auth/passkey/register/verify", {"challenge_id": r["challenge_id"], "credential": bad})[0] == 400
    r = c.req("POST", "/auth/passkey/register/options", {})[1]            # a failed attempt consumes the challenge
    ok = c.req("POST", "/auth/passkey/register/verify", {"challenge_id": r["challenge_id"], "name": "Test key",
                                                          "credential": dev.create(r["options"])})
    assert ok[0] == 200, ok[1]
    assert c.req("GET", "/data.json")[0] == 200                            # enrolment finished the MFA requirement
    assert [p["name"] for p in c.req("GET", "/auth/status")[1]["passkeys"]] == ["Test key"]
    c.req("POST", "/auth/logout", {})

    # passwordless login (discoverable credential, user verification required)
    c2 = Client(srv.port)
    o = c2.req("POST", "/auth/passkey/options", {})[1]
    assert o["options"]["userVerification"] == "required"
    assert c2.req("POST", "/auth/passkey/verify", {"challenge_id": o["challenge_id"],
                                                    "credential": dev.get(o["options"], origin="https://evil.example")})[0] == 401
    o = c2.req("POST", "/auth/passkey/options", {})[1]
    assert c2.req("POST", "/auth/passkey/verify", {"challenge_id": o["challenge_id"],
                                                    "credential": dev.get(o["options"], uv=False)})[0] == 401   # no UV
    o = c2.req("POST", "/auth/passkey/options", {})[1]
    cred = dev.get(o["options"])
    assert c2.req("POST", "/auth/passkey/verify", {"challenge_id": o["challenge_id"], "credential": cred})[0] == 200
    assert c2.req("GET", "/data.json")[0] == 200
    c3 = Client(srv.port)                                                  # replaying the same assertion fails
    assert c3.req("POST", "/auth/passkey/verify", {"challenge_id": o["challenge_id"], "credential": cred})[0] == 400
    assert c3.req("GET", "/data.json")[0] == 401

    # password first, passkey as second factor
    c4 = Client(srv.port)
    j = c4.req("POST", "/auth/login", {"username": "admin", "password": PW})[1]
    assert j["state"] == "pending" and j["methods"] == ["passkey"]
    o = c4.req("POST", "/auth/passkey/options", {})[1]
    assert o["options"]["allowCredentials"][0]["id"] == b64u(dev.cred_id)
    assert c4.req("POST", "/auth/passkey/verify", {"challenge_id": o["challenge_id"], "credential": dev.get(o["options"])})[0] == 200
    assert c4.req("GET", "/data.json")[0] == 200

    # the only second factor cannot be deleted; CLI reset removes everything
    pid = c4.req("GET", "/auth/status")[1]["passkeys"][0]["id"]
    assert c4.req("POST", "/auth/passkey/delete", {"id": pid})[0] == 409
    assert srv.auth.set_password_cli("admin", "brand new password", reset_mfa=True) == "updated"
    assert srv.auth.account(1) == {"totp": False, "passkeys": []}
    assert c4.req("GET", "/data.json")[0] == 401                           # CLI reset also ends sessions


def test_passkeys_need_secure_origin(srv):
    c, _ = _setup_and_login(srv)
    h = {"Host": "wardwire.lan"}
    st = c.req("GET", "/auth/status", headers=h)[1]
    assert st["passkeys_supported"] is False and "HTTPS" in st["passkeys_note"]
    assert c.req("POST", "/auth/passkey/register/options", {}, headers={**h, "Origin": "http://wardwire.lan"})[0] == 400
    h2 = {"Host": "wardwire.lan", "X-Forwarded-Proto": "https"}              # behind a TLS proxy
    assert c.req("GET", "/auth/status", headers=h2)[1]["passkeys_supported"] is True
    h3 = {"Host": "10.0.0.8", "X-Forwarded-Proto": "https"}
    assert c.req("GET", "/auth/status", headers=h3)[1]["passkeys_supported"] is False   # IP address: no passkeys


def test_csrf_and_input_checks(srv):
    c = Client(srv.port)
    assert c.req("POST", "/auth/login", {"username": "a", "password": "b"}, headers={"Origin": "https://evil.example"})[0] == 403
    assert c.req("POST", "/auth/login", None, headers={"Content-Type": "text/plain"}, raw="x")[0] == 415
    assert c.req("POST", "/auth/login", None, headers={"Content-Type": "application/json"}, raw="{bad")[0] == 400
    assert c.req("POST", "/auth/login", None, headers={"Content-Type": "application/json"}, raw="[]")[0] == 400
    assert c.req("POST", "/auth/nope", {})[0] == 404
    assert c.req("POST", "/other", {})[0] == 404


def test_cookie_flags(srv):
    c, _ = _setup_and_login(srv)
    r = c.req("POST", "/auth/login", {"username": "admin", "password": PW}, headers={"X-Forwarded-Proto": "https"})[2]
    sc = r.getheader("Set-Cookie")
    assert "HttpOnly" in sc and "SameSite=Lax" in sc and "Secure" in sc


def test_rate_limit(srv):
    c = Client(srv.port)
    srv.auth.setup(("admin"), PW, srv.auth.setup_code())
    codes = [c.req("POST", "/auth/login", {"username": "admin", "password": "wrong password!"})[0] for _ in range(9)]
    assert codes[:8] == [401] * 8 and codes[8] == 429
    st, _, r = c.req("POST", "/auth/login", {"username": "admin", "password": PW})
    assert st == 429 and int(r.getheader("Retry-After")) > 0               # even the right password is refused while locked


# ------------------------------------------------------------------ live DNS / RDAP
class _Rdap(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        docs = {
            "/domain/example.com": {"ldhName": "EXAMPLE.COM", "status": ["client transfer prohibited"],
                "events": [{"eventAction": "registration", "eventDate": "1995-08-14T04:00:00Z"},
                           {"eventAction": "expiration", "eventDate": "2030-08-13T04:00:00Z"}],
                "nameservers": [{"ldhName": "A.IANA-SERVERS.NET"}],
                "entities": [{"roles": ["registrar"], "publicIds": [{"type": "IANA Registrar ID", "identifier": "376"}],
                              "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Example Registrar, Inc."]]]}]},
            "/ip/93.184.216.34": {"name": "EDGECAST-NETBLK-03", "country": "US", "handle": "NET-93-184-216-0-1",
                "cidr0_cidrs": [{"v4prefix": "93.184.216.0", "length": 24}],
                "entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Edgecast Inc."]]]}]},
        }
        doc = docs.get(self.path)
        if doc is None:
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(doc).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/rdap+json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def rdap():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Rdap)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


_real_gai = socket.getaddrinfo


def test_domain_inspect(rdap, monkeypatch):
    def fake_gai(host, *a, **k):
        if host == "127.0.0.1":                                            # the fake RDAP server itself
            return _real_gai(host, *a, **k)
        if host == "www.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
                    (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:21f:cb07:6820:80da:af6b:8b2c", 0, 0, 0))]
        if host == "blocked.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("0.0.0.0", 0))]
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", fake_gai)
    ni = NetInfo(rdap)
    r = ni.inspect_domain("www.example.com", ip_checker=lambda ip: {"verdict": "not_listed"})
    assert [i["ip"] for i in r["dns"]["ips"]] == ["93.184.216.34", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]
    assert r["dns"]["ips"][0]["verdict"] == "not_listed"
    d = r["rdap"]                                                          # www.example.com 404 -> walks up to example.com
    assert d["available"] and d["domain"] == "example.com" and d["registrar"] == "Example Registrar, Inc."
    assert d["registrar_iana_id"] == "376" and d["expires"].startswith("2030") and d["nameservers"] == ["a.iana-servers.net"]
    s = ni.inspect_domain("blocked.example")
    assert s["dns"]["sinkhole"] is True and s["dns"]["ips"] == []
    n = ni.inspect_domain("nothing.invalid")
    assert n["dns"]["error"] == "Name does not resolve" and n["rdap"]["available"] is False
    assert ni.inspect_domain("bad host!")["dns"]["error"] == "Not a valid host name"


def test_ip_inspect(rdap, monkeypatch):
    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: ("www.example.com", [], [ip]) if ip == "93.184.216.34"
                        else (_ for _ in ()).throw(socket.herror(1, "Unknown host")))
    ni = NetInfo(rdap)
    r = ni.inspect_ip("93.184.216.34")
    assert r["ptr"]["names"] == ["www.example.com"]
    assert r["domain"]["registrar"] == "Example Registrar, Inc."
    assert r["network"]["name"] == "EDGECAST-NETBLK-03" and r["network"]["org"] == "Edgecast Inc."
    assert r["network"]["range"] == "93.184.216.0/24" and r["network"]["country"] == "US"
    p = ni.inspect_ip("10.0.0.5")                                          # private: PTR only, no RDAP
    assert p["ptr"]["error"] == "No reverse DNS record" and p["network"] is None and p["domain"] is None


def test_rdap_disabled_and_unreachable(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: _real_gai(h, *a, **k) if h == "127.0.0.1"
                        else [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 0))])
    off = NetInfo(None).inspect_domain("example.com")
    assert off["rdap"]["available"] is False and "disabled" in off["rdap"]["note"] and off["dns"]["ips"][0]["ip"] == "1.2.3.4"
    dead = NetInfo("http://127.0.0.1:1").inspect_domain("example.com")      # nothing listens there
    assert dead["rdap"]["available"] is False and "not reachable" in dead["rdap"]["note"]


def test_lookup_endpoint_merges_blocklist_and_live(srv, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: _real_gai(h, *a, **k) if h == "127.0.0.1"
                        else [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 0))])
    srv.netinfo = NetInfo(None)
    c, _ = _setup_and_login(srv)
    secret = c.req("POST", "/auth/totp/begin", {})[1]["secret"]
    c.req("POST", "/auth/totp/confirm", {"code": authmod.totp_code(secret, int(time.time() // 30))})
    st, j, _ = c.req("GET", "/api/lookup?q=" + urllib.parse.quote("https://ad1.tracker.example/x"))
    assert st == 200 and j["verdict"] == "blocked"                         # blocklist verdict
    assert j["intel"]["dns"]["ips"][0] == {"ip": "1.2.3.4", "verdict": "blocked", "cc": None, "asn": None, "org": None}
