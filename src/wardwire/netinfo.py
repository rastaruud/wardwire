"""Live look-ups next to the blocklist check: DNS (forward/reverse) and registration data via RDAP.

IP      -> reverse DNS name(s), registrar of the name's registered domain, network owner (RDAP)
Domain  -> IP addresses (A/AAAA), registrar, dates, name servers (RDAP)

DNS uses the container's resolver. If that is a Pi-hole, blocked names resolve to 0.0.0.0 / :: -
this is reported as "sinkhole" instead of as an address. RDAP goes to RDAP_URL (default https://rdap.org,
which redirects to the registry); set RDAP_URL=- to keep every query inside the LAN.
"""
from __future__ import annotations

import concurrent.futures as cf
import ipaddress
import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger("wardwire.netinfo")

DNS_TIMEOUT = 4.0
RDAP_TIMEOUT = 7.0
CACHE_TTL = 3600
CACHE_MAX = 500
HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)(\.[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)*$")


class NetInfo:
    def __init__(self, rdap_url: str | None, user_agent: str = "wardwire"):
        self.rdap_url = rdap_url
        self.ua = user_agent
        self._pool = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="netinfo")
        self._sem = threading.Semaphore(4)          # never hammer the RDAP service
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- helpers
    def _cached(self, key: str, fn):
        now = time.time()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < CACHE_TTL:
                return hit[1]
        val = fn()
        if isinstance(val, dict) and val.get("transient"):
            return val                      # timeouts etc. are not worth remembering
        with self._lock:
            if len(self._cache) >= CACHE_MAX:
                for k in sorted(self._cache, key=lambda k: self._cache[k][0])[: CACHE_MAX // 4]:
                    del self._cache[k]
            self._cache[key] = (time.time(), val)
        return val

    def _timed(self, fn, *args, timeout: float = DNS_TIMEOUT):
        return self._pool.submit(fn, *args).result(timeout=timeout)

    # ---------------------------------------------------------------- DNS
    def resolve(self, host: str) -> dict:
        """-> {"ips": [...], "error": str|None, "sinkhole": bool}"""
        def go():
            try:
                infos = self._timed(socket.getaddrinfo, host, None, 0, socket.SOCK_STREAM)
            except socket.gaierror as e:
                if e.errno == socket.EAI_AGAIN:
                    return {"ips": [], "error": "DNS temporarily unavailable", "sinkhole": False, "transient": True}
                return {"ips": [], "error": "Name does not resolve", "sinkhole": False}
            except (cf.TimeoutError, TimeoutError):
                return {"ips": [], "error": "DNS timeout", "sinkhole": False, "transient": True}
            ips = sorted({i[4][0].split("%")[0] for i in infos}, key=lambda x: (":" in x, x))
            sink = bool(ips) and all(ipaddress.ip_address(i).is_unspecified for i in ips)
            return {"ips": [] if sink else ips, "error": None, "sinkhole": sink}
        return self._cached("dns:" + host, go)

    def reverse(self, ip: str) -> dict:
        """-> {"names": [...], "error": str|None}"""
        def go():
            try:
                name, aliases, _ = self._timed(socket.gethostbyaddr, ip)
            except socket.herror:
                return {"names": [], "error": "No reverse DNS record"}
            except (cf.TimeoutError, TimeoutError):
                return {"names": [], "error": "DNS timeout", "transient": True}
            except OSError as e:
                return {"names": [], "error": f"DNS error: {e}", "transient": True}
            names = [n.lower().rstrip(".") for n in [name, *aliases] if n]
            return {"names": list(dict.fromkeys(names))[:5], "error": None}
        return self._cached("ptr:" + ip, go)

    # ---------------------------------------------------------------- RDAP
    def _rdap_get(self, path: str):
        """-> (status, json|None). status 0 = transport problem."""
        if not self.rdap_url:
            return -1, None
        url = f"{self.rdap_url}/{path}"
        req = urllib.request.Request(url, headers={"Accept": "application/rdap+json, application/json",
                                                   "User-Agent": self.ua})
        with self._sem:
            try:
                with urllib.request.urlopen(req, timeout=RDAP_TIMEOUT) as r:
                    return r.status, json.loads(r.read(2_000_000).decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                return e.code, None
            except Exception as e:  # timeout, DNS, TLS, bad JSON ...
                log.info("RDAP %s failed: %s", path, e)
                return 0, None

    @staticmethod
    def _vcard_name(entity: dict) -> str | None:
        for item in (entity.get("vcardArray") or [None, []])[1]:
            if item and item[0] == "fn" and len(item) >= 4 and item[3]:
                return str(item[3])
        return None

    @classmethod
    def _entity_with_role(cls, doc: dict, role: str) -> dict | None:
        stack = list(doc.get("entities") or [])
        while stack:
            e = stack.pop(0)
            if role in (e.get("roles") or []):
                return e
            stack.extend(e.get("entities") or [])
        return None

    def domain_info(self, host: str) -> dict:
        """Registration data of the registered domain that contains `host` (walks up from the full name)."""
        def go():
            if not self.rdap_url:
                return {"available": False, "note": "RDAP is disabled (RDAP_URL)"}
            labels = host.split(".")
            if len(labels) < 2:
                return {"available": False, "note": "Not a domain name"}
            tried = 0
            last = None
            for i in range(0, len(labels) - 1):
                cand = ".".join(labels[i:])
                st, doc = self._rdap_get(f"domain/{cand}")
                tried += 1
                last = st
                if st == 200 and doc:
                    reg = self._entity_with_role(doc, "registrar")
                    ev = {e.get("eventAction"): e.get("eventDate") for e in doc.get("events") or []}
                    ids = (reg or {}).get("publicIds") or []
                    return {
                        "available": True, "domain": cand.lower(),
                        "registrar": (self._vcard_name(reg) if reg else None),
                        "registrar_iana_id": next((p.get("identifier") for p in ids if "IANA" in str(p.get("type", ""))), None),
                        "created": ev.get("registration"), "expires": ev.get("expiration"),
                        "changed": ev.get("last changed"),
                        "status": (doc.get("status") or [])[:6],
                        "nameservers": [n.get("ldhName", "").lower() for n in (doc.get("nameservers") or [])][:8],
                    }
                if st in (0, 429) or st >= 500:
                    break
                if tried >= 4:
                    break
            if last == 0:
                return {"available": False, "note": "RDAP service not reachable", "transient": True}
            if last == 429:
                return {"available": False, "note": "RDAP rate limit reached, try again later", "transient": True}
            return {"available": False, "note": "No registration data found (no RDAP service for this TLD?)"}
        return self._cached("rdap-d:" + host, go)

    def ip_info(self, ip: str) -> dict:
        def go():
            if not self.rdap_url:
                return {"available": False, "note": "RDAP is disabled (RDAP_URL)"}
            st, doc = self._rdap_get(f"ip/{ip}")
            if st != 200 or not doc:
                return {"available": False, "note": "No network data (RDAP)"}
            org = None
            for role in ("registrant", "administrative", "technical"):
                e = self._entity_with_role(doc, role)
                if e and self._vcard_name(e):
                    org = self._vcard_name(e)
                    break
            cidrs = [f"{c.get('v4prefix') or c.get('v6prefix')}/{c.get('length')}" for c in doc.get("cidr0_cidrs") or []]
            return {"available": True, "name": doc.get("name"), "org": org, "country": doc.get("country"),
                    "range": ", ".join(cidrs[:3]) or (f"{doc.get('startAddress')} - {doc.get('endAddress')}"
                                                       if doc.get("startAddress") else None),
                    "handle": doc.get("handle")}
        return self._cached("rdap-i:" + ip, go)

    # ---------------------------------------------------------------- entry points
    def inspect_domain(self, host: str, ip_checker=None) -> dict:
        if not HOST_RE.match(host):
            return {"kind": "domain", "dns": {"ips": [], "error": "Not a valid host name", "sinkhole": False}, "rdap": None}
        with cf.ThreadPoolExecutor(max_workers=2) as ex:
            f_dns = ex.submit(self.resolve, host)
            f_rdap = ex.submit(self.domain_info, host)
            dns, rdap = f_dns.result(), f_rdap.result()
        ips = []
        for ip in dns["ips"][:12]:
            item = {"ip": ip}
            if ip_checker:
                item.update(ip_checker(ip))
            ips.append(item)
        return {"kind": "domain", "dns": {**dns, "ips": ips}, "rdap": rdap}

    def inspect_ip(self, ip: str) -> dict:
        addr = ipaddress.ip_address(ip)
        ptr = self.reverse(ip)
        out: dict = {"kind": "ip", "ptr": ptr, "domain": None, "network": None}
        if not addr.is_global:
            return out
        with cf.ThreadPoolExecutor(max_workers=2) as ex:
            f_net = ex.submit(self.ip_info, ip)
            f_dom = ex.submit(self.domain_info, ptr["names"][0]) if ptr["names"] and HOST_RE.match(ptr["names"][0]) else None
            out["network"] = f_net.result()
            out["domain"] = f_dom.result() if f_dom else None
        return out
