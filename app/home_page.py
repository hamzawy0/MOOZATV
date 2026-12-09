"""
MOOZATV — Home Feed & Smart Filter Page.
Displays the latest additions from every active channel/provider with:
  - Category filter pills (All, Movies, Series, Anime, Live TV) + Source picker
  - Smooth horizontal shelves with ◀ / ▶ scroll buttons + horizontal scrollbar + wheel
  - Full multi-row grid automatically when filtering a specific source!
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import Qt, Signal, QTimer, QSize
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QComboBox, QLineEdit, QGridLayout,
)

from app.apps_drawer_page import MiniAppLaunchTile
from app.client import BridgeClient, run_async
from app.custom_sources import custom_sources
from app.history import watch_history
from app.i18n import i18n
from app.icons import svg_icon
from app.preferences import preferences
from app.widgets import PosterCard, extract_catalog_genres, clean_genre_label


class _OverlayShelfStrip(QWidget):
    """Edge-to-edge horizontal shelf with floating translucent ‹ / › overlay arrows."""

    def __init__(self, hscroll: QScrollArea, scroll_fn, step_px: int = 580):
        super().__init__()
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._hscroll = hscroll
        self._scroll_fn = scroll_fn
        self._step = step_px

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(hscroll)

        arrow_css = (
            "QPushButton {"
            "  background: rgba(8, 10, 20, 0.54);"
            "  border: 1px solid rgba(255, 255, 255, 0.20);"
            "  border-radius: 21px;"
            "  color: rgba(255, 255, 255, 0.92);"
            "  font-size: 24px; font-weight: 700; padding-bottom: 3px;"
            "}"
            "QPushButton:hover {"
            "  background: rgba(15, 18, 34, 0.88);"
            "  border: 1.5px solid rgba(255, 255, 255, 0.65);"
            "  color: #ffffff;"
            "}"
            "QPushButton:pressed { background: rgba(155, 89, 240, 0.78); }"
        )
        self.btn_left = QPushButton("‹", self)
        self.btn_left.setFixedSize(42, 68)
        self.btn_left.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_left.setStyleSheet(arrow_css)

        self.btn_right = QPushButton("›", self)
        self.btn_right.setFixedSize(42, 68)
        self.btn_right.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_right.setStyleSheet(arrow_css)

        if i18n.is_rtl:
            self.btn_left.clicked.connect(lambda: self._scroll_fn(self._hscroll, self._step))
            self.btn_right.clicked.connect(lambda: self._scroll_fn(self._hscroll, -self._step))
        else:
            self.btn_left.clicked.connect(lambda: self._scroll_fn(self._hscroll, -self._step))
            self.btn_right.clicked.connect(lambda: self._scroll_fn(self._hscroll, self._step))

        self.btn_left.raise_()
        self.btn_right.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        h = max(68, self._hscroll.height() - 18)
        y = max(6, (h - self.btn_left.height()) // 2)
        self.btn_left.move(8, y)
        self.btn_right.move(max(8, self.width() - self.btn_right.width() - 8), y)
        self.btn_left.raise_()
        self.btn_right.raise_()


class HorizontalShelfScroll(QScrollArea):
    """QScrollArea that translates Shift+Wheel (or wheel when horizontal) smoothly."""

    def wheelEvent(self, event):
        hbar = self.horizontalScrollBar()
        if hbar and hbar.maximum() > 0:
            dx = event.angleDelta().x()
            dy = event.angleDelta().y()
            if dx != 0:
                delta = dx if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else -dx
                hbar.setValue(hbar.value() + delta)
                event.accept()
                return
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and dy != 0:
                hbar.setValue(hbar.value() - dy)
                event.accept()
                return
        super().wheelEvent(event)


class HomePage(QWidget):
    """Home dashboard showing latest releases per channel + smart filters."""

    item_clicked = Signal(dict)
    item_clicked_with_context = Signal(dict, list, int)
    see_all_catalog = Signal(dict)
    see_all_catalog_with_genre = Signal(dict, object)
    search_requested = Signal(str)
    favorite_toggled = Signal(dict, bool)
    open_apps_drawer = Signal()

    def __init__(self):
        super().__init__()
        self._client: BridgeClient | None = None
        self._catalogs: list[dict] = []
        self._type_filter: str = "all"
        self._source_filter: str = "all"
        self._feed_token: int = 0
        self._pending_cats: list[tuple[dict, str | None]] = []
        self._batch_pos: int = 0
        self._loading_batch: bool = False
        self._force_fresh: bool = False
        self._footer_w: QWidget | None = None
        self._has_rendered_shelves: bool = False
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        # ── Top Search + Header ──────────────────────────────────────────
        top = QHBoxLayout()
        top.setSpacing(10)
        self.title_lbl = QLabel(i18n.t("latest_from_channels"))
        self.title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #f0f0f8; background: transparent;")
        top.addWidget(self.title_lbl, 1)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.search_input.setMaximumWidth(360)
        self.search_input.returnPressed.connect(lambda: self.search_requested.emit(self.search_input.text()))
        top.addWidget(self.search_input)

        self.btn_search = QPushButton()
        self.btn_search.setObjectName("SearchBtn")
        self.btn_search.setIcon(svg_icon("search", "#ffffff", 18))
        self.btn_search.clicked.connect(lambda: self.search_requested.emit(self.search_input.text()))
        top.addWidget(self.btn_search)
        root.addLayout(top)

        # ── Smart Filter Pills Row ───────────────────────────────────────
        filters = QHBoxLayout()
        filters.setSpacing(8)

        self.btn_apps_shortcut = QPushButton("  " + i18n.t("apps_drawer"))
        self.btn_apps_shortcut.setObjectName("ConnectBtn")
        self.btn_apps_shortcut.setIcon(svg_icon("apps", "#ffffff", 16))
        self.btn_apps_shortcut.setIconSize(QSize(16, 16))
        self.btn_apps_shortcut.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apps_shortcut.clicked.connect(self.open_apps_drawer.emit)
        filters.addWidget(self.btn_apps_shortcut)

        self._pill_btns: dict[str, QPushButton] = {}
        for key, label_key in [
            ("all", "filter_all"),
            ("movie", "filter_movie"),
            ("series", "filter_series"),
            ("anime", "filter_anime"),
            ("tv", "filter_live"),
        ]:
            btn = QPushButton(i18n.t(label_key))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self._set_type_filter(k))
            self._pill_btns[key] = btn
            filters.addWidget(btn)

        filters.addSpacing(12)
        self.lbl_src = QLabel(i18n.t("filter_source"))
        self.lbl_src.setStyleSheet("color: #8b8fa8; font-size: 12px; font-weight: 600; background: transparent;")
        filters.addWidget(self.lbl_src)

        self.source_combo = QComboBox()
        self.source_combo.setObjectName("PlayerCombo")
        self.source_combo.setMinimumWidth(240)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        filters.addWidget(self.source_combo)

        filters.addStretch()
        self._style_pills()
        root.addLayout(filters)

        # ── Vertical Scroll of Channel Shelves / Grid ────────────────────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_vertical_scroll)
        self.scroll.verticalScrollBar().rangeChanged.connect(lambda _mn, _mx: self._check_scroll_need_more())
        self.container = QWidget()
        self.shelves_layout = QVBoxLayout(self.container)
        self.shelves_layout.setContentsMargins(0, 4, 0, 12)
        self.shelves_layout.setSpacing(20)
        self.shelves_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def _style_pills(self):
        for key, btn in self._pill_btns.items():
            active = (key == self._type_filter)
            btn.setObjectName("TopNavPillActive" if active else "TopNavPill")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def set_data(self, client: BridgeClient, catalogs: list[dict], force_fresh: bool = False):
        self._client = client
        self._catalogs = catalogs
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem(i18n.t("all_sources"), "all")
        for c in catalogs:
            name = c.get("name") or c.get("id") or ""
            ctype = c.get("type") or ""
            cid = str(c.get("id", ""))
            prefix = "🆕 " if custom_sources.is_unread_catalog(cid) else ""
            self.source_combo.addItem(f"{prefix}{name} ({ctype})", f"{ctype}::{cid}")
        self.source_combo.blockSignals(False)
        self.load_feed(force_fresh=force_fresh)

    def _set_type_filter(self, key: str):
        self._type_filter = key
        self._style_pills()
        self.scroll.verticalScrollBar().setValue(0)
        self.load_feed()

    def show_source(self, cat: dict):
        """Programmatically switch Home into a specific Library's WATCH IT category-shelf view."""
        target_key = f"{cat.get('type', '')}::{cat.get('id', '')}"
        idx = self.source_combo.findData(target_key)
        if idx >= 0:
            self.source_combo.blockSignals(True)
            self.source_combo.setCurrentIndex(idx)
            self.source_combo.blockSignals(False)
        self._source_filter = target_key
        self.scroll.verticalScrollBar().setValue(0)
        self.load_feed()

    def _on_source_changed(self, _):
        self._source_filter = self.source_combo.currentData() or "all"
        self.scroll.verticalScrollBar().setValue(0)
        self.load_feed()

    @staticmethod
    def _match_catalog_and_genre(cat: dict, type_filter: str) -> tuple[bool, str | None]:
        """Classify Bridge 'other'/'tv' and custom catalogs accurately for Smart Filters."""
        if type_filter == "all":
            return (True, None)

        t = (cat.get("type") or "").lower()
        cid = str(cat.get("id") or "").lower()
        name = str(cat.get("name") or "").lower()
        blob = f"{cid} {name}"
        genres = extract_catalog_genres(cat)

        def pick_genre(priority_keys: tuple[str, ...]) -> str | None:
            for pk in priority_keys:
                for g in genres:
                    if pk in g.lower():
                        return g
            return None

        is_pure_anime = any(k in blob for k in (
            "anime", "animerco", "witanime", "toon", "cartoon", "carateen", "أنمي", "انمي", "كرتون",
        )) or t == "anime"

        is_live_tv = t in ("tv", "live", "channel") or any(k in blob for k in (
            "fullmatch", "syrialive", "iptv", "allott", "jiotv", "bein", "yalla",
            "yacine", "tvgarden", "famelack", "m3uplayer", "direct", "بث مباشر", "مباريات",
        ))

        is_utility = any(k in blob for k in ("_rate_", "تقييم الإضافات", "youtube"))

        if type_filter == "tv":
            if is_live_tv:
                return (True, None)
            if any("بث" in g and "مباشر" in g for g in genres):
                return (True, pick_genre(("البث المباشر",)))
            return (False, None)

        if type_filter == "anime":
            if is_pure_anime:
                return (True, None)
            ag = pick_genre(("أفلام انمي", "أفلام أنمي", "الافلام الانيميشن", "انيميشن", "مسلسلات أنمي", "انمي", "أنمي", "anime", "كرتون"))
            return (True, ag) if ag else (False, None)

        if is_live_tv or is_utility:
            return (False, None)

        if type_filter == "movie":
            if t == "movie":
                return (True, None)
            mg = pick_genre((
                "أحدث الأفلام", "احدث الافلام", "افلام جديد", "أفلام جديد", "أفلام عربية", "أفلام عربي",
                "أفلام أجنب", "أفلام هندي", "افلام تركية", "latest movie", "أفلام", "افلام", "movies", "movie",
            ))
            if mg and not is_pure_anime:
                return (True, mg)
            if is_pure_anime:
                return (False, None)
            if any(k in blob for k in ("alooy", "3isk", "قصة عشق", "_2_", "عشق 2", "krmzy", "قرمزي", "asia2tv", "viu", "bristege")):
                return (False, None)
            if t == "other" and not any("مسلسل" in g.lower() for g in genres):
                return (True, None)
            return (False, None)

        if type_filter == "series":
            if is_pure_anime:
                return (False, None)
            if t == "series":
                return (True, None)
            sg = pick_genre((
                "أحدث المسلسلات", "احدث المسلسلات", "مسلسلات جديد", "أحدث الحلقات", "آخر الحلقات", "اخر الحلقات",
                "latest series", "مسلسلات رمضان", "رمضان", "مسلسلات عربي", "مسلسلات عربية",
                "مسلسلات", "حلقات", "دراما", "series", "drama", "episodes",
            ))
            if sg:
                return (True, sg)
            if any(k in blob for k in ("moviebox", "ofcmovies", "kinogo", "egydead", "aflaam")):
                return (False, None)
            if t == "other":
                return (True, None)
            return (False, None)

        return (False, None)

    def _matching_catalogs(self) -> list[tuple[dict, str | None]]:
        cats = self._catalogs
        if self._source_filter != "all" and "::" in self._source_filter:
            t, cid = self._source_filter.split("::", 1)
            return [(c, None) for c in cats if c.get("type") == t and c.get("id") == cid]

        def is_tail_custom(c: dict) -> bool:
            cid = str(c.get("id", ""))
            return custom_sources.is_user_added_catalog(cid) or custom_sources.is_unread_catalog(cid)

        tail_custom = [(c, None) for c in cats if is_tail_custom(c) and self._match_catalog_and_genre(c, self._type_filter)[0]]

        if self._type_filter == "all":
            base = [(c, None) for c in cats if not is_tail_custom(c)]
            return base + tail_custom

        head: list[tuple[dict, str | None]] = []
        for c in cats:
            if is_tail_custom(c):
                continue
            ok, g = self._match_catalog_and_genre(c, self._type_filter)
            if ok:
                head.append((c, g))
        return head + tail_custom

    def _clear_shelves(self):
        self._footer_w = None
        self._has_rendered_shelves = False
        while self.shelves_layout.count():
            ch = self.shelves_layout.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

    def load_feed(self, force_fresh: bool = False):
        if not self._client or not self._catalogs:
            return
        self._feed_token += 1
        self._force_fresh = force_fresh
        self._clear_shelves()
        cats = self._matching_catalogs()
        self._pending_cats = cats
        self._batch_pos = 0
        self._loading_batch = False

        if not cats:
            lbl = QLabel("—")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("color: #8b8fa8; padding: 40px;")
            self.shelves_layout.addWidget(lbl)
            return

        if self._source_filter != "all":
            cat, g = cats[0]
            self._load_single_source_view(cat, use_cache=not force_fresh, genre=g)
            return

        # Smart TV Home Launcher Top Rows (Apps Dock + Continue Watching)
        if self._catalogs:
            self.shelves_layout.addWidget(self._make_apps_launcher_row(cats))
        if self._type_filter == "all":
            cw = self._make_continue_watching_row()
            if cw is not None:
                self.shelves_layout.addWidget(cw)

        self._load_next_batch(use_cache=not force_fresh)

    def _make_apps_launcher_row(self, matched_cats: list[tuple[dict, str | None]]) -> QWidget:
        """Apple TV / Android TV top row of glossy squircle app icons."""
        box = QFrame()
        box.setStyleSheet(
            "QFrame#AppsHeroBox { background: rgba(255, 255, 255, 0.035); border: 1px solid rgba(255, 255, 255, 0.11); border-radius: 18px; }"
        )
        box.setObjectName("AppsHeroBox")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(svg_icon("apps", "#c4b5fd", 20).pixmap(20, 20))
        ico.setStyleSheet("background: transparent;")
        hdr.addWidget(ico)

        lbl = QLabel(i18n.t("your_apps"))
        lbl.setStyleSheet("font-size: 16px; font-weight: 800; color: #f5f7ff; background: transparent;")
        hdr.addWidget(lbl, 1)

        btn_drawer = QPushButton(i18n.t("open_app_drawer", count=len(self._catalogs)))
        btn_drawer.setObjectName("BackBtn")
        btn_drawer.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_drawer.clicked.connect(self.open_apps_drawer.emit)
        hdr.addWidget(btn_drawer)
        lay.addLayout(hdr)

        # Order: pinned apps first, then matched catalogs (up to 22 quick tiles)
        pins = preferences.get_pinned()
        pin_rank = {k: idx for idx, k in enumerate(pins)}
        raw_list = [c for c, _ in matched_cats]
        ordered = sorted(
            raw_list,
            key=lambda c: (0, pin_rank[custom_sources.cat_key(c)]) if custom_sources.cat_key(c) in pin_rank else (1, 0),
        )[:22]

        hscroll = HorizontalShelfScroll()
        hscroll.setLayoutDirection(Qt.LayoutDirection.RightToLeft if i18n.is_rtl else Qt.LayoutDirection.LeftToRight)
        hscroll.setWidgetResizable(True)
        hscroll.setFixedHeight(MiniAppLaunchTile.TILE_H + 28)
        hscroll.setFrameShape(QFrame.Shape.NoFrame)
        hscroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hscroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        row_w = QWidget()
        row_lay = QHBoxLayout(row_w)
        row_lay.setContentsMargins(2, 2, 2, 8)
        row_lay.setSpacing(10)
        for c in ordered:
            tile = MiniAppLaunchTile(c)
            tile.clicked.connect(self._on_app_tile_clicked)
            row_lay.addWidget(tile)
        row_lay.addStretch()
        hscroll.setWidget(row_w)
        lay.addWidget(_OverlayShelfStrip(hscroll, self._scroll_shelf, step_px=480))
        return box

    def _on_app_tile_clicked(self, cat_d: dict):
        if str(cat_d.get("id", "")) == "moozatv_yallashoot":
            self.see_all_catalog_with_genre.emit(cat_d, None)
            return
        self.show_source(cat_d)

    def _make_continue_watching_row(self) -> QWidget | None:
        recent = watch_history.get_recent(14)
        if not recent:
            return None
        metas = []
        for r in recent:
            pos = float(r.get("pos") or 0)
            dur = float(r.get("duration") or 0)
            pct = min(100, max(8, int((pos / dur) * 100))) if (pos >= 5 and dur > 0) else (25 if pos >= 5 else 0)
            metas.append({
                "id": r.get("parent_id") or r.get("id"),
                "type": r.get("type", "movie"),
                "name": r.get("title", ""),
                "poster": r.get("poster", ""),
                "_progress_pct": pct,
            })
        pseudo_cat = {"id": "_continue_watching", "type": "history", "name": i18n.t("continue_watching")}
        return self._make_shelf(pseudo_cat, metas, show_see_all=False)

    def _load_single_source_view(self, cat: dict, use_cache: bool = True, genre: str | None = None):
        # Clean Library Header (NO top genre buttons strip!)
        lib_hdr = QWidget()
        lh_lay = QHBoxLayout(lib_hdr)
        lh_lay.setContentsMargins(2, 0, 2, 4)
        lh_lay.setSpacing(10)

        lbl_lib = QLabel(f"📚  {cat.get('name', cat.get('id'))}")
        lbl_lib.setStyleSheet("font-size: 20px; font-weight: 800; color: #ffffff; background: transparent;")
        lh_lay.addWidget(lbl_lib, 1)

        btn_reset = QPushButton("←  " + i18n.t("back_all_sources"))
        btn_reset.setObjectName("BackBtn")
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.clicked.connect(lambda: self.source_combo.setCurrentIndex(0))
        lh_lay.addWidget(btn_reset)
        self.shelves_layout.addWidget(lib_hdr)

        # Always show Continue Watching first when entering a library
        cw = self._make_continue_watching_row()
        if cw is not None:
            self.shelves_layout.addWidget(cw)

        genres = extract_catalog_genres(cat)
        if genres and not genre:
            # Render each category as a WATCH IT horizontal scrollable shelf with translucent arrows + Show all
            self._pending_cats = [(cat, None)] + [(cat, g) for g in genres]
            self._batch_pos = 0
            self._loading_batch = False
            self._load_next_batch(use_cache=use_cache)
            return

        # Single-feed library (or pre-filtered single genre): clean grid below Continue Watching
        self._pending_cats = []
        self._batch_pos = 0
        token = self._feed_token
        loading = QLabel(i18n.t("loading"))
        loading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading.setStyleSheet("color: #8b8fa8; font-size: 13px; padding: 40px;")
        self.shelves_layout.addWidget(loading)

        client = self._client

        def fetch_one():
            return (client.get_catalog(cat["type"], cat["id"], genre=genre, use_cache=use_cache) or [])[:60]

        def on_ok(metas: list[dict]):
            if token != self._feed_token:
                return
            self.shelves_layout.removeWidget(loading)
            loading.deleteLater()
            self.shelves_layout.addWidget(self._make_full_grid(cat, metas, initial_genre=genre))

        self._sig = run_async(
            fetch_one,
            on_ok,
            lambda _: (self.shelves_layout.removeWidget(loading), loading.deleteLater()),
        )

    def _on_vertical_scroll(self, value: int):
        if self._loading_batch or not self._pending_cats:
            return
        if self._batch_pos >= len(self._pending_cats):
            return
        vbar = self.scroll.verticalScrollBar()
        if vbar.maximum() > 0 and value >= vbar.maximum() - 620:
            self._load_next_batch(use_cache=not self._force_fresh)

    def _check_scroll_need_more(self):
        if self._loading_batch or not self._pending_cats:
            return
        if self._batch_pos >= len(self._pending_cats):
            return
        vbar = self.scroll.verticalScrollBar()
        if vbar.maximum() <= 30 or vbar.value() >= vbar.maximum() - 620:
            self._load_next_batch(use_cache=not self._force_fresh)

    def _maybe_autofill_more(self, token: int):
        if token != self._feed_token or self._loading_batch:
            return
        self._check_scroll_need_more()

    def _remove_footer(self):
        if self._footer_w is not None:
            self.shelves_layout.removeWidget(self._footer_w)
            self._footer_w.deleteLater()
            self._footer_w = None

    def _show_footer(self, text: str, clickable: bool = False, on_click=None):
        self._remove_footer()
        wrap = QWidget()
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(0, 8, 0, 12)
        wl.addStretch()
        if clickable:
            btn = QPushButton(text)
            btn.setObjectName("ConnectBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(on_click or (lambda: self._load_next_batch(use_cache=False)))
            wl.addWidget(btn)
        else:
            lbl = QLabel(text)
            lbl.setStyleSheet("color: #9ca3af; font-size: 13px; font-weight: 600; background: transparent;")
            wl.addWidget(lbl)
        wl.addStretch()
        self._footer_w = wrap
        self.shelves_layout.addWidget(wrap)

    def _load_next_batch(self, use_cache: bool = True):
        if self._loading_batch or not self._client:
            return
        if self._batch_pos >= len(self._pending_cats):
            self._remove_footer()
            return

        batch_size = 6
        batch = self._pending_cats[self._batch_pos:self._batch_pos + batch_size]
        self._batch_pos += len(batch)
        self._loading_batch = True
        token = self._feed_token
        client = self._client

        self._show_footer(i18n.t("loading_more_libs"), clickable=False)

        def fetch_batch():
            results: list[tuple[dict, str | None, list[dict]]] = []
            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = {
                    pool.submit(client.get_catalog, c["type"], c["id"], genre=g, use_cache=use_cache): (c, g)
                    for c, g in batch
                }
                for fut in as_completed(futs):
                    cat, g = futs[fut]
                    try:
                        metas = fut.result() or []
                        if metas:
                            results.append((cat, g, metas[:16]))
                    except Exception:
                        continue
            order = {(c["type"], c["id"], g): idx for idx, (c, g) in enumerate(batch)}
            results.sort(key=lambda triple: order.get((triple[0]["type"], triple[0]["id"], triple[1]), 999))
            return results

        def on_ok(shelves: list[tuple[dict, str | None, list[dict]]]):
            if token != self._feed_token:
                return
            self._loading_batch = False
            self._remove_footer()
            for cat, g, metas in shelves:
                self._has_rendered_shelves = True
                self.shelves_layout.addWidget(self._make_shelf(cat, metas, active_genre=g))
            if self._batch_pos < len(self._pending_cats):
                self._show_footer(i18n.t("load_more_libs"), clickable=True)
                if not shelves:
                    self._load_next_batch(use_cache=use_cache)
                else:
                    QTimer.singleShot(80, lambda t=token: self._maybe_autofill_more(t))
            elif self._has_rendered_shelves:
                self._show_footer(
                    i18n.t("refresh_all_libs"),
                    clickable=True,
                    on_click=lambda: self.load_feed(force_fresh=True),
                )

        def on_err(_):
            if token != self._feed_token:
                return
            self._loading_batch = False
            self._remove_footer()
            if self._batch_pos < len(self._pending_cats):
                self._show_footer(i18n.t("load_more_libs"), clickable=True)

        self._sig_batch = run_async(fetch_batch, on_ok, on_err)

    def _make_full_grid(self, cat: dict, metas: list[dict], initial_genre: str | None = None) -> QWidget:
        """When a specific source is filtered, show its website sub-sections + grid + Load More."""
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 12)
        lay.setSpacing(12)

        state = {"items": list(metas), "genre": initial_genre}
        seen_ids = {m.get("id") or m.get("name") for m in state["items"]}

        suffix0 = f" — {clean_genre_label(initial_genre)}" if initial_genre else ""
        title = QLabel(f"{cat.get('name', cat.get('id'))}{suffix0}  •  ({len(state['items'])})")
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f0f0f8; background: transparent;")
        lay.addWidget(title)

        grid_w = QWidget()
        grid = QGridLayout(grid_w)
        grid.setSpacing(14)
        avail = self.scroll.viewport().width() or 920
        cols = max(2, avail // (PosterCard.CARD_W + 14))

        def fill_grid(items_list: list[dict]):
            while grid.count():
                ch = grid.takeAt(0)
                if ch.widget():
                    ch.widget().deleteLater()
            snapshot = list(items_list)
            for idx, m in enumerate(items_list):
                card = PosterCard(m)
                card.clicked.connect(
                    lambda d, lst=snapshot, i=idx: (
                        self.item_clicked_with_context.emit(d, lst, i),
                        self.item_clicked.emit(d),
                    )
                )
                card.favorite_toggled.connect(self.favorite_toggled.emit)
                grid.addWidget(card, idx // cols, idx % cols)

        fill_grid(state["items"])
        lay.addWidget(grid_w)

        btn_more = QPushButton(i18n.t("load_more"))
        btn_more.setObjectName("ConnectBtn")
        btn_more.setFixedWidth(260)

        def load_more():
            if not self._client:
                return
            btn_more.setEnabled(False)
            btn_more.setText(i18n.t("loading_more"))
            skip = len(state["items"])
            g = state["genre"]

            def on_ok(more_metas: list[dict]):
                btn_more.setEnabled(True)
                added = 0
                for m in more_metas:
                    mid = m.get("id") or m.get("name")
                    if mid and mid in seen_ids:
                        continue
                    if mid:
                        seen_ids.add(mid)
                    idx = len(state["items"])
                    state["items"].append(m)
                    c = PosterCard(m)
                    c.clicked.connect(self.item_clicked.emit)
                    c.favorite_toggled.connect(self.favorite_toggled.emit)
                    grid.addWidget(c, idx // cols, idx % cols)
                    added += 1
                suffix = f" — {clean_genre_label(g)}" if g else ""
                title.setText(f"{cat.get('name', cat.get('id'))}{suffix}  •  ({len(state['items'])})")
                if added == 0:
                    btn_more.hide()
                else:
                    btn_more.setText(i18n.t("load_more"))

            self._sig_more = run_async(
                lambda: self._client.get_catalog(cat["type"], cat["id"], skip=skip, genre=g),
                on_ok,
                lambda _: btn_more.hide(),
            )

        btn_more.clicked.connect(load_more)
        lay.addWidget(btn_more, 0, Qt.AlignmentFlag.AlignCenter)
        return box

    def _make_shelf(self, cat: dict, metas: list[dict], active_genre: str | None = None, show_see_all: bool = True) -> QWidget:
        is_unread = custom_sources.is_unread_catalog(str(cat.get("id", "")))
        box = QFrame()
        lay = QVBoxLayout(box)
        if is_unread:
            box.setObjectName("UnreadShelf")
            box.setStyleSheet(
                "QFrame#UnreadShelf { background: rgba(16, 185, 129, 0.08); border: 1.5px solid rgba(16, 185, 129, 0.65); border-radius: 16px; }"
            )
            lay.setContentsMargins(12, 10, 12, 8)
        else:
            lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        if is_unread:
            badge = QLabel(i18n.t("new_badge"))
            badge.setStyleSheet(
                "background: #10b981; color: #052e16; font-size: 11px; font-weight: 800;"
                "border-radius: 8px; padding: 3px 10px;"
            )
            hdr.addWidget(badge)

        if self._source_filter != "all" and cat.get("id") != "_continue_watching":
            header_txt = clean_genre_label(active_genre) if active_genre else i18n.t("all_default")
        else:
            sub_txt = f"  •  {clean_genre_label(active_genre)}" if active_genre else ""
            header_txt = f"{cat.get('name', cat.get('id'))}{sub_txt}"

        title = QLabel(header_txt)
        title.setStyleSheet(
            f"font-size: 19px; font-weight: 800; color: {'#6ee7b7' if is_unread else '#ffffff'}; background: transparent;"
        )
        hdr.addWidget(title)

        if self._source_filter == "all" and cat.get("id") != "_continue_watching" and cat.get("type"):
            type_pill = QLabel(str(cat.get("type", "")).upper())
            type_pill.setStyleSheet(
                "color: #94a3b8; font-size: 11px; font-weight: 700;"
                "background: rgba(255,255,255,0.06); border-radius: 6px; padding: 2px 8px;"
            )
            hdr.addWidget(type_pill)

        hdr.addStretch(1)

        if show_see_all:
            genres_count = len(extract_catalog_genres(cat))
            see_all_lbl = (
                i18n.t("show_all_shelf")
                if (self._source_filter != "all" or genres_count <= 1)
                else i18n.t("see_all_genres", count=genres_count)
            )
            btn_all = QPushButton(see_all_lbl)
            btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_all.setStyleSheet(
                "QPushButton { background: transparent; border: none; color: #cbd5e1;"
                "font-size: 13px; font-weight: 700; padding: 4px 10px; border-radius: 10px; }"
                "QPushButton:hover { background: rgba(255,255,255,0.09); color: #ffffff; }"
            )

            def on_see_all(_, c=cat, g=active_genre):
                self.see_all_catalog.emit(c)
                self.see_all_catalog_with_genre.emit(c, g)

            btn_all.clicked.connect(on_see_all)
            hdr.addWidget(btn_all)
        lay.addLayout(hdr)

        hscroll = HorizontalShelfScroll()
        hscroll.setLayoutDirection(Qt.LayoutDirection.RightToLeft if i18n.is_rtl else Qt.LayoutDirection.LeftToRight)
        hscroll.setWidgetResizable(True)
        hscroll.setFixedHeight(PosterCard.CARD_H + 34)
        hscroll.setFrameShape(QFrame.Shape.NoFrame)
        hscroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hscroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        row_w = QWidget()
        row_lay = QHBoxLayout(row_w)
        row_lay.setContentsMargins(4, 2, 4, 10)
        row_lay.setSpacing(14)
        snapshot = list(metas)
        for idx, m in enumerate(metas):
            card = PosterCard(m)
            card.clicked.connect(
                lambda d, lst=snapshot, i=idx: (
                    self.item_clicked_with_context.emit(d, lst, i),
                    self.item_clicked.emit(d),
                )
            )
            card.favorite_toggled.connect(self.favorite_toggled.emit)
            row_lay.addWidget(card)
        row_lay.addStretch()
        hscroll.setWidget(row_w)

        lay.addWidget(_OverlayShelfStrip(hscroll, self._scroll_shelf, step_px=580))
        return box

    @staticmethod
    def _scroll_shelf(scroll_area: QScrollArea, delta_px: int):
        hbar = scroll_area.horizontalScrollBar()
        if hbar:
            hbar.setValue(hbar.value() + delta_px)

    def retranslate(self):
        self.title_lbl.setText(i18n.t("latest_from_channels"))
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.lbl_src.setText(i18n.t("filter_source"))
        self.btn_apps_shortcut.setText("  " + i18n.t("apps_drawer"))
        if self.source_combo.count() > 0:
            self.source_combo.blockSignals(True)
            self.source_combo.setItemText(0, i18n.t("all_sources"))
            self.source_combo.blockSignals(False)
        for key, label_key in [
            ("all", "filter_all"),
            ("movie", "filter_movie"),
            ("series", "filter_series"),
            ("anime", "filter_anime"),
            ("tv", "filter_live"),
        ]:
            self._pill_btns[key].setText(i18n.t(label_key))
        self._style_pills()
        self.load_feed()
