"""
MOOZATV — Fast Two-Tier Cache (RAM + Disk) & Connection-Pooled Poster Loader.
Stores catalogs, metadata, and poster images in %LOCALAPPDATA%/MOOZATV/cache/
so catalogs, home shelves, and posters load instantaneously.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

from app.history import get_app_data_dir


class MediaCache:
    """Thread-safe RAM + Disk cache for catalogs, metadata, and posters."""

    CATALOG_TTL = 15 * 60     # 15 minutes (keeps latest items fresh while avoiding bursts)
    META_TTL = 24 * 3600      # 24 hours
    MAX_RAM_POSTERS = 500

    def __init__(self):
        self._base = get_app_data_dir() / "cache"
        self._cat_dir = self._base / "catalogs"
        self._meta_dir = self._base / "meta"
        self._poster_dir = self._base / "posters"
        for d in (self._cat_dir, self._meta_dir, self._poster_dir):
            d.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._ram_catalogs: dict[str, tuple[float, list[dict]]] = {}
        self._ram_meta: dict[str, tuple[float, dict]] = {}
        self._ram_posters: OrderedDict[str, bytes] = OrderedDict()

        # Pooled HTTP session + worker pool for ultra-fast parallel poster loading
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "MOOZATV/1.0"})
        adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)
        self.poster_pool = ThreadPoolExecutor(max_workers=12)

    @staticmethod
    def _key_hash(key: str) -> str:
        return hashlib.md5(key.encode("utf-8")).hexdigest()

    # ── Catalogs ──────────────────────────────────────────────────────────
    def get_catalog(self, cat_type: str, cat_id: str) -> list[dict] | None:
        key = f"{cat_type}::{cat_id}"
        now = time.time()
        with self._lock:
            ram = self._ram_catalogs.get(key)
            if ram and (now - ram[0]) < self.CATALOG_TTL:
                return list(ram[1])

        path = self._cat_dir / f"{self._key_hash(key)}.json"
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                ts = float(raw.get("ts", 0))
                if (now - ts) < self.CATALOG_TTL:
                    metas = raw.get("metas") or []
                    with self._lock:
                        self._ram_catalogs[key] = (ts, metas)
                    return list(metas)
            except Exception:
                pass
        return None

    def set_catalog(self, cat_type: str, cat_id: str, metas: list[dict]):
        if not metas:
            return
        key = f"{cat_type}::{cat_id}"
        now = time.time()
        with self._lock:
            self._ram_catalogs[key] = (now, list(metas))
        path = self._cat_dir / f"{self._key_hash(key)}.json"
        try:
            path.write_text(
                json.dumps({"ts": now, "metas": metas}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    # ── Meta ──────────────────────────────────────────────────────────────
    def get_meta(self, item_type: str, item_id: str) -> dict | None:
        key = f"{item_type}::{item_id}"
        now = time.time()
        with self._lock:
            ram = self._ram_meta.get(key)
            if ram and (now - ram[0]) < self.META_TTL:
                return dict(ram[1])

        path = self._meta_dir / f"{self._key_hash(key)}.json"
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                ts = float(raw.get("ts", 0))
                if (now - ts) < self.META_TTL:
                    meta = raw.get("meta") or {}
                    with self._lock:
                        self._ram_meta[key] = (ts, meta)
                    return dict(meta)
            except Exception:
                pass
        return None

    def set_meta(self, item_type: str, item_id: str, meta: dict):
        if not meta:
            return
        key = f"{item_type}::{item_id}"
        now = time.time()
        with self._lock:
            self._ram_meta[key] = (now, dict(meta))
        path = self._meta_dir / f"{self._key_hash(key)}.json"
        try:
            path.write_text(
                json.dumps({"ts": now, "meta": meta}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    # ── Posters ───────────────────────────────────────────────────────────
    def get_poster_cached(self, url: str) -> bytes | None:
        if not url:
            return None
        with self._lock:
            if url in self._ram_posters:
                self._ram_posters.move_to_end(url)
                return self._ram_posters[url]
        path = self._poster_dir / f"{self._key_hash(url)}.img"
        if path.exists():
            try:
                data = path.read_bytes()
                if data:
                    self._put_ram_poster(url, data)
                    return data
            except Exception:
                pass
        return None

    def fetch_poster(self, url: str) -> bytes:
        cached = self.get_poster_cached(url)
        if cached is not None:
            return cached
        r = self._session.get(url, timeout=10)
        r.raise_for_status()
        data = r.content
        if data:
            self._put_ram_poster(url, data)
            path = self._poster_dir / f"{self._key_hash(url)}.img"
            try:
                path.write_bytes(data)
            except Exception:
                pass
        return data

    def _put_ram_poster(self, url: str, data: bytes):
        with self._lock:
            self._ram_posters[url] = data
            self._ram_posters.move_to_end(url)
            while len(self._ram_posters) > self.MAX_RAM_POSTERS:
                self._ram_posters.popitem(last=False)

    # ── Clear ─────────────────────────────────────────────────────────────
    def clear_all(self):
        with self._lock:
            self._ram_catalogs.clear()
            self._ram_meta.clear()
            self._ram_posters.clear()
        for d in (self._cat_dir, self._meta_dir, self._poster_dir):
            for f in d.iterdir():
                try:
                    f.unlink()
                except Exception:
                    pass


media_cache = MediaCache()
