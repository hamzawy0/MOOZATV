"""
MOOZATV — Home Feed & Smart Filter Page.
Displays the latest additions from every active channel/provider with:
  - Category filter pills (All, Movies, Series, Anime, Live TV) + Source picker
  - Smooth horizontal shelves with ◀ / ▶ scroll buttons + horizontal scrollbar + wheel
  - Full multi-row grid automatically when filtering a specific source!
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import Qt, Signal, QTimer, QSize, QObject, QRectF
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QComboBox, QLineEdit, QGridLayout,
)

from app.apps_drawer_page import MiniAppLaunchTile
from app.cache import media_cache
from app.client import BridgeClient, run_async
from app.custom_sources import custom_sources
from app.history import watch_history
from app.i18n import i18n
from app.icons import svg_icon
from app.iptv import iptv_manager
from app.preferences import preferences
from app.widgets import (
    PosterCard, GenrePillStrip, extract_catalog_genres, clean_genre_label,
    extract_meta_rating, make_clear_search_btn, lookup_public_rating, lookup_public_backdrop,
)


class _RatingSignal(QObject):
    rated = Signal(object, str)  # PosterCard, rating_str


class _HeroImgSignal(QObject):
    loaded = Signal(str, bytes)


class HeroCoverWidget(QFrame):
    """Transparent Morph Cinematic Hero Overlay whose backdrop bleeds full-screen behind top shelves."""

    play_clicked = Signal(dict)
    details_clicked = Signal(dict)
    download_clicked = Signal(dict)
    backdrop_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedHeight(252)
        self.setObjectName("MorphHeroCover")
        self.setStyleSheet("QFrame#MorphHeroCover { background: transparent; border: none; }")
        self._meta: dict = {}
        self._bg_url: str = ""
        self._bg_pix: QPixmap | None = None
        self._bg_tok: int = 0
        self._img_sig = _HeroImgSignal(self)
        self._img_sig.loaded.connect(self._on_img_loaded)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 18, 16, 12)
        lay.setSpacing(8)
        lay.addStretch(1)

        self.lbl_title = QLabel("MOOZATV")
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setMaximumWidth(640)
        self.lbl_title.setStyleSheet("font-size: 32px; font-weight: 900; color: #ffffff; background: transparent;")
        lay.addWidget(self.lbl_title)

        self.lbl_meta_line = QLabel("")
        self.lbl_meta_line.setStyleSheet("font-size: 13px; font-weight: 700; color: #cbd5e1; background: transparent;")
        lay.addWidget(self.lbl_meta_line)

        self.lbl_desc = QLabel("")
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setMaximumWidth(620)
        self.lbl_desc.setMaximumHeight(54)
        self.lbl_desc.setStyleSheet("font-size: 13px; color: #e2e8f0; background: transparent;")
        lay.addWidget(self.lbl_desc)

        lay.addSpacing(4)
        btns = QHBoxLayout()
        btns.setSpacing(10)

        self.btn_play = QPushButton(i18n.t("hero_play"))
        self.btn_play.setFixedHeight(40)
        self.btn_play.setMinimumWidth(124)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setStyleSheet(
            "QPushButton { background: #eef2f6; border: none; border-radius: 20px;"
            "padding: 6px 20px; color: #14171d; font-size: 13.5px; font-weight: 900; }"
            "QPushButton:hover { background: #ffffff; }"
        )
        self.btn_play.clicked.connect(lambda: self.play_clicked.emit(self._meta) if self._meta else None)
        btns.addWidget(self.btn_play)

        self.btn_info = QPushButton(i18n.t("hero_more_info"))
        self.btn_info.setFixedHeight(40)
        self.btn_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_info.setStyleSheet(
            "QPushButton { background: rgba(38,43,52,0.85); border: 1px solid rgba(255,255,255,0.22);"
            "border-radius: 20px; padding: 6px 18px; color: #ffffff; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(58,66,80,0.95); border-color: #ffffff; }"
        )
        self.btn_info.clicked.connect(lambda: self.details_clicked.emit(self._meta) if self._meta else None)
        btns.addWidget(self.btn_info)

        self.btn_dl = QPushButton()
        self.btn_dl.setIcon(svg_icon("download", "#ffffff", 16))
        self.btn_dl.setFixedSize(40, 40)
        self.btn_dl.setToolTip(i18n.t("download"))
        self.btn_dl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dl.setStyleSheet(
            "QPushButton { background: rgba(38,43,52,0.85); border: 1px solid rgba(255,255,255,0.22); border-radius: 20px; }"
            "QPushButton:hover { background: #10b981; border-color: #34d399; }"
        )
        self.btn_dl.clicked.connect(lambda: self.download_clicked.emit(self._meta) if self._meta else None)
        btns.addWidget(self.btn_dl)

        btns.addStretch(1)
        lay.addLayout(btns)
        self.hide()

    def set_item(self, meta: dict):
        cbg_mode = str(preferences.get("cinematic_backgrounds", "landscape"))
        if not meta:
            return
        if meta.get("id") == self._meta.get("id") and (cbg_mode == "off") == (self._bg_pix is None and not self._bg_url):
            return
        self._meta = dict(meta)
        self._bg_tok += 1
        tok = self._bg_tok
        self.lbl_title.setText(str(meta.get("name") or i18n.t("untitled")))
        bits = []
        mtype = str(meta.get("type") or "").lower()
        if mtype == "movie":
            bits.append(i18n.t("filter_movie"))
        elif mtype == "series":
            bits.append(i18n.t("filter_series"))
        elif mtype == "tv":
            bits.append("Live TV")
        rating = extract_meta_rating(meta)
        if rating:
            bits.append(f"★ {rating}")
        rel = str(meta.get("releaseInfo") or "").strip()
        if rel:
            bits.append(rel[:28])
        self.lbl_meta_line.setText("   •   ".join(bits))
        desc = str(meta.get("description") or "").strip()
        self.lbl_desc.setText((desc[:210] + "…") if len(desc) > 210 else desc)
        self.lbl_desc.setVisible(bool(desc))
        self.btn_dl.setVisible(mtype != "tv")

        if cbg_mode == "off":
            self._bg_url = ""
            self._bg_pix = None
            self.backdrop_changed.emit()
            self.update()
            self.show()
            return

        bg_explicit = str(meta.get("background") or "").strip()
        poster_fb = str(meta.get("poster") or "").strip()
        # Prefer wide artwork when available; fall back cleanly to poster while auto-upgrading in background if HD fanart exists
        url = bg_explicit or poster_fb
        self._bg_url = url
        if url:
            self._load_bg_url(url)
        if (not bg_explicit) and cbg_mode != "off" and mtype in ("movie", "series", "anime"):
            title_q = str(meta.get("name") or "")

            def resolve_wide():
                wide = lookup_public_backdrop(title_q, mtype)
                if wide and wide != url and tok == self._bg_tok:
                    d = media_cache.get_poster_cached(wide) or media_cache.fetch_poster(wide)
                    if d and tok == self._bg_tok:
                        self._bg_url = wide
                        self._img_sig.loaded.emit(wide, d)

            media_cache.poster_pool.submit(resolve_wide)
        elif not url:
            self._bg_pix = None
            self.backdrop_changed.emit()
            self.update()
        self.show()
        self.backdrop_changed.emit()

    def _load_bg_url(self, url: str):
        cached = media_cache.get_poster_ram(url)
        if cached:
            self._apply_bg(url, cached)
        else:
            def fetch():
                try:
                    d = media_cache.fetch_poster(url)
                    if d:
                        self._img_sig.loaded.emit(url, d)
                except Exception:
                    pass
            media_cache.poster_pool.submit(fetch)

    def _on_img_loaded(self, url: str, data: bytes):
        if url == self._bg_url:
            self._apply_bg(url, data)

    def _apply_bg(self, url: str, data: bytes):
        cbg_mode = str(preferences.get("cinematic_backgrounds", "all"))
        if cbg_mode == "off":
            self._bg_pix = None
            self.backdrop_changed.emit()
            return
        img = QImage()
        if img.loadFromData(data):
            self._bg_pix = QPixmap.fromImage(img)
            self.update()
            self.backdrop_changed.emit()

    def retranslate(self):
        self.btn_play.setText(i18n.t("hero_play"))
        self.btn_info.setText(i18n.t("hero_more_info"))
        self.btn_dl.setToolTip(i18n.t("download"))
        if self._meta:
            self.set_item(dict(self._meta, id=self._meta.get("id")))


class _HomeBackdropCanvas(QWidget):
    """Transparent scroll viewport canvas so shelves float smoothly over HomePage's fixed backdrop."""

    def __init__(self, hero: HeroCoverWidget):
        super().__init__()
        self._hero = hero
        self.setStyleSheet("background: transparent;")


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
            "  background: rgba(20, 23, 29, 0.72);"
            "  border: 1px solid rgba(255, 255, 255, 0.16);"
            "  border-radius: 21px;"
            "  color: rgba(255, 255, 255, 0.92);"
            "  font-size: 24px; font-weight: 700; padding-bottom: 3px;"
            "}"
            "QPushButton:hover {"
            "  background: rgba(38, 43, 52, 0.94);"
            "  border: 1.5px solid rgba(255, 255, 255, 0.65);"
            "  color: #ffffff;"
            "}"
            "QPushButton:pressed { background: #eef2f6; color: #14171d; }"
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
    hero_play_requested = Signal(dict)
    hero_download_requested = Signal(dict)
    see_all_catalog = Signal(dict)
    see_all_catalog_with_genre = Signal(dict, object)
    search_requested = Signal(str)
    favorite_toggled = Signal(dict, bool)
    open_apps_drawer = Signal()
    active_subscription_selected = Signal(str)
    nav_snapshot_requested = Signal()

    def __init__(self):
        super().__init__()
        self._client: BridgeClient | None = None
        self._catalogs: list[dict] = []
        self._type_filter: str = "all"
        self._source_filter: str = str(preferences.get("active_home_source", "all") or "all")
        self._fav_providers_only: bool = False
        self._feed_token: int = 0
        self._pending_cats: list[tuple[dict, str | None]] = []
        self._batch_pos: int = 0
        self._loading_batch: bool = False
        self._force_fresh: bool = False
        self._footer_w: QWidget | None = None
        self._has_rendered_shelves: bool = False
        self._hero_pool: list[dict] = []
        self._hero_idx: int = 0
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(130)
        self._pending_hover_meta: dict = {}
        self._hover_timer.timeout.connect(self._apply_hover_hero)
        self._comp_bg_pix: QPixmap | None = None
        self._comp_bg_key: tuple = ()
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 10, 0, 0)
        root.setSpacing(8)

        hdr_bar = QWidget()
        hdr_lay = QVBoxLayout(hdr_bar)
        hdr_lay.setContentsMargins(20, 0, 20, 4)
        hdr_lay.setSpacing(10)

        # ── Top Search + Header ──────────────────────────────────────────
        top = QHBoxLayout()
        top.setSpacing(10)
        self.title_lbl = QLabel(i18n.t("latest_from_channels"))
        self.title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #f0f0f8; background: transparent;")
        top.addWidget(self.title_lbl, 1)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.search_input.setMaximumWidth(340)
        self.search_input.returnPressed.connect(lambda: self.search_requested.emit(self.search_input.text()))
        top.addWidget(self.search_input)

        self.btn_search_clear = make_clear_search_btn(self.search_input)
        top.addWidget(self.btn_search_clear)

        self.btn_search = QPushButton()
        self.btn_search.setObjectName("SearchBtn")
        self.btn_search.setIcon(svg_icon("search", "#ffffff", 18))
        self.btn_search.clicked.connect(lambda: self.search_requested.emit(self.search_input.text()))
        top.addWidget(self.btn_search)
        hdr_lay.addLayout(top)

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

        filters.addSpacing(8)
        self.source_box = QFrame()
        self.source_box.setObjectName("HomeSourceBox")
        sb_lay = QHBoxLayout(self.source_box)
        sb_lay.setContentsMargins(10, 4, 6, 4)
        sb_lay.setSpacing(8)

        self.lbl_src = QLabel(i18n.t("filter_source"))
        self.lbl_src.setStyleSheet("color: #6ee7b7; font-size: 12px; font-weight: 800; background: transparent; border: none;")
        sb_lay.addWidget(self.lbl_src)

        self.source_combo = QComboBox()
        self.source_combo.setObjectName("PlayerCombo")
        self.source_combo.setMinimumWidth(220)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        sb_lay.addWidget(self.source_combo)

        self.btn_star_provider = QPushButton("☆")
        self.btn_star_provider.setFixedSize(32, 32)
        self.btn_star_provider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_star_provider.setToolTip(i18n.t("star_provider"))
        self.btn_star_provider.clicked.connect(self._toggle_current_provider_star)
        sb_lay.addWidget(self.btn_star_provider)
        filters.addWidget(self.source_box)

        self.btn_fav_providers = QPushButton(i18n.t("fav_providers_only"))
        self.btn_fav_providers.setObjectName("BackBtn")
        self.btn_fav_providers.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav_providers.clicked.connect(self._toggle_fav_providers_only)
        filters.addWidget(self.btn_fav_providers)

        filters.addStretch()
        self._style_pills()
        hdr_lay.addLayout(filters)
        root.addWidget(hdr_bar)

        # ── Vertical Scroll of Channel Shelves / Grid ────────────────────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("background: transparent;")
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_vertical_scroll)
        self.scroll.verticalScrollBar().rangeChanged.connect(lambda _mn, _mx: self._check_scroll_need_more())

        self.hero_cover = HeroCoverWidget()
        self.hero_cover.setFixedHeight(218)
        self.hero_cover.play_clicked.connect(lambda m: self.hero_play_requested.emit(m))
        self.hero_cover.details_clicked.connect(lambda m: self.item_clicked.emit(m))
        self.hero_cover.download_clicked.connect(lambda m: self.hero_download_requested.emit(m))

        self.container = _HomeBackdropCanvas(self.hero_cover)
        self.hero_cover.backdrop_changed.connect(self.update)
        self.shelves_layout = QVBoxLayout(self.container)
        self.shelves_layout.setContentsMargins(20, 4, 20, 14)
        self.shelves_layout.setSpacing(18)
        self.shelves_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def paintEvent(self, event):
        """Fixed full-window cinema wallpaper beneath ALL scrolling poster shelves (cached pre-composited!)."""
        p = QPainter(self)
        r = self.rect()
        pix = getattr(self.hero_cover, "_bg_pix", None)
        bg_url = getattr(self.hero_cover, "_bg_url", "")
        if not pix or pix.isNull():
            p.fillRect(r, QColor("#191c22"))
            p.end()
            return

        ckey = (bg_url, pix.cacheKey(), r.width(), r.height(), i18n.is_rtl)
        if self._comp_bg_pix is None or self._comp_bg_key != ckey:
            comp = QPixmap(r.size())
            comp.fill(QColor("#14171d"))
            cp = QPainter(comp)
            cp.setRenderHint(QPainter.RenderHint.Antialiasing)
            cp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            if pix.width() < pix.height():
                # Portrait poster: render crisp & clear on showcase side with seamless dark obsidian gradient
                target_w = max(int(r.width() * 0.56), int(r.height() * (pix.width() / max(1, pix.height()))))
                scaled = pix.scaled(
                    target_w, r.height(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                draw_x = 0 if i18n.is_rtl else max(0, r.width() - scaled.width())
                cp.drawPixmap(draw_x, 0, scaled, 0, 0, min(r.width(), scaled.width()), r.height())

                fade = QLinearGradient(r.width() if i18n.is_rtl else 0, 0, 0 if i18n.is_rtl else r.width(), 0)
                fade.setColorAt(0.0, QColor(20, 23, 29, 255))
                fade.setColorAt(0.42, QColor(20, 23, 29, 230))
                fade.setColorAt(0.70, QColor(20, 23, 29, 65))
                fade.setColorAt(1.0, QColor(20, 23, 29, 12))
                cp.fillRect(r, fade)
            else:
                scaled = pix.scaled(
                    r.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                sx = max(0, (scaled.width() - r.width()) // 2)
                sy = max(0, (scaled.height() - r.height()) // 5)
                cp.drawPixmap(0, 0, scaled, sx, sy, r.width(), r.height())

                h_grad = QLinearGradient(r.width() if i18n.is_rtl else 0, 0, 0 if i18n.is_rtl else r.width(), 0)
                h_grad.setColorAt(0.0, QColor(14, 17, 23, 178))
                h_grad.setColorAt(0.46, QColor(14, 17, 23, 52))
                h_grad.setColorAt(0.86, QColor(14, 17, 23, 0))
                cp.fillRect(r, h_grad)

            v_grad = QLinearGradient(0, 0, 0, r.height())
            v_grad.setColorAt(0.0, QColor(14, 17, 23, 32))
            v_grad.setColorAt(0.45, QColor(14, 17, 23, 86))
            v_grad.setColorAt(0.85, QColor(14, 17, 23, 175))
            v_grad.setColorAt(1.0, QColor(14, 17, 23, 224))
            cp.fillRect(r, v_grad)
            cp.end()
            self._comp_bg_pix = comp
            self._comp_bg_key = ckey

        p.drawPixmap(0, 0, self._comp_bg_pix)
        p.end()

    def _style_pills(self):
        for key, btn in self._pill_btns.items():
            active = (key == self._type_filter)
            btn.setObjectName("TopNavPillActive" if active else "TopNavPill")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _apply_hover_hero(self):
        if self._pending_hover_meta:
            self.hero_cover.set_item(self._pending_hover_meta)

    def _on_card_hovered(self, meta: dict):
        self._pending_hover_meta = meta
        self._hover_timer.start()

    def set_data(self, client: BridgeClient, catalogs: list[dict], force_fresh: bool = False):
        self._client = client
        self._catalogs = catalogs
        self._populate_source_combo()
        self.load_feed(force_fresh=force_fresh)

    def _populate_source_combo(self):
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem(i18n.t("all_sources"), "all")
        for sub in iptv_manager.list_subscriptions():
            key = f"sub_group::{sub['id']}"
            is_fav = preferences.is_favorite_provider(key)
            if self._fav_providers_only and not is_fav:
                continue
            star = "★ " if is_fav else ""
            self.source_combo.addItem(
                f"{star}📡 " + i18n.t("vod_sub_full", name=sub["name"]),
                key,
            )
        for c in self._catalogs:
            if c.get("_iptv_sub_id"):
                continue
            name = c.get("name") or c.get("id") or ""
            ctype = c.get("type") or ""
            cid = str(c.get("id", ""))
            key = f"{ctype}::{cid}"
            is_fav = preferences.is_favorite_provider(key)
            if self._fav_providers_only and not is_fav:
                continue
            prefix = "★ " if is_fav else ("🆕 " if custom_sources.is_unread_catalog(cid) else "")
            self.source_combo.addItem(f"{prefix}{name} ({ctype})", key)
        idx = self.source_combo.findData(self._source_filter)
        if idx >= 0:
            self.source_combo.setCurrentIndex(idx)
        else:
            self._source_filter = "all"
            self.source_combo.setCurrentIndex(0)
        self.source_combo.blockSignals(False)
        self._sync_provider_star_btn()

    def _sync_provider_star_btn(self):
        cur = str(self.source_combo.currentData() or "all")
        can_star = bool(cur and cur != "all")
        self.btn_star_provider.setVisible(can_star)
        is_star = can_star and preferences.is_favorite_provider(cur)
        self.btn_star_provider.setText("★" if is_star else "☆")
        self.btn_star_provider.setStyleSheet(
            "QPushButton { background: rgba(250,204,21,0.18); border: 1.5px solid #facc15; border-radius: 9px; color: #facc15; font-size: 15px; font-weight: 900; padding: 0; }"
            if is_star else
            "QPushButton { background: #252a33; border: 1px solid rgba(255,255,255,0.14); border-radius: 9px; color: #94a3b8; font-size: 15px; font-weight: 900; padding: 0; }"
            "QPushButton:hover { border-color: #facc15; color: #facc15; }"
        )
        # Distinct emerald active-provider highlight around the active Source container
        self.source_box.setStyleSheet(
            "QFrame#HomeSourceBox { background: rgba(16,185,129,0.14); border: 1.5px solid rgba(52,211,153,0.85); border-radius: 14px; }"
            if can_star else
            "QFrame#HomeSourceBox { background: rgba(255,255,255,0.05); border: 1.5px solid rgba(255,255,255,0.22); border-radius: 14px; }"
        )

    def _toggle_current_provider_star(self):
        cur = str(self.source_combo.currentData() or "all")
        if cur and cur != "all":
            preferences.toggle_favorite_provider(cur)
            self._populate_source_combo()
            if self._fav_providers_only:
                self.load_feed()

    def _toggle_fav_providers_only(self):
        self._fav_providers_only = not self._fav_providers_only
        self.btn_fav_providers.setObjectName("TopNavPillActive" if self._fav_providers_only else "BackBtn")
        self.btn_fav_providers.style().unpolish(self.btn_fav_providers)
        self.btn_fav_providers.style().polish(self.btn_fav_providers)
        self._populate_source_combo()
        self.scroll.verticalScrollBar().setValue(0)
        self.load_feed()

    def _set_type_filter(self, key: str):
        if key != self._type_filter:
            self.nav_snapshot_requested.emit()
        self._type_filter = key
        self._style_pills()
        self.scroll.verticalScrollBar().setValue(0)
        self.load_feed()

    def show_source(self, cat: dict):
        """Programmatically switch Home into a specific Library's WATCH IT category-shelf view."""
        target_key = f"{cat.get('type', '')}::{cat.get('id', '')}"
        if target_key != self._source_filter:
            self.nav_snapshot_requested.emit()
        idx = self.source_combo.findData(target_key)
        if idx >= 0:
            self.source_combo.blockSignals(True)
            self.source_combo.setCurrentIndex(idx)
            self.source_combo.blockSignals(False)
        self._source_filter = target_key
        self.scroll.verticalScrollBar().setValue(0)
        self.load_feed()

    def _on_source_changed(self, _):
        nxt = self.source_combo.currentData() or "all"
        if nxt != self._source_filter:
            self.nav_snapshot_requested.emit()
        self._source_filter = nxt
        preferences.set("active_home_source", self._source_filter)
        if str(self._source_filter).startswith("sub_group::"):
            sid = self._source_filter.split("::", 1)[1]
            iptv_manager.set_active_subscription(sid)
            self.active_subscription_selected.emit(sid)
        self._sync_provider_star_btn()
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

        iptv_kind = str(cat.get("_iptv_kind") or "").lower()
        if cid.startswith("iptv_sub_") or iptv_kind:
            if iptv_kind == "tv" or cid.endswith("_live") or t == "tv":
                return (True, None) if type_filter == "tv" else (False, None)
            if iptv_kind == "movie" or cid.endswith("_vod") or t == "movie":
                return (True, None) if type_filter == "movie" else (False, None)
            if iptv_kind == "series" or cid.endswith("_series") or t == "series":
                return (True, None) if type_filter == "series" else (False, None)

        is_pure_anime = any(k in blob for k in (
            "anime", "animerco", "witanime", "toon", "cartoon", "carateen", "أنمي", "انمي", "كرتون",
        )) or t == "anime"

        is_live_tv = t in ("tv", "live", "channel") or (
            t not in ("movie", "series", "anime")
            and any(k in blob for k in (
                "fullmatch", "syrialive", "iptv", "allott", "jiotv", "bein", "yalla",
                "yacine", "tvgarden", "famelack", "m3uplayer", "direct", "بث مباشر", "مباريات",
            ))
        )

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
        if self._source_filter.startswith("sub_group::"):
            sid = self._source_filter.split("::", 1)[1]
            sub_cats = [(c, None) for c in cats if str(c.get("_iptv_sub_id") or "") == sid]
            if self._type_filter != "all":
                sub_cats = [(c, None) for c, _ in sub_cats if self._match_catalog_and_genre(c, self._type_filter)[0]]
            return sub_cats
        if self._source_filter != "all" and "::" in self._source_filter:
            t, cid = self._source_filter.split("::", 1)
            return [(c, None) for c in cats if c.get("type") == t and c.get("id") == cid]

        if self._fav_providers_only:
            cats = [
                c for c in cats
                if preferences.is_favorite_provider(f"{c.get('type', '')}::{c.get('id', '')}")
                or (c.get("_iptv_sub_id") and preferences.is_favorite_provider(f"iptv:{c.get('_iptv_sub_id')}"))
            ]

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
        self._hero_pool = []
        while self.shelves_layout.count():
            ch = self.shelves_layout.takeAt(0)
            w = ch.widget()
            if w and w is not self.hero_cover:
                w.deleteLater()
        self.hero_cover.hide()
        self.container.update()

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

        # Dynamic Cinematic Hero Cover Banner (updates live as user hovers posters!)
        self.shelves_layout.addWidget(self.hero_cover)

        if self._source_filter.startswith("sub_group::"):
            sid = self._source_filter.split("::", 1)[1]
            cw = self._make_continue_watching_row(sub_id=sid)
            if cw is not None:
                self.shelves_layout.addWidget(cw)
            if self._type_filter != "all" and len(cats) == 1:
                self._load_sub_group_shelves(sid, cats[0][0], use_cache=not force_fresh)
            else:
                self._load_next_batch(use_cache=not force_fresh)
            return

        if self._source_filter != "all":
            cat, g = cats[0]
            self._load_single_source_view(cat, use_cache=not force_fresh, genre=g)
            return

        # Smart TV Home Launcher Top Row (Continue Watching stays in its own dedicated tab when All is active)
        if self._catalogs:
            self.shelves_layout.addWidget(self._make_apps_launcher_row(cats))

        self._load_next_batch(use_cache=not force_fresh)

    def _make_apps_launcher_row(self, matched_cats: list[tuple[dict, str | None]]) -> QWidget:
        """Apple TV / Android TV top row of glossy squircle app icons."""
        box = QFrame()
        box.setStyleSheet(
            "QFrame#AppsHeroBox { background: rgba(26, 30, 38, 0.56); border: 1px solid rgba(255, 255, 255, 0.11); border-radius: 18px; }"
        )
        box.setObjectName("AppsHeroBox")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(svg_icon("apps", "#eef2f6", 20).pixmap(20, 20))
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

    def _make_continue_watching_row(self, sub_id: str = "") -> QWidget | None:
        recent = watch_history.get_recent(25)
        if sub_id:
            prefix = f"iptv:{sub_id}:"
            recent = [r for r in recent if str(r.get("parent_id") or r.get("id") or "").startswith(prefix)]
        recent = recent[:14]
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

    def _load_sub_group_shelves(self, sid: str, cat: dict, use_cache: bool = True):
        """Expand a single IPTV distributor's Movies / Series / Live catalog into categorized shelves."""
        tok = self._feed_token
        ctype = str(cat.get("_iptv_kind") or cat.get("type") or "movie").lower()
        self._pending_cats = []
        self._batch_pos = 0
        self._show_footer(i18n.t("loading_more_libs"), clickable=False)

        def fetch_cats():
            if ctype == "tv":
                c_list, _ = iptv_manager.get_live_data(sid)
                return c_list or []
            c_list, _ = iptv_manager.get_vod_categories_and_items(sid, ctype)
            return c_list or []

        def on_ok(c_list: list[dict]):
            if tok != self._feed_token:
                return
            self._remove_footer()
            expanded: list[tuple[dict, str | None]] = [(cat, None)]
            seen_g: set[str] = set()
            for c_obj in c_list:
                cname = str(c_obj.get("category_name") or "").strip()
                if cname and cname.lower() not in seen_g:
                    seen_g.add(cname.lower())
                    expanded.append((cat, cname))
            self._pending_cats = expanded
            self._batch_pos = 0
            self._load_next_batch(use_cache=use_cache)

        def on_err(_):
            if tok != self._feed_token:
                return
            self._remove_footer()
            self._pending_cats = [(cat, None)]
            self._batch_pos = 0
            self._load_next_batch(use_cache=use_cache)

        self._sig_sub = run_async(fetch_cats, on_ok, on_err)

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
                card.hovered.connect(self._on_card_hovered)
                card.favorite_toggled.connect(self.favorite_toggled.emit)
                grid.addWidget(card, idx // cols, idx % cols)
        if state["items"] and not self.hero_cover._meta:
            self.hero_cover.set_item(state["items"][0])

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

        if self._source_filter.startswith("sub_group::") and cat.get("id") != "_continue_watching":
            header_txt = clean_genre_label(active_genre) if active_genre else str(cat.get("name") or cat.get("id"))
        elif self._source_filter != "all" and cat.get("id") != "_continue_watching":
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

        PosterCard.apply_size_mode(str(preferences.get("poster_size", "comfortable")))
        hscroll = HorizontalShelfScroll()
        hscroll.setLayoutDirection(Qt.LayoutDirection.RightToLeft if i18n.is_rtl else Qt.LayoutDirection.LeftToRight)
        hscroll.setWidgetResizable(True)
        hscroll.setFixedHeight(PosterCard.CARD_H + 38)
        hscroll.setFrameShape(QFrame.Shape.NoFrame)
        hscroll.setStyleSheet("background: transparent;")
        hscroll.viewport().setStyleSheet("background: transparent;")
        hscroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hscroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        row_w = QWidget()
        row_w.setStyleSheet("background: transparent;")
        row_lay = QHBoxLayout(row_w)
        row_lay.setContentsMargins(6, 8, 6, 10)
        row_lay.setSpacing(12)

        display_metas = list(metas)
        sort_pref = str(preferences.get("title_sort", "default"))
        if sort_pref == "az":
            display_metas.sort(key=lambda x: str(x.get("name") or "").lower())
        elif sort_pref == "za":
            display_metas.sort(key=lambda x: str(x.get("name") or "").lower(), reverse=True)

        snapshot = list(display_metas)
        cards_needing_rating: list[tuple[PosterCard, dict]] = []
        for idx, m in enumerate(display_metas):
            card = PosterCard(m)
            card.clicked.connect(
                lambda d, lst=snapshot, i=idx: (
                    self.item_clicked_with_context.emit(d, lst, i),
                    self.item_clicked.emit(d),
                )
            )
            card.hovered.connect(self._on_card_hovered)
            card.favorite_toggled.connect(self.favorite_toggled.emit)
            row_lay.addWidget(card)
            iid = str(m.get("id") or "")
            mtype = str(m.get("type") or "")
            if mtype in ("movie", "series") and not extract_meta_rating(m):
                cards_needing_rating.append((card, m))
        row_lay.addStretch()
        hscroll.setWidget(row_w)

        if display_metas and not self.hero_cover._meta:
            self.hero_cover.set_item(display_metas[0])

        if cards_needing_rating:
            self._enrich_shelf_ratings(cards_needing_rating[:8])

        lay.addWidget(_OverlayShelfStrip(hscroll, self._scroll_shelf, step_px=580))
        return box

    def _enrich_shelf_ratings(self, pairs: list[tuple[PosterCard, dict]]):
        """Gently import ratings from website meta pages in background so posters display ★ ratings."""
        client = self._client
        if not client:
            return
        sig = _RatingSignal(self)

        def _apply(card, r_str: str):
            try:
                if card and not card.isHidden():
                    card.set_rating(r_str)
            except RuntimeError:
                pass

        sig.rated.connect(_apply)
        if not hasattr(self, "_rating_sigs"):
            self._rating_sigs = []
        self._rating_sigs.append(sig)
        tok = self._feed_token

        def worker():
            for card, m in pairs:
                if tok != self._feed_token:
                    return
                try:
                    iid = str(m.get("id") or "")
                    mtype = str(m.get("type") or "movie")
                    r_str = ""
                    if iid and not iid.startswith("iptv:") and client is not None:
                        full = media_cache.get_meta(mtype, iid) or client.get_meta(mtype, iid)
                        if isinstance(full, dict):
                            r_str = extract_meta_rating(full)
                    if not r_str:
                        r_str = lookup_public_rating(str(m.get("name") or ""), mtype)
                    if r_str:
                        m["imdbRating"] = r_str
                        sig.rated.emit(card, r_str)
                except Exception:
                    continue

        media_cache.poster_pool.submit(worker)

    @staticmethod
    def _scroll_shelf(scroll_area: QScrollArea, delta_px: int):
        hbar = scroll_area.horizontalScrollBar()
        if hbar:
            hbar.setValue(hbar.value() + delta_px)

    def clear_search(self):
        if self.search_input.text():
            self.search_input.clear()

    def hideEvent(self, ev):
        self.clear_search()
        super().hideEvent(ev)

    def retranslate(self):
        self.title_lbl.setText(i18n.t("latest_from_channels"))
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.btn_search_clear.setToolTip(i18n.t("clear_search"))
        self.btn_star_provider.setToolTip(i18n.t("star_provider"))
        self.btn_fav_providers.setText(i18n.t("fav_providers_only"))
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
        self.hero_cover.retranslate()
        self._style_pills()
        self.load_feed()
