"""Optional: sync a UniFi firewall group with ips-unifi.txt via the API.

IMPORTANT: Not tested against real UniFi hardware. The endpoints match what community scripts
for UniFi OS (UDM/UCG) use. The sync runs as a dry run by default.

Create once in UniFi (not automatic):
  1. Settings > Profiles > IP Groups: an IPv4 group, e.g. "wardwire" (may be empty)
  2. A firewall rule that blocks traffic to this group (e.g. LAN -> WAN, destination = group)
  3. A local API user with minimal permissions

Environment variables: UNIFI_URL, UNIFI_API_KEY (or UNIFI_USER + UNIFI_PASS), UNIFI_SITE (default "default"),
UNIFI_URL_FALLBACK (second address, tried when the first is unreachable), UNIFI_GROUP (default "wardwire", "-" = off), UNIFI_GROUP_DOH, UNIFI_AUTO (default "false"), UNIFI_DRY_RUN (default "true"),
UNIFI_VERIFY_TLS ("true"|"false"|path to a CA file, default "true").
"""
from __future__ import annotations

import http.cookiejar
import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.error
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
    """Talks to the UDM. `fallback_url` is a second address that is tried when the first one cannot be reached
    (connection refused, timeout, DNS failure). An answer from the server, even an error such as 401, never triggers it.
    Each address has its own certificate setting (`verify`, `fallback_verify`; empty = same as the first)."""

    def __init__(self, url: str, user: str, password: str, site: str, verify: str, api_key: str = "",
                 fallback_url: str = "", fallback_verify: str | None = None):
        self.primary = url.rstrip("/")
        self.fallback_url = (fallback_url or "").strip().rstrip("/")
        self._fallback_verify = fallback_verify or verify
        self.url = self.primary                     # the address in use; the primary one is tried first when a client is created
        self.using_fallback = False
        self.site = site
        self.api_key = api_key
        self._user, self._password = user, password
        self.csrf: str | None = None
        self._logged_in: str | None = None
        self._openers = {}
        for base, v in ((self.primary, verify), (self.fallback_url, self._fallback_verify)):
            if base and base not in self._openers:
                self._openers[base] = urllib.request.build_opener(
                    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), urllib.request.HTTPSHandler(context=_ssl_context(v)))
        if not api_key:
            self._login(self.primary)

    def _do(self, base: str, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["X-API-KEY"] = self.api_key
        if self.csrf and self._logged_in == base:
            headers["X-CSRF-Token"] = self.csrf
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        with self._openers[base].open(req, timeout=30) as r:
            tok = r.headers.get("X-CSRF-Token") or r.headers.get("X-Updated-CSRF-Token")
            if tok:
                self.csrf = tok
            raw = r.read()
            return json.loads(raw) if raw else {}

    def _login(self, base: str) -> None:
        try:
            self._do(base, "POST", "/api/auth/login", {"username": self._user, "password": self._password, "remember": False})
            self._logged_in = base
        except urllib.error.HTTPError as e:
            raise UnifiError(f"Login failed: {e}") from e
        except Exception as e:
            if base == self.primary and self.fallback_url:
                return                                    # primary unreachable: the first request will log in on the fallback
            raise UnifiError(f"Login failed: {e}") from e

    def _req(self, method: str, path: str, body: dict | None = None):
        bases = [self.url] + [u for u in (self.primary, self.fallback_url) if u and u != self.url]
        last: Exception | None = None
        for base in bases:
            try:
                if not self.api_key and self._logged_in != base:
                    self.csrf = None
                    self._login(base)
                res = self._do(base, method, path, body)
            except urllib.error.HTTPError:
                raise                                       # the server answered: a second address would say the same
            except (urllib.error.URLError, OSError) as e:
                last = e
                continue
            except UnifiError as e:
                last = e
                continue
            if base != self.url:
                log.warning("UniFi: %s is not reachable, using the fallback %s", self.url, base)
            self.url = base
            self.using_fallback = bool(self.fallback_url) and base == self.fallback_url
            return res
        raise last if last else UnifiError("no UniFi address")

    def groups(self) -> list[dict]:
        return self._req("GET", f"/proxy/network/api/s/{self.site}/rest/firewallgroup").get("data", [])

    def create_group(self, name: str, gtype: str, members: list[str]) -> None:
        self._req("POST", f"/proxy/network/api/s/{self.site}/rest/firewallgroup", {"name": name, "group_type": gtype, "group_members": members})

    def update_group(self, group: dict) -> None:
        self._req("PUT", f"/proxy/network/api/s/{self.site}/rest/firewallgroup/{group['_id']}", group)


def read_list(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]


def _sync_group(cfg: Config, client, src_name: str, group_name: str, gtype: str, dry: bool, wanted: list[str] | None = None,
                guard: bool = True, groups: list[dict] | None = None) -> dict:
    if wanted is None:
        src = cfg.public_dir / src_name
        if not src.exists():
            raise UnifiError(f"{src} is missing (run a build first)")
        wanted = read_list(src)
        if len(wanted) > cfg.unifi_max_entries:
            raise UnifiError(f"{len(wanted)} entries > unifi.max_entries ({cfg.unifi_max_entries})")
    group = next((g for g in (groups if groups is not None else client.groups()) if g.get("name") == group_name), None)
    new = set(wanted)
    if group is None:
        result = {"group": group_name, "current": 0, "new": len(new), "add": len(new), "remove": 0, "dry_run": dry, "applied": False, "created": True}
        if dry:
            log.info("UniFi (dry run): group '%s' would be created with %d entries", group_name, len(new))
            return result
        client.create_group(group_name, gtype, sorted(new))
        result["applied"] = True
        log.info("UniFi: group '%s' created (%d entries)", group_name, len(new))
        return result
    if group.get("group_type") != gtype:
        raise UnifiError(f"Group '{group_name}' has type {group.get('group_type')}, expected {gtype}")
    current = set(group.get("group_members", []))
    result = {"group": group_name, "current": len(current), "new": len(new),
              "add": len(new - current), "remove": len(current - new), "dry_run": dry, "applied": False}
    # guard: do not accidentally delete almost everything
    if guard and current and len(new) < len(current) * 0.5 and len(current) >= 100:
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


def group_names(base: str, n: int) -> list[str]:
    return [base] + [f"{base}-{i}" for i in range(2, n + 1)]


def _sync_split(cfg: Config, client, src_name: str, base: str, gtype: str, dry: bool) -> dict:
    """Split the list into groups of at most unifi_group_size entries: base, base-2, base-3 ... (gateways get slow with huge groups)."""
    src = cfg.public_dir / src_name
    if not src.exists():
        raise UnifiError(f"{src} is missing (run a build first)")
    wanted = read_list(src)
    if len(wanted) > cfg.unifi_max_entries:
        raise UnifiError(f"{len(wanted)} entries > unifi.max_entries ({cfg.unifi_max_entries})")
    size = max(100, cfg.unifi_group_size)
    parts = [wanted[i:i + size] for i in range(0, len(wanted), size)] or [[]]
    existing = client.groups()
    names = group_names(base, len(parts))
    results = [_sync_group(cfg, client, src_name, nm, gtype, dry, wanted=part, groups=existing) for nm, part in zip(names, parts)]
    # groups from an earlier, larger run: empty them so nothing stale keeps blocking
    k = len(parts) + 1
    while any(g.get("name") == f"{base}-{k}" for g in existing):
        results.append(_sync_group(cfg, client, src_name, f"{base}-{k}", gtype, dry, wanted=[], guard=False, groups=existing))
        k += 1
    out = dict(results[0])
    for key in ("current", "new", "add", "remove"):
        out[key] = sum(r[key] for r in results)
    out["applied"] = any(r["applied"] for r in results)
    out["groups"] = results
    out["entries"] = len(wanted)
    out["group"] = base if len(results) == 1 else f"{base} (+{len(results) - 1} more)"
    return out


def make_client(env=None) -> Client:
    env = os.environ if env is None else env
    if not env.get("UNIFI_URL"):
        raise UnifiError("UNIFI_URL is not set")
    return Client(env["UNIFI_URL"], env.get("UNIFI_USER", ""), env.get("UNIFI_PASS", ""),
                  env.get("UNIFI_SITE", "default"), env.get("UNIFI_VERIFY_TLS", "true"), env.get("UNIFI_API_KEY", ""),
                  env.get("UNIFI_URL_FALLBACK", "").strip(), env.get("UNIFI_VERIFY_TLS_FALLBACK", "").strip() or None)


def main_group(env=None) -> str:
    """Name of the security-IP group; "-" or "off" switches that group off (only the DoH group is kept then)."""
    env = os.environ if env is None else env
    g = env.get("UNIFI_GROUP", "wardwire").strip()
    return "" if g.lower() in ("", "-", "off") else g


def auto_enabled(env=None) -> bool:
    """The build loop only syncs by itself when UNIFI_URL is set and UNIFI_AUTO=true (default: buttons only)."""
    env = os.environ if env is None else env
    return bool(env.get("UNIFI_URL")) and env.get("UNIFI_AUTO", "false").lower() == "true"


def sync(cfg: Config, dry_run: bool | None = None, client: Client | None = None) -> dict:
    """Security-IP group (UNIFI_GROUP, optional), DoH group (UNIFI_GROUP_DOH) and IPv6 group (UNIFI_GROUP6).
    wardwire only ever touches the groups named here (and their numbered continuations)."""
    env = os.environ
    if client is None:
        client = make_client(env)
    dry = (env.get("UNIFI_DRY_RUN", "true").lower() != "false") if dry_run is None else dry_run
    result: dict = {}
    mg = main_group(env)
    if mg:
        result = _sync_split(cfg, client, "ips-unifi.txt", mg, "address-group", dry)
    gd = env.get("UNIFI_GROUP_DOH", "").strip()
    if gd:
        try:
            result["doh"] = _sync_split(cfg, client, "ips-doh.txt", gd, "address-group", dry)
        except UnifiError as e:
            result["doh"] = {"error": str(e)}
            log.error("UniFi DoH group: %s", e)
    g6 = env.get("UNIFI_GROUP6", "").strip()
    if g6:
        try:
            result["v6"] = _sync_split(cfg, client, "ips-unifi6.txt", g6, "ipv6-address-group", dry)
        except UnifiError as e:
            result["v6"] = {"error": str(e)}
            log.error("UniFi IPv6: %s", e)
    if not result:
        raise UnifiError("No group configured: set UNIFI_GROUP_DOH (and/or UNIFI_GROUP)")
    if getattr(client, "using_fallback", False):
        result["via_fallback"] = True
    return result


def _flat(result: dict) -> list[dict]:
    """One row per configured list: name, entries, add, remove, applied, error."""
    rows = []
    for key, label in (("main", None), ("doh", "doh"), ("v6", "v6")):
        r = result if key == "main" else result.get(label)
        if not r or (key == "main" and "group" not in r):
            continue
        if "error" in r and "group" not in r:
            rows.append({"group": label, "error": r["error"]})
            continue
        rows.append({"group": r.get("group"), "entries": r.get("entries", r.get("new")), "current": r.get("current"),
                     "add": r.get("add"), "remove": r.get("remove"), "applied": r.get("applied"), "created": r.get("created", False)})
    return rows


def record(cfg: Config, mode: str, result: dict | None, error: str | None = None) -> dict:
    """Remember the last run (state/unifi-last.json) for the dashboard. mode: preview | sync | auto."""
    out = {"time": int(time.time()), "mode": mode, "ok": error is None, "error": error,
           "dry_run": bool(result and any(r.get("dry_run") for r in [result] + [result.get(k) or {} for k in ("doh", "v6")])),
           "via_fallback": bool(result and result.get("via_fallback")),
           "groups": _flat(result) if result else []}
    try:
        cfg.ensure_dirs()
        (cfg.state_dir / "unifi-last.json").write_text(json.dumps(out), encoding="utf-8")
    except OSError as e:
        log.warning("could not save the UniFi status: %s", e)
    return out


def last(cfg: Config) -> dict | None:
    try:
        return json.loads((cfg.state_dir / "unifi-last.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run(cfg: Config, mode: str, client: Client | None = None) -> dict:
    """mode 'preview' = dry run, 'sync' = real (button), 'auto' = follows UNIFI_DRY_RUN. Always records the outcome."""
    dry = True if mode == "preview" else False if mode == "sync" else None
    try:
        res = sync(cfg, dry_run=dry, client=client)
    except Exception as e:
        record(cfg, mode, None, str(getattr(e, "reason", e))[:300])
        raise
    return record(cfg, mode, res)
