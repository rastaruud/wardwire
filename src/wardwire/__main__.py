"""Kommandozeile: run | build | serve | check | unifi"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

from . import build as buildmod
from . import fetch, unifi
from .config import ConfigError, load_config
from .parse import parse_feed


def _setup_logging() -> None:
    logging.Formatter.converter = __import__("time").gmtime  # Logs in UTC
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)sZ %(levelname)s %(name)s: %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")


def cmd_run(cfg) -> int:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    log = logging.getLogger("wardwire.run")
    while not stop.is_set():
        try:
            buildmod.run_build(cfg)
            if os.environ.get("UNIFI_URL"):
                try:
                    unifi.sync(cfg)
                except Exception as e:
                    log.error("UniFi-Abgleich fehlgeschlagen: %s", e)
        except Exception:
            log.exception("Build fehlgeschlagen, nächster Versuch nach dem Intervall")
        stop.wait(cfg.interval_hours * 3600)
    return 0


def cmd_all(cfg) -> int:
    """Alles in einem Container: Webserver im Hintergrund, Build-Schleife im Hauptthread."""
    from .server import serve
    port = int(os.environ.get("PORT", "8080"))
    threading.Thread(target=serve, args=(cfg,), kwargs={"port": port}, daemon=True, name="web").start()
    return cmd_run(cfg)


def cmd_check(cfg) -> int:
    """Alle Feeds probeweise laden und Status anzeigen (schreibt keine Listen)."""
    bad = 0
    for f in cfg.feeds:
        if not f.enabled:
            print(f"{'-':>7}  {f.name:<28} deaktiviert")
            continue
        dl = fetch.download(cfg, f)
        if dl.error:
            bad += 1
            print(f"{'FEHLER':>7}  {f.name:<28} {dl.error}  ({f.url})")
            continue
        text = dl.data.decode("utf-8", errors="replace") if dl.data else (fetch.read_cache(cfg, f) or "")
        n = len(parse_feed(text, f.is_ip))
        if n == 0:
            bad += 1
        print(f"{n:>7}  {f.name:<28} {'OK' if n else 'KEINE GÜLTIGEN EINTRÄGE'}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="wardwire")
    p.add_argument("command", choices=["all", "run", "build", "serve", "check", "unifi"],
                   help="all = Builder + Web in einem Prozess (Standard im Docker-Image)")
    p.add_argument("--config", help="Ordner mit feeds.yaml (Standard: $WARDWIRE_CONFIG oder /config)")
    p.add_argument("--apply", action="store_true", help="unifi: wirklich schreiben (sonst Trockenlauf)")
    p.add_argument("--no-geo", action="store_true", help="build: Geo-Datenbanken nicht aktualisieren")
    a = p.parse_args(argv)
    _setup_logging()
    try:
        cfg = load_config(a.config)
    except ConfigError as e:
        print(f"Konfigurationsfehler: {e}", file=sys.stderr)
        return 2
    cfg.ensure_dirs()
    if a.command == "all":
        return cmd_all(cfg)
    if a.command == "run":
        return cmd_run(cfg)
    if a.command == "build":
        buildmod.run_build(cfg, refresh_geo=not a.no_geo)
        return 0
    if a.command == "check":
        return cmd_check(cfg)
    if a.command == "unifi":
        try:
            r = unifi.sync(cfg, dry_run=not a.apply)
        except unifi.UnifiError as e:
            print(f"UniFi: {e}", file=sys.stderr)
            return 1
        print(r)
        return 0
    from .server import serve
    serve(cfg, port=int(os.environ.get("PORT", "8080")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
