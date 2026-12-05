"""Optional: sync a UniFi firewall group with ips-unifi.txt via the API.

IMPORTANT: Not tested against real UniFi hardware. The endpoints match what community scripts
for UniFi OS (UDM/UCG) use. The sync runs as a dry run by default.

Create once in UniFi (not automatic):
  1. Settings > Profiles > IP Groups: an IPv4 group, e.g. "wardwire" (may be empty)
  2. A firewall rule that blocks traffic to this group (e.g. LAN -> WAN, destination = group)
  3. A local API user with minimal permissions

Environment variables: UNIFI_URL, UNIFI_USER, UNIFI_PASS, UNIFI_SITE (default "default"),
UNIFI_GROUP (default "wardwire"), UNIFI_DRY_RUN (default "true"),
UNIFI_VERIFY_TLS ("true"|"false"|path to a CA file, default "true").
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
            raise UnifiError(f"Login failed: {e}") from e

    def groups(self) -> list[dict]:
        return self._req("GET", f"/proxy/network/api/s/{self.site}/rest/firewallgroup").get("data", [])

    def update_group(self, group: dict) -> None:
        self._req("PUT", f"/proxy/network/api/s/{self.site}/rest/firewallgroup/{group['_id']}", group)


def read_list(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]


def _sync_group(cfg: Config, client, src_name: str, group_name: str, gtype: str, dry: bool) -> dict:
    src = cfg.public_dir / src_name
    if not src.exists():
        raise UnifiError(f"{src} is missing (run a build first)")
    wanted = read_list(src)
    if len(wanted) > cfg.unifi_max_entries:
        raise UnifiError(f"{len(wanted)} entries > unifi.max_entries ({cfg.unifi_max_entries})")
    group = next((g for g in client.groups() if g.get("name") == group_name), None)
    if group is None:
        raise UnifiError(f"Firewall group '{group_name}' not found (please create it in UniFi)")
    if group.get("group_type") != gtype:
        raise UnifiError(f"Group '{group_name}' has type {group.get('group_type')}, expected {gtype}")
    current = set(group.get("group_members", []))
    new = set(wanted)
    result = {"group": group_name, "current": len(current), "new": len(new),
              "add": len(new - current), "remove": len(current - new), "dry_run": dry, "applied": False}
    # guard: do not accidentally delete almost everything
    if current and len(new) < len(current) * 0.5 and len(current) >= 100:
        raise UnifiError(f"Aborted: new list ({len(new)}) is less than half the size of the current one ({len(current)})")
    if new == current:
        log.info("UniFi: group '%s' is already up to date (%d entries)", group_name, len(current))
        return result
    if dry:
        log.info("UniFi (dry run): +%d / -%d in group '%s'", result["add"], result["remove"], group_name)
        return result
    group["group_members"] = sorted(new)
    client.update_group(group)
    result["applied"] = True
    log.info("UniFi: group '%s' updated (+%d / -%d)", group_name, result["add"], result["remove"])
    return result


def sync(cfg: Config, dry_run: bool | None = None, client: Client | None = None) -> dict:
    """IPv4 group (UNIFI_GROUP); additionally IPv6 (UNIFI_GROUP6, type ipv6-address-group) when set."""
    env = os.environ
    url = env.get("UNIFI_URL")
    if not url and client is None:
        raise UnifiError("UNIFI_URL is not set")
    dry = (env.get("UNIFI_DRY_RUN", "true").lower() != "false") if dry_run is None else dry_run
    if client is None:
        client = Client(url, env.get("UNIFI_USER", ""), env.get("UNIFI_PASS", ""),
                        env.get("UNIFI_SITE", "default"), env.get("UNIFI_VERIFY_TLS", "true"))
    result = _sync_group(cfg, client, "ips-unifi.txt", env.get("UNIFI_GROUP", "wardwire"), "address-group", dry)
    g6 = env.get("UNIFI_GROUP6", "").strip()
    if g6:
        try:
            result["v6"] = _sync_group(cfg, client, "ips-unifi6.txt", g6, "ipv6-address-group", dry)
        except UnifiError as e:
            result["v6"] = {"error": str(e)}
            log.error("UniFi IPv6: %s", e)
    return result
