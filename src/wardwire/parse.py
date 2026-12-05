"""Parser für Blocklisten-Formate (hosts, adblock, einfache Domainlisten, IP-Listen)."""
from __future__ import annotations

import ipaddress
import re

DOMAIN_RE = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$"
)
ABP_RE = re.compile(r"^\|\|([a-z0-9._-]+)\^(?:\$([a-z0-9,~=_-]+))?$")
ABP_ALLOWED_OPTS = {"important", "all", "doc", "document"}
HOST_IPS = {"0.0.0.0", "127.0.0.1", "::", "::1", "0", "127.0.0.2"}
SKIP_NAMES = {
    "localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost",
    "ip6-loopback", "ip6-localnet", "ip6-mcastprefix", "ip6-allnodes", "ip6-allrouters",
    "ip6-allhosts", "0.0.0.0",
}


def clean_domain(token: str) -> str | None:
    d = token.strip().lower().rstrip(".")
    if not d or d in SKIP_NAMES:
        return None
    if DOMAIN_RE.match(d):
        try:  # reine IP-Adressen sind keine Domains
            ipaddress.ip_address(d)
            return None
        except ValueError:
            return d
    return None


def parse_domains(text: str) -> set[str]:
    """Erkennt pro Zeile automatisch: hosts-Zeile, ||domain^ (Adblock) oder nackte Domain."""
    out: set[str] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#!;[":
            continue
        if line.startswith("@@"):
            continue
        if line.startswith("||"):
            m = ABP_RE.match(line.lower())
            if not m:
                continue
            opts = m.group(2)
            if opts and not set(opts.split(",")) <= ABP_ALLOWED_OPTS:
                continue
            d = clean_domain(m.group(1))
            if d:
                out.add(d)
            continue
        line = line.split("#", 1)[0].strip()
        parts = line.split()
        if not parts:
            continue
        if parts[0] in HOST_IPS or _is_ip(parts[0]):
            if len(parts) < 2:
                continue
            d = clean_domain(parts[1])
        else:
            d = clean_domain(parts[0])
        if d:
            out.add(d)
    return out


def _is_ip(tok: str) -> bool:
    try:
        ipaddress.ip_address(tok)
        return True
    except ValueError:
        return False


def canon_net(net) -> str:
    """Einzel-IPs ohne /32 bzw. /128 darstellen."""
    if net.prefixlen == net.max_prefixlen:
        return str(net.network_address)
    return str(net)


def parse_ips(text: str) -> set[str]:
    """Erste Spalte jeder Zeile als IP oder CIDR (Spamhaus: '1.2.3.0/24 ; SBL1' wird unterstützt)."""
    out: set[str] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#;!/":
            continue
        tok = re.split(r"[\s;,#]", line, maxsplit=1)[0]
        try:
            net = ipaddress.ip_network(tok, strict=False)
        except ValueError:
            continue
        out.add(canon_net(net))
    return out


def parse_feed(text: str, is_ip: bool) -> set[str]:
    return parse_ips(text) if is_ip else parse_domains(text)
