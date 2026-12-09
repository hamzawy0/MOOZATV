"""
MOOZATV — Watch History & Resume Playback Manager.
Persists playback positions in %LOCALAPPDATA%/MOOZATV/history.json.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path


def get_app_data_dir() -> Path:
    """Return persistent data directory for MOOZATV."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "MOOZATV"
    path.mkdir(parents=True, exist_ok=True)
    return path


class WatchHistory:
    """Thread-safe persistent watch history and playback position store."""

    def __init__(self):
        self._file = get_app_data_dir() / "history.json"
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self):
        if self._file.exists():
            try:
                with open(self._file, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._data = raw
            except Exception:
                self._data = {}

    def _save(self):
        try:
            tmp = self._file.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            tmp.replace(self._file)
        except Exception:
            pass

    def update_position(
        self,
        item_id: str,
        pos: float,
        duration: float,
        title: str = "",
        item_type: str = "movie",
        poster: str = "",
        parent_id: str = "",
    ):
        """Save current playback position for *item_id*."""
        if not item_id or pos < 5:
            return
        with self._lock:
            existing = self._data.get(item_id, {})
            self._data[item_id] = {
                "id": item_id,
                "parent_id": parent_id or existing.get("parent_id", ""),
                "type": item_type or existing.get("type", "movie"),
                "title": title or existing.get("title", ""),
                "poster": poster or existing.get("poster", ""),
                "pos": round(float(pos), 1),
                "duration": round(float(duration), 1) if duration else existing.get("duration", 0.0),
                "updated_at": int(time.time()),
            }
            self._save()

    def get_position(self, item_id: str) -> float:
        """Return saved resume position in seconds, or 0.0 if none / finished."""
        if not item_id:
            return 0.0
        with self._lock:
            entry = self._data.get(item_id)
            if not entry:
                return 0.0
            pos = float(entry.get("pos", 0.0))
            dur = float(entry.get("duration", 0.0))
            # If watched > 95% or < 10s, don't auto-resume
            if pos < 10.0:
                return 0.0
            if dur > 0 and pos >= dur * 0.95:
                return 0.0
            return pos

    def get_recent(self, limit: int = 30) -> list[dict]:
        """Return recently watched items sorted by most recent first."""
        with self._lock:
            items = list(self._data.values())
        items.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
        return items[:limit]

    def remove(self, item_id: str):
        with self._lock:
            if item_id in self._data:
                del self._data[item_id]
                self._save()


# Global instance
watch_history = WatchHistory()
