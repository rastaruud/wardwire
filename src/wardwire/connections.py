"""Connections edited in the dashboard (Pi-hole, mail, UniFi, tokens). They override the environment variables.

Stored in <data>/state/connections.json (mode 0600, not encrypted: a key on the same volume would add nothing).
Secrets are never sent back to the browser.
"""
from __future__ import annotations

import json
import os
import re
import threading

from .config import Config

SECRETS = {"SYNC_TOKEN", "SYNC_FROM_TOKEN", "PIHOLE_1_PASSWORD", "PIHOLE_2_PASSWORD", "UNIFI_PASS", "UNIFI_API_KEY", "LIST_TOKEN", "METRICS_TOKEN", "WEBHOOK_URL", "UPTIME_KUMA_URL", "NTFY_URL", "NTFY_TOKEN", "TELEGRAM_BOT_TOKEN", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "BACKUP_PASSWORD"}
URLS = {"SYNC_FROM", "PIHOLE_1_URL", "PIHOLE_2_URL", "PIHOLE_VIP_URL", "UNIFI_URL", "UNIFI_URL_FALLBACK", "WEBHOOK_URL", "UPTIME_KUMA_URL", "NTFY_URL", "R2_ENDPOINT", "LIST_BASE_URL"}
PLAIN = {"TELEGRAM_CHAT_ID", "PIHOLE_1_DESC", "PIHOLE_2_DESC", "PIHOLE_1_NAME", "PIHOLE_2_NAME", "SMTP_HOST", "SMTP_PORT", "MAIL_FROM", "MAIL_TO", "UNIFI_USER", "UNIFI_SITE",
         "UNIFI_GROUP", "UNIFI_GROUP6", "UNIFI_GROUP_DOH", "UNIFI_DRY_RUN", "UNIFI_AUTO", "UNIFI_VERIFY_TLS", "UNIFI_VERIFY_TLS_FALLBACK",
         "R2_BUCKET", "BACKUP_AUTO", "BACKUP_KEEP", "BACKUP_MAX_GB"}
KEYS = SECRETS | URLS | PLAIN
NAME_RE = re.compile(r"^[A-Za-z0-9 ._-]{1,30}$")
_lock = threading.Lock()
_env_before: dict = {}


class ConnectionsError(ValueError):
    pass


def _path(cfg: Config):
    return cfg.state_dir / "connections.json"


def load(cfg: Config) -> dict:
    p = _path(cfg)
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            return {k: str(v) for k, v in raw.items() if k in KEYS}
        except (ValueError, OSError):
            pass
    return {}


def _save(cfg: Config, data: dict) -> None:
    cfg.ensure_dirs()
    p = _path(cfg)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def _check(key: str, val: str) -> str:
    val = val.strip()
    if not val:
        return ""
    if key in URLS:
        if not re.match(r"^https?://[^\s/]+", val) or len(val) > 2000:
            raise ConnectionsError(f"{key}: must start with http:// or https://")
    elif key == "SMTP_PORT":
        if not val.isdigit() or not 1 <= int(val) <= 65535:
            raise ConnectionsError("SMTP_PORT: 1-65535")
    elif key in ("MAIL_FROM", "MAIL_TO"):
        for a in val.split(","):
            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", a.strip()):
                raise ConnectionsError(f"{key}: not an e-mail address: {a.strip()}")
    elif key in ("PIHOLE_1_NAME", "PIHOLE_2_NAME") and not NAME_RE.match(val):
        raise ConnectionsError(f"{key}: 1-30 chars (letters, digits, space . _ -)")
    elif key in ("PIHOLE_1_DESC", "PIHOLE_2_DESC") and not re.match(r"^[^\x00-\x1f<>]{1,40}$", val):
        raise ConnectionsError(f"{key}: 1-40 characters, no < or >")
    elif key == "BACKUP_PASSWORD" and len(val) < 12:
        raise ConnectionsError("BACKUP_PASSWORD: at least 12 characters")
    elif key == "BACKUP_KEEP" and not (val.isdigit() and 1 <= int(val) <= 60):
        raise ConnectionsError("BACKUP_KEEP: a number from 1 to 60")
    elif key == "BACKUP_MAX_GB":
        try:
            ok = 0 < float(val) <= 5
        except ValueError:
            ok = False
        if not ok:
            raise ConnectionsError("BACKUP_MAX_GB: a number above 0 and at most 5")
    elif key == "R2_BUCKET" and not re.match(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", val):
        raise ConnectionsError("R2_BUCKET: 3-63 characters, lower case letters, digits, - and .")
    elif key in ("UNIFI_DRY_RUN", "UNIFI_AUTO", "BACKUP_AUTO") and val.lower() not in ("true", "false"):
        raise ConnectionsError(f"{key}: true or false")
    elif key in ("UNIFI_VERIFY_TLS", "UNIFI_VERIFY_TLS_FALLBACK") and val.lower() not in ("true", "false") and not val.startswith("/"):
        raise ConnectionsError(f"{key}: true, false or the path to a CA file")
    elif len(val) > 500:
        raise ConnectionsError(f"{key}: too long")
    return val


def apply(cfg: Config) -> None:
    """Put the stored values into the environment (and the mail settings of cfg)."""
    with _lock:
        for k in KEYS:                                   # remember the original (Portainer) value once
            _env_before.setdefault(k, os.environ.get(k))
        stored = load(cfg)
        for k in KEYS:
            if k in stored and stored[k] != "":
                os.environ[k] = stored[k]
            elif _env_before[k] is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = _env_before[k]
        env = os.environ
        cfg.smtp_host = (env.get("SMTP_HOST") or None)
        if (cfg.smtp_host or "").lower() in ("-", "off"):
            cfg.smtp_host = None
        try:
            cfg.smtp_port = int(env.get("SMTP_PORT") or 25)
        except ValueError:
            cfg.smtp_port = 25
        cfg.mail_from = env.get("MAIL_FROM") or cfg.mail_from
        if env.get("MAIL_TO"):
            cfg.mail_to = [a.strip() for a in env["MAIL_TO"].split(",") if a.strip()]


def update(cfg: Config, values: dict) -> None:
    """values: key -> new value. For secrets, "" keeps the stored one and "__clear__" removes it."""
    with _lock:
        data = load(cfg)
        for k, v in values.items():
            if k not in KEYS:
                raise ConnectionsError(f"Unknown setting {k}")
            v = str(v)
            if k in SECRETS:
                if v == "":
                    continue
                if v == "__clear__":
                    data.pop(k, None)
                    continue
            data[k] = _check(k, v) if v != "" else ""
            if data[k] == "":
                data.pop(k, None) if k not in SECRETS else None
        _save(cfg, data)
    apply(cfg)


def describe(cfg: Config) -> dict:
    """Current effective values; secrets only as set/unset."""
    stored = load(cfg)
    out = {}
    for k in sorted(KEYS):
        val = os.environ.get(k, "")
        out[k] = {"set": bool(val)} if k in SECRETS else {"value": val}
        out[k]["source"] = "dashboard" if stored.get(k) else ("environment" if val else "unset")
    return out
