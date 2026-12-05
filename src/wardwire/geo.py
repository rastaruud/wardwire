"""Optional geo/ASN enrichment with DB-IP Lite (CC BY 4.0, attribution required).

The .mmdb files live in <data>/geo/. If they are missing, everything keeps working without geo data.
"""
from __future__ import annotations

import datetime as dt
import gzip
import ipaddress
import logging
import shutil
import urllib.request
from pathlib import Path

try:
    import maxminddb
except ImportError:  # pragma: no cover
    maxminddb = None

log = logging.getLogger("wardwire.geo")

BASE = "https://download.db-ip.com/free"
KINDS = {"country": "dbip-country-lite", "asn": "dbip-asn-lite"}


def _months(n: int = 3):
    d = dt.datetime.now(dt.timezone.utc).date().replace(day=1)
    for _ in range(n):
        yield f"{d.year}-{d.month:02d}"
        d = (d - dt.timedelta(days=1)).replace(day=1)


def update_geo(geo_dir: Path, ua: str, max_age_days: int = 25) -> dict[str, str]:
    """Download missing or old databases. Errors are not fatal. Returns the status per kind."""
    geo_dir.mkdir(parents=True, exist_ok=True)
    status: dict[str, str] = {}
    for kind, prefix in KINDS.items():
        target = geo_dir / f"{kind}.mmdb"
        if target.exists():
            age = dt.datetime.now().timestamp() - target.stat().st_mtime
            if age < max_age_days * 86400:
                status[kind] = "current"
                continue
        ok = False
        for ym in _months():
            url = f"{BASE}/{prefix}-{ym}.mmdb.gz"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": ua})
                tmp = target.with_suffix(".tmp")
                with urllib.request.urlopen(req, timeout=120) as r, gzip.GzipFile(fileobj=r) as gz, open(tmp, "wb") as out:
                    shutil.copyfileobj(gz, out)
                tmp.replace(target)
                status[kind] = f"downloaded ({ym})"
                ok = True
                break
            except Exception as e:
                log.info("Geo DB %s could not be downloaded: %s", url, e)
        if not ok:
            status[kind] = "present (old)" if target.exists() else "missing"
    return status


class Geo:
    def __init__(self, geo_dir: Path):
        self.country = self._open(geo_dir / "country.mmdb")
        self.asn = self._open(geo_dir / "asn.mmdb")

    @staticmethod
    def _open(path: Path):
        if maxminddb is None or not path.exists():
            return None
        try:
            return maxminddb.open_database(str(path))
        except Exception as e:
            log.warning("Geo DB %s unreadable: %s", path, e)
            return None

    @property
    def available(self) -> bool:
        return self.country is not None or self.asn is not None

    def lookup(self, ip: str) -> dict:
        res: dict = {"cc": None, "asn": None, "org": None}
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            return res
        if self.country:
            try:
                rec = self.country.get(ip) or {}
                res["cc"] = (rec.get("country") or {}).get("iso_code")
            except Exception:
                pass
        if self.asn:
            try:
                rec = self.asn.get(ip) or {}
                res["asn"] = rec.get("autonomous_system_number")
                res["org"] = rec.get("autonomous_system_organization")
            except Exception:
                pass
        return res

    def close(self) -> None:
        for r in (self.country, self.asn):
            if r:
                r.close()
