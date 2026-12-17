"""Command line: all | run | build | serve | check | unifi | passwd"""
from __future__ import annotations

import argparse
from pathlib import Path
import logging
import os
import signal
import sys
import threading

from . import build as buildmod
from . import connections, control
from . import backup, fetch, sync, unifi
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
            if sync.is_replica():
                sync.pull(cfg)
            control.mark(True)
            try:
                buildmod.run_build(cfg)
            finally:
                control.mark(False)
            if unifi.auto_enabled():
                try:
                    unifi.run(cfg, "auto")
                except Exception as e:
                    log.error("UniFi sync failed: %s", e)
            if backup.auto_due(cfg):
                try:
                    backup.run_backup(cfg, "auto")
                except Exception as e:
                    log.error("Automatic backup failed: %s", e)
                    backup.alert_failure(cfg, str(e))
        except Exception:
            log.exception("Build failed, will retry after the interval")
        control.wait(stop, cfg.interval_hours * 3600)
    return 0


def cmd_all(cfg) -> int:
    """Everything in one container: web server in the background, build loop in the main thread."""
    from .server import serve
    port = int(os.environ.get("PORT", "8080"))
    threading.Thread(target=serve, args=(cfg,), kwargs={"port": port}, daemon=True, name="web").start()
    return cmd_run(cfg)


def cmd_passwd(cfg, user: str | None, reset_mfa: bool) -> int:
    """Create a user or set a new password - the way back in if you lose your second factor.
    Docker: docker exec -it wardwire python -m wardwire passwd <user> [--reset-mfa]"""
    import getpass
    from .auth import Auth, AuthError
    if not user:
        print("usage: python -m wardwire passwd <user> [--reset-mfa]", file=sys.stderr)
        return 2
    pw = getpass.getpass("New password: ")
    if pw != getpass.getpass("Repeat: "):
        print("Passwords differ.", file=sys.stderr)
        return 1
    try:
        what = Auth(cfg.state_dir / "auth.db").set_password_cli(user, pw, reset_mfa)
    except AuthError as e:
        print(e.message, file=sys.stderr)
        return 1
    print(f"User {user}: {what}" + (" (second factors removed)" if reset_mfa else ""))
    return 0


def cmd_check(cfg) -> int:
    """Try-download all feeds and show their status (writes no lists)."""
    bad = 0
    for f in cfg.feeds:
        if not f.enabled:
            print(f"{'-':>7}  {f.name:<28} disabled")
            continue
        dl = fetch.download(cfg, f)
        if dl.error:
            bad += 1
            print(f"{'ERROR':>7}  {f.name:<28} {dl.error}  ({f.url})")
            continue
        text = dl.data.decode("utf-8", errors="replace") if dl.data else (fetch.read_cache(cfg, f) or "")
        n = len(parse_feed(text, f.is_ip))
        if n == 0:
            bad += 1
        print(f"{n:>7}  {f.name:<28} {'OK' if n else 'NO VALID ENTRIES'}")
    return 1 if bad else 0


def cmd_backup(cfg) -> int:
    try:
        r = backup.run_backup(cfg, "cli")
    except backup.BackupError as e:
        print(f"Backup: {e}", file=sys.stderr)
        return 1
    print(f"Backup uploaded: {r['key']} ({r['size'] // 1024} KB), {r['count']} kept")
    return 0


def cmd_restore(cfg, source: str) -> int:
    """Stage a restore. It is applied at the next start of the container (the old files are kept in state/pre-restore-*)."""
    import getpass
    pw = os.environ.get("BACKUP_PASSWORD") or getpass.getpass("Backup password: ")
    os.environ["BACKUP_PASSWORD"] = pw
    try:
        if source not in ("latest",) and Path(source).is_file():
            files = backup.read_archive(backup.decrypt(Path(source).read_bytes(), pw))
            key = source
        else:
            key, files = backup.fetch_plain(cfg, None if source == "latest" else source)
        d = backup.stage_restore(cfg, files)
    except backup.BackupError as e:
        print(f"Restore: {e}", file=sys.stderr)
        return 1
    print(f"Staged {len(files) - 1} files from {key} in {d}.\nRestart the container now (docker restart wardwire): they are applied at start; the current files are kept in state/pre-restore-*.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="wardwire")
    p.add_argument("command", choices=["all", "run", "build", "serve", "check", "unifi", "passwd", "backup", "restore"],
                   help="all = builder + web in one process (default in the Docker image); passwd = create a user / set a password")
    p.add_argument("--config", help="folder with feeds.yaml (default: $WARDWIRE_CONFIG or /config)")
    p.add_argument("user", nargs="?", help="passwd: user name; restore: latest | a key from the bucket | path of a downloaded .wwbk file")
    p.add_argument("--reset-mfa", action="store_true", help="passwd: also remove the authenticator app and all passkeys")
    p.add_argument("--apply", action="store_true", help="unifi: really write (default is a dry run)")
    p.add_argument("--no-geo", action="store_true", help="build: do not update the geo databases")
    a = p.parse_args(argv)
    _setup_logging()
    try:
        cfg = load_config(a.config)
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2
    cfg.ensure_dirs()
    if backup.apply_pending(cfg):
        print("A staged restore was applied; the previous files are in state/pre-restore-*", file=sys.stderr)
    from . import logbuf
    logbuf.install(cfg.state_dir)
    connections.apply(cfg)
    if a.command == "all":
        return cmd_all(cfg)
    if a.command == "run":
        return cmd_run(cfg)
    if a.command == "passwd":
        return cmd_passwd(cfg, a.user, a.reset_mfa)
    if a.command == "build":
        buildmod.run_build(cfg, refresh_geo=not a.no_geo)
        return 0
    if a.command == "check":
        return cmd_check(cfg)
    if a.command == "backup":
        return cmd_backup(cfg)
    if a.command == "restore":
        return cmd_restore(cfg, a.user or "latest")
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
