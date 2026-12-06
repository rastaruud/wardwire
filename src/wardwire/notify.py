"""E-mail notification (SMTP without login, optional). Only sends when the problem list changes."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import os
import smtplib
import urllib.parse
import urllib.request
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .config import Config

log = logging.getLogger("wardwire.notify")


def send_mail(cfg: Config, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = cfg.mail_from
    msg["To"] = ", ".join(cfg.mail_to)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(cfg.mail_from or "wardwire@localhost").rpartition("@")[2] or None)
    msg.set_content(body)
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=20) as s:
        s.send_message(msg)  # deliberately no STARTTLS/login: internal relay


def send_webhook(title: str, message: str, problems: list[str] | None = None) -> bool:
    """POST JSON to WEBHOOK_URL (if set). Returns True when delivered or nothing configured."""
    url = os.environ.get("WEBHOOK_URL", "").strip()
    if not url:
        return True
    body = json.dumps({"source": "wardwire", "title": title, "message": message, "problems": problems or []}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Title": title.encode("ascii", "replace").decode()})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Webhook failed: %s", e)
        return False


def send_ntfy(title: str, message: str, urgent: bool = False) -> bool:
    """POST to NTFY_URL (the full topic URL, e.g. https://ntfy.sh/my-topic or your own server). NTFY_TOKEN is optional."""
    url = os.environ.get("NTFY_URL", "").strip()
    if not url:
        return True
    headers = {"Title": title.encode("ascii", "replace").decode(), "Tags": "warning" if urgent else "white_check_mark",
               "Priority": "high" if urgent else "default"}
    tok = os.environ.get("NTFY_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, data=message.encode("utf-8"), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("ntfy failed: %s", e)
        return False


def send_telegram(title: str, message: str) -> bool:
    """Telegram bot message (TELEGRAM_BOT_TOKEN from @BotFather, TELEGRAM_CHAT_ID of your chat)."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return True
    body = json.dumps({"chat_id": chat, "text": f"{title}\n\n{message}"[:4000], "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Telegram failed: %s", str(e).replace(token, "***"))
        return False


def dispatch(cfg: Config, a: dict, subject: str, body: str, problems: list[str]) -> None:
    """Send one message to every channel that is switched on and set up. Mail errors are raised so the caller retries."""
    if a.get("webhook", True):
        send_webhook(subject, body, problems)
    if a.get("ntfy", True):
        send_ntfy(subject, body, urgent=bool(problems))
    if a.get("telegram", True):
        send_telegram(subject, body)
    if a.get("mail", True) and cfg.smtp_host and cfg.mail_from and cfg.mail_to:
        send_mail(cfg, subject, body)


def heartbeat(ok: bool, msg: str = "") -> None:
    """Uptime Kuma push monitor: GET <url>?status=up|down&msg=..."""
    url = os.environ.get("UPTIME_KUMA_URL", "").strip()
    if not url:
        return
    sep = "&" if "?" in url else "?"
    full = f"{url}{sep}status={'up' if ok else 'down'}&msg={urllib.parse.quote(msg[:200] or 'OK')}"
    try:
        with urllib.request.urlopen(full, timeout=10):
            pass
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Uptime Kuma heartbeat failed: %s", e)


def send_webhook(title: str, message: str, problems: list[str] | None = None) -> bool:
    """POST {"title","message","problems"} as JSON to WEBHOOK_URL (works with n8n, Home Assistant, Gotify proxies ...)."""
    url = os.environ.get("WEBHOOK_URL", "").strip()
    if not url:
        return False
    body = json.dumps({"title": title, "message": message, "problems": problems or [], "source": "wardwire"}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Title": title.encode("ascii", "replace").decode()})
    try:
        urllib.request.urlopen(req, timeout=10).read(1000)
        return True
    except Exception as e:
        log.warning("Webhook failed: %s", e)
        return False


def kuma_heartbeat(ok: bool, msg: str = "") -> bool:
    """Uptime Kuma 'push' monitor: GET <url>?status=up|down&msg=..."""
    url = os.environ.get("UPTIME_KUMA_URL", "").strip()
    if not url:
        return False
    sep = "&" if "?" in url else "?"
    full = f"{url}{sep}status={'up' if ok else 'down'}&msg={urllib.parse.quote(msg[:200] or ('OK' if ok else 'problems'))}"
    try:
        urllib.request.urlopen(full, timeout=10).read(1000)
        return True
    except Exception as e:
        log.warning("Uptime Kuma push failed: %s", e)
        return False


def notify_if_changed(cfg: Config, problems: list[str]) -> None:
    marker = cfg.state_dir / "last_notified.json"
    import re
    from . import alerts
    digest = hashlib.sha256(re.sub(r"\d+", "#", "\n".join(sorted(problems))).encode()).hexdigest()   # numbers change all the time
    prev = None
    if marker.exists():
        try:
            prev = json.loads(marker.read_text()).get("digest")
        except (ValueError, OSError):
            prev = None
    heartbeat(not problems, f"{len(problems)} problems" if problems else "OK")
    a = alerts.load(cfg)
    if digest == prev or alerts.muted(a):
        return
    if not a["feeds"] or (problems == [] and not a["recovery"]):
        marker.write_text(json.dumps({"digest": digest}))
        return
    if problems:
        subject = "wardwire: problems"
        body = "The last build found the following problems:\n\n" + "\n".join(f"- {p}" for p in problems[:30])
    else:
        subject = "wardwire: all clear"
        body = "All feeds and lists are healthy again."
    try:
        dispatch(cfg, a, subject, body, problems)
        marker.write_text(json.dumps({"digest": digest}))
    except Exception as e:  # try again on the next build
        log.warning("Sending mail failed: %s", e)
