"""Load configuration (feeds.yaml + allowlist.txt + environment variables)."""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DOMAIN_KINDS = {"domain", "allow_domain"}
IP_KINDS = {"ip", "allow_ip", "doh_ip"}
KINDS = DOMAIN_KINDS | IP_KINDS
IP_CATEGORY = "ips"


class ConfigError(Exception):
    pass


@dataclass
class Feed:
    name: str
    url: str
    kind: str
    category: str
    weight: int = 1
    enabled: bool = True

    @property
    def is_allow(self) -> bool:
        return self.kind.startswith("allow_")

    @property
    def is_ip(self) -> bool:
        return self.kind in IP_KINDS


@dataclass
class Config:
    config_dir: Path
    data_dir: Path
    web_dir: Path
    interval_hours: float = 6.0
    shrink_guard: float = 0.5
    defaults_dir: Path | None = None   # bundled defaults (fallback for files not found in config_dir)
    wildcard: bool = True       # write ||domain^ for entries from adblock sources (Pi-hole blocks subdomains too)
    guard_min_entries: int = 100
    min_score: dict[str, int] = field(default_factory=dict)
    feeds: list[Feed] = field(default_factory=list)
    allow_domains: set[str] = field(default_factory=set)
    allow_nets: list = field(default_factory=list)
    clients: dict[str, str] = field(default_factory=dict)
    smtp_host: str | None = None
    smtp_port: int = 25
    mail_from: str | None = None
    mail_to: list[str] = field(default_factory=list)
    unifi_max_entries: int = 10000
    unifi_group_size: int = 5000
    public_url: str | None = None      # e.g. https://wardwire.example.lan (needed for passkeys behind a proxy)
    require_mfa: bool = True
    rdap_url: str | None = "https://rdap.org"
    extra_block: list = field(default_factory=list)   # extra blocked domains from the dashboard
    update_check: bool = True              # ask GitHub whether a newer VERSION exists (shown in the footer)
    update_repo: str = "rastaruud/wardwire"
    user_agent: str = "wardwire/0.1 (+self-hosted)"
    download_timeout: int = 90
    max_download_mb: int = 200

    # derived paths
    @property
    def public_dir(self) -> Path:
        return self.data_dir / "public"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def state_dir(self) -> Path:
        return self.data_dir / "state"

    @property
    def geo_dir(self) -> Path:
        return self.data_dir / "geo"

    def ensure_dirs(self) -> None:
        for d in (self.public_dir, self.cache_dir, self.state_dir, self.geo_dir):
            d.mkdir(parents=True, exist_ok=True)

    def domain_categories(self) -> list[str]:
        cats: list[str] = []
        for f in self.feeds:
            if f.kind == "domain" and f.enabled and f.category not in cats:
                cats.append(f.category)
        return cats


def _read_allowlist(path: Path) -> tuple[set[str], list]:
    domains: set[str] = set()
    nets: list = []
    if not path.exists():
        return domains, nets
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip().lower()
        if not line:
            continue
        try:
            nets.append(ipaddress.ip_network(line, strict=False))
        except ValueError:
            domains.add(line.rstrip("."))
    return domains, nets


def load_config(config_dir: str | os.PathLike | None = None) -> Config:
    config_dir = Path(config_dir or os.environ.get("WARDWIRE_CONFIG", "/config"))
    data_dir = Path(os.environ.get("WARDWIRE_DATA", "/data"))
    web_dir = Path(os.environ.get("WARDWIRE_WEB", Path(__file__).resolve().parents[2] / "web"))

    # Per file: the mounted config folder first, otherwise the defaults bundled in the image.
    defaults = Path(os.environ.get("WARDWIRE_DEFAULTS", Path(__file__).resolve().parents[2] / "config"))

    def pick(name: str) -> Path:
        p = config_dir / name
        return p if p.exists() else defaults / name

    yml = pick("feeds.yaml")
    if not yml.exists():
        raise ConfigError(f"feeds.yaml not found in {config_dir} or {defaults}")
    raw = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    s = raw.get("settings", {}) or {}

    cfg = Config(config_dir=config_dir, data_dir=data_dir, web_dir=web_dir)
    cfg.defaults_dir = defaults
    cfg.interval_hours = float(s.get("interval_hours", cfg.interval_hours))
    cfg.shrink_guard = float(s.get("shrink_guard", cfg.shrink_guard))
    cfg.guard_min_entries = int(s.get("guard_min_entries", cfg.guard_min_entries))
    cfg.min_score = {str(k): int(v) for k, v in (s.get("min_score") or {}).items()}
    cfg.clients = {str(k): str(v) for k, v in (s.get("clients") or {}).items()}
    cfg.unifi_max_entries = int((raw.get("unifi") or {}).get("max_entries", cfg.unifi_max_entries))
    cfg.unifi_group_size = int((raw.get("unifi") or {}).get("group_size", cfg.unifi_group_size))
    cfg.download_timeout = int(s.get("download_timeout", cfg.download_timeout))
    cfg.max_download_mb = int(s.get("max_download_mb", cfg.max_download_mb))
    nt = raw.get("notify") or {}
    cfg.smtp_host = os.environ.get("SMTP_HOST") or nt.get("smtp_host") or None
    if (cfg.smtp_host or "").lower() in ("-", "off"):
        cfg.smtp_host = None
    cfg.smtp_port = int(os.environ.get("SMTP_PORT") or nt.get("smtp_port") or 25)
    cfg.mail_from = os.environ.get("MAIL_FROM") or nt.get("mail_from") or None
    cfg.mail_to = [a.strip() for a in (os.environ.get("MAIL_TO") or nt.get("mail_to") or "").split(",") if a.strip()]

    cfg.public_url = (os.environ.get("PUBLIC_URL") or "").strip().rstrip("/") or None
    cfg.wildcard = (os.environ.get("LIST_WILDCARD") or "true").strip().lower() not in ("0", "false", "no", "off")
    cfg.require_mfa = os.environ.get("REQUIRE_MFA", "true").strip().lower() not in ("0", "false", "no", "off")
    rdap = (os.environ.get("RDAP_URL") or cfg.rdap_url or "").strip().rstrip("/")
    cfg.rdap_url = None if rdap in ("", "-", "off") else rdap

    cfg.update_check = os.environ.get("UPDATE_CHECK", "true").strip().lower() not in ("0", "false", "no", "off")
    cfg.update_repo = (os.environ.get("UPDATE_REPO") or cfg.update_repo).strip().strip("/")

    seen: set[str] = set()
    for item in raw.get("feeds", []) or []:
        try:
            kind = item["kind"]
            if kind not in KINDS:
                raise ConfigError(f"Feed {item.get('name')}: kind '{kind}' unknown ({sorted(KINDS)})")
            name = str(item["name"])
            if name in seen:
                raise ConfigError(f"Duplicate feed name: {name}")
            seen.add(name)
            category = IP_CATEGORY if kind in IP_KINDS else str(item.get("category", "default"))
            if kind in DOMAIN_KINDS and kind == "allow_domain":
                category = "allow"
            cfg.feeds.append(
                Feed(
                    name=name,
                    url=str(item["url"]),
                    kind=kind,
                    category=category,
                    weight=int(item.get("weight", 1)),
                    enabled=bool(item.get("enabled", True)),
                )
            )
        except KeyError as e:
            raise ConfigError(f"Incomplete feed entry, missing field: {e}") from e

    cfg.allow_domains, cfg.allow_nets = _read_allowlist(pick("allowlist.txt"))
    return cfg
