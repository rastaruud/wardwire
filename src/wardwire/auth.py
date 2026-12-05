"""Local authentication for the dashboard: password (scrypt) + TOTP + passkeys (WebAuthn).

Everything lives in one SQLite file (state/auth.db, mode 600). The module has no HTTP code; server.py
maps requests to these methods. Session states:
  pending  password ok, second factor still required (5 min)
  enroll   password ok, but no second factor enrolled yet and REQUIRE_MFA is on (30 min): may only enrol one
  full     authenticated (12 h)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import struct
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

SESSION_TTL = {"pending": 300, "enroll": 1800, "full": 12 * 3600}
CHALLENGE_TTL = 300
MIN_PASSWORD = 12
MAX_PASSWORD = 256
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
RP_NAME = "wardwire"


ROLES = ("admin", "viewer")


class AuthError(Exception):
    def __init__(self, message: str, status: int = 400, retry_after: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retry_after = retry_after


# ------------------------------------------------------------------ primitives
def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=128 * 1024 * 1024)
    return "scrypt${}${}${}${}${}".format(SCRYPT_N, SCRYPT_R, SCRYPT_P,
                                          base64.b64encode(salt).decode(), base64.b64encode(h).decode())


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        want = base64.b64decode(h)
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=128 * 1024 * 1024, dklen=len(want))
        return hmac.compare_digest(got, want)
    except Exception:
        return False


def totp_code(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32)
    mac = hmac.new(key, struct.pack(">Q", counter), "sha1").digest()
    o = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** 6:06d}"


def totp_match(secret_b32: str, code: str, last_counter: int = 0, now: float | None = None) -> int | None:
    """Counter of the matching 30 s step (window +-1), or None. A step can be used only once."""
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    cur = int((now if now is not None else time.time()) // 30)
    for c in (cur - 1, cur, cur + 1):
        if c > last_counter and hmac.compare_digest(totp_code(secret_b32, c), code):
            return c
    return None


def _tok_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class RateLimiter:
    """Counts failures per key in a sliding window (in memory)."""

    def __init__(self, limit: int = 8, window: int = 900):
        self.limit, self.window = limit, window
        self._f: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> list[float]:
        lst = [t for t in self._f.get(key, []) if now - t < self.window]
        if lst:
            self._f[key] = lst
        else:
            self._f.pop(key, None)
        return lst

    def check(self, *keys: str) -> None:
        now = time.time()
        with self._lock:
            for k in keys:
                lst = self._prune(k, now)
                if len(lst) >= self.limit:
                    raise AuthError("Too many failed attempts. Try again later.", 429,
                                    retry_after=int(self.window - (now - lst[0])) + 1)

    def fail(self, *keys: str) -> None:
        now = time.time()
        with self._lock:
            for k in keys:
                self._prune(k, now)
                self._f.setdefault(k, []).append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._f.pop(k, None)


# ------------------------------------------------------------------ store + flows
class Auth:
    def __init__(self, db_path: Path, require_mfa: bool = True):
        self.path = Path(db_path)
        self.require_mfa = require_mfa
        self._lock = threading.RLock()
        self._challenges: dict[str, tuple[bytes, str, int | None, float]] = {}
        self.limiter = RateLimiter()
        self._dummy_hash = hash_password(secrets.token_hex(8))   # equalises timing for unknown users
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS users(
                  id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE NOT NULL, pw_hash TEXT NOT NULL,
                  totp_secret TEXT, totp_pending TEXT, totp_last INTEGER NOT NULL DEFAULT 0,
                  handle BLOB NOT NULL, created INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS passkeys(
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, public_key BLOB NOT NULL,
                  sign_count INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL, created INTEGER NOT NULL,
                  last_used INTEGER);
                CREATE TABLE IF NOT EXISTS sessions(
                  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, state TEXT NOT NULL,
                  created INTEGER NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
            """)
        try:
            with self._db() as c:                      # 0.6.0: roles (existing users stay admins)
                c.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'admin'")
        except sqlite3.OperationalError:
            pass
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @contextmanager
    def _db(self):
        with self._lock:
            con = sqlite3.connect(self.path, timeout=10)
            con.row_factory = sqlite3.Row
            try:
                yield con
                con.commit()
            finally:
                con.close()

    # ---- first-run setup
    def needs_setup(self) -> bool:
        with self._db() as c:
            return c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    def setup_code(self) -> str:
        with self._db() as c:
            row = c.execute("SELECT v FROM meta WHERE k='setup_code'").fetchone()
            if row:
                return row["v"]
            code = "-".join(secrets.token_hex(2) for _ in range(3))
            c.execute("INSERT INTO meta(k, v) VALUES('setup_code', ?)", (code,))
            return code

    def setup(self, username: str, password: str, code: str, ip: str = "") -> None:
        if not self.needs_setup():
            raise AuthError("Setup is already done.", 409)
        self.limiter.check(f"setup:{ip}")
        if not hmac.compare_digest((code or "").strip().lower(), self.setup_code()):
            self.limiter.fail(f"setup:{ip}")
            raise AuthError("Wrong setup code (see the container log).", 403)
        self._create_user(username, password)
        with self._db() as c:
            c.execute("DELETE FROM meta WHERE k='setup_code'")

    def _check_username(self, username: str) -> str:
        u = (username or "").strip()
        if not (1 <= len(u) <= 64) or not all(ch.isalnum() or ch in "._-@" for ch in u):
            raise AuthError("Username: 1-64 characters, letters/digits and . _ - @ only.")
        return u

    def _check_password(self, pw: str, username: str = "") -> None:
        if len(pw or "") < MIN_PASSWORD:
            raise AuthError(f"Password must have at least {MIN_PASSWORD} characters.")
        if len(pw) > MAX_PASSWORD:
            raise AuthError("Password too long.")
        if username and pw.lower() == username.lower():
            raise AuthError("Password must not equal the username.")

    def _create_user(self, username: str, password: str, role: str = "admin") -> int:
        u = self._check_username(username)
        self._check_password(password, u)
        if role not in ROLES:
            raise AuthError("Role must be admin or viewer.")
        try:
            with self._db() as c:
                cur = c.execute("INSERT INTO users(username, pw_hash, handle, created, role) VALUES(?,?,?,?,?)",
                                (u, hash_password(password), os.urandom(32), int(time.time()), role))
                return cur.lastrowid
        except sqlite3.IntegrityError:
            raise AuthError("User already exists.", 409)

    def set_password_cli(self, username: str, password: str, reset_mfa: bool = False) -> str:
        """Used by `python -m wardwire passwd`: create the user or set a new password (optionally drop MFA)."""
        u = self._check_username(username)
        self._check_password(password, u)
        with self._db() as c:
            row = c.execute("SELECT id FROM users WHERE username=?", (u,)).fetchone()
            if not row:
                self._create_user(u, password)
                return "created"
            c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(password), row["id"]))
            c.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
            if reset_mfa:
                c.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL, totp_last=0 WHERE id=?", (row["id"],))
                c.execute("DELETE FROM passkeys WHERE user_id=?", (row["id"],))
        return "updated"

    # ---- sessions
    def _new_session(self, user_id: int, state: str) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self._db() as c:
            c.execute("DELETE FROM sessions WHERE expires < ?", (now,))
            c.execute("INSERT INTO sessions VALUES(?,?,?,?,?)",
                      (_tok_hash(token), user_id, state, now, now + SESSION_TTL[state]))
        return token

    def session(self, token: str | None) -> dict | None:
        if not token:
            return None
        with self._db() as c:
            row = c.execute("""SELECT s.state, s.expires, u.id AS uid, u.username, u.role FROM sessions s
                               JOIN users u ON u.id = s.user_id WHERE s.token_hash=?""", (_tok_hash(token),)).fetchone()
            if not row or row["expires"] < time.time():
                return None
            return {"state": row["state"], "user_id": row["uid"], "username": row["username"], "role": row["role"]}

    def set_state(self, token: str, state: str) -> None:
        now = int(time.time())
        with self._db() as c:
            c.execute("UPDATE sessions SET state=?, expires=? WHERE token_hash=?",
                      (state, now + SESSION_TTL[state], _tok_hash(token)))

    # ---- user administration (admins only; the web layer enforces that)
    def users(self) -> list[dict]:
        with self._db() as c:
            rows = c.execute("SELECT id, username, role, created, totp_secret IS NOT NULL AS totp, "
                             "(SELECT COUNT(*) FROM passkeys p WHERE p.user_id=users.id) AS keys FROM users ORDER BY username").fetchall()
        return [{"id": r["id"], "username": r["username"], "role": r["role"], "created": r["created"],
                 "totp": bool(r["totp"]), "passkeys": r["keys"]} for r in rows]

    def _admins(self, c) -> int:
        return c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]

    def create_user(self, username: str, password: str, role: str) -> int:
        return self._create_user(username, password, role)

    def set_role(self, user_id: int, role: str) -> None:
        if role not in ROLES:
            raise AuthError("Role must be admin or viewer.")
        with self._db() as c:
            row = c.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise AuthError("Unknown user.", 404)
            if row["role"] == "admin" and role != "admin" and self._admins(c) <= 1:
                raise AuthError("There must be at least one admin.", 409)
            c.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))

    def delete_user(self, user_id: int) -> None:
        with self._db() as c:
            row = c.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise AuthError("Unknown user.", 404)
            if row["role"] == "admin" and self._admins(c) <= 1:
                raise AuthError("There must be at least one admin.", 409)
            for tbl in ("sessions", "passkeys"):
                c.execute(f"DELETE FROM {tbl} WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM users WHERE id=?", (user_id,))

    def admin_reset(self, user_id: int, new_password, reset_mfa: bool) -> None:
        with self._db() as c:
            row = c.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise AuthError("Unknown user.", 404)
            if new_password:
                self._check_password(new_password, row["username"])
                c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(new_password), user_id))
            if reset_mfa:
                c.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL, totp_last=0 WHERE id=?", (user_id,))
                c.execute("DELETE FROM passkeys WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def sessions(self, user_id: int, current: str | None) -> list[dict]:
        now = int(time.time())
        cur = _tok_hash(current) if current else ""
        with self._db() as c:
            rows = c.execute("SELECT token_hash, state, created, expires FROM sessions WHERE user_id=? AND expires>? ORDER BY created DESC",
                             (user_id, now)).fetchall()
        return [{"id": r["token_hash"][:16], "state": r["state"], "created": r["created"], "expires": r["expires"],
                 "current": r["token_hash"] == cur} for r in rows]

    def revoke(self, user_id: int, sid: str, current: str | None) -> bool:
        if not sid or len(sid) < 8:
            return False
        cur = _tok_hash(current) if current else ""
        with self._db() as c:
            row = c.execute("SELECT token_hash FROM sessions WHERE user_id=? AND token_hash LIKE ?", (user_id, sid + "%")).fetchone()
            if not row or row["token_hash"] == cur:
                return False
            c.execute("DELETE FROM sessions WHERE token_hash=?", (row["token_hash"],))
        return True

    def logout(self, token: str | None) -> None:
        if token:
            with self._db() as c:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (_tok_hash(token),))

    def _methods(self, user_id: int) -> dict:
        with self._db() as c:
            u = c.execute("SELECT totp_secret FROM users WHERE id=?", (user_id,)).fetchone()
            n = c.execute("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (user_id,)).fetchone()[0]
        return {"totp": bool(u and u["totp_secret"]), "passkeys": n}

    # ---- password login
    def login_password(self, username: str, password: str, ip: str = "") -> tuple[str, dict]:
        ukey = f"user:{(username or '').strip().lower()}"
        self.limiter.check(f"ip:{ip}", ukey)
        with self._db() as c:
            row = c.execute("SELECT id, pw_hash FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
        ok = verify_password(password or "", row["pw_hash"] if row else self._dummy_hash)
        if not (row and ok):
            self.limiter.fail(f"ip:{ip}", ukey)
            raise AuthError("Invalid username or password.", 401)
        m = self._methods(row["id"])
        if m["totp"] or m["passkeys"]:
            state = "pending"
        elif self.require_mfa:
            state = "enroll"
        else:
            state = "full"
        if state != "pending":
            self.limiter.reset(ukey)
        return self._new_session(row["id"], state), {"state": state, "methods": [k for k in ("totp", "passkey") if (m["totp"] if k == "totp" else m["passkeys"])]}

    def login_totp(self, token: str, code: str, ip: str = "") -> None:
        s = self.session(token)
        if not s or s["state"] != "pending":
            raise AuthError("Please sign in with your password first.", 401)
        ukey = f"user:{s['username'].lower()}"
        self.limiter.check(f"ip:{ip}", ukey)
        with self._db() as c:
            u = c.execute("SELECT totp_secret, totp_last FROM users WHERE id=?", (s["user_id"],)).fetchone()
            step = totp_match(u["totp_secret"], code, u["totp_last"]) if u and u["totp_secret"] else None
            if step is None:
                self.limiter.fail(f"ip:{ip}", ukey)
                raise AuthError("Invalid code.", 401)
            c.execute("UPDATE users SET totp_last=? WHERE id=?", (step, s["user_id"]))
        self.limiter.reset(ukey)
        self.set_state(token, "full")

    # ---- WebAuthn plumbing
    def _put_challenge(self, challenge: bytes, purpose: str, user_id: int | None) -> str:
        now = time.time()
        with self._lock:
            for k in [k for k, v in self._challenges.items() if v[3] < now]:
                del self._challenges[k]
            if len(self._challenges) > 2000:
                self._challenges.clear()
            cid = secrets.token_urlsafe(16)
            self._challenges[cid] = (challenge, purpose, user_id, now + CHALLENGE_TTL)
            return cid

    def _pop_challenge(self, cid: str, purpose: str) -> tuple[bytes, int | None]:
        with self._lock:
            item = self._challenges.pop(cid or "", None)
        if not item or item[3] < time.time() or item[1] != purpose:
            raise AuthError("The passkey request expired. Please try again.", 400)
        return item[0], item[2]

    # ---- passkey login (second factor after password, or passwordless with a discoverable credential)
    def passkey_login_options(self, rp_id: str, pending_token: str | None = None) -> dict:
        allow = None
        uid = None
        if pending_token:
            s = self.session(pending_token)
            if not s or s["state"] != "pending":
                raise AuthError("Please sign in with your password first.", 401)
            uid = s["user_id"]
            with self._db() as c:
                allow = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(r["id"]))
                         for r in c.execute("SELECT id FROM passkeys WHERE user_id=?", (uid,))]
        opts = generate_authentication_options(rp_id=rp_id, allow_credentials=allow or None,
                                               user_verification=UserVerificationRequirement.REQUIRED)
        cid = self._put_challenge(opts.challenge, "login", uid)
        return {"challenge_id": cid, "options": json.loads(options_to_json(opts))}

    def passkey_login_verify(self, challenge_id: str, credential: dict, rp_id: str, origin: str,
                             pending_token: str | None = None, ip: str = "") -> str:
        self.limiter.check(f"ip:{ip}")
        challenge, uid = self._pop_challenge(challenge_id, "login")
        try:
            cred_id = credential["id"]
            with self._db() as c:
                row = c.execute("SELECT * FROM passkeys WHERE id=?", (cred_id,)).fetchone()
            if not row or (uid is not None and row["user_id"] != uid):
                raise ValueError("unknown credential")
            ver = verify_authentication_response(
                credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
                credential_public_key=bytes(row["public_key"]), credential_current_sign_count=row["sign_count"],
                require_user_verification=True)
        except Exception:
            self.limiter.fail(f"ip:{ip}")
            raise AuthError("Passkey verification failed.", 401)
        with self._db() as c:
            c.execute("UPDATE passkeys SET sign_count=?, last_used=? WHERE id=?",
                      (ver.new_sign_count, int(time.time()), cred_id))
        if pending_token:
            self.logout(pending_token)
        return self._new_session(row["user_id"], "full")

    # ---- passkey registration
    def passkey_register_options(self, user_id: int, rp_id: str) -> dict:
        with self._db() as c:
            u = c.execute("SELECT username, handle FROM users WHERE id=?", (user_id,)).fetchone()
            existing = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(r["id"]))
                        for r in c.execute("SELECT id FROM passkeys WHERE user_id=?", (user_id,))]
        opts = generate_registration_options(
            rp_id=rp_id, rp_name=RP_NAME, user_name=u["username"], user_id=bytes(u["handle"]),
            exclude_credentials=existing,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED))
        cid = self._put_challenge(opts.challenge, "register", user_id)
        return {"challenge_id": cid, "options": json.loads(options_to_json(opts))}

    def passkey_register_verify(self, user_id: int, challenge_id: str, credential: dict, name: str,
                                rp_id: str, origin: str) -> None:
        challenge, uid = self._pop_challenge(challenge_id, "register")
        if uid != user_id:
            raise AuthError("The passkey request expired. Please try again.", 400)
        try:
            ver = verify_registration_response(credential=credential, expected_challenge=challenge,
                                               expected_rp_id=rp_id, expected_origin=origin,
                                               require_user_verification=True)
        except Exception:
            raise AuthError("Passkey registration failed.", 400)
        label = (name or "").strip()[:60] or "Passkey"
        try:
            with self._db() as c:
                c.execute("INSERT INTO passkeys(id, user_id, public_key, sign_count, name, created) VALUES(?,?,?,?,?,?)",
                          (bytes_to_base64url(ver.credential_id), user_id, ver.credential_public_key,
                           ver.sign_count, label, int(time.time())))
        except sqlite3.IntegrityError:
            raise AuthError("This passkey is already registered.", 409)

    def passkey_delete(self, user_id: int, passkey_id: str) -> None:
        m = self._methods(user_id)
        if self.require_mfa and m["passkeys"] <= 1 and not m["totp"]:
            raise AuthError("This is your only second factor. Add another one first.", 409)
        with self._db() as c:
            c.execute("DELETE FROM passkeys WHERE id=? AND user_id=?", (passkey_id, user_id))

    # ---- TOTP enrolment
    def totp_begin(self, user_id: int) -> dict:
        secret = base64.b32encode(os.urandom(20)).decode()
        with self._db() as c:
            u = c.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
            c.execute("UPDATE users SET totp_pending=? WHERE id=?", (secret, user_id))
        from urllib.parse import quote
        uri = f"otpauth://totp/{quote(RP_NAME)}:{quote(u['username'])}?secret={secret}&issuer={quote(RP_NAME)}"
        return {"secret": secret, "uri": uri}

    def totp_confirm(self, user_id: int, code: str, ip: str = "") -> None:
        self.limiter.check(f"ip:{ip}")
        with self._db() as c:
            u = c.execute("SELECT totp_pending FROM users WHERE id=?", (user_id,)).fetchone()
            step = totp_match(u["totp_pending"], code) if u and u["totp_pending"] else None
            if step is None:
                self.limiter.fail(f"ip:{ip}")
                raise AuthError("Invalid code. Check the clock on your phone and try again.", 400)
            c.execute("UPDATE users SET totp_secret=totp_pending, totp_pending=NULL, totp_last=? WHERE id=?",
                      (step, user_id))

    def totp_disable(self, user_id: int, password: str) -> None:
        self._reauth(user_id, password)
        m = self._methods(user_id)
        if self.require_mfa and m["passkeys"] == 0:
            raise AuthError("This is your only second factor. Add a passkey first.", 409)
        with self._db() as c:
            c.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL, totp_last=0 WHERE id=?", (user_id,))

    # ---- password change
    def _reauth(self, user_id: int, password: str) -> None:
        with self._db() as c:
            row = c.execute("SELECT pw_hash, username FROM users WHERE id=?", (user_id,)).fetchone()
        self.limiter.check(f"user:{row['username'].lower()}")
        if not verify_password(password or "", row["pw_hash"]):
            self.limiter.fail(f"user:{row['username'].lower()}")
            raise AuthError("Current password is wrong.", 403)

    def change_password(self, user_id: int, current: str, new: str, keep_token: str | None = None) -> None:
        self._reauth(user_id, current)
        with self._db() as c:
            name = c.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()["username"]
        self._check_password(new, name)
        with self._db() as c:
            c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(new), user_id))
            c.execute("DELETE FROM sessions WHERE user_id=? AND token_hash != ?",
                      (user_id, _tok_hash(keep_token or "")))

    # ---- status for the UI
    def account(self, user_id: int) -> dict:
        with self._db() as c:
            pk = [{"id": r["id"], "name": r["name"], "created": r["created"], "last_used": r["last_used"]}
                  for r in c.execute("SELECT id, name, created, last_used FROM passkeys WHERE user_id=? ORDER BY created",
                                     (user_id,))]
            u = c.execute("SELECT totp_secret FROM users WHERE id=?", (user_id,)).fetchone()
        return {"totp": bool(u["totp_secret"]), "passkeys": pk}
