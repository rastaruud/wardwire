"""Benachrichtigung per E-Mail (SMTP ohne Login, optional). Meldet nur, wenn sich die Problemliste ändert."""
from __future__ import annotations

import hashlib
import json
import logging
import smtplib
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
        s.send_message(msg)  # bewusst ohne STARTTLS/Login: internes Relay


def notify_if_changed(cfg: Config, problems: list[str]) -> None:
    marker = cfg.state_dir / "last_notified.json"
    digest = hashlib.sha256("\n".join(sorted(problems)).encode()).hexdigest()
    prev = None
    if marker.exists():
        try:
            prev = json.loads(marker.read_text()).get("digest")
        except (ValueError, OSError):
            prev = None
    if digest == prev:
        return
    if not (cfg.smtp_host and cfg.mail_from and cfg.mail_to):
        marker.write_text(json.dumps({"digest": digest}))
        return
    if problems:
        subject = "wardwire: Probleme"
        body = "Folgende Probleme wurden beim letzten Build gefunden:\n\n" + "\n".join(f"- {p}" for p in problems[:30])
    else:
        subject = "wardwire: wieder in Ordnung"
        body = "Alle Feeds und Listen sind wieder ok."
    try:
        send_mail(cfg, subject, body)
        marker.write_text(json.dumps({"digest": digest}))
    except Exception as e:  # beim nächsten Build erneut versuchen
        log.warning("Mailversand fehlgeschlagen: %s", e)
