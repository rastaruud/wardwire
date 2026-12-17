"""Encrypted backup of wardwire's own data to an S3-compatible bucket (built for Cloudflare R2, free tier 10 GB).

What is saved: the login database (users, passkeys), the dashboard settings (connections, alerts, feeds, approvals) and the
audit log. NOT saved: lists, caches and geo databases (rebuilt automatically). The archive is encrypted with a password you
choose (AES-256-GCM, key from scrypt); without that password a backup cannot be opened, not even by you.

Limits you set: BACKUP_KEEP backups (default 14) and a hard size limit for the WHOLE bucket (BACKUP_MAX_GB, default 5,
never more than 5). The limit is enforced here before every upload: R2 itself has no hard spending cap.

Restore is deliberately a command line action (python -m wardwire restore ...): it stages the files and applies them at
the next start, after moving the current ones to state/pre-restore-<time>/.

Environment: R2_ENDPOINT (https://<account id>.r2.cloudflarestorage.com), R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
BACKUP_PASSWORD, BACKUP_AUTO (daily, default false), BACKUP_KEEP, BACKUP_MAX_GB.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import io
import json
import logging
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import Config

log = logging.getLogger("wardwire.backup")

MAGIC = b"WWBK1\n"
PREFIX = "wardwire-backup/"
HARD_MAX_GB = 5.0
ESSENTIAL = ("connections.json", "settings.json", "alerts.json", "approvals.json", "audit.jsonl")
PENDING = "restore-pending"


class BackupError(Exception):
    pass


# --------------------------------------------------------------------------- limits and settings
def settings(env=None) -> dict:
    env = os.environ if env is None else env
    try:
        keep = int(env.get("BACKUP_KEEP") or 14)
    except ValueError:
        keep = 14
    try:
        gb = float(env.get("BACKUP_MAX_GB") or HARD_MAX_GB)
    except ValueError:
        gb = HARD_MAX_GB
    return {"keep": max(1, min(keep, 60)), "max_bytes": int(max(0.01, min(gb, HARD_MAX_GB)) * 1024 ** 3),
            "auto": env.get("BACKUP_AUTO", "false").lower() == "true", "password": env.get("BACKUP_PASSWORD", "")}


def configured(env=None) -> bool:
    env = os.environ if env is None else env
    return all(env.get(k, "").strip() for k in ("R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"))


# --------------------------------------------------------------------------- S3 client (SigV4, stdlib only)
def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign(method: str, host: str, path: str, query: dict, headers: dict, payload_hash: str, key_id: str, secret: str,
         region: str = "auto", service: str = "s3", now: dt.datetime | None = None) -> dict:
    """AWS Signature V4 for one request; returns the headers to send (Authorization, x-amz-date, x-amz-content-sha256)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    amz = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz[:8]
    hdrs = {k.lower(): str(v).strip() for k, v in headers.items()}
    hdrs.update({"host": host, "x-amz-date": amz, "x-amz-content-sha256": payload_hash})
    signed = ";".join(sorted(hdrs))
    canon_q = "&".join(f"{urllib.parse.quote(str(k), safe='-_.~')}={urllib.parse.quote(str(v), safe='-_.~')}" for k, v in sorted(query.items()))
    canon = "\n".join([method, urllib.parse.quote(path, safe="/-_.~"), canon_q,
                       "".join(f"{k}:{hdrs[k]}\n" for k in sorted(hdrs)), signed, payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(canon.encode()).hexdigest()])
    k = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret).encode(), day), region), service), "aws4_request")
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    out = dict(headers)
    out.update({"x-amz-date": amz, "x-amz-content-sha256": payload_hash,
                "Authorization": f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={signed}, Signature={sig}"})
    return out


class R2:
    def __init__(self, endpoint: str, bucket: str, key_id: str, secret: str, region: str = "auto", timeout: int = 60):
        u = urllib.parse.urlparse(endpoint.strip().rstrip("/"))
        if u.scheme not in ("http", "https") or not u.netloc:
            raise BackupError("R2_ENDPOINT must look like https://<account id>.r2.cloudflarestorage.com")
        self.base, self.host = f"{u.scheme}://{u.netloc}", u.netloc
        self.bucket, self.key_id, self.secret, self.region, self.timeout = bucket.strip(), key_id.strip(), secret.strip(), region, timeout

    @classmethod
    def from_env(cls, env=None) -> "R2":
        env = os.environ if env is None else env
        if not configured(env):
            raise BackupError("Backup is not configured (endpoint, bucket, access key and secret key are required)")
        return cls(env["R2_ENDPOINT"], env["R2_BUCKET"], env["R2_ACCESS_KEY_ID"], env["R2_SECRET_ACCESS_KEY"])

    def _call(self, method: str, key: str = "", query: dict | None = None, body: bytes = b"") -> bytes:
        path = f"/{self.bucket}" + (f"/{key}" if key else "")
        query = query or {}
        headers = sign(method, self.host, path, query, {}, hashlib.sha256(body).hexdigest(), self.key_id, self.secret, self.region)
        url = self.base + urllib.parse.quote(path, safe="/-_.~") + ("?" + urllib.parse.urlencode(sorted(query.items()), quote_via=urllib.parse.quote) if query else "")
        req = urllib.request.Request(url, data=body if method in ("PUT", "POST") else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = ET.fromstring(e.read()).findtext("Message") or ""
            except Exception:                                   # noqa: BLE001 - the error body is optional
                pass
            raise BackupError(f"R2 answered {e.code}" + (f": {detail}" if detail else "")) from e
        except (urllib.error.URLError, OSError) as e:
            raise BackupError(f"R2 not reachable: {getattr(e, 'reason', e)}") from e

    def put(self, key: str, data: bytes) -> None:
        self._call("PUT", key, body=data)

    def get(self, key: str) -> bytes:
        return self._call("GET", key)

    def delete(self, key: str) -> None:
        self._call("DELETE", key)

    def list(self, prefix: str = "") -> list[dict]:
        """Every object of the bucket (or below a prefix): [{key, size, time}], oldest first."""
        out, token = [], None
        while True:
            q = {"list-type": "2", "max-keys": "1000"}
            if prefix:
                q["prefix"] = prefix
            if token:
                q["continuation-token"] = token
            root = ET.fromstring(self._call("GET", "", q))
            ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
            for c in root.findall(f"{ns}Contents"):
                out.append({"key": c.findtext(f"{ns}Key") or "", "size": int(c.findtext(f"{ns}Size") or 0), "time": c.findtext(f"{ns}LastModified") or ""})
            if (root.findtext(f"{ns}IsTruncated") or "").lower() == "true" and root.findtext(f"{ns}NextContinuationToken"):
                token = root.findtext(f"{ns}NextContinuationToken")
            else:
                return sorted(out, key=lambda o: (o["time"], o["key"]))


# --------------------------------------------------------------------------- archive and encryption
def make_archive(cfg: Config) -> bytes:
    """tar.gz in memory: manifest.json, state/auth.db (consistent copy), and the settings files that exist."""
    buf = io.BytesIO()
    names: list[str] = []
    with tarfile.open(fileobj=buf, mode="w:gz") as tar, tempfile.TemporaryDirectory() as tmp:
        db = cfg.state_dir / "auth.db"
        if db.exists():
            dst = Path(tmp) / "auth.db"
            src, out = sqlite3.connect(db, timeout=10), sqlite3.connect(dst)
            try:
                src.backup(out)                                  # safe while the server is running
            finally:
                out.close(); src.close()
            tar.add(dst, arcname="state/auth.db"); names.append("state/auth.db")
        for n in ESSENTIAL:
            p = cfg.state_dir / n
            if p.exists():
                tar.add(p, arcname=f"state/{n}"); names.append(f"state/{n}")
        from . import __version__
        man = json.dumps({"format": 1, "wardwire": __version__, "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "files": names}).encode()
        info = tarfile.TarInfo("manifest.json"); info.size = len(man); info.mtime = int(time.time())
        tar.addfile(info, io.BytesIO(man))
    return buf.getvalue()


def _key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, dklen=32, maxmem=96 * 1024 * 1024)


def encrypt(data: bytes, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if len(password) < 12:
        raise BackupError("The backup password needs at least 12 characters")
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, data, MAGIC)


def decrypt(blob: bytes, password: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28 + 16:
        raise BackupError("This is not a wardwire backup file")
    salt, nonce, ct = blob[len(MAGIC):len(MAGIC) + 16], blob[len(MAGIC) + 16:len(MAGIC) + 28], blob[len(MAGIC) + 28:]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, ct, MAGIC)
    except InvalidTag as e:
        raise BackupError("Wrong password, or the file is damaged") from e


def read_archive(raw: bytes) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
            for m in tar.getmembers():
                if not m.isfile() or m.name.startswith("/") or ".." in m.name.split("/"):
                    raise BackupError("Unsafe file name in the archive")
                out[m.name] = tar.extractfile(m).read()
    except tarfile.TarError as e:
        raise BackupError(f"The archive is damaged: {e}") from e
    if "manifest.json" not in out:
        raise BackupError("The archive has no manifest")
    return out


# --------------------------------------------------------------------------- status
def _status_path(cfg: Config) -> Path:
    return cfg.state_dir / "backup-last.json"


def last(cfg: Config) -> dict | None:
    try:
        return json.loads(_status_path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _record(cfg: Config, **kw) -> dict:
    prev = last(cfg) or {}
    out = {"time": int(time.time()), **kw}
    out["last_ok"] = out["time"] if kw.get("ok") else prev.get("last_ok")
    out["last_alert"] = prev.get("last_alert")
    try:
        cfg.ensure_dirs()
        _status_path(cfg).write_text(json.dumps(out), encoding="utf-8")
    except OSError as e:
        log.warning("could not save the backup status: %s", e)
    return out


# --------------------------------------------------------------------------- actions
def usage(client: R2) -> dict:
    objs = client.list()
    ours = [o for o in objs if o["key"].startswith(PREFIX)]
    return {"objects": len(objs), "total_bytes": sum(o["size"] for o in objs), "backups": ours}


def run_backup(cfg: Config, mode: str = "manual", client: R2 | None = None) -> dict:
    """Create, encrypt and upload one backup; keep the newest BACKUP_KEEP; never let the bucket pass the size limit."""
    st = settings()
    try:
        if not st["password"]:
            raise BackupError("Set a backup password first (the backup contains users, passkeys and secrets)")
        client = client or R2.from_env()
        blob = encrypt(make_archive(cfg), st["password"])
        u = usage(client)
        ours, total = u["backups"], u["total_bytes"]
        # make room by deleting the oldest backups, but never the newest one before the new upload has worked
        while total + len(blob) > st["max_bytes"] and len(ours) > 1:
            old = ours.pop(0)
            client.delete(old["key"]); total -= old["size"]
            log.info("Backup: deleted %s to stay under the size limit", old["key"])
        if total + len(blob) > st["max_bytes"]:
            raise BackupError(f"Not uploaded: the bucket would reach {(total + len(blob)) / 1024 ** 2:.1f} MB, over the limit of {st['max_bytes'] / 1024 ** 3:.2f} GB")
        key = PREFIX + dt.datetime.now(dt.timezone.utc).strftime("wardwire-%Y%m%d-%H%M%S-%f.wwbk")
        client.put(key, blob)
        ours.append({"key": key, "size": len(blob), "time": ""}); total += len(blob)
        while len(ours) > st["keep"]:
            old = ours.pop(0)
            client.delete(old["key"]); total -= old["size"]
        res = _record(cfg, ok=True, mode=mode, key=key, size=len(blob), count=len(ours), total_bytes=total, error=None)
        log.info("Backup: %s uploaded (%d KB), %d kept, bucket %.1f MB", key, len(blob) // 1024, len(ours), total / 1024 ** 2)
        return res
    except Exception as e:
        _record(cfg, ok=False, mode=mode, error=str(e)[:300])
        raise


def fetch_plain(cfg: Config, key: str | None = None, client: R2 | None = None) -> tuple[str, dict[str, bytes]]:
    """Download (newest, or `key`), decrypt and unpack. Returns (key, files). Nothing is applied."""
    st = settings()
    if not st["password"]:
        raise BackupError("No backup password is set")
    client = client or R2.from_env()
    if not key:
        ours = usage(client)["backups"]
        if not ours:
            raise BackupError("There is no backup in the bucket yet")
        key = ours[-1]["key"]
    if not key.startswith(PREFIX) or ".." in key:
        raise BackupError("Not a wardwire backup key")
    return key, read_archive(decrypt(client.get(key), st["password"]))


def verify(cfg: Config, key: str | None = None, client: R2 | None = None) -> dict:
    """Prove the newest backup can be opened: download, decrypt, unpack, check the login database. Applies nothing."""
    key, files = fetch_plain(cfg, key, client)
    info = json.loads(files["manifest.json"])
    if "state/auth.db" in files:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "auth.db"
            p.write_bytes(files["state/auth.db"])
            con = sqlite3.connect(p)
            try:
                if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupError("The login database in the backup is damaged")
                users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            except sqlite3.DatabaseError as e:
                raise BackupError(f"The login database in the backup is damaged: {e}") from e
            finally:
                con.close()
    else:
        users = None
    return {"key": key, "created": info.get("created"), "wardwire": info.get("wardwire"), "files": info.get("files", []), "users": users}


def stage_restore(cfg: Config, files: dict[str, bytes]) -> Path:
    """Put the files into state/restore-pending/; apply_pending() moves them into place at the next start."""
    d = cfg.state_dir / PENDING
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for name, data in files.items():
        if name.startswith("state/"):
            (d / name[len("state/"):]).write_bytes(data)
    (d / "manifest.json").write_bytes(files["manifest.json"])
    return d


def apply_pending(cfg: Config) -> bool:
    """At startup, before anything opens the databases: swap in a staged restore. The old files are kept."""
    d = cfg.state_dir / PENDING
    if not (d / "manifest.json").exists():
        return False
    old = cfg.state_dir / ("pre-restore-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S"))
    old.mkdir(parents=True)
    staged = {p.name for p in d.iterdir()}
    for p in list(d.iterdir()):
        if p.name == "manifest.json":
            continue
        cur = cfg.state_dir / p.name
        if cur.exists():
            shutil.move(str(cur), str(old / p.name))
        for ext in ("-wal", "-shm"):                              # leftovers of the old database would corrupt the restored one
            w = cfg.state_dir / (p.name + ext)
            if w.exists():
                shutil.move(str(w), str(old / (p.name + ext)))
        shutil.move(str(p), str(cfg.state_dir / p.name))
    for name in ("auth.db",) + ESSENTIAL:                            # not in the backup = did not exist then: move the current one aside too
        cur = cfg.state_dir / name
        if name not in staged and cur.exists():
            shutil.move(str(cur), str(old / name))
    shutil.rmtree(d, ignore_errors=True)
    log.warning("Backup restored from the staged files; the previous files are in %s", old)
    return True


def auto_due(cfg: Config, env=None) -> bool:
    """Daily automatic backup: on, configured, and the last successful one is older than 20 hours."""
    env = os.environ if env is None else env
    if env.get("BACKUP_AUTO", "false").lower() != "true" or not configured(env):
        return False
    ok = (last(cfg) or {}).get("last_ok")
    return not ok or time.time() - ok > 20 * 3600


def alert_failure(cfg: Config, message: str) -> None:
    """Tell the notification channels (not e-mail) about a failed automatic backup, at most once a day."""
    from . import notify
    st = last(cfg) or {}
    if time.time() - (st.get("last_alert") or 0) < 20 * 3600:
        return
    for fn in (notify.send_webhook, notify.send_ntfy, notify.send_telegram):
        try:
            fn("wardwire: backup failed", message)
        except Exception as e:                                   # noqa: BLE001 - an alert must never crash the loop
            log.warning("backup alert failed: %s", e)
    st["last_alert"] = int(time.time())
    try:
        _status_path(cfg).write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass
