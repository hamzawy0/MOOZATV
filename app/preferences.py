"""
MOOZATV — Persistent User Preferences Manager.
Stores language, button theme, AeroGlass mode, and pinned TV apps in
%LOCALAPPDATA%/MOOZATV/preferences.json so choices persist across restarts.
"""
from __future__ import annotations

import json
import threading

from app.history import get_app_data_dir

BUTTON_STYLES = ("aero", "capsule", "neon")
GLASS_MODES = ("acrylic", "mica", "solid")


class PreferencesManager:
    """Thread-safe persistent user settings store."""

    DEFAULTS = {
        "lang": "en",
        "button_style": "aero",
        "glass_mode": "acrylic",
        "pinned_apps": [],
        "skipped_update_version": "",
        "auto_check_updates": True,
    }

    def __init__(self):
        self._file = get_app_data_dir() / "preferences.json"
        self._lock = threading.Lock()
        self._data: dict = dict(self.DEFAULTS)
        self._listeners: list = []
        self._load()

    def _load(self):
        if not self._file.exists():
            return
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, default_val in self.DEFAULTS.items():
                    if k in raw and isinstance(raw[k], type(default_val)):
                        self._data[k] = raw[k]
        except Exception:
            pass
        if self._data.get("lang") not in ("en", "ar"):
            self._data["lang"] = "en"
        if self._data.get("button_style") not in BUTTON_STYLES:
            self._data["button_style"] = "aero"
        if self._data.get("glass_mode") not in GLASS_MODES:
            self._data["glass_mode"] = "acrylic"

    def _save(self):
        try:
            tmp = self._file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._file)
        except Exception:
            pass

    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value):
        changed = False
        with self._lock:
            if self._data.get(key) != value:
                self._data[key] = value
                self._save()
                changed = True
        if changed:
            for cb in list(self._listeners):
                try:
                    cb(key, value)
                except Exception:
                    pass

    @property
    def lang(self) -> str:
        return str(self.get("lang", "en"))

    @property
    def button_style(self) -> str:
        val = str(self.get("button_style", "aero"))
        return val if val in BUTTON_STYLES else "aero"

    def cycle_button_style(self) -> str:
        idx = (BUTTON_STYLES.index(self.button_style) + 1) % len(BUTTON_STYLES)
        nxt = BUTTON_STYLES[idx]
        self.set("button_style", nxt)
        return nxt

    @property
    def glass_mode(self) -> str:
        val = str(self.get("glass_mode", "acrylic"))
        return val if val in GLASS_MODES else "acrylic"

    def cycle_glass_mode(self) -> str:
        idx = (GLASS_MODES.index(self.glass_mode) + 1) % len(GLASS_MODES)
        nxt = GLASS_MODES[idx]
        self.set("glass_mode", nxt)
        return nxt

    def is_pinned(self, app_key: str) -> bool:
        with self._lock:
            return app_key in (self._data.get("pinned_apps") or [])

    def get_pinned(self) -> list[str]:
        with self._lock:
            return list(self._data.get("pinned_apps") or [])

    def toggle_pin(self, app_key: str) -> bool:
        if not app_key:
            return False
        with self._lock:
            pins = list(self._data.get("pinned_apps") or [])
            if app_key in pins:
                pins = [p for p in pins if p != app_key]
                now_pinned = False
            else:
                pins.insert(0, app_key)
                now_pinned = True
            self._data["pinned_apps"] = pins
            self._save()
        for cb in list(self._listeners):
            try:
                cb("pinned_apps", pins)
            except Exception:
                pass
        return now_pinned

    def on_change(self, callback):
        self._listeners.append(callback)


preferences = PreferencesManager()
