"""Optional: UniFi-Firewallgruppe per API mit ips-unifi.txt abgleichen.

WICHTIG: Gegen ein echtes UniFi-Gerät nicht von mir getestet. Die Endpunkte entsprechen dem, was
Community-Skripte für UniFi OS (UDM/UCG) nutzen. Standardmäßig läuft der Abgleich als Trockenlauf.

Einmalig in UniFi anlegen (nicht automatisch):
  1. Einstellungen > Profile > IP-Gruppen: IPv4-Gruppe z. B. "wardwire" (darf leer sein)
  2. Firewall-Regel, die Verkehr zu dieser Gruppe blockiert (z. B. LAN -> WAN, Ziel = Gruppe)
  3. Lokalen API-Benutzer mit minimalen Rechten anlegen

Umgebungsvariablen: UNIFI_URL, UNIFI_USER, UNIFI_PASS, UNIFI_SITE (default "default"),
UNIFI_GROUP (default "wardwire"), UNIFI_DRY_RUN (default "true"),
UNIFI_VERIFY_TLS ("true"|"false"|Pfad zu CA-Datei, default "true").
"""
from __future__ import annotations

import http.cookiejar
import json
import logging
import os
import ssl
import urllib.request
from pathlib import Path

from .config import Config

log = logging.getLogger("wardwire.unifi")


class UnifiError(Exception):
    pass


def _ssl_context(verify: str) -> ssl.SSLContext:
    if verify.lower() == "false":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if verify.lower() == "true":
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=verify)


class Client:
    def __init__(self, url: str, user: str, password: str, site: str, verify: str):
        self.url = url.rstrip("/")
        self.site = site
        self.csrf: str | None = None
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar), urllib.request.HTTPSHandler(context=_ssl_context(verify))
        )
        self._login(user, password)

    def _req(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        with self.opener.open(req, timeout=30) as r:
            tok = r.headers.get("X-CSRF-Token") or r.headers.get("X-Updated-CSRF-Token")
            if tok:
                self.csrf = tok
            raw = r.read()
            return json.loads(raw) if raw else {}

    def _login(self, user: str, password: str) -> None:
        try:
            self._req("POST", "/api/auth/login", {"username": user, "password": password, "remember": False})
        except Exception as e:
            raise UnifiError(f"Login fehlgeschlagen: {e}") from e

    def groups(self) -> list[dict]:
        return self._req("GET", f"/proxy/network/api/s/{self.site}/rest/firewallgroup").get("data", [])

    def update_group(self, group: dict) -> None:
        self._req("PUT", f"/proxy/network/api/s/{self.site}/rest/firewallgroup/{group['_id']}", group)


def read_list(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]


def sync(cfg: Config, dry_run: bool | None = None, client: Client | None = None) -> dict:
    env = os.environ
    url = env.get("UNIFI_URL")
    if not url and client is None:
        raise UnifiError("UNIFI_URL nicht gesetzt")
    dry = (env.get("UNIFI_DRY_RUN", "true").lower() != "false") if dry_run is None else dry_run
    group_name = env.get("UNIFI_GROUP", "wardwire")
    src = cfg.public_dir / "ips-unifi.txt"
    if not src.exists():
        raise UnifiError(f"{src} fehlt (erst einen Build laufen lassen)")
    wanted = read_list(src)
    if len(wanted) > cfg.unifi_max_entries:
        raise UnifiError(f"{len(wanted)} Einträge > unifi.max_entries ({cfg.unifi_max_entries})")

    if client is None:
        client = Client(url, env.get("UNIFI_USER", ""), env.get("UNIFI_PASS", ""),
                        env.get("UNIFI_SITE", "default"), env.get("UNIFI_VERIFY_TLS", "true"))
    group = next((g for g in client.groups() if g.get("name") == group_name), None)
    if group is None:
        raise UnifiError(f"Firewallgruppe '{group_name}' nicht gefunden (bitte in UniFi anlegen)")
    if group.get("group_type") != "address-group":
        raise UnifiError(f"Gruppe '{group_name}' ist vom Typ {group.get('group_type')}, erwartet address-group (IPv4)")
    current = set(group.get("group_members", []))
    new = set(wanted)
    result = {"group": group_name, "current": len(current), "new": len(new),
              "add": len(new - current), "remove": len(current - new), "dry_run": dry, "applied": False}
    # Schutz: nicht versehentlich fast alles löschen
    if current and len(new) < len(current) * 0.5 and len(current) >= 100:
        raise UnifiError(f"Abbruch: neue Liste ({len(new)}) ist weniger als halb so groß wie die aktuelle ({len(current)})")
    if new == current:
        log.info("UniFi: Gruppe '%s' ist bereits aktuell (%d Einträge)", group_name, len(current))
        return result
    if dry:
        log.info("UniFi (Trockenlauf): +%d / -%d in Gruppe '%s'", result["add"], result["remove"], group_name)
        return result
    group["group_members"] = sorted(new)
    client.update_group(group)
    result["applied"] = True
    log.info("UniFi: Gruppe '%s' aktualisiert (+%d / -%d)", group_name, result["add"], result["remove"])
    return result
