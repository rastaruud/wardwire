"""Step 15: encrypted backup to an S3-compatible bucket (R2), retention, hard size limit, verify and staged restore."""
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import sqlite3
import threading
import urllib.parse
import xml.sax.saxutils as sx

import pytest

from wardwire import backup


# ---- a small in-memory S3 that checks the signature with the same function the client uses
class FakeS3:
    def __init__(self, bucket="wardwire", key_id="AKID", secret="SECRET"):
        self.objs, self.bucket, self.key_id, self.secret, self.clock, self.calls = {}, bucket, key_id, secret, 0, []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _auth(self, body):
                u = urllib.parse.urlparse(self.path)
                q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
                a = self.headers.get("Authorization", "")
                date = self.headers.get("x-amz-date", "")
                if hashlib.sha256(body).hexdigest() != self.headers.get("x-amz-content-sha256"):
                    return False
                now = dt.datetime.strptime(date, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
                want = backup.sign(self.command, self.headers["Host"], urllib.parse.unquote(u.path), q, {}, self.headers["x-amz-content-sha256"],
                                   outer.key_id, outer.secret, "auto", "s3", now)["Authorization"]
                return a == want

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                if not self._auth(body):
                    self.send_response(403); self.send_header("Content-Length", "0"); self.end_headers(); return
                u = urllib.parse.urlparse(self.path)
                parts = urllib.parse.unquote(u.path).lstrip("/").split("/", 1)
                key = parts[1] if len(parts) > 1 else ""
                q = dict(urllib.parse.parse_qsl(u.query))
                outer.calls.append((self.command, key))
                out, code = b"", 200
                if self.command == "PUT":
                    outer.clock += 1
                    outer.objs[key] = (body, outer.clock)
                elif self.command == "DELETE":
                    outer.objs.pop(key, None); code = 204
                elif self.command == "GET" and key:
                    if key not in outer.objs:
                        code, out = 404, b"<Error><Message>NoSuchKey</Message></Error>"
                    else:
                        out = outer.objs[key][0]
                else:   # list-type=2 with paging of 2 to exercise the continuation token
                    keys = sorted(k for k in outer.objs if k.startswith(q.get("prefix", "")))
                    start = int(q.get("continuation-token", "0"))
                    page = keys[start:start + 2]
                    more = start + 2 < len(keys)
                    xml = "<ListBucketResult xmlns='http://s3.amazonaws.com/doc/2006-03-01/'>" + "".join(
                        f"<Contents><Key>{sx.escape(k)}</Key><Size>{len(outer.objs[k][0])}</Size><LastModified>2026-12-07T09:{outer.objs[k][1]:02d}:00.000Z</LastModified></Contents>" for k in page)
                    xml += f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>" + (f"<NextContinuationToken>{start + 2}</NextContinuationToken>" if more else "") + "</ListBucketResult>"
                    out = xml.encode()
                self.send_response(code); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

            do_GET = do_PUT = do_DELETE = _do

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def client(self):
        return backup.R2(self.url, self.bucket, self.key_id, self.secret)

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def s3():
    f = FakeS3()
    yield f
    f.close()


@pytest.fixture
def bk(env, monkeypatch):
    """A cfg with something to back up and the backup settings in the environment."""
    cfg = env.cfg
    cfg.ensure_dirs()
    con = sqlite3.connect(cfg.state_dir / "auth.db")
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)"); con.execute("INSERT INTO users (name) VALUES ('admin'), ('viewer')"); con.commit(); con.close()
    (cfg.state_dir / "connections.json").write_text(json.dumps({"TELEGRAM_CHAT_ID": "123"}))
    (cfg.state_dir / "audit.jsonl").write_text('{"event":"login"}\n')
    monkeypatch.setenv("BACKUP_PASSWORD", "correct horse battery")
    monkeypatch.setenv("BACKUP_KEEP", "3")
    monkeypatch.delenv("BACKUP_MAX_GB", raising=False)
    return cfg


# ---- signing: the same canonical request the AWS SDK (botocore) produces
def test_signature_matches_the_aws_sdk():
    now = dt.datetime(2026, 12, 7, 9, 30, 15, tzinfo=dt.timezone.utc)
    key, secret = "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"
    h = backup.sign("GET", "abc.r2.cloudflarestorage.com", "/wardwire", {"list-type": "2", "max-keys": "1000", "prefix": "wardwire-backup/"},
                    {}, hashlib.sha256(b"").hexdigest(), key, secret, "auto", "s3", now)
    assert "Signature=b3ea669de39ee17529b3d93b2b2aa859245ca57afedf0ac653fad254f4c80d9d" in h["Authorization"]
    h = backup.sign("PUT", "abc.r2.cloudflarestorage.com", "/wardwire/wardwire-backup/wardwire-20261207-093015.wwbk", {}, {},
                    hashlib.sha256(b"hello world").hexdigest(), key, secret, "auto", "s3", now)
    assert "Signature=888757608bd4a08f2a1afcc58ef161979897115641019c91e2c938289dd1f173" in h["Authorization"]
    assert "Credential=AKIDEXAMPLE/20261207/auto/s3/aws4_request" in h["Authorization"]


# ---- encryption
def test_encrypt_roundtrip_and_wrong_password():
    blob = backup.encrypt(b"secret data", "correct horse battery")
    assert b"secret data" not in blob and blob.startswith(backup.MAGIC)
    assert backup.decrypt(blob, "correct horse battery") == b"secret data"
    with pytest.raises(backup.BackupError, match="Wrong password"):
        backup.decrypt(blob, "another long password")
    with pytest.raises(backup.BackupError, match="not a wardwire backup"):
        backup.decrypt(b"garbage", "correct horse battery")
    tampered = bytearray(blob); tampered[-1] ^= 1
    with pytest.raises(backup.BackupError):
        backup.decrypt(bytes(tampered), "correct horse battery")
    with pytest.raises(backup.BackupError, match="12 characters"):
        backup.encrypt(b"x", "short")
    assert backup.encrypt(b"x" * 10, "correct horse battery") != backup.encrypt(b"x" * 10, "correct horse battery")   # fresh salt and nonce


def test_archive_contents_and_unsafe_names(bk):
    files = backup.read_archive(backup.make_archive(bk))
    assert set(files) == {"manifest.json", "state/auth.db", "state/connections.json", "state/audit.jsonl"}
    assert json.loads(files["manifest.json"])["files"] == ["state/auth.db", "state/connections.json", "state/audit.jsonl"]
    import io, tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        i = tarfile.TarInfo("../evil"); i.size = 1; t.addfile(i, io.BytesIO(b"x"))
    with pytest.raises(backup.BackupError, match="Unsafe"):
        backup.read_archive(buf.getvalue())


# ---- run, retention, limit
def test_backup_keeps_only_the_newest_and_records_status(bk, s3):
    c = s3.client()
    for _ in range(5):
        r = backup.run_backup(bk, "manual", client=c)
    keys = [o["key"] for o in c.list(backup.PREFIX)]
    assert len(keys) == 3 and keys[-1] == r["key"] and r["count"] == 3        # BACKUP_KEEP=3
    assert all(not o["key"].startswith(backup.PREFIX) or o["key"].endswith(".wwbk") for o in c.list())
    st = backup.last(bk)
    assert st["ok"] and st["last_ok"] and st["total_bytes"] == sum(o["size"] for o in c.list())
    assert b"admin" not in b"".join(v[0] for v in s3.objs.values())            # nothing readable in the bucket


def test_hard_size_limit_is_enforced(bk, s3, monkeypatch):
    big = os.urandom(3 * 1024 * 1024)
    (bk.state_dir / "audit.jsonl").write_bytes(big)                           # incompressible: each backup is about 3 MB
    monkeypatch.setenv("BACKUP_KEEP", "50")
    monkeypatch.setenv("BACKUP_MAX_GB", "0.01")                               # about 10.2 MB
    c = s3.client()
    for _ in range(5):
        backup.run_backup(bk, "manual", client=c)
    u = backup.usage(c)
    assert u["total_bytes"] <= int(0.01 * 1024 ** 3) and 1 <= len(u["backups"]) <= 3   # old ones were removed to make room
    # a foreign object that already fills the bucket: nothing is uploaded, nothing of ours is lost before the upload works
    s3.objs["other/huge.bin"] = (b"x" * (11 * 1024 * 1024), 99)
    before = [o["key"] for o in c.list(backup.PREFIX)]
    with pytest.raises(backup.BackupError, match="over the limit"):
        backup.run_backup(bk, "auto", client=c)
    assert backup.last(bk)["ok"] is False and "over the limit" in backup.last(bk)["error"]
    assert len([o["key"] for o in c.list(backup.PREFIX)]) >= 1 and set(o["key"] for o in c.list(backup.PREFIX)) <= set(before)


def test_limit_can_never_exceed_5_gb(monkeypatch):
    monkeypatch.setenv("BACKUP_MAX_GB", "50")
    assert backup.settings()["max_bytes"] == 5 * 1024 ** 3
    monkeypatch.setenv("BACKUP_KEEP", "999")
    assert backup.settings()["keep"] == 60
    monkeypatch.delenv("BACKUP_MAX_GB"); monkeypatch.delenv("BACKUP_KEEP")
    assert backup.settings()["max_bytes"] == 5 * 1024 ** 3 and backup.settings()["keep"] == 14


def test_no_password_no_backup(bk, s3, monkeypatch):
    monkeypatch.delenv("BACKUP_PASSWORD")
    with pytest.raises(backup.BackupError, match="password"):
        backup.run_backup(bk, "manual", client=s3.client())
    assert not s3.objs and backup.last(bk)["ok"] is False


def test_wrong_credentials_are_reported(bk, s3):
    bad = backup.R2(s3.url, "wardwire", "AKID", "WRONG")
    with pytest.raises(backup.BackupError, match="403"):
        backup.run_backup(bk, "manual", client=bad)
    assert not s3.objs


# ---- verify and restore
def test_verify_and_wrong_password(bk, s3, monkeypatch):
    c = s3.client()
    backup.run_backup(bk, "manual", client=c)
    v = backup.verify(bk, client=c)
    assert v["users"] == 2 and "state/auth.db" in v["files"] and v["key"].startswith(backup.PREFIX)
    monkeypatch.setenv("BACKUP_PASSWORD", "some other password!")
    with pytest.raises(backup.BackupError, match="Wrong password"):
        backup.verify(bk, client=c)
    with pytest.raises(backup.BackupError, match="Not a wardwire backup key"):
        backup.fetch_plain(bk, "../etc/passwd", client=c)


def test_staged_restore_is_applied_at_start_and_old_files_are_kept(bk, s3):
    c = s3.client()
    backup.run_backup(bk, "manual", client=c)
    _, files = backup.fetch_plain(bk, client=c)
    (bk.state_dir / "connections.json").write_text('{"TELEGRAM_CHAT_ID": "CHANGED"}')
    (bk.state_dir / "auth.db-wal").write_bytes(b"stale")
    (bk.state_dir / "alerts.json").write_text('{"x": 1}')                       # did not exist when the backup was made
    backup.stage_restore(bk, files)
    assert json.loads((bk.state_dir / "connections.json").read_text())["TELEGRAM_CHAT_ID"] == "CHANGED"      # nothing applied yet
    assert backup.apply_pending(bk) is True
    assert json.loads((bk.state_dir / "connections.json").read_text())["TELEGRAM_CHAT_ID"] == "123"
    assert sqlite3.connect(bk.state_dir / "auth.db").execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2
    old = next(p for p in bk.state_dir.iterdir() if p.name.startswith("pre-restore-"))
    assert json.loads((old / "connections.json").read_text())["TELEGRAM_CHAT_ID"] == "CHANGED" and (old / "auth.db-wal").exists()
    assert not (bk.state_dir / "auth.db-wal").exists() and not (bk.state_dir / backup.PENDING).exists()
    assert not (bk.state_dir / "alerts.json").exists() and (old / "alerts.json").exists()    # files that were not in the backup are moved aside, not kept
    assert backup.apply_pending(bk) is False                                   # nothing staged any more


# ---- automatic schedule and settings
def test_auto_due(bk, monkeypatch):
    env = {"BACKUP_AUTO": "true", "R2_ENDPOINT": "https://x", "R2_BUCKET": "b", "R2_ACCESS_KEY_ID": "k", "R2_SECRET_ACCESS_KEY": "s"}
    assert backup.auto_due(bk, env) is True                                    # never backed up
    backup._record(bk, ok=True, mode="auto")
    assert backup.auto_due(bk, env) is False                                   # done a moment ago
    p = bk.state_dir / "backup-last.json"
    d = json.loads(p.read_text()); d["last_ok"] -= 21 * 3600; p.write_text(json.dumps(d))
    assert backup.auto_due(bk, env) is True
    assert backup.auto_due(bk, {**env, "BACKUP_AUTO": "false"}) is False
    assert backup.auto_due(bk, {k: v for k, v in env.items() if k != "R2_BUCKET"}) is False


def test_failure_alert_once_a_day(bk, monkeypatch):
    from wardwire import notify
    sent = []
    for n in ("send_webhook", "send_ntfy", "send_telegram"):
        monkeypatch.setattr(notify, n, lambda *a, _n=n, **k: sent.append(_n) or True)
    backup._record(bk, ok=False, mode="auto", error="boom")
    backup.alert_failure(bk, "boom"); backup.alert_failure(bk, "boom")
    assert sent == ["send_webhook", "send_ntfy", "send_telegram"]              # second call within a day is silent


def test_connection_values_are_checked(env):
    from wardwire import connections
    connections.update(env.cfg, {"R2_ENDPOINT": "https://abc.r2.cloudflarestorage.com", "R2_BUCKET": "wardwire", "BACKUP_AUTO": "true", "BACKUP_KEEP": "14", "BACKUP_MAX_GB": "5",
                                 "BACKUP_PASSWORD": "correct horse battery", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "secret"})
    for k, v in (("BACKUP_PASSWORD", "short"), ("BACKUP_KEEP", "0"), ("BACKUP_KEEP", "61"), ("BACKUP_MAX_GB", "6"), ("BACKUP_MAX_GB", "0"),
                 ("BACKUP_MAX_GB", "abc"), ("BACKUP_AUTO", "maybe"), ("R2_BUCKET", "Bad Bucket!"), ("R2_ENDPOINT", "abc.r2.cloudflarestorage.com")):
        with pytest.raises(connections.ConnectionsError):
            connections.update(env.cfg, {k: v})
    d = connections.describe(env.cfg)
    assert d["R2_SECRET_ACCESS_KEY"] == {"set": True, "source": "dashboard"} and "value" not in d["BACKUP_PASSWORD"]


def test_secrets_are_not_logged():
    from wardwire import logbuf
    assert "R2_SECRET_ACCESS_KEY" in logbuf._SECRET_KEYS and "BACKUP_PASSWORD" in logbuf._SECRET_KEYS
