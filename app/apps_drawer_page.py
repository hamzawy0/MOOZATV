"""
MOOZATV — Smart TV App Drawer & App Icon Tiles (Apple TV / Android TV Launcher Style).
Displays every streaming provider, live TV pack, and custom playlist as a glossy
squircle TV App tile with real cached website/plugin logos, search, filters, and pinning.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import Qt, Signal, QSize, QObject
from PySide6.QtGui import QColor, QImage, QPixmap, QPainter, QPainterPath, QLinearGradient
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QLineEdit, QScrollArea, QFrame, QGraphicsDropShadowEffect,
)

from app.cache import media_cache
from app.custom_sources import custom_sources, BEIN_LOGO
from app.i18n import i18n
from app.icons import svg_icon
from app.preferences import preferences
from app.widgets import extract_catalog_genres, _round_pixmap

_INSTALLED_PLUGINS_FILE = Path.home() / ".cncverse_bridge" / "installed_plugins.json"
_PLUGIN_ICON_CACHE: tuple[float, dict[str, str]] = (0.0, {})

_DOMAIN_FALLBACKS: dict[str, str] = {
    "akwam": "akwam.to",
    "cimaclub": "cimaclub.top",
    "cimanow": "cimanow.cc",
    "wecima": "wecima.film",
    "mycima": "wecima.film",
    "faselhd": "faselhd.io",
    "shahid4u": "shahid4u.net",
    "topcinema": "topcinema.cam",
    "egydead": "egydead.fyi",
    "egybest": "egybest.org",
    "alooytv": "alooytv.tv",
    "lodynet": "lodynet.watch",
    "viu": "viu.com",
    "youtube": "youtube.com",
    "witanime": "witanime.cyou",
    "anime4up": "anime4up.rest",
    "animerco": "animerco.org",
    "yacinetv": "yacinetv.app",
    "tvgarden": "tv.garden",
}

_TV_PALETTES: list[tuple[str, str, str]] = [
    ("#8b5cf6", "#4f46e5", "#8b5cf6"),
    ("#ec4899", "#9333ea", "#ec4899"),
    ("#ef4444", "#b91c1c", "#ef4444"),
    ("#10b981", "#047857", "#10b981"),
    ("#06b6d4", "#2563eb", "#06b6d4"),
    ("#f59e0b", "#ea580c", "#f59e0b"),
    ("#3b82f6", "#1d4ed8", "#3b82f6"),
    ("#14b8a6", "#0f766e", "#14b8a6"),
    ("#a855f7", "#ec4899", "#a855f7"),
    ("#6366f1", "#0ea5e9", "#6366f1"),
]


class _IconLoadSignal(QObject):
    loaded = Signal(bytes)


def _norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _get_installed_plugin_icons() -> dict[str, str]:
    global _PLUGIN_ICON_CACHE
    try:
        if not _INSTALLED_PLUGINS_FILE.exists():
            return {}
        mtime = _INSTALLED_PLUGINS_FILE.stat().st_mtime
        if mtime == _PLUGIN_ICON_CACHE[0] and _PLUGIN_ICON_CACHE[1]:
            return _PLUGIN_ICON_CACHE[1]
        raw = json.loads(_INSTALLED_PLUGINS_FILE.read_text(encoding="utf-8"))
        mapping: dict[str, str] = {}
        if isinstance(raw, list):
            for p in raw:
                ico = str(p.get("iconUrl") or "").strip().replace("%size%", "128")
                if not ico:
                    continue
                for field in ("internalName", "displayName", "name"):
                    val = _norm_key(str(p.get(field) or ""))
                    if val:
                        mapping[val] = ico
                        if val.endswith("provider"):
                            mapping[val[:-8]] = ico
        _PLUGIN_ICON_CACHE = (mtime, mapping)
        return mapping
    except Exception:
        return {}


def resolve_catalog_icon_url(cat: dict) -> str:
    """Resolve the official icon/logo URL for any Bridge plugin, M3U, Addon, or built-in pack."""
    if cat.get("icon"):
        return str(cat["icon"])
    cid = str(cat.get("id") or "")
    if cid == "moozatv_bein":
        return BEIN_LOGO
    if cid == "moozatv_yallashoot":
        return "__yalla_crest__"
    if cid.startswith("m3u_iptvorg_"):
        return "https://www.google.com/s2/favicons?domain=iptv-org.github.io&sz=128"

    # Custom user M3U or Addon: derive logo from source URL domain or addon manifest
    if cid.startswith("m3u_"):
        entries = custom_sources.get_all_custom_entries().get("m3u_lists", [])
        match = next((m for m in entries if m.get("id") == cid), None)
        if match and match.get("url"):
            host = urlparse(str(match["url"])).netloc
            if host and "." in host:
                return f"https://www.google.com/s2/favicons?domain={host}&sz=128"
    if cid.startswith("addon_"):
        aid = cid.split("::", 1)[0]
        man = custom_sources._addon_cache.get(aid) or {}
        if man.get("logo"):
            return str(man["logo"])
        addons = custom_sources.get_all_custom_entries().get("addons", [])
        match = next((a for a in addons if a.get("id") == aid), None)
        if match and match.get("base_url"):
            host = urlparse(str(match["base_url"])).netloc
            if host and "." in host:
                return f"https://www.google.com/s2/favicons?domain={host}&sz=128"

    # CNCVerse Bridge plugin catalog: e.g. 'cnc_Akwam_other' -> 'akwam'
    icons_map = _get_installed_plugin_icons()
    core = re.sub(r"^cnc_(?:unknown_)?", "", cid, flags=re.I)
    core = re.sub(r"_(?:other|tv|movie|series|anime|live)$", "", core, flags=re.I)
    nk = _norm_key(core)
    if nk in icons_map:
        return icons_map[nk]
    title_nk = _norm_key(clean_app_title(cat))
    if title_nk in icons_map:
        return icons_map[title_nk]

    for key, dom in _DOMAIN_FALLBACKS.items():
        if key in nk or key in title_nk:
            return f"https://www.google.com/s2/favicons?domain={dom}&sz=128"
    return ""


def render_yalla_crest_pixmap(size: int, radius: int = 18) -> QPixmap:
    """Render a crisp custom emerald-gold stadium soccer emblem for Today's Matches."""
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, size * 2, size * 2)
    grad.setColorAt(0.0, QColor("#10b981"))
    grad.setColorAt(0.55, QColor("#059669"))
    grad.setColorAt(1.0, QColor("#064e3b"))

    path = QPainterPath()
    path.addRoundedRect(2, 2, size * 2 - 4, size * 2 - 4, radius * 2, radius * 2)
    p.fillPath(path, grad)

    ball = svg_icon("matches", "#ffffff", int(size * 1.15)).pixmap(int(size * 1.15), int(size * 1.15))
    bx = (size * 2 - ball.width()) // 2
    by = (size * 2 - ball.height()) // 2
    p.drawPixmap(bx, by, ball)
    p.end()

    pix.setDevicePixelRatio(2.0)
    return pix


def clean_app_title(cat: dict) -> str:
    """Return a clean TV app display name without noisy '(other)'/'(tv)' suffixes."""
    raw = str(cat.get("name") or cat.get("id") or "").strip()
    cleaned = re.sub(r"\s*\((?:other|tv|movie|series|live)\)\s*$", "", raw, flags=re.I)
    cleaned = re.sub(r"^[📺⚽🔗🎬]+\s*", "", cleaned).strip()
    return cleaned or raw


def app_monogram(title: str) -> str:
    """Build a crisp 1–2 character monogram for the TV squircle icon."""
    words = [w for w in re.split(r"[\s\-_•()/]+", title) if w]
    alpha_words = [re.sub(r"[^\w\u0600-\u06FF]", "", w) for w in words]
    alpha_words = [w for w in alpha_words if w]
    if not alpha_words:
        return "TV"
    first = alpha_words[0]
    if re.search(r"[\u0600-\u06FF]", first):
        if len(alpha_words) >= 2 and re.search(r"[\u0600-\u06FF]", alpha_words[1]):
            return f"{first[0]} {alpha_words[1][0]}"
        return first[:2]
    if len(alpha_words) >= 2:
        return (alpha_words[0][0] + alpha_words[1][0]).upper()
    return first[:2].upper()


def pick_app_palette(cat: dict) -> tuple[str, str, str]:
    """Select a curated brand-aware gradient palette for a catalog."""
    blob = f"{cat.get('id', '')} {cat.get('name', '')}".lower()
    ctype = str(cat.get("type", "")).lower()
    if any(k in blob for k in ("bein", "yalla", "sport", "match", "kora", "ملعب", "مباريات")):
        return ("#10b981", "#047857", "#10b981")
    if any(k in blob for k in ("cimanow", "cima", "netflix", "wecima", "mycima", "topcinema", "fasel")):
        return ("#ef4444", "#9333ea", "#ef4444")
    if any(k in blob for k in ("anime", "toon", "cartoon", "carateen", "witanime", "أنمي", "كرتون")):
        return ("#ec4899", "#8b5cf6", "#ec4899")
    if ctype in ("tv", "live") or any(k in blob for k in ("iptv", "live", "yacine", "syria", "tvgarden")):
        return ("#06b6d4", "#2563eb", "#06b6d4")
    if any(k in blob for k in ("shahid", "viu", "oscar", "watch")):
        return ("#f59e0b", "#db2777", "#f59e0b")
    digest = hashlib.md5(str(cat.get("id", "")).encode("utf-8")).digest()[0]
    return _TV_PALETTES[digest % len(_TV_PALETTES)]


def _bind_async_squircle_logo(owner: QWidget, label: QLabel, icon_url: str, px: int, radius: int):
    """Attach cached/async website or plugin logo onto *label*, keeping monogram fallback if unavailable."""
    if not icon_url:
        return
    if icon_url == "__yalla_crest__":
        label.setText("")
        label.setPixmap(render_yalla_crest_pixmap(px, radius))
        return

    def apply_bytes(data: bytes):
        img = QImage()
        if img.loadFromData(data) and img.width() >= 12 and img.height() >= 12:
            label.setText("")
            label.setPixmap(_round_pixmap(QPixmap.fromImage(img), px - 4, px - 4, max(8, radius - 2)))

    cached = media_cache.get_poster_cached(icon_url)
    if cached is not None:
        apply_bytes(cached)
        return

    sig = _IconLoadSignal(owner)
    sig.loaded.connect(apply_bytes)
    owner._ico_sig = sig

    def task():
        try:
            data = media_cache.fetch_poster(icon_url)
            if data:
                sig.loaded.emit(data)
        except Exception:
            pass

    media_cache.poster_pool.submit(task)


class MiniAppLaunchTile(QFrame):
    """Compact Smart TV app icon tile for the Home Launcher quick-launch row."""

    clicked = Signal(dict)

    TILE_W = 114
    TILE_H = 118

    def __init__(self, cat: dict):
        super().__init__()
        self.cat = cat
        self.setObjectName("AppTileCard")
        self.setFixedSize(self.TILE_W, self.TILE_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        c0, c1, _ = pick_app_palette(cat)
        title = clean_app_title(cat)
        mono = app_monogram(title)
        is_unread = custom_sources.is_unread_catalog(str(cat.get("id", "")))

        if is_unread:
            self.setStyleSheet(
                "QFrame#AppTileCard { background: rgba(16, 185, 129, 0.16); border: 1.5px solid #10b981; border-radius: 20px; }"
                "QFrame#AppTileCard:hover { background: rgba(16, 185, 129, 0.28); border-color: #6ee7b7; }"
            )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(6)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_sq = QLabel(mono)
        self.icon_sq.setFixedSize(56, 56)
        self.icon_sq.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_sq.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {c0}, stop:1 {c1});"
            "border: 1.5px solid rgba(255, 255, 255, 0.36);"
            "border-radius: 16px; color: #ffffff; font-size: 17px; font-weight: 800;"
        )
        lay.addWidget(self.icon_sq, 0, Qt.AlignmentFlag.AlignCenter)
        _bind_async_squircle_logo(self, self.icon_sq, resolve_catalog_icon_url(cat), 56, 16)

        name_lbl = QLabel(title)
        name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_lbl.setWordWrap(False)
        fm = name_lbl.fontMetrics()
        name_lbl.setText(fm.elidedText(title, Qt.TextElideMode.ElideRight, self.TILE_W - 16))
        name_lbl.setStyleSheet("color: #f0f3ff; font-size: 11px; font-weight: 700; background: transparent;")
        lay.addWidget(name_lbl)

        self.setToolTip(f"{title} — {i18n.t('open_channels_tip')}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.cat)
        super().mousePressEvent(event)


class AppTileCard(QFrame):
    """Full-size Android TV / Apple TV App Drawer tile with real website logo, badge, and pin button."""

    clicked = Signal(dict)
    pin_toggled = Signal(str, bool)

    CARD_W = 178
    CARD_H = 176

    def __init__(self, cat: dict):
        super().__init__()
        self.cat = cat
        self.cat_key = custom_sources.cat_key(cat)
        self.setObjectName("AppTileCard")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        c0, c1, _ = pick_app_palette(cat)
        title = clean_app_title(cat)
        mono = app_monogram(title)
        cid = str(cat.get("id", ""))
        is_unread = custom_sources.is_unread_catalog(cid)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 5)
        shadow.setColor(QColor("#10b981") if is_unread else QColor(0, 0, 0, 115))
        self.setGraphicsEffect(shadow)

        if is_unread:
            self.setStyleSheet(
                "QFrame#AppTileCard { background: rgba(16, 185, 129, 0.16); border: 1.5px solid #10b981; border-radius: 20px; }"
                "QFrame#AppTileCard:hover { background: rgba(16, 185, 129, 0.28); border-color: #6ee7b7; }"
            )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(7)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Glossy Squircle TV App Icon (loads official website/plugin logo!)
        self.icon_sq = QLabel(mono)
        self.icon_sq.setFixedSize(72, 72)
        self.icon_sq.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_sq.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {c0}, stop:1 {c1});"
            "border: 1.5px solid rgba(255, 255, 255, 0.40);"
            "border-radius: 20px; color: #ffffff; font-size: 22px; font-weight: 800; letter-spacing: 0.5px;"
        )
        lay.addWidget(self.icon_sq, 0, Qt.AlignmentFlag.AlignCenter)
        _bind_async_squircle_logo(self, self.icon_sq, resolve_catalog_icon_url(cat), 72, 20)

        # App Name
        name_lbl = QLabel(title)
        name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_lbl.setWordWrap(True)
        name_lbl.setMaximumHeight(36)
        name_lbl.setStyleSheet("color: #f8faff; font-size: 13px; font-weight: 800; background: transparent;")
        lay.addWidget(name_lbl)

        # Subtitle badge (NEW / Sections count / LIVE / VOD)
        genres_n = len(extract_catalog_genres(cat))
        ctype = str(cat.get("type", "")).lower()
        if is_unread:
            sub_txt = i18n.t("new_badge")
            sub_css = "background: #10b981; color: #052e16; border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 800;"
        elif genres_n > 1:
            sub_txt = i18n.t("sections_badge", count=genres_n)
            sub_css = "background: rgba(155, 89, 240, 0.20); color: #e2d4ff; border: 1px solid rgba(155,89,240,0.38); border-radius: 8px; padding: 2px 9px; font-size: 10px; font-weight: 700;"
        elif ctype in ("tv", "live"):
            sub_txt = "● " + i18n.t("live_badge")
            sub_css = "background: rgba(6, 182, 212, 0.18); color: #67e8f9; border: 1px solid rgba(6,182,212,0.38); border-radius: 8px; padding: 2px 9px; font-size: 10px; font-weight: 700;"
        else:
            sub_txt = i18n.t("vod_badge")
            sub_css = "background: rgba(255, 255, 255, 0.07); color: #aeb6d0; border-radius: 8px; padding: 2px 9px; font-size: 10px; font-weight: 600;"

        badge = QLabel(sub_txt)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(sub_css)
        lay.addWidget(badge, 0, Qt.AlignmentFlag.AlignCenter)

        # Floating Pin ★ button at top-right corner
        self.btn_pin = QPushButton(self)
        self.btn_pin.setFixedSize(28, 28)
        self.btn_pin.move(self.CARD_W - 36, 8)
        self.btn_pin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pin.clicked.connect(self._on_pin_clicked)
        self.sync_pin_icon()
        self.btn_pin.raise_()

    def sync_pin_icon(self):
        pinned = preferences.is_pinned(self.cat_key)
        if pinned:
            self.btn_pin.setIcon(svg_icon("star", "#fbbf24", 15))
            self.btn_pin.setToolTip(i18n.t("unpin_app"))
            self.btn_pin.setStyleSheet(
                "QPushButton { background: rgba(251, 191, 36, 0.22); border: 1px solid rgba(251, 191, 36, 0.72); border-radius: 14px; }"
                "QPushButton:hover { background: rgba(251, 191, 36, 0.38); }"
            )
        else:
            self.btn_pin.setIcon(svg_icon("star_outline", "#cbd5e1", 14))
            self.btn_pin.setToolTip(i18n.t("pin_app"))
            self.btn_pin.setStyleSheet(
                "QPushButton { background: rgba(12, 15, 28, 0.62); border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 14px; }"
                "QPushButton:hover { background: rgba(251, 191, 36, 0.28); border-color: #fbbf24; }"
            )
        self.btn_pin.setIconSize(QSize(14, 14))

    def _on_pin_clicked(self):
        state = preferences.toggle_pin(self.cat_key)
        self.sync_pin_icon()
        self.pin_toggled.emit(self.cat_key, state)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.cat)
        super().mousePressEvent(event)


class AppsDrawerPage(QWidget):
    """Smart TV App Drawer displaying all platforms & live channel packs as app tiles."""

    app_launched = Signal(dict)
    add_source_requested = Signal()
    pins_changed = Signal()

    def __init__(self):
        super().__init__()
        self._catalogs: list[dict] = []
        self._filter_mode: str = "all"
        self._last_cols: int = 0
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 14)
        root.setSpacing(14)

        # ── AeroGlass Hero Banner ────────────────────────────────────────
        hero = QFrame()
        hero.setStyleSheet(
            "QFrame { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 rgba(139, 92, 246, 0.20), stop:0.6 rgba(59, 130, 246, 0.12), stop:1 rgba(16, 185, 129, 0.10));"
            "border: 1px solid rgba(255, 255, 255, 0.16); border-radius: 18px; }"
        )
        h_lay = QHBoxLayout(hero)
        h_lay.setContentsMargins(20, 14, 20, 14)
        h_lay.setSpacing(14)

        ico_lbl = QLabel()
        ico_lbl.setPixmap(svg_icon("apps", "#d8b4fe", 32).pixmap(32, 32))
        ico_lbl.setStyleSheet("background: transparent; border: none;")
        h_lay.addWidget(ico_lbl)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(2)
        self.title_lbl = QLabel(i18n.t("all_apps_title"))
        self.title_lbl.setStyleSheet("font-size: 20px; font-weight: 800; color: #ffffff; background: transparent; border: none;")
        txt_col.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(i18n.t("apps_subtitle"))
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #cbd5e1; background: transparent; border: none;")
        txt_col.addWidget(self.sub_lbl)
        h_lay.addLayout(txt_col, 1)

        self.btn_add_app = QPushButton("  " + i18n.t("add_new_app"))
        self.btn_add_app.setObjectName("ConnectBtn")
        self.btn_add_app.setIcon(svg_icon("plus", "#ffffff", 17))
        self.btn_add_app.setIconSize(QSize(17, 17))
        self.btn_add_app.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_app.clicked.connect(self.add_source_requested.emit)
        h_lay.addWidget(self.btn_add_app)
        root.addWidget(hero)

        # ── Search + Smart Filter Pills ──────────────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_apps"))
        self.search_input.setMaximumWidth(340)
        self.search_input.textChanged.connect(lambda _: self._render_grid())
        bar.addWidget(self.search_input)

        self._pill_btns: dict[str, QPushButton] = {}
        for key, tkey in [
            ("all", "filter_all"),
            ("pinned", "filter_pinned"),
            ("movie", "filter_movie"),
            ("series", "filter_series"),
            ("anime", "filter_anime"),
            ("tv", "filter_live"),
            ("new", "filter_new"),
        ]:
            b = QPushButton(i18n.t(tkey))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self._set_filter(k))
            self._pill_btns[key] = b
            bar.addWidget(b)

        bar.addStretch()
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet("color: #9aa1bc; font-size: 12px; font-weight: 700; background: transparent;")
        bar.addWidget(self.count_lbl)
        self._style_pills()
        root.addLayout(bar)

        # ── Scrollable TV App Icon Grid ──────────────────────────────────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(2, 4, 2, 18)
        self.grid.setSpacing(16)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.scroll.setWidget(self.grid_host)
        root.addWidget(self.scroll, 1)

    def _style_pills(self):
        for k, b in self._pill_btns.items():
            if k == self._filter_mode:
                b.setObjectName("TopNavPillActive")
            else:
                b.setObjectName("TopNavPill")
            b.style().unpolish(b)
            b.style().polish(b)

    def _set_filter(self, mode: str):
        self._filter_mode = mode
        self._style_pills()
        self.scroll.verticalScrollBar().setValue(0)
        self._render_grid()

    def set_catalogs(self, catalogs: list[dict]):
        self._catalogs = list(catalogs)
        self._render_grid()

    def _filtered_catalogs(self) -> list[dict]:
        from app.home_page import HomePage

        q = self.search_input.text().strip().lower()
        pins = preferences.get_pinned()
        pin_rank = {k: i for i, k in enumerate(pins)}

        matched: list[dict] = []
        for c in self._catalogs:
            cid = str(c.get("id", ""))
            ckey = custom_sources.cat_key(c)
            name = clean_app_title(c).lower()
            if q and q not in name and q not in cid.lower():
                continue
            if self._filter_mode == "pinned" and ckey not in pin_rank:
                continue
            if self._filter_mode == "new" and not custom_sources.is_unread_catalog(cid):
                continue
            if self._filter_mode in ("movie", "series", "anime", "tv"):
                if not HomePage._match_catalog_and_genre(c, self._filter_mode)[0]:
                    continue
            matched.append(c)

        matched.sort(key=lambda c: (0, pin_rank[custom_sources.cat_key(c)]) if custom_sources.cat_key(c) in pin_rank else (1, 0))
        return matched

    def _calc_cols(self) -> int:
        avail = self.scroll.viewport().width() or max(820, self.width() - 60)
        return max(3, avail // (AppTileCard.CARD_W + 16))

    def _render_grid(self):
        while self.grid.count():
            ch = self.grid.takeAt(0)
            w = ch.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        items = self._filtered_catalogs()
        self.count_lbl.setText(f"{len(items)}")
        cols = self._calc_cols()
        self._last_cols = cols

        for idx, cat in enumerate(items):
            tile = AppTileCard(cat)
            tile.clicked.connect(self.app_launched.emit)
            tile.pin_toggled.connect(self._on_pin_toggled)
            self.grid.addWidget(tile, idx // cols, idx % cols)

    def _on_pin_toggled(self, _key: str, _state: bool):
        self._render_grid()
        self.pins_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        new_cols = self._calc_cols()
        if new_cols != self._last_cols and self._catalogs:
            self._render_grid()

    def retranslate(self):
        self.title_lbl.setText(i18n.t("all_apps_title"))
        self.sub_lbl.setText(i18n.t("apps_subtitle"))
        self.btn_add_app.setText("  " + i18n.t("add_new_app"))
        self.search_input.setPlaceholderText(i18n.t("search_apps"))
        for key, tkey in [
            ("all", "filter_all"),
            ("pinned", "filter_pinned"),
            ("movie", "filter_movie"),
            ("series", "filter_series"),
            ("anime", "filter_anime"),
            ("tv", "filter_live"),
            ("new", "filter_new"),
        ]:
            self._pill_btns[key].setText(i18n.t(tkey))
        self._style_pills()
        self._render_grid()
