"""
MOOZATV — Persistent Favorites Manager (Channels, Live Streams, Movies, Series).
Stores favorites in %LOCALAPPDATA%/MOOZATV/favorites.json.
"""
from __future__ import annotations

import json
import threading
import time

from app.history import get_app_data_dir


class FavoritesManager:
    """Thread-safe persistent favorites store."""

    def __init__(self):
        self._file = get_app_data_dir() / "favorites.json"
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self):
        if not self._file.exists():
            return
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except Exception:
            self._data = {}

    def _save(self):
        try:
            tmp = self._file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._file)
        except Exception:
            pass

    def is_favorite(self, item_id: str) -> bool:
        if not item_id:
            return False
        with self._lock:
            return item_id in self._data

    def add(self, meta: dict) -> dict | None:
        item_id = str(meta.get("id", "")).strip()
        if not item_id:
            return None
        entry = {
            "id": item_id,
            "type": meta.get("type", "tv"),
            "name": meta.get("name", item_id),
            "poster": meta.get("poster", ""),
            "releaseInfo": meta.get("releaseInfo") or meta.get("year") or "",
            "description": meta.get("description", ""),
            "added_at": int(time.time()),
        }
        if meta.get("stream_url"):
            entry["stream_url"] = meta["stream_url"]
        if meta.get("sources"):
            entry["sources"] = list(meta["sources"])
        with self._lock:
            self._data[item_id] = entry
            self._save()
        return entry

    def remove(self, item_id: str) -> bool:
        if not item_id:
            return False
        with self._lock:
            if item_id in self._data:
                del self._data[item_id]
                self._save()
                return True
        return False

    def toggle(self, meta: dict) -> bool:
        """Toggle favorite status for *meta*. Returns True if now favorited."""
        item_id = str(meta.get("id", "")).strip()
        if not item_id:
            return False
        if self.is_favorite(item_id):
            self.remove(item_id)
            return False
        self.add(meta)
        return True

    def get_all(self) -> list[dict]:
        """Return favorited items ordered most recently added first."""
        with self._lock:
            items = list(self._data.values())
        items.sort(key=lambda x: x.get("added_at", 0), reverse=True)
        return items

    def get_entry(self, item_id: str) -> dict | None:
        with self._lock:
            e = self._data.get(item_id)
            return dict(e) if e else None

    def clear(self):
        with self._lock:
            self._data.clear()
            self._save()


# Global instance
favorites = FavoritesManager()
