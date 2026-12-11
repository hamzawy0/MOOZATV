"""CNCVerse-Bridge + Custom Sources unified Stremio Addon API client with Cache & Pagination."""
import threading
import urllib.parse

import requests
from PySide6.QtCore import QObject, Signal

from app.bridge_launcher import get_bridge_url
from app.cache import media_cache
from app.custom_sources import custom_sources
from app.favorites import favorites
from app.iptv import iptv_manager

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8080"


class AsyncSignals(QObject):
    finished = Signal(object)
    error = Signal(str)


def run_async(fn, on_success, on_error=None):
    """Run *fn* in a background thread; call *on_success(result)* or
    *on_error(str)* on the main thread when done."""
    signals = AsyncSignals()
    signals.finished.connect(on_success)
    if on_error:
        signals.error.connect(on_error)

    def _task():
        try:
            signals.finished.emit(fn())
        except Exception as exc:
            signals.error.emit(str(exc))

    t = threading.Thread(target=_task, daemon=True)
    t._signals = signals
    t.start()
    return signals


class BridgeClient:
    """Unified client routing to local embedded Bridge + Custom Sources with Cache & skip= pagination."""

    def __init__(self, base_url: str = DEFAULT_BRIDGE_URL):
        self.base_url = base_url.rstrip("/")
        self._tls = threading.local()

    @property
    def session(self) -> requests.Session:
        sess = getattr(self._tls, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": "MOOZATV/2.0"})
            self._tls.session = sess
        return sess

    @staticmethod
    def _q(value: str) -> str:
        return urllib.parse.quote(str(value), safe="")

    def _live_base(self) -> str:
        """Always resolve the live local Bridge URL so restarts/port shifts never leave stale ports."""
        b = (self.base_url or "").rstrip("/")
        if "127.0.0.1" in b or "localhost" in b:
            live = get_bridge_url().rstrip("/")
            if live:
                self.base_url = live
                return live
        return b

    def get_cached_manifest(self) -> dict | None:
        cached = media_cache.get_cached_manifest()
        if not cached:
            return None
        extra_cats = iptv_manager.get_extra_catalogs() + custom_sources.get_extra_catalogs()
        merged = extra_cats + [
            c for c in (cached.get("catalogs") or [])
            if not str(c.get("id", "")).startswith("iptv_sub_")
            and not custom_sources.is_user_added_catalog(str(c.get("id", "")))
        ]
        out = dict(cached)
        out["catalogs"] = custom_sources.sort_catalogs(merged)
        return out

    def get_manifest(self) -> dict:
        bridge_manifest: dict = {"catalogs": []}
        try:
            r = self.session.get(f"{self._live_base()}/manifest.json", timeout=10)
            r.raise_for_status()
            bridge_manifest = r.json()
            if bridge_manifest.get("catalogs"):
                media_cache.set_cached_manifest(bridge_manifest)
        except Exception:
            cached = media_cache.get_cached_manifest()
            if cached:
                bridge_manifest = cached

        extra_cats = iptv_manager.get_extra_catalogs() + custom_sources.get_extra_catalogs()
        merged = extra_cats + (bridge_manifest.get("catalogs") or [])
        bridge_manifest["catalogs"] = custom_sources.sort_catalogs(merged)
        return bridge_manifest

    def get_catalog(
        self,
        cat_type: str,
        cat_id: str,
        search: str | None = None,
        skip: int = 0,
        genre: str | None = None,
        use_cache: bool = True,
    ) -> list:
        custom = custom_sources.get_catalog_items(cat_type, cat_id, search, genre=genre)
        if custom is not None:
            return custom[skip:] if skip > 0 else custom

        iptv_items = iptv_manager.get_catalog_items(cat_type, cat_id, search=search, genre=genre)
        if iptv_items is not None:
            return iptv_items[skip:] if skip > 0 else iptv_items

        cache_id = f"{cat_id}::g={genre}" if genre else cat_id

        # Return cached page 0 immediately if valid & not searching/paginating
        if use_cache and not search and skip == 0:
            cached = media_cache.get_catalog(cat_type, cache_id)
            if cached is not None:
                return cached

        t, cid = self._q(cat_type), self._q(cat_id)
        extras: list[str] = []
        if genre:
            extras.append(f"genre={self._q(genre)}")
        if search:
            extras.append(f"search={urllib.parse.quote(search.strip(), safe='')}")
        if skip > 0:
            extras.append(f"skip={int(skip)}")

        base = self._live_base()
        if extras:
            url = f"{base}/catalog/{t}/{cid}/{'&'.join(extras)}.json"
        else:
            url = f"{base}/catalog/{t}/{cid}.json"

        try:
            r = self.session.get(url, timeout=14)
            r.raise_for_status()
            metas = r.json().get("metas", [])
        except Exception:
            if not search and skip == 0:
                stale = media_cache.get_catalog(cat_type, cache_id)
                if stale is not None:
                    return stale
            raise

        if not search and metas:
            if skip == 0:
                media_cache.set_catalog(cat_type, cache_id, metas)
            else:
                # Merge newly loaded items into disk cache so next visit has even more!
                existing = media_cache.get_catalog(cat_type, cache_id) or []
                seen = {m.get("id") for m in existing if m.get("id")}
                merged = list(existing)
                for m in metas:
                    if m.get("id") not in seen:
                        merged.append(m)
                        seen.add(m.get("id"))
                media_cache.set_catalog(cat_type, cache_id, merged)
        return metas

    def get_meta(self, item_type: str, item_id: str) -> dict:
        custom_meta = custom_sources.get_item_meta(item_type, item_id)
        if custom_meta is not None:
            return custom_meta
        iptv_meta = iptv_manager.get_item_meta(item_type, item_id)
        if iptv_meta is not None:
            return iptv_meta
        fav = favorites.get_entry(item_id)
        if fav and (item_id.startswith(("yalla:", "bein:", "m3u_", "direct_", "iptv:")) or fav.get("stream_url")):
            return dict(fav, videos=[])
        cached = media_cache.get_meta(item_type, item_id)
        if cached is not None:
            return cached
        t, iid = self._q(item_type), self._q(item_id)
        r = self.session.get(f"{self._live_base()}/meta/{t}/{iid}.json", timeout=20)
        r.raise_for_status()
        meta = r.json().get("meta", {})
        if meta:
            media_cache.set_meta(item_type, item_id, meta)
            if meta.get("imdbRating"):
                media_cache.patch_item_rating(item_id, str(meta["imdbRating"]))
        return meta

    def get_streams(self, item_type: str, item_id: str) -> list:
        custom = custom_sources.get_streams_for_item(item_type, item_id)
        if custom:
            return custom
        iptv_streams = iptv_manager.get_streams_for_item(item_type, item_id)
        if iptv_streams:
            return iptv_streams
        fav = favorites.get_entry(item_id)
        if fav and (fav.get("sources") or fav.get("stream_url")):
            urls = fav.get("sources") or [fav["stream_url"]]
            return [{"name": f"Server {i + 1}" if len(urls) > 1 else "Stream", "title": fav.get("name", ""), "url": u} for i, u in enumerate(urls)]
        if custom is not None:
            return custom

        t, iid = self._q(item_type), self._q(item_id)
        r = self.session.get(f"{self._live_base()}/stream/{t}/{iid}.json", timeout=25)
        r.raise_for_status()
        return r.json().get("streams", [])
