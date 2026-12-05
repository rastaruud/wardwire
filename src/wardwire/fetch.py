"""Feeds herunterladen (mit ETag/Last-Modified) und lokal zwischenspeichern."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import Config, Feed


@dataclass
class Download:
    data: bytes | None = None        # neuer Inhalt (None bei 304 oder Fehler)
    not_modified: bool = False
    error: str | None = None
    etag: str | None = None
    last_modified: str | None = None


def _paths(cfg: Config, feed: Feed) -> tuple[Path, Path]:
    return cfg.cache_dir / f"{feed.name}.body", cfg.cache_dir / f"{feed.name}.meta.json"


def read_cache(cfg: Config, feed: Feed) -> str | None:
    body, _ = _paths(cfg, feed)
    if body.exists():
        return body.read_bytes().decode("utf-8", errors="replace")
    return None


def write_cache(cfg: Config, feed: Feed, data: bytes, etag: str | None, last_modified: str | None) -> None:
    body, meta = _paths(cfg, feed)
    tmp = body.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, body)
    meta.write_text(json.dumps({"etag": etag, "last_modified": last_modified}), encoding="utf-8")


def download(cfg: Config, feed: Feed) -> Download:
    body, meta = _paths(cfg, feed)
    headers = {"User-Agent": cfg.user_agent, "Accept-Encoding": "identity"}
    if body.exists() and meta.exists():
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            if m.get("etag"):
                headers["If-None-Match"] = m["etag"]
            if m.get("last_modified"):
                headers["If-Modified-Since"] = m["last_modified"]
        except (ValueError, OSError):
            pass
    req = urllib.request.Request(feed.url, headers=headers)
    limit = cfg.max_download_mb * 1024 * 1024
    try:
        with urllib.request.urlopen(req, timeout=cfg.download_timeout) as r:
            data = r.read(limit + 1)
            if len(data) > limit:
                return Download(error=f"Antwort größer als {cfg.max_download_mb} MB")
            return Download(
                data=data,
                etag=r.headers.get("ETag"),
                last_modified=r.headers.get("Last-Modified"),
            )
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return Download(not_modified=True)
        return Download(error=f"HTTP {e.code}")
    except Exception as e:  # Netzwerkfehler, Timeout, TLS usw.
        return Download(error=f"{type(e).__name__}: {e}")
