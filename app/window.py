"""
MOOZATV — Main Application Window (1-stream 1.0.15 Icon Rail + Apple TV Glass UI).
Pages:
  0: HomePage (Latest additions from every channel + smart filters)
  1: Channels / Browse Grid (Catalogs drawer + searchable poster grid)
  2: Details / Episodes
  3: PlayerWidget (Always LTR, Crisp SVG icons, Quality badge, Track modals)
  4: DownloadsPage (Resumable offline downloads)
  5: ExtensionsPage (Repositories & .cs3 plugins manager)
  6: SettingsPage
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QPoint, QEvent, QTimer, QObject, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QPixmap, QColor, QBrush, QFont, QImage, QFontMetrics
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QLineEdit, QPushButton, QLabel,
    QScrollArea, QGridLayout, QStackedWidget, QMessageBox, QFrame, QDialog,
)

from app.apps_drawer_page import AppsDrawerPage
from app.cache import media_cache
from app.continue_page import ContinueWatchingPage
from app.details_page import DetailsPage
from app.i18n import i18n
from app.icons import svg_icon
from app.iptv import iptv_manager
from app.live_tv_page import LiveTVPage
from app.matches_page import MatchesPage
from app.vod_page import VODBrowsePage
from app.preferences import preferences
from app.styles import build_stylesheet, FALLBACK_BG
from app.client import BridgeClient, run_async, DEFAULT_BRIDGE_URL
from app.widgets import (
    PosterCard, GenrePillStrip, extract_catalog_genres, clean_genre_label,
    AutoFitSplitter, fit_sidebar_width, make_clear_search_btn,
)
from app.player import PlayerWidget
from app.home_page import HomePage
from app.downloads_page import DownloadsPage
from app.extensions_page import ExtensionsPage
from app.settings_page import SettingsPage
from app.downloader import download_manager
from app.favorites import favorites
from app.history import watch_history
from app.custom_sources import custom_sources
from app.glass import enable_window_effects, set_border_color
from app.bridge_launcher import ensure_bridge_running, stop_embedded_bridge, get_bridge_url, is_bridge_alive
from app.updater import UpdateBanner, UpdateDialog, UpdateInfo, check_for_update
from app.version import APP_VERSION


class _UpdateCheckSignals(QObject):
    finished = Signal(object, bool)
    failed = Signal(str, bool)


class _ProvidersStatusDialog(QDialog):
    """Liquid Glass Connected Servers / Service Providers Manager popup from bottom status bar."""

    def __init__(self, raw_catalogs: list[dict], on_changed, on_open_settings, parent: QWidget | None = None):
        super().__init__(parent)
        self._raw_catalogs = list(raw_catalogs or [])
        self._on_changed = on_changed
        self._on_open_settings = on_open_settings
        self.setWindowTitle(i18n.t("srv_mgr_title"))
        self.setMinimumSize(680, 540)
        self.setModal(True)
        self.setStyleSheet(
            "QDialog { background: #181c23; color: #f1f5f9; border: 1px solid rgba(255,255,255,0.20); border-radius: 18px; }"
        )
        self._build_ui()
        self._populate()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        hdr = QLabel(i18n.t("srv_mgr_title"))
        hdr.setStyleSheet("font-size: 18px; font-weight: 900; color: #ffffff; background: transparent;")
        lay.addWidget(hdr)

        sub = QLabel(i18n.t("srv_mgr_sub"))
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size: 12px; color: #94a3b8; background: transparent;")
        lay.addWidget(sub)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        self._list_lay = QVBoxLayout(host)
        self._list_lay.setContentsMargins(0, 4, 4, 8)
        self._list_lay.setSpacing(8)
        self._list_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        btn_set = QPushButton(i18n.t("srv_open_settings"))
        btn_set.setObjectName("BackBtn")
        btn_set.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_set.clicked.connect(lambda: (self.accept(), self._on_open_settings()))
        foot.addWidget(btn_set)
        foot.addStretch(1)
        btn_close = QPushButton(i18n.t("cancel"))
        btn_close.setObjectName("ConnectBtn")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        lay.addLayout(foot)

    def _make_row(self, title: str, subtitle: str, enabled: bool, on_toggle) -> QFrame:
        f = QFrame()
        f.setStyleSheet(
            "QFrame { background: rgba(37,42,51,0.88); border: 1px solid rgba(52,211,153,0.45); border-radius: 13px; }"
            if enabled else
            "QFrame { background: rgba(28,32,39,0.65); border: 1px solid rgba(255,255,255,0.09); border-radius: 13px; }"
        )
        rl = QHBoxLayout(f)
        rl.setContentsMargins(14, 10, 14, 10)
        rl.setSpacing(10)

        col = QVBoxLayout()
        col.setSpacing(2)
        nm = QLabel(title)
        nm.setStyleSheet("font-size: 13.5px; font-weight: 800; color: #f8fafc; background: transparent; border: none;")
        col.addWidget(nm)
        if subtitle:
            sb = QLabel(subtitle)
            sb.setStyleSheet("font-size: 11px; color: #94a3b8; background: transparent; border: none;")
            col.addWidget(sb)
        rl.addLayout(col, 1)

        st = QLabel(i18n.t("srv_connected") if enabled else i18n.t("srv_disconnected"))
        st.setStyleSheet(
            "color: #6ee7b7; background: rgba(16,185,129,0.16); border: 1px solid rgba(52,211,153,0.45); border-radius: 9px; padding: 3px 10px; font-size: 11px; font-weight: 800;"
            if enabled else
            "color: #94a3b8; background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.14); border-radius: 9px; padding: 3px 10px; font-size: 11px; font-weight: 700;"
        )
        rl.addWidget(st)

        btn = QPushButton(i18n.t("srv_disconnect") if enabled else i18n.t("srv_connect"))
        btn.setObjectName("DangerBtn" if enabled else "ConnectBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(on_toggle)
        rl.addWidget(btn)
        return f

    def _populate(self):
        while self._list_lay.count():
            it = self._list_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        subs = iptv_manager.list_subscriptions(include_disabled=True)
        if subs:
            h1 = QLabel(i18n.t("srv_iptv_hdr"))
            h1.setStyleSheet("font-size: 13px; font-weight: 900; color: #6ee7b7; padding: 4px 2px; background: transparent;")
            self._list_lay.addWidget(h1)
            for s in subs:
                sid = s["id"]
                en = bool(s.get("enabled", True))
                self._list_lay.addWidget(
                    self._make_row(
                        f"📡 {s['name']}  [{s.get('kind', 'xtream').upper()}]",
                        str(s.get("server") or s.get("url") or s.get("file_path") or ""),
                        en,
                        lambda _, sub_id=sid, nxt=(not en): self._toggle_iptv(sub_id, nxt),
                    )
                )

        web_seen: set[str] = set()
        web_rows: list[dict] = []
        for c in self._raw_catalogs:
            cid = str(c.get("id") or "")
            if not cid or cid.startswith("iptv_sub_") or cid in web_seen:
                continue
            web_seen.add(cid)
            web_rows.append(c)

        if web_rows:
            h2 = QLabel(i18n.t("srv_web_hdr"))
            h2.setStyleSheet("font-size: 13px; font-weight: 900; color: #cbd5e1; padding: 10px 2px 4px 2px; background: transparent;")
            self._list_lay.addWidget(h2)
            for c in web_rows:
                cid = str(c.get("id") or "")
                en = custom_sources.is_source_enabled(cid)
                self._list_lay.addWidget(
                    self._make_row(
                        f"🌐 {c.get('name') or cid}",
                        f"{str(c.get('type') or '').upper()}  •  {cid}",
                        en,
                        lambda _, src_id=cid, nxt=(not en): self._toggle_web(src_id, nxt),
                    )
                )

    def _toggle_iptv(self, sub_id: str, enabled: bool):
        iptv_manager.set_subscription_enabled(sub_id, enabled)
        self._populate()
        if callable(self._on_changed):
            self._on_changed()

    def _toggle_web(self, src_id: str, enabled: bool):
        custom_sources.set_source_enabled(src_id, enabled)
        self._populate()
        if callable(self._on_changed):
            self._on_changed()


class MainWindow(QMainWindow):
    """MOOZATV main window with 1-stream left icon rail and embedded bridge."""

    RAIL_W = 64
    CHANNELS_DRAWER_W = 240

    PAGE_HOME = 0
    PAGE_BROWSE = 1
    PAGE_DETAILS = 2
    PAGE_PLAYER = 3
    PAGE_DOWNLOADS = 4
    PAGE_EXTENSIONS = 5
    PAGE_SETTINGS = 6
    PAGE_APPS = 7
    PAGE_MATCHES = 8
    PAGE_LIVE_TV = 9
    PAGE_CONTINUE = 10
    PAGE_MOVIES = 11
    PAGE_SERIES = 12

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"MOOZATV v{APP_VERSION}")
        self._latest_update: UpdateInfo | None = None
        self._checking_updates = False
        self._played_from_live_tv = False
        self._upd_sig = _UpdateCheckSignals(self)
        self._upd_sig.finished.connect(self._on_update_check_done)
        self._upd_sig.failed.connect(self._on_update_check_failed)
        self.resize(1420, 880)
        self.setMinimumSize(900, 600)

        self.client = BridgeClient(DEFAULT_BRIDGE_URL)
        self.catalogs: list[dict] = []
        self._raw_catalogs: list[dict] = []
        self.current_meta: dict = {}
        self.episodes_list: list = []
        self._played_from_matches: bool = False
        self._context_items: list[dict] = []
        self._context_index: int = -1
        self._grid_items: list[dict] = []
        self._active_cat: dict | None = None
        self._active_genre: str | None = None
        self._last_browse_cat: dict | None = None
        self._last_browse_genre: str | None = None
        self._browse_token: int = 0
        self._was_max_before_fs: bool = False
        self._browse_metas: list[dict] = []
        self._browse_seen: set[str] = set()
        self._loading_more: bool = False
        self._has_more: bool = False
        self._drag_pos: QPoint | None = None
        self._glass_ok = False
        self._active_nav = "home"
        self._nav_history: list[dict] = []
        self._nav_restoring: bool = False

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._build_ui()
        self._bind_shortcuts()
        self._apply_direction()

        i18n.on_change(lambda _: self._on_lang_changed())
        download_manager.auto_resume_pending()
        self.connect_bridge()
        if preferences.get("auto_check_updates", True):
            QTimer.singleShot(3500, lambda: self.check_app_updates(manual=False))

    # ══════════════════════════════════════════════════════════════════════
    #  UI Construction
    # ══════════════════════════════════════════════════════════════════════
    def _build_ui(self):
        self.central = QWidget()
        self.central.setObjectName("CentralContainer")
        self.setCentralWidget(self.central)

        root = QVBoxLayout(self.central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Morph Floating Top Navigation Header ────────────────────────
        self.title_bar = QWidget()
        self.title_bar.setObjectName("TitleBar")
        self.title_bar.setFixedHeight(60)
        tb = QHBoxLayout(self.title_bar)
        tb.setContentsMargins(16, 6, 12, 6)
        tb.setSpacing(10)

        # App TV-shaped 'M' Monogram Icon Badge — clicking opens Settings (version stays in Settings -> App Updates)
        self.logo_icon = QPushButton()
        self.logo_icon.setFixedSize(38, 38)
        self.logo_icon.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logo_icon.setToolTip(f"MOOZATV  •  {i18n.t('settings')}")
        self.logo_icon.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:1 rgba(40,46,58,0.80));"
            "border: 1px solid rgba(255,255,255,0.24); border-top: 1px solid rgba(255,255,255,0.44); border-radius: 11px; padding: 3px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.24); border-color: #ffffff; }"
        )
        self._load_title_logo()
        self.logo_icon.clicked.connect(self.show_settings)
        tb.addWidget(self.logo_icon)

        # Compact Global Back button (enabled when leaving main tabs)
        self.btn_global_back = QPushButton(" " + i18n.t("back"))
        self.btn_global_back.setObjectName("BackBtn")
        self.btn_global_back.setIcon(svg_icon("back", "#f0f0f8", 14))
        self.btn_global_back.setIconSize(QSize(14, 14))
        self.btn_global_back.setFixedHeight(32)
        self.btn_global_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_global_back.setToolTip(i18n.t("back"))
        self.btn_global_back.clicked.connect(self._on_global_back)
        self.btn_global_back.setEnabled(False)
        tb.addWidget(self.btn_global_back)

        tb.addStretch(1)

        # Centered Clean Morph Floating Capsule Navigation Bar (responsive, zero clipping)
        self.nav_capsule = QFrame()
        self.nav_capsule.setObjectName("MorphNavCapsule")
        self.nav_capsule.setFixedHeight(44)
        nc = QHBoxLayout(self.nav_capsule)
        nc.setContentsMargins(10, 4, 10, 4)
        nc.setSpacing(5)

        self._top_pills: dict[str, QPushButton] = {}
        self._icon_nav_keys = {"apps", "settings"}
        for key, label_key, slot in [
            ("home", "home", self.show_home),
            ("live_tv", "nav_live_tv", self.show_live_tv),
            ("movies", "nav_movies", self.show_movies_filter),
            ("series", "nav_series", self.show_series_filter),
            ("matches", "nav_matches", self.show_matches),
            ("history", "nav_continue", self.show_continue_watching),
        ]:
            pb = QPushButton(i18n.t(label_key))
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.clicked.connect(slot)
            self._top_pills[key] = pb
            nc.addWidget(pb)

        for key, ico_name, tip_key, slot in [
            ("apps", "apps", "apps_drawer", self.show_apps_drawer),
            ("settings", "settings", "settings", self.show_settings),
        ]:
            ib = QPushButton()
            ib.setObjectName("NavIconPill")
            ib.setIcon(svg_icon(ico_name, "#cbd5e1", 16))
            ib.setIconSize(QSize(16, 16))
            ib.setToolTip(i18n.t(tip_key))
            ib.setCursor(Qt.CursorShape.PointingHandCursor)
            ib.clicked.connect(slot)
            self._top_pills[key] = ib
            nc.addWidget(ib)

        tb.addWidget(self.nav_capsule)
        tb.addStretch(1)

        self.lang_btn = QPushButton("عربي" if i18n.lang == "en" else "EN")
        self.lang_btn.setObjectName("TitleBtn")
        self.lang_btn.setFixedWidth(56)
        self.lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_btn.clicked.connect(self._toggle_language)
        tb.addWidget(self.lang_btn)

        btn_min = QPushButton("─")
        btn_min.setObjectName("TitleBtn")
        btn_min.clicked.connect(self.showMinimized)
        tb.addWidget(btn_min)

        self.btn_max = QPushButton("❐")
        self.btn_max.setObjectName("TitleBtn")
        self.btn_max.clicked.connect(self._toggle_maximize)
        tb.addWidget(self.btn_max)

        btn_close = QPushButton("✕")
        btn_close.setObjectName("TitleBtnClose")
        btn_close.clicked.connect(self.close)
        tb.addWidget(btn_close)

        root.addWidget(self.title_bar)

        self.update_banner = UpdateBanner()
        self.update_banner.install_clicked.connect(lambda: self._open_update_dialog(auto_start=True))
        self.update_banner.details_clicked.connect(lambda: self._open_update_dialog(auto_start=False))
        self.update_banner.dismiss_clicked.connect(self.update_banner.hide)
        root.addWidget(self.update_banner)

        # ── Body (AeroGlass Icon Dock + Channels Drawer + Stack) ─────────
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # 1. Side AeroGlass Icon Dock
        self.rail = QWidget()
        self.rail.setObjectName("GlassRail")
        self.rail.setFixedWidth(self.RAIL_W)
        rail_lay = QVBoxLayout(self.rail)
        rail_lay.setContentsMargins(8, 14, 8, 14)
        rail_lay.setSpacing(10)

        self._rail_btns: dict[str, QPushButton] = {}
        nav_items = [
            ("home", "home", i18n.t("home"), self.show_home),
            ("apps", "apps", i18n.t("apps_drawer"), self.show_apps_drawer),
            ("matches", "matches", i18n.t("matches_nav"), self.show_matches),
            ("channels", "channels", i18n.t("channels"), self.show_channels),
            ("favorites", "heart", i18n.t("favorites"), self.show_favorites),
            ("history", "history", i18n.t("continue_watching"), self.show_continue_watching),
            ("downloads", "download", i18n.t("downloads"), self.show_downloads),
            ("extensions", "extensions", i18n.t("extensions"), self.show_extensions),
        ]
        for key, ico, tip, slot in nav_items:
            b = self._make_rail_btn(ico, tip, slot)
            self._rail_btns[key] = b
            rail_lay.addWidget(b, 0, Qt.AlignmentFlag.AlignCenter)

        rail_lay.addStretch()

        b_set = self._make_rail_btn("settings", i18n.t("settings"), self.show_settings)
        self._rail_btns["settings"] = b_set
        rail_lay.addWidget(b_set, 0, Qt.AlignmentFlag.AlignCenter)

        self.rail.hide()
        body.addWidget(self.rail)

        # 2. Resizable Channels Drawer + Main Content Stack (inside AutoFitSplitter)
        self._drawer_fav_only: bool = False
        self.browse_splitter = AutoFitSplitter(Qt.Orientation.Horizontal)
        self.browse_splitter.setHandleWidth(5)
        self.browse_splitter.setStyleSheet(
            "QSplitter::handle { background: rgba(255,255,255,0.05); border-radius: 2px; }"
            "QSplitter::handle:hover { background: rgba(255,255,255,0.34); }"
        )
        self.browse_splitter.handle_double_clicked.connect(lambda _: self._apply_drawer_sizing(force_auto=True))

        self.channels_drawer = QWidget()
        self.channels_drawer.setObjectName("ChannelsDrawer")
        self.channels_drawer.setMinimumWidth(190)
        self.channels_drawer.setMaximumWidth(460)
        cd = QVBoxLayout(self.channels_drawer)
        cd.setContentsMargins(10, 12, 10, 10)
        cd.setSpacing(8)

        self.lbl_sections = QLabel(i18n.t("channels"))
        self.lbl_sections.setStyleSheet("font-size: 13px; font-weight: 700; color: #c4b5fd; padding: 2px 6px; background: transparent;")
        cd.addWidget(self.lbl_sections)

        cat_search_row = QHBoxLayout()
        cat_search_row.setSpacing(6)
        self.cat_filter_input = QLineEdit()
        self.cat_filter_input.setObjectName("BridgeInput")
        self.cat_filter_input.setPlaceholderText(i18n.t("search"))
        self.cat_filter_input.textChanged.connect(self._filter_catalog_list)
        cat_search_row.addWidget(self.cat_filter_input, 1)
        self.btn_cat_filter_clear = make_clear_search_btn(self.cat_filter_input, lambda: self._filter_catalog_list(""))
        cat_search_row.addWidget(self.btn_cat_filter_clear)
        cd.addLayout(cat_search_row)

        self.btn_drawer_fav_only = QPushButton(i18n.t("fav_providers_only"))
        self.btn_drawer_fav_only.setObjectName("BackBtn")
        self.btn_drawer_fav_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_drawer_fav_only.clicked.connect(self._toggle_drawer_fav_providers)
        cd.addWidget(self.btn_drawer_fav_only)

        self.catalog_list = QListWidget()
        self.catalog_list.setObjectName("CatalogList")
        self.catalog_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.catalog_list.model().rowsMoved.connect(lambda *_: self._sync_order_from_list())
        self.catalog_list.itemClicked.connect(self.on_catalog_selected)
        cd.addWidget(self.catalog_list, 1)

        # Catalog reorder controls (Up / Down / Pin to Top)
        ord_row = QHBoxLayout()
        ord_row.setSpacing(4)
        self.btn_cat_up = QPushButton("▲")
        self.btn_cat_up.setObjectName("BackBtn")
        self.btn_cat_up.setToolTip(i18n.t("move_up"))
        self.btn_cat_up.clicked.connect(lambda: self._move_catalog(-1))
        ord_row.addWidget(self.btn_cat_up)

        self.btn_cat_down = QPushButton("▼")
        self.btn_cat_down.setObjectName("BackBtn")
        self.btn_cat_down.setToolTip(i18n.t("move_down"))
        self.btn_cat_down.clicked.connect(lambda: self._move_catalog(1))
        ord_row.addWidget(self.btn_cat_down)

        self.btn_cat_top = QPushButton("★")
        self.btn_cat_top.setObjectName("BackBtn")
        self.btn_cat_top.setToolTip(i18n.t("pin_top"))
        self.btn_cat_top.clicked.connect(self._pin_catalog_top)
        ord_row.addWidget(self.btn_cat_top)

        self.btn_cat_star_prov = QPushButton("☆")
        self.btn_cat_star_prov.setObjectName("BackBtn")
        self.btn_cat_star_prov.setToolTip(i18n.t("star_provider"))
        self.btn_cat_star_prov.clicked.connect(self._toggle_selected_catalog_star)
        ord_row.addWidget(self.btn_cat_star_prov)
        cd.addLayout(ord_row)

        self.channels_drawer.hide()
        self.browse_splitter.addWidget(self.channels_drawer)

        # 3. Main Content Stack
        self.stack = QStackedWidget()
        self.stack.currentChanged.connect(self._on_stack_changed)
        self.browse_splitter.addWidget(self.stack)
        self.browse_splitter.setSizes([250, 1170])
        body.addWidget(self.browse_splitter, 1)

        # PAGE 0 — Home Feed + Smart Filters
        self.home_page = HomePage()
        self.home_page.item_clicked_with_context.connect(self._set_item_context)
        self.home_page.item_clicked.connect(self.open_item)
        self.home_page.hero_play_requested.connect(self._play_hero_item)
        self.home_page.hero_download_requested.connect(
            lambda m: self._start_item_download(m.get("type", "movie"), m.get("id", ""), m.get("name", "video"), m.get("poster", ""))
        )
        self.home_page.see_all_catalog_with_genre.connect(self._open_catalog_with_genre)
        self.home_page.search_requested.connect(self._run_global_search)
        self.home_page.favorite_toggled.connect(self._on_card_fav_toggled)
        self.home_page.open_apps_drawer.connect(self.show_apps_drawer)
        self.home_page.active_subscription_selected.connect(self._sync_active_iptv_pages)
        self.home_page.nav_snapshot_requested.connect(self._on_home_substate_will_change)
        self.stack.addWidget(self.home_page)

        # PAGE 1 — Channels / Browse Grid
        browse_page = QWidget()
        bp = QVBoxLayout(browse_page)
        bp.setContentsMargins(14, 8, 14, 14)
        bp.setSpacing(10)

        browse_back_wrap = QWidget()
        browse_back_wrap.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        bb_lay = QHBoxLayout(browse_back_wrap)
        bb_lay.setContentsMargins(0, 0, 0, 0)
        self.btn_browse_back = QPushButton("←  " + i18n.t("back_to_browse"))
        self.btn_browse_back.setObjectName("BackBtn")
        self.btn_browse_back.setMinimumWidth(110)
        self.btn_browse_back.setFixedHeight(34)
        self.btn_browse_back.clicked.connect(self._on_global_back)
        bb_lay.addWidget(self.btn_browse_back)
        bb_lay.addStretch()
        bp.addWidget(browse_back_wrap)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.search_input.returnPressed.connect(self.on_search)
        search_row.addWidget(self.search_input, 1)

        self.btn_search_clear = make_clear_search_btn(self.search_input, self._on_browse_search_cleared)
        search_row.addWidget(self.btn_search_clear)

        self.btn_search = QPushButton("  " + i18n.t("search"))
        self.btn_search.setObjectName("SearchBtn")
        self.btn_search.setIcon(svg_icon("search", "#ffffff", 17))
        self.btn_search.clicked.connect(self.on_search)
        search_row.addWidget(self.btn_search)
        bp.addLayout(search_row)

        self.section_header = QLabel(i18n.t("choose_section"))
        self.section_header.setObjectName("SectionHeader")
        bp.addWidget(self.section_header)

        self.genre_strip = GenrePillStrip()
        self.genre_strip.genre_selected.connect(self._on_browse_genre)
        bp.addWidget(self.genre_strip)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_browse_scroll)

        browse_wrap = QWidget()
        bw_lay = QVBoxLayout(browse_wrap)
        bw_lay.setContentsMargins(0, 0, 0, 14)
        bw_lay.setSpacing(14)

        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        bw_lay.addWidget(self.grid_container)

        self.btn_load_more = QPushButton(i18n.t("load_more"))
        self.btn_load_more.setObjectName("ConnectBtn")
        self.btn_load_more.setFixedWidth(260)
        self.btn_load_more.clicked.connect(self._load_more_catalog)
        self.btn_load_more.hide()
        bw_lay.addWidget(self.btn_load_more, 0, Qt.AlignmentFlag.AlignCenter)

        self.scroll.setWidget(browse_wrap)
        bp.addWidget(self.scroll, 1)
        self.stack.addWidget(browse_page)

        # PAGE 2 — Netflix / Plex Details & Episodes Page
        self.details_page = DetailsPage()
        self.details_page.back_requested.connect(self._back_from_details)
        self.details_page.play_direct_requested.connect(self.play_direct_item)
        self.details_page.download_direct_requested.connect(self._download_direct_from_details)
        self.details_page.episode_selected.connect(self._play_episode_from_details)
        self.details_page.episode_download_requested.connect(self._download_episode_from_details)
        self.details_page.favorite_toggled.connect(self._sync_all_card_favs)
        self.btn_back_browse = self.details_page.btn_back_browse
        self.btn_watch = self.details_page.btn_watch
        self.btn_fav_detail = self.details_page.btn_fav_detail
        self.stack.addWidget(self.details_page)

        # PAGE 3 — Player
        self.player_widget = PlayerWidget()
        self.player_widget.back_requested.connect(self._exit_player)
        self.player_widget.fullscreen_toggled.connect(self._handle_fullscreen)
        self.player_widget.favorite_toggled.connect(lambda _: self._sync_all_card_favs())
        self.player_widget.episode_requested.connect(self._play_episode_from_details)
        self.player_widget.item_switch_requested.connect(self._switch_player_item)
        self.stack.addWidget(self.player_widget)

        # PAGE 4 — Offline Downloads
        self.downloads_page = DownloadsPage()
        self.downloads_page.play_offline.connect(self._play_offline_file)
        self.stack.addWidget(self.downloads_page)

        # PAGE 5 — Extensions & Repositories Manager
        self.extensions_page = ExtensionsPage()
        self.extensions_page.engine_reloaded.connect(lambda: self.connect_bridge(force_fresh=True))
        self.extensions_page.sources_changed.connect(self.refresh_manifest_only)
        self.extensions_page.open_catalog_requested.connect(self._jump_to_catalog_id)
        self.stack.addWidget(self.extensions_page)

        # PAGE 6 — Settings
        self.settings_page = SettingsPage()
        self.settings_page.language_toggled.connect(self._toggle_language)
        self.settings_page.refresh_requested.connect(lambda: self.connect_bridge(force_fresh=True))
        self.settings_page.open_downloads_requested.connect(self.show_downloads)
        self.settings_page.check_updates_requested.connect(lambda: self.check_app_updates(manual=True))
        self.settings_page.open_extensions_requested.connect(self.show_extensions)
        self.settings_page.subscriptions_changed.connect(self._on_subscriptions_changed)
        self.settings_page.library_display_changed.connect(self._on_library_display_changed)
        self.stack.addWidget(self.settings_page)

        # PAGE 7 — Smart TV App Drawer
        self.apps_page = AppsDrawerPage()
        self.apps_page.app_launched.connect(self._open_library_home)
        self.apps_page.add_source_requested.connect(self.show_extensions)
        self.apps_page.pins_changed.connect(lambda: self.home_page.load_feed())
        self.stack.addWidget(self.apps_page)

        # PAGE 8 — Dedicated Today's Matches (Yalla Shoot + Sports IPTV)
        self.matches_page = MatchesPage()
        self.matches_page.watch_match.connect(self._watch_match_live)
        self.matches_page.watch_sports_channel.connect(self._watch_live_channel)
        self.stack.addWidget(self.matches_page)

        # PAGE 9 — Morph 3-Pane Live TV Screen
        self.live_tv_page = LiveTVPage()
        self.live_tv_page.watch_channel.connect(self._watch_live_channel)
        self.live_tv_page.open_iptv_settings.connect(lambda: (self.show_settings(), self.settings_page.open_section("add_sub")))
        self.stack.addWidget(self.live_tv_page)

        # PAGE 10 — Standalone Continue Watching Tab
        self.continue_page = ContinueWatchingPage()
        self.continue_page.item_clicked_with_context.connect(self._set_item_context)
        self.continue_page.item_clicked.connect(self.open_item)
        self.stack.addWidget(self.continue_page)

        # PAGE 11 & 12 — Morph 2-Pane Dedicated Movies & Series Libraries
        self.movies_page = VODBrowsePage("movie")
        self.movies_page.item_clicked_with_context.connect(self._set_item_context)
        self.movies_page.item_clicked.connect(self.open_item)
        self.movies_page.favorite_toggled.connect(self._on_card_fav_toggled)
        self.movies_page.open_iptv_settings.connect(lambda: (self.show_settings(), self.settings_page.open_section("add_sub")))
        self.stack.addWidget(self.movies_page)

        self.series_page = VODBrowsePage("series")
        self.series_page.item_clicked_with_context.connect(self._set_item_context)
        self.series_page.item_clicked.connect(self.open_item)
        self.series_page.favorite_toggled.connect(self._on_card_fav_toggled)
        self.series_page.open_iptv_settings.connect(lambda: (self.show_settings(), self.settings_page.open_section("add_sub")))
        self.stack.addWidget(self.series_page)

        root.addLayout(body, 1)

        # ── Sleek Bottom Utility & Status Bar (Search, Favorites, Downloads, Refresh, Clock & Date) ──
        self.bottom_bar = QFrame()
        self.bottom_bar.setObjectName("BottomStatusBar")
        self.bottom_bar.setFixedHeight(38)
        bb = QHBoxLayout(self.bottom_bar)
        bb.setContentsMargins(16, 4, 16, 4)
        bb.setSpacing(8)

        self.btn_bottom_search = QPushButton("  " + i18n.t("search"))
        self.btn_bottom_search.setObjectName("BackBtn")
        self.btn_bottom_search.setIcon(svg_icon("search", "#e2e8f0", 14))
        self.btn_bottom_search.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bottom_search.clicked.connect(self.show_channels_search)
        bb.addWidget(self.btn_bottom_search)

        self.btn_bottom_favs = QPushButton("  " + i18n.t("favorites"))
        self.btn_bottom_favs.setObjectName("BackBtn")
        self.btn_bottom_favs.setIcon(svg_icon("heart", "#ef4444", 14))
        self.btn_bottom_favs.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bottom_favs.clicked.connect(self.show_favorites)
        bb.addWidget(self.btn_bottom_favs)

        self.btn_bottom_downloads = QPushButton("  " + i18n.t("downloads"))
        self.btn_bottom_downloads.setObjectName("BackBtn")
        self.btn_bottom_downloads.setIcon(svg_icon("download", "#60a5fa", 14))
        self.btn_bottom_downloads.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bottom_downloads.clicked.connect(self.show_downloads)
        bb.addWidget(self.btn_bottom_downloads)

        self.btn_global_refresh = QPushButton("  " + i18n.t("refresh"))
        self.btn_global_refresh.setObjectName("BackBtn")
        self.btn_global_refresh.setIcon(svg_icon("refresh", "#cbd5e1", 14))
        self.btn_global_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_global_refresh.clicked.connect(self._on_global_refresh)
        bb.addWidget(self.btn_global_refresh)

        bb.addStretch(1)

        self.btn_update_pill = QPushButton()
        self.btn_update_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update_pill.setStyleSheet(
            "QPushButton { background: rgba(16,185,129,0.22); border: 1px solid #34d399;"
            "border-radius: 11px; padding: 3px 10px; color: #6ee7b7; font-size: 11px; font-weight: 900; }"
            "QPushButton:hover { background: rgba(16,185,129,0.38); color: #ffffff; }"
        )
        self.btn_update_pill.clicked.connect(lambda: self._open_update_dialog(auto_start=False))
        self.btn_update_pill.hide()
        bb.addWidget(self.btn_update_pill)

        self.status_pill = QPushButton(i18n.t("starting_bridge"))
        self.status_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status_pill.setToolTip(i18n.t("srv_mgr_title"))
        self.status_pill.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(52,211,153,0.18), stop:1 rgba(16,185,129,0.10));"
            "border: 1px solid rgba(52,211,153,0.45); border-top: 1px solid rgba(110,231,183,0.65);"
            "border-radius: 11px; padding: 3px 12px; color: #a7f3d0; font-size: 11px; font-weight: 800; }"
            "QPushButton:hover { background: rgba(16,185,129,0.28); border-color: #6ee7b7; color: #ffffff; }"
        )
        self.status_pill.clicked.connect(self._open_servers_manager)
        bb.addWidget(self.status_pill)

        self.clock_lbl = QLabel(time.strftime("%H:%M"))
        self.clock_lbl.setStyleSheet("color: #ffffff; font-size: 13px; font-weight: 800; background: transparent; padding-left: 6px;")
        self.date_lbl = QLabel(time.strftime("%a, %d %b"))
        self.date_lbl.setStyleSheet("color: #9aa3b2; font-size: 11.5px; font-weight: 600; background: transparent;")
        bb.addWidget(self.clock_lbl)
        bb.addWidget(self.date_lbl)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(15000)
        self._clock_timer.timeout.connect(
            lambda: (self.clock_lbl.setText(time.strftime("%H:%M")), self.date_lbl.setText(time.strftime("%a, %d %b")))
        )
        self._clock_timer.start()

        root.addWidget(self.bottom_bar)
        self._style_rail("home")

    def _load_title_logo(self):
        self.logo_icon.setIcon(svg_icon("mooza_tv_logo", "#eef2f6", 26))
        self.logo_icon.setIconSize(QSize(26, 26))

    @staticmethod
    def _make_rail_btn(icon_name: str, tooltip: str, slot) -> QPushButton:
        btn = QPushButton()
        btn.setIcon(svg_icon(icon_name, "#a8adc4", 21))
        btn.setIconSize(QSize(21, 21))
        btn.setFixedSize(46, 46)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(slot)
        return btn

    def _style_rail(self, active_key: str):
        self._active_nav = active_key
        icon_map = {
            "home": "home",
            "apps": "apps",
            "matches": "matches",
            "channels": "channels",
            "favorites": "heart",
            "history": "history",
            "downloads": "download",
            "extensions": "extensions",
            "settings": "settings",
            "search": "search",
        }
        for key, btn in self._rail_btns.items():
            is_act = (key == active_key)
            btn.setIcon(svg_icon(icon_map.get(key, "apps"), "#14171d" if is_act else "#a5adcb", 21))
        for key, pb in self._top_pills.items():
            is_act = (key == active_key)
            if key in self._icon_nav_keys:
                pb.setObjectName("NavIconPillActive" if is_act else "NavIconPill")
                ico_c = "#14171d" if is_act else "#cbd5e1"
                pb.setIcon(svg_icon(icon_map.get(key, "apps"), ico_c, 16))
            else:
                pb.setObjectName("TopNavPillActive" if is_act else "TopNavPill")
            pb.style().unpolish(pb)
            pb.style().polish(pb)
        for key, b in [("search", self.btn_bottom_search), ("favorites", self.btn_bottom_favs), ("downloads", self.btn_bottom_downloads)]:
            is_act = (key == active_key)
            b.setObjectName("TopNavPillActive" if is_act else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)
        self._sync_responsive_header()

    def _sync_responsive_header(self):
        w = self.width() or 1280
        if w < 1100:
            fpx, pad_x = 10, 8
        elif w < 1340:
            fpx, pad_x = 11, 11
        else:
            fpx, pad_x = 12, 15
        for key, pb in self._top_pills.items():
            if key in self._icon_nav_keys:
                continue
            is_act = (pb.objectName() == "TopNavPillActive")
            if is_act:
                pb.setStyleSheet(
                    f"font-size: {fpx}px; font-weight: 800; padding: 5px {pad_x}px;"
                )
            else:
                pb.setStyleSheet(
                    f"font-size: {fpx}px; font-weight: 700; padding: 5px {pad_x}px;"
                )

    def _capture_nav_state(self) -> dict:
        return {
            "page": self.stack.currentIndex(),
            "nav": self._active_nav,
            "home_type": self.home_page._type_filter,
            "home_src": self.home_page._source_filter,
            "home_y": self.home_page.scroll.verticalScrollBar().value(),
            "movies_src": self.movies_page._active_source_key,
            "movies_cat": self.movies_page._active_cat_id,
            "movies_y": self.movies_page.scroll.verticalScrollBar().value(),
            "series_src": self.series_page._active_source_key,
            "series_cat": self.series_page._active_cat_id,
            "series_y": self.series_page.scroll.verticalScrollBar().value(),
            "live_src": self.live_tv_page._active_source_key,
            "live_cat": self.live_tv_page._active_cat_id,
            "live_y": self.live_tv_page.ch_scroll.verticalScrollBar().value(),
            "matches_tab": self.matches_page._view_tab,
            "matches_filter": self.matches_page._filter,
            "matches_league": self.matches_page._league_filter,
            "matches_fav": self.matches_page._fav_teams_only,
            "matches_y": self.matches_page.scroll.verticalScrollBar().value(),
            "settings_tab": self.settings_page._active_tab,
            "browse_drawer": self.channels_drawer.isVisible(),
            "browse_cat": self._active_cat,
            "browse_genre": self._active_genre,
            "browse_y": self.scroll.verticalScrollBar().value(),
            "details_meta": dict(self.current_meta) if self.stack.currentIndex() == self.PAGE_DETAILS and self.current_meta else None,
        }

    def _on_home_substate_will_change(self):
        if not self._nav_restoring and self.stack.currentIndex() == self.PAGE_HOME:
            self._push_nav_snapshot(None)

    def _push_nav_snapshot(self, target_page: int | None = None):
        if self._nav_restoring:
            return
        cur = self.stack.currentIndex()
        if cur == self.PAGE_PLAYER:
            return
        if target_page is not None and cur == target_page and cur not in (self.PAGE_BROWSE, self.PAGE_DETAILS):
            return
        snap = self._capture_nav_state()
        if self._nav_history:
            prev = self._nav_history[-1]
            same_key = (
                prev["page"] == snap["page"]
                and prev["nav"] == snap["nav"]
                and prev["home_type"] == snap["home_type"]
                and prev["home_src"] == snap["home_src"]
                and prev["movies_cat"] == snap["movies_cat"]
                and prev["series_cat"] == snap["series_cat"]
                and prev["live_cat"] == snap["live_cat"]
                and prev["settings_tab"] == snap["settings_tab"]
            )
            if same_key:
                self._nav_history[-1] = snap
                return
        self._nav_history.append(snap)
        if len(self._nav_history) > 30:
            self._nav_history.pop(0)

    def _enter_page(self, target_page: int, nav_key: str | None = None):
        if not self._nav_restoring:
            self._push_nav_snapshot(target_page)
        if nav_key:
            self._style_rail(nav_key)
        self.stack.setCurrentIndex(target_page)
        self._sync_global_back()

    def _restore_nav_state(self, entry: dict):
        self._nav_restoring = True
        try:
            p = int(entry.get("page", self.PAGE_HOME))
            nav = str(entry.get("nav") or "home")
            self._style_rail(nav)
            self.channels_drawer.setVisible(bool(entry.get("browse_drawer")) if p == self.PAGE_BROWSE else False)

            if p == self.PAGE_HOME:
                want_t = str(entry.get("home_type") or "all")
                want_s = str(entry.get("home_src") or "all")
                changed = (self.home_page._type_filter != want_t) or (self.home_page._source_filter != want_s)
                if changed:
                    self.home_page._type_filter = want_t
                    self.home_page._source_filter = want_s
                    idx_s = self.home_page.source_combo.findData(want_s)
                    self.home_page.source_combo.blockSignals(True)
                    if idx_s >= 0:
                        self.home_page.source_combo.setCurrentIndex(idx_s)
                    self.home_page.source_combo.blockSignals(False)
                    self.home_page._style_pills()
                    self.home_page._sync_provider_star_btn()
                    self.home_page.load_feed()
                self.stack.setCurrentIndex(self.PAGE_HOME)
                self._sync_all_card_favs()
                hy = int(entry.get("home_y") or 0)
                QTimer.singleShot(25, lambda v=hy: self.home_page.scroll.verticalScrollBar().setValue(v))

            elif p in (self.PAGE_MOVIES, self.PAGE_SERIES):
                vp = self.movies_page if p == self.PAGE_MOVIES else self.series_page
                src_k = str(entry.get("movies_src" if p == self.PAGE_MOVIES else "series_src") or "all")
                cat_k = str(entry.get("movies_cat" if p == self.PAGE_MOVIES else "series_cat") or "_all")
                vy = int(entry.get("movies_y" if p == self.PAGE_MOVIES else "series_y") or 0)
                if not vp._all_items:
                    vp._active_source_key = src_k
                    vp._active_cat_id = cat_k
                    vp.set_data(self.client, self.catalogs)
                elif vp._active_source_key != src_k:
                    vp._active_source_key = src_k
                    vp._active_cat_id = cat_k
                    vp.refresh_data(force=False)
                elif vp._active_cat_id != cat_k:
                    vp._select_category(cat_k)
                self.stack.setCurrentIndex(p)
                QTimer.singleShot(25, lambda w=vp, v=vy: w.scroll.verticalScrollBar().setValue(v))

            elif p == self.PAGE_LIVE_TV:
                lsrc = str(entry.get("live_src") or "")
                lcat = str(entry.get("live_cat") or "_all")
                ly = int(entry.get("live_y") or 0)
                if not self.live_tv_page._all_channels:
                    self.live_tv_page._active_source_key = lsrc
                    self.live_tv_page._active_cat_id = lcat
                    self.live_tv_page.set_data(self.client, self.catalogs)
                elif self.live_tv_page._active_source_key != lsrc:
                    self.live_tv_page._active_source_key = lsrc
                    self.live_tv_page._active_cat_id = lcat
                    self.live_tv_page.refresh_live_tv(force=False)
                elif self.live_tv_page._active_cat_id != lcat:
                    self.live_tv_page._select_category(lcat)
                self.stack.setCurrentIndex(self.PAGE_LIVE_TV)
                QTimer.singleShot(25, lambda v=ly: self.live_tv_page.ch_scroll.verticalScrollBar().setValue(v))

            elif p == self.PAGE_MATCHES:
                self.matches_page._view_tab = str(entry.get("matches_tab") or "matches")
                self.matches_page._filter = str(entry.get("matches_filter") or "all")
                self.matches_page._league_filter = str(entry.get("matches_league") or "all")
                self.matches_page._fav_teams_only = bool(entry.get("matches_fav"))
                self.matches_page._style_pills()
                self.matches_page._render_cards()
                self.stack.setCurrentIndex(self.PAGE_MATCHES)
                my = int(entry.get("matches_y") or 0)
                QTimer.singleShot(25, lambda v=my: self.matches_page.scroll.verticalScrollBar().setValue(v))

            elif p == self.PAGE_SETTINGS:
                self.settings_page.open_section(str(entry.get("settings_tab") or "add_sub"))
                self.stack.setCurrentIndex(self.PAGE_SETTINGS)

            elif p == self.PAGE_DETAILS:
                dm = entry.get("details_meta")
                if dm and dm.get("id") != (self.details_page._meta or {}).get("id"):
                    self.current_meta = dm
                    self.details_page.set_item(dm, fallback=dm)
                self.details_page.refresh_progress()
                self.stack.setCurrentIndex(self.PAGE_DETAILS)
                self._sync_detail_fav_btn()
                self._sync_all_card_favs()

            elif p == self.PAGE_BROWSE:
                self.stack.setCurrentIndex(self.PAGE_BROWSE)
                by = int(entry.get("browse_y") or 0)
                QTimer.singleShot(25, lambda v=by: self.scroll.verticalScrollBar().setValue(v))

            else:
                self.stack.setCurrentIndex(p)
        finally:
            self._nav_restoring = False
            self._sync_global_back()

    def _go_back_in_history(self) -> bool:
        while self._nav_history:
            prev = self._nav_history.pop()
            if prev.get("page") == self.PAGE_PLAYER:
                continue
            self._restore_nav_state(prev)
            return True
        return False

    def _sync_global_back(self):
        idx = self.stack.currentIndex()
        self.btn_global_back.setEnabled(bool(self._nav_history) or idx != self.PAGE_HOME)

    def _on_global_back(self):
        idx = self.stack.currentIndex()
        if idx == self.PAGE_PLAYER:
            self.player_widget._on_back()
        elif idx == self.PAGE_DETAILS:
            self._back_from_details()
        elif not self._go_back_in_history() and idx != self.PAGE_HOME:
            self.show_home()

    def _on_global_refresh(self):
        self.btn_global_refresh.setEnabled(False)
        self.btn_global_refresh.setText(i18n.t("refreshing"))
        self.status_pill.setText(i18n.t("refreshing"))
        media_cache.clear_all()
        custom_sources._m3u_cache.clear()
        iptv_manager.clear_runtime_cache()

        def finish():
            self.btn_global_refresh.setEnabled(True)
            self.btn_global_refresh.setText(i18n.t("refresh"))

        def on_ok(manifest):
            self._set_raw_catalogs(manifest.get("catalogs", []))
            self._populate_catalog_list(self.cat_filter_input.text())
            self.apps_page.set_catalogs(self.catalogs)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            self.home_page.set_data(self.client, self.catalogs, force_fresh=True)
            self.live_tv_page.set_data(self.client, self.catalogs, force=True)
            self.movies_page.set_data(self.client, self.catalogs, force=True)
            self.series_page.set_data(self.client, self.catalogs, force=True)
            idx = self.stack.currentIndex()
            if idx == self.PAGE_CONTINUE:
                self.continue_page.refresh()
            elif idx == self.PAGE_BROWSE:
                if self._active_nav == "favorites":
                    self.show_favorites()
                elif self._active_cat:
                    self._load_catalog(self._active_cat, genre=self._active_genre)
            elif idx == self.PAGE_EXTENSIONS:
                self.extensions_page.refresh_repos()
            elif idx == self.PAGE_DOWNLOADS:
                self.downloads_page.refresh()
            elif idx == self.PAGE_MATCHES:
                self.matches_page.refresh_matches(force=True)
            finish()

        def on_err(_):
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            finish()

        def do_refresh():
            if not is_bridge_alive(get_bridge_url()):
                ensure_bridge_running(wait_seconds=20.0)
            self.client.base_url = get_bridge_url()
            return self.client.get_manifest()

        self._sig_gr = run_async(do_refresh, on_ok, on_err)

    # ══════════════════════════════════════════════════════════════════════
    #  Navigation
    # ══════════════════════════════════════════════════════════════════════
    def show_home(self):
        self.channels_drawer.hide()
        already_home = (self.stack.currentIndex() == self.PAGE_HOME)
        self._enter_page(self.PAGE_HOME, "home")
        if already_home and not self._nav_restoring and self.home_page._type_filter != "all":
            self.home_page._set_type_filter("all")
        self._sync_all_card_favs()

    def show_live_tv(self):
        self.channels_drawer.hide()
        self._enter_page(self.PAGE_LIVE_TV, "live_tv")
        if not self.live_tv_page._all_channels:
            self.live_tv_page.set_data(self.client, self.catalogs)

    def show_movies_filter(self):
        self.channels_drawer.hide()
        self._enter_page(self.PAGE_MOVIES, "movies")
        if not self.movies_page._all_items:
            self.movies_page.set_data(self.client, self.catalogs)

    def show_series_filter(self):
        self.channels_drawer.hide()
        self._enter_page(self.PAGE_SERIES, "series")
        if not self.series_page._all_items:
            self.series_page.set_data(self.client, self.catalogs)

    def _sync_active_iptv_pages(self, sid: str):
        key = f"iptv:{sid}"
        for pkey, page in (
            ("active_live_source", self.live_tv_page),
            ("active_movies_source", self.movies_page),
            ("active_series_source", self.series_page),
        ):
            preferences.set(pkey, key)
            page._active_source_key = key
            if hasattr(page, "_all_channels"):
                page._all_channels = []
                page._sync_source_btn_label()
            elif hasattr(page, "_all_items"):
                page._all_items = []
                page._sync_source_btn_label()

    def _play_hero_item(self, meta: dict):
        if not meta:
            return
        self._switch_player_item(meta, [meta], 0)

    def show_channels_search(self):
        self.channels_drawer.show()
        self.search_input.clear()
        self.home_page.clear_search()
        self._enter_page(self.PAGE_BROWSE, "search")
        self.search_input.setFocus()

    def _on_stack_changed(self, idx: int):
        if hasattr(self, "live_tv_page") and idx != self.PAGE_LIVE_TV:
            self.live_tv_page.stop_preview(destroy=True)
        if hasattr(self, "player_widget") and idx != self.PAGE_PLAYER:
            self.player_widget.stop()
        if hasattr(self, "bottom_bar"):
            self.bottom_bar.setVisible(idx != self.PAGE_PLAYER)
        if hasattr(self, "search_input") and idx not in (self.PAGE_BROWSE, self.PAGE_DETAILS, self.PAGE_PLAYER):
            if self.search_input.text():
                self.search_input.clear()

    def _on_browse_search_cleared(self):
        self._browse_token += 1
        self._clear_grid()
        if self._active_cat:
            self._load_catalog(self._active_cat, genre=self._active_genre)
        else:
            self.section_header.setText(i18n.t("choose_section"))

    def _watch_live_channel(self, ch: dict, playlist: list, idx: int):
        self.live_tv_page.stop_preview()
        self.current_meta = ch
        self._played_from_matches = False
        self._played_from_live_tv = True
        self._context_items = list(playlist)
        self._context_index = idx
        self.fetch_and_play(
            ch.get("type", "tv"),
            ch.get("id", ""),
            ch.get("name", ""),
            playlist_items=playlist,
            playlist_index=idx,
        )

    def _on_library_display_changed(self):
        self.live_tv_page.refresh_display_layout()
        self.movies_page.refresh_display_layout()
        self.series_page.refresh_display_layout()
        self._apply_drawer_sizing()
        self.home_page.load_feed()

    def _apply_drawer_sizing(self, force_auto: bool = False):
        mode = "auto" if force_auto else str(preferences.get("sidebar_width_mode", "auto"))
        if mode == "auto":
            texts = [self.catalog_list.item(i).text() for i in range(self.catalog_list.count())]
            target_w = fit_sidebar_width(texts, self.catalog_list.font(), min_w=210, max_w=420, pad=56, default_w=250)
        elif mode.isdigit():
            target_w = max(190, min(450, int(mode)))
        else:
            target_w = 250
        cur = self.browse_splitter.sizes()
        tot = sum(cur) or 1420
        self.browse_splitter.setSizes([target_w, max(500, tot - target_w)])

    def _download_direct_from_details(self):
        if not self.current_meta:
            return
        self._start_item_download(
            self.current_meta.get("type", "movie"),
            self.current_meta.get("id", ""),
            self.current_meta.get("name", "video"),
            self.current_meta.get("poster", ""),
        )

    def _download_episode_from_details(self, ep: dict):
        s = ep.get("_norm_season") or ep.get("season") or 1
        e = ep.get("_norm_episode") or ep.get("episode") or 1
        ep_title = ep.get("title") or ep.get("name") or ""
        series_name = self.current_meta.get("name", "")
        full_title = f"{series_name} S{int(s):02d}E{int(e):02d}" + (f" - {ep_title}" if ep_title else "")
        self._start_item_download(
            self.current_meta.get("type", "series"),
            ep.get("id", ""),
            full_title,
            self.current_meta.get("poster", ""),
        )

    def _start_item_download(self, item_type: str, item_id: str, title: str, poster: str = ""):
        if not item_id:
            return
        self.status_pill.setText(i18n.t("dl_resolving"))

        def on_ok(streams: list[dict]):
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            valid = [s for s in (streams or []) if s.get("url")]
            if not valid:
                QMessageBox.warning(self, i18n.t("no_streams_title"), i18n.t("no_streams"))
                return
            # Prefer direct downloadable video files (.mp4/.mkv/.ts) over HLS if multiple streams exist
            direct = next(
                (s for s in valid if any(ext in s["url"].lower() for ext in (".mp4", ".mkv", ".avi", ".mov"))),
                valid[0],
            )
            hints = direct.get("behaviorHints") or {}
            req_h = (hints.get("proxyHeaders") or {}).get("request") or {}
            download_manager.start_download(
                title=title,
                url=direct["url"],
                headers=req_h,
                poster=poster,
                item_id=item_id,
            )
            QMessageBox.information(self, i18n.t("downloads"), i18n.t("dl_queued_msg", title=title))

        def on_err(err: str):
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            QMessageBox.warning(self, i18n.t("error_playback"), f"{i18n.t('error_streams')}:\n{err}")

        self._sig_dl = run_async(lambda: self.client.get_streams(item_type, item_id), on_ok, on_err)

    def _set_raw_catalogs(self, raw_cats: list[dict]) -> list[dict]:
        self._raw_catalogs = list(raw_cats or [])
        filtered: list[dict] = []
        for c in self._raw_catalogs:
            cid = str(c.get("id") or "")
            if cid.startswith("iptv_sub_"):
                sid = str(c.get("_iptv_sub_id") or "")
                if sid and not iptv_manager.is_subscription_enabled(sid):
                    continue
            elif not custom_sources.is_source_enabled(cid):
                continue
            filtered.append(c)
        self.catalogs = filtered
        return filtered

    def _apply_live_provider_toggle(self):
        """Immediately apply connect/disconnect provider changes across UI pages."""
        self._set_raw_catalogs(self._raw_catalogs)
        self._populate_catalog_list(self.cat_filter_input.text())
        self.apps_page.set_catalogs(self.catalogs)
        self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
        self.home_page.set_data(self.client, self.catalogs, force_fresh=False)
        self.live_tv_page.set_data(self.client, self.catalogs, force=False)
        self.movies_page.set_data(self.client, self.catalogs, force=False)
        self.series_page.set_data(self.client, self.catalogs, force=False)
        self.settings_page._refresh_subs_views()

    def _open_servers_manager(self):
        dlg = _ProvidersStatusDialog(
            raw_catalogs=self._raw_catalogs,
            on_changed=self._apply_live_provider_toggle,
            on_open_settings=lambda: (self.show_settings(), self.settings_page.open_section("subs")),
            parent=self,
        )
        dlg.exec()

    def _on_subscriptions_changed(self):
        self.live_tv_page.refresh_live_tv(force=True)
        self.movies_page.set_data(self.client, self.catalogs, force=True)
        self.series_page.set_data(self.client, self.catalogs, force=True)
        self.matches_page._load_sports_channels()
        self.refresh_manifest_only()
        iptv_manager.prefetch_all_background()

    def show_apps_drawer(self):
        self.channels_drawer.hide()
        self.apps_page.set_catalogs(self.catalogs)
        self._enter_page(self.PAGE_APPS, "apps")

    def show_matches(self):
        self.channels_drawer.hide()
        self._enter_page(self.PAGE_MATCHES, "matches")
        if not self.matches_page._matches:
            self.matches_page.refresh_matches(force=False)

    def _watch_match_live(self, match_meta: dict):
        self.current_meta = match_meta
        self._played_from_matches = True
        matches = list(self.matches_page._matches)
        idx = next((i for i, m in enumerate(matches) if m.get("id") == match_meta.get("id")), 0 if matches else -1)
        self._context_items = matches
        self._context_index = idx
        self.fetch_and_play(
            match_meta.get("type", "tv"),
            match_meta.get("id", ""),
            match_meta.get("name", ""),
            playlist_items=matches,
            playlist_index=idx,
        )

    def show_channels(self):
        self.channels_drawer.show()
        self._enter_page(self.PAGE_BROWSE, "channels")
        if self._active_cat is None:
            target = self._last_browse_cat or (self.catalogs[0] if self.catalogs else None)
            if target:
                self._load_catalog(target, genre=self._last_browse_genre if target == self._last_browse_cat else None)
                return
        self._sync_all_card_favs()

    def show_favorites(self):
        self._browse_token += 1
        self.channels_drawer.hide()
        self._active_cat = None
        self._active_genre = None
        self.genre_strip.hide()
        self._has_more = False
        self.btn_load_more.hide()
        self._enter_page(self.PAGE_BROWSE, "favorites")
        self.scroll.verticalScrollBar().setValue(0)
        favs = favorites.get_all()
        self.section_header.setText(f"❤️ {i18n.t('favorites')}  ({len(favs)})")
        if favs:
            self._populate_grid(favs)
        else:
            self._clear_grid()
            empty = QLabel(i18n.t("favorites_empty"))
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setStyleSheet("color: #8b8fa8; font-size: 14px; padding: 60px 20px; background: transparent;")
            self.grid_layout.addWidget(empty, 0, 0)

    def show_continue_watching(self):
        self.channels_drawer.hide()
        self.continue_page.refresh()
        self._enter_page(self.PAGE_CONTINUE, "history")

    def show_downloads(self):
        self.channels_drawer.hide()
        self.downloads_page.refresh()
        self._enter_page(self.PAGE_DOWNLOADS, "downloads")

    def show_extensions(self):
        self.channels_drawer.hide()
        self._enter_page(self.PAGE_EXTENSIONS, "extensions")

    def show_settings(self):
        self.channels_drawer.hide()
        self._enter_page(self.PAGE_SETTINGS, "settings")

    def _back_from_details(self):
        if self._go_back_in_history():
            return
        if self._active_nav == "home":
            self.show_home()
        elif self._active_nav == "movies":
            self.show_movies_filter()
        elif self._active_nav == "series":
            self.show_series_filter()
        elif self._active_nav == "live_tv":
            self.show_live_tv()
        elif self._active_nav == "apps":
            self.show_apps_drawer()
        elif self._active_nav == "matches":
            self.show_matches()
        elif self._active_nav == "favorites":
            self.show_favorites()
        elif self._active_nav == "history":
            self.show_continue_watching()
        else:
            self.show_channels()

    # ══════════════════════════════════════════════════════════════════════
    #  Shortcuts & Window Events
    # ══════════════════════════════════════════════════════════════════════
    def _bind_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key.Key_F11), self, self._toggle_maximize)

    def keyPressEvent(self, event):
        if self.stack.currentIndex() == self.PAGE_PLAYER:
            if self.player_widget.handle_key(event):
                return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.title_bar.geometry().contains(event.pos()):
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.title_bar.geometry().contains(event.pos()):
            self._toggle_maximize()
        super().mouseDoubleClickEvent(event)

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
            self.btn_max.setText("□")
        else:
            self.showMaximized()
            self.btn_max.setText("❐")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_top_pills"):
            self._sync_responsive_header()

    def apply_visual_theme(self):
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(preferences.button_style, preferences.glass_mode))
        self.apply_glass()
        self._style_rail(self._active_nav)
        self.home_page._style_pills()
        self.apps_page._style_pills()
        self.matches_page._style_pills()

    def apply_glass(self):
        hwnd = int(self.winId())
        self._glass_ok = enable_window_effects(hwnd, mode=preferences.glass_mode)
        if self._glass_ok:
            set_border_color(hwnd, 90, 98, 114)
        else:
            self.setStyleSheet(FALLBACK_BG)

    # ══════════════════════════════════════════════════════════════════════
    #  Language
    # ══════════════════════════════════════════════════════════════════════
    def _toggle_language(self):
        i18n.toggle()

    def _apply_direction(self):
        if i18n.is_rtl:
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        else:
            self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def _on_lang_changed(self):
        self._apply_direction()
        self.lang_btn.setText("عربي" if i18n.lang == "en" else "EN")
        self.lbl_sections.setText(i18n.t("channels"))
        self.btn_drawer_fav_only.setText(i18n.t("fav_providers_only"))
        self.btn_cat_star_prov.setToolTip(i18n.t("star_provider"))
        self.btn_cat_filter_clear.setToolTip(i18n.t("clear_search"))
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.btn_search_clear.setToolTip(i18n.t("clear_search"))
        self.btn_search.setText("  " + i18n.t("search"))
        self.btn_load_more.setText(i18n.t("load_more"))
        self.btn_browse_back.setText("←  " + i18n.t("back_to_browse"))
        self.btn_global_back.setText(" " + i18n.t("back"))
        self.btn_global_refresh.setText("  " + i18n.t("refresh"))
        self.btn_bottom_search.setText("  " + i18n.t("search"))
        self.btn_bottom_favs.setText("  " + i18n.t("favorites"))
        self.btn_bottom_downloads.setText("  " + i18n.t("downloads"))

        top_labels = {
            "home": "home",
            "live_tv": "nav_live_tv",
            "movies": "nav_movies",
            "series": "nav_series",
            "matches": "nav_matches",
            "history": "nav_continue",
        }
        for k, tkey in top_labels.items():
            if k in self._top_pills:
                self._top_pills[k].setText(i18n.t(tkey))

        tips = {
            "apps": i18n.t("apps_drawer"),
            "favorites": i18n.t("favorites"),
            "downloads": i18n.t("downloads"),
            "search": i18n.t("search"),
            "settings": i18n.t("settings"),
        }
        for k, tip in tips.items():
            if k in self._top_pills:
                self._top_pills[k].setToolTip(tip)

        self.home_page.retranslate()
        self.live_tv_page.retranslate()
        self.movies_page.retranslate()
        self.series_page.retranslate()
        self.continue_page.retranslate()
        self.apps_page.retranslate()
        self.matches_page.retranslate()
        self.details_page.retranslate()
        self.player_widget.retranslate()
        self.downloads_page.retranslate()
        self.extensions_page.retranslate()
        self.settings_page.retranslate()
        self.update_banner.retranslate()
        if self._latest_update:
            self.btn_update_pill.setText(i18n.t("upd_pill_btn", version=self._latest_update.version))
            self.settings_page.set_update_subtitle(
                i18n.t("upd_banner_msg", version=self._latest_update.version)
            )
        if self._active_cat and self.genre_strip.isVisible():
            self.genre_strip.set_genres(extract_catalog_genres(self._active_cat), active=self._active_genre)

    # ══════════════════════════════════════════════════════════════════════
    #  Embedded Bridge Connection
    # ══════════════════════════════════════════════════════════════════════
    def connect_bridge(self, force_fresh: bool = False):
        if force_fresh:
            media_cache.clear_all()
            custom_sources._m3u_cache.clear()
            iptv_manager.clear_runtime_cache(purge_disk=True)

        # Ultra-fast 0ms startup from disk cache before background live sync completes
        if not force_fresh:
            cached = self.client.get_cached_manifest()
            if cached and cached.get("catalogs"):
                self._set_raw_catalogs(cached["catalogs"])
                self._populate_catalog_list(self.cat_filter_input.text())
                self._apply_drawer_sizing()
                self.apps_page.set_catalogs(self.catalogs)
                self.home_page.set_data(self.client, self.catalogs, force_fresh=False)
                self.live_tv_page.set_data(self.client, self.catalogs, force=False)
                self.movies_page.set_data(self.client, self.catalogs, force=False)
                self.series_page.set_data(self.client, self.catalogs, force=False)
                self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))

        self.status_pill.setText(i18n.t("starting_bridge"))

        def _connect_task():
            ensure_bridge_running(wait_seconds=25.0)
            self.client.base_url = get_bridge_url()
            return self.client.get_manifest()

        def on_ok(manifest):
            raw_cats = manifest.get("catalogs", [])
            prev_ids = [c.get("id") for c in self.catalogs]
            self._set_raw_catalogs(raw_cats)
            changed = ([c.get("id") for c in self.catalogs] != prev_ids)
            self._populate_catalog_list(self.cat_filter_input.text())
            self._apply_drawer_sizing()
            self.apps_page.set_catalogs(self.catalogs)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            if force_fresh or changed or not self.home_page._has_rendered_shelves:
                self.home_page.set_data(self.client, self.catalogs, force_fresh=force_fresh)
            if force_fresh or changed or not self.live_tv_page._all_channels:
                self.live_tv_page.set_data(self.client, self.catalogs, force=force_fresh)
            if force_fresh or changed or not self.movies_page._all_items:
                self.movies_page.set_data(self.client, self.catalogs, force=force_fresh)
            if force_fresh or changed or not self.series_page._all_items:
                self.series_page.set_data(self.client, self.catalogs, force=force_fresh)
            iptv_manager.prefetch_all_background()
            if self.stack.currentIndex() == self.PAGE_BROWSE and self._active_cat:
                self._load_catalog(self._active_cat, genre=self._active_genre)

        def on_err(err):
            if self.catalogs:
                self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            else:
                self.status_pill.setText(i18n.t("connection_failed"))

        self._sig_m = run_async(_connect_task, on_ok, on_err)

    def refresh_manifest_only(self):
        """Immediately refresh catalogs & Home feed after adding M3U/Direct/beIN links."""
        media_cache.clear_all()
        custom_sources._m3u_cache.clear()
        self.client.base_url = get_bridge_url()

        def on_ok(manifest):
            self._set_raw_catalogs(manifest.get("catalogs", []))
            self._populate_catalog_list(self.cat_filter_input.text())
            self.apps_page.set_catalogs(self.catalogs)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            self.home_page.set_data(self.client, self.catalogs, force_fresh=True)
            self.live_tv_page.set_data(self.client, self.catalogs, force=True)
            self.movies_page.set_data(self.client, self.catalogs, force=True)
            self.series_page.set_data(self.client, self.catalogs, force=True)

        self._sig_rm = run_async(self.client.get_manifest, on_ok, lambda _: None)

    def _move_catalog(self, delta: int):
        row = self.catalog_list.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if new_row < 0 or new_row >= self.catalog_list.count():
            return
        item = self.catalog_list.takeItem(row)
        self.catalog_list.insertItem(new_row, item)
        self.catalog_list.setCurrentRow(new_row)
        self._sync_order_from_list()

    def _pin_catalog_top(self):
        row = self.catalog_list.currentRow()
        if row <= 0:
            return
        item = self.catalog_list.takeItem(row)
        self.catalog_list.insertItem(0, item)
        self.catalog_list.setCurrentRow(0)
        self._sync_order_from_list()

    def _sync_order_from_list(self):
        # Only persist full order when list isn't filtered
        if self.cat_filter_input.text().strip():
            return
        reordered = []
        keys = []
        for i in range(self.catalog_list.count()):
            cat = self.catalog_list.item(i).data(Qt.ItemDataRole.UserRole)
            if cat:
                reordered.append(cat)
                keys.append(custom_sources.cat_key(cat))
        self.catalogs = reordered
        custom_sources.set_order(keys)
        self.apps_page.set_catalogs(self.catalogs)
        self.home_page.set_data(self.client, self.catalogs)

    @staticmethod
    def _style_catalog_item(item: QListWidgetItem, cat: dict, is_unread: bool):
        name = cat.get("name", cat.get("id", ""))
        ctype = cat.get("type", "")
        if is_unread:
            item.setText(f"🆕  {name} ({ctype})")
            item.setBackground(QBrush(QColor(16, 185, 129, 70)))
            item.setForeground(QBrush(QColor("#6ee7b7")))
            f = item.font()
            f.setBold(True)
            item.setFont(f)
        else:
            item.setText(f"{name} ({ctype})")
            item.setBackground(QBrush())
            item.setForeground(QBrush(QColor("#d8daf0")))
            f = item.font()
            f.setBold(False)
            item.setFont(f)

    def _refresh_catalog_item_styles(self):
        for i in range(self.catalog_list.count()):
            it = self.catalog_list.item(i)
            cat = it.data(Qt.ItemDataRole.UserRole)
            if cat:
                self._style_catalog_item(it, cat, custom_sources.is_unread_catalog(str(cat.get("id", ""))))

    def _toggle_drawer_fav_providers(self):
        self._drawer_fav_only = not self._drawer_fav_only
        self.btn_drawer_fav_only.setObjectName("TopNavPillActive" if self._drawer_fav_only else "BackBtn")
        self.btn_drawer_fav_only.style().unpolish(self.btn_drawer_fav_only)
        self.btn_drawer_fav_only.style().polish(self.btn_drawer_fav_only)
        self._populate_catalog_list(self.cat_filter_input.text())

    def _toggle_selected_catalog_star(self):
        item = self.catalog_list.currentItem()
        if not item:
            return
        cat = item.data(Qt.ItemDataRole.UserRole) or {}
        sid = str(cat.get("_iptv_sub_id") or "")
        key = f"iptv:{sid}" if sid else f"{cat.get('type', '')}::{cat.get('id', '')}"
        preferences.toggle_favorite_provider(key)
        self._populate_catalog_list(self.cat_filter_input.text())
        self.home_page._populate_source_combo()

    def _populate_catalog_list(self, filter_text: str = ""):
        self.catalog_list.clear()
        q = filter_text.strip().lower()
        for cat in self.catalogs:
            name = cat.get("name", cat.get("id", ""))
            ctype = cat.get("type", "")
            sid = str(cat.get("_iptv_sub_id") or "")
            prov_key = f"iptv:{sid}" if sid else f"{ctype}::{cat.get('id', '')}"
            is_fav_p = preferences.is_favorite_provider(prov_key)
            if self._drawer_fav_only and not is_fav_p:
                continue
            if q and q not in str(name).lower() and q not in str(ctype).lower():
                continue
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, cat)
            self._style_catalog_item(item, cat, custom_sources.is_unread_catalog(str(cat.get("id", ""))))
            if is_fav_p:
                item.setText("★ " + item.text())
            self.catalog_list.addItem(item)

    def _filter_catalog_list(self, text: str):
        self._populate_catalog_list(text)

    def _jump_to_catalog_id(self, cat_id: str):
        """Open Channels view, scroll straight to added catalog at the bottom, and load it."""
        if cat_id == "moozatv_yallashoot":
            self.show_matches()
            return

        def find_cat():
            return next(
                (c for c in self.catalogs if c.get("id") == cat_id or str(c.get("id", "")).startswith(cat_id + "::")),
                None,
            )

        cat = find_cat()
        if not cat:
            try:
                self.catalogs = self.client.get_manifest().get("catalogs", [])
                self._populate_catalog_list()
                self.home_page.set_data(self.client, self.catalogs)
                cat = find_cat()
            except Exception:
                pass
        if cat:
            self._active_cat = cat
        self.show_channels()
        if self.cat_filter_input.text():
            self.cat_filter_input.clear()
        if not cat:
            return
        for i in range(self.catalog_list.count()):
            it = self.catalog_list.item(i)
            c = it.data(Qt.ItemDataRole.UserRole)
            if c and c.get("id") == cat.get("id"):
                self.catalog_list.setCurrentRow(i)
                self.catalog_list.scrollToItem(it, QListWidget.ScrollHint.EnsureVisible)
                break
        self._load_catalog(cat)

    # ══════════════════════════════════════════════════════════════════════
    #  Browsing & Search
    # ══════════════════════════════════════════════════════════════════════
    def _open_catalog_dict(self, cat: dict):
        self._open_catalog_with_genre(cat, None)

    def _open_library_home(self, cat: dict):
        if str(cat.get("id", "")) == "moozatv_yallashoot":
            self.show_matches()
            return
        self.show_home()
        self.home_page.show_source(cat)

    def _open_catalog_with_genre(self, cat: dict, genre: object = None):
        if str(cat.get("id", "")) == "moozatv_yallashoot":
            self.show_matches()
            return
        self._active_cat = cat
        self.show_channels()
        self._load_catalog(cat, genre=str(genre) if genre else None)

    def _sync_catalog_selection(self, cat: dict):
        cid, ctype = cat.get("id"), cat.get("type")
        for i in range(self.catalog_list.count()):
            it = self.catalog_list.item(i)
            c = it.data(Qt.ItemDataRole.UserRole)
            if c and c.get("id") == cid and c.get("type") == ctype:
                self.catalog_list.setCurrentRow(i)
                self.catalog_list.scrollToItem(it, QListWidget.ScrollHint.EnsureVisible)
                break

    def on_catalog_selected(self, item: QListWidgetItem):
        cat = item.data(Qt.ItemDataRole.UserRole)
        self._load_catalog(cat)

    def _on_browse_genre(self, genre: object):
        if self._active_cat:
            self._load_catalog(self._active_cat, genre=str(genre) if genre else None)

    def _load_catalog(self, cat: dict, genre: str | None = None):
        self._browse_token += 1
        tok = self._browse_token
        self._enter_page(self.PAGE_BROWSE)
        self.scroll.verticalScrollBar().setValue(0)
        self._active_cat = cat
        self._active_genre = genre
        self._last_browse_cat = cat
        self._last_browse_genre = genre
        self._sync_catalog_selection(cat)
        self._browse_metas = []
        self._browse_seen = set()
        self._loading_more = False
        self._has_more = True
        self.btn_load_more.hide()
        self.genre_strip.set_genres(extract_catalog_genres(cat), active=genre)

        label = f"{cat.get('name', '')} — {clean_genre_label(genre)}" if genre else cat.get("name", "")
        self.section_header.setText(i18n.t("loading_section", name=label))
        self._clear_grid()

        def on_ok(metas):
            if tok != self._browse_token:
                return
            self._append_metas_to_grid(metas, label)
            self._has_more = len(metas) >= 5
            self.btn_load_more.setVisible(self._has_more)
            self.btn_load_more.setText(i18n.t("load_more"))
            cid = str(cat.get("id", ""))
            if custom_sources.mark_catalog_read(cid):
                self._refresh_catalog_item_styles()
                self.extensions_page._render_custom_strip()

        def on_err(err):
            if tok != self._browse_token:
                return
            self._has_more = False
            self.btn_load_more.hide()
            self.section_header.setText(i18n.t("error_section", error=err))

        self._sig_c = run_async(
            lambda: self.client.get_catalog(cat["type"], cat["id"], skip=0, genre=genre),
            on_ok, on_err,
        )

    def _on_browse_scroll(self, value: int):
        if not self._active_cat or self._loading_more or not self._has_more:
            return
        vbar = self.scroll.verticalScrollBar()
        if vbar.maximum() > 0 and value >= vbar.maximum() - 280:
            self._load_more_catalog()

    def _load_more_catalog(self):
        cat = self._active_cat
        if not cat or self._loading_more or not self._has_more:
            return
        tok = self._browse_token
        self._loading_more = True
        self.btn_load_more.setText(i18n.t("loading_more"))
        self.btn_load_more.setEnabled(False)
        skip = len(self._browse_metas)
        genre = self._active_genre
        label = f"{cat.get('name', '')} — {clean_genre_label(genre)}" if genre else cat.get("name", "")

        def on_ok(metas):
            if tok != self._browse_token:
                return
            self._loading_more = False
            self.btn_load_more.setEnabled(True)
            added = self._append_metas_to_grid(metas, label)
            self._has_more = added > 0
            self.btn_load_more.setVisible(self._has_more)
            self.btn_load_more.setText(i18n.t("load_more"))

        def on_err(_):
            if tok != self._browse_token:
                return
            self._loading_more = False
            self.btn_load_more.setEnabled(True)
            self._has_more = False
            self.btn_load_more.hide()

        self._sig_more = run_async(
            lambda: self.client.get_catalog(cat["type"], cat["id"], skip=skip, genre=genre),
            on_ok, on_err,
        )

    def _append_metas_to_grid(self, metas: list[dict], cat_name: str) -> int:
        avail = self.scroll.viewport().width() or 920
        cols = max(2, avail // (PosterCard.CARD_W + 14))
        added = 0
        for meta in metas:
            mid = meta.get("id") or meta.get("name")
            if mid and mid in self._browse_seen:
                continue
            if mid:
                self._browse_seen.add(mid)
            idx = len(self._browse_metas)
            self._browse_metas.append(meta)
            card = PosterCard(meta)
            card.clicked.connect(lambda m, i=idx: (self._set_item_context(m, self._browse_metas, i), self.open_item(m)))
            card.favorite_toggled.connect(self._on_card_fav_toggled)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)
            added += 1
        self._grid_items = self._browse_metas
        self.section_header.setText(f"{cat_name}  ({len(self._browse_metas)})")
        return added

    def _run_global_search(self, query: str):
        query = query.strip()
        if not query:
            return
        self.search_input.setText(query)
        self.on_search()

    def on_search(self):
        query = self.search_input.text().strip()
        if not query:
            return
        self._browse_token += 1
        tok = self._browse_token
        self.channels_drawer.show()
        self._enter_page(self.PAGE_BROWSE, "search")
        self.scroll.verticalScrollBar().setValue(0)
        self._active_cat = None
        self._active_genre = None
        self.genre_strip.hide()
        self._has_more = False
        self.btn_load_more.hide()
        self._sync_global_back()
        self.section_header.setText(i18n.t("searching", query=query))
        self._clear_grid()

        searchable = [
            c for c in self.catalogs
            if any(e.get("name") == "search" for e in (c.get("extra") or []))
            and not str(c.get("id", "")).startswith("iptv_sub_")
        ] or [c for c in self.catalogs if not str(c.get("id", "")).startswith("iptv_sub_")][:8]

        def _search_cat(cat):
            try:
                cname = str(cat.get("name") or cat.get("id") or "")
                res = self.client.get_catalog(cat["type"], cat["id"], search=query, use_cache=False) or []
                for it in res:
                    if isinstance(it, dict) and not it.get("_provider_name"):
                        it["_provider_name"] = cname
                return res
            except Exception:
                return []

        def do_search():
            all_metas, seen = [], set()
            # 1) Search Bridge/website searchable catalogs in parallel
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = [pool.submit(_search_cat, cat) for cat in searchable[:12]]
                for f in as_completed(futs):
                    for m in (f.result() or []):
                        mid = m.get("id")
                        if mid and mid not in seen:
                            seen.add(mid)
                            all_metas.append(m)
            # 2) Also search cached / active IPTV subscriptions (VOD, Series, Live TV)
            ql = query.lower()
            for sub in iptv_manager.list_subscriptions():
                sid = sub["id"]
                sname = f"📡 {sub.get('name', 'IPTV')}"
                for items in (
                    iptv_manager.get_vod_catalog_items(sid, "movie", search=query) if sub.get("kind") == "xtream" else [],
                    iptv_manager.get_vod_catalog_items(sid, "series", search=query) if sub.get("kind") == "xtream" else [],
                    [ch for ch in (iptv_manager._live_items.get(sid) or []) if ql in str(ch.get("name") or "").lower()][:25],
                ):
                    for m in items:
                        mid = m.get("id")
                        if mid and mid not in seen:
                            seen.add(mid)
                            entry = dict(m)
                            entry["_provider_name"] = sname
                            all_metas.append(entry)
            return all_metas

        def on_ok(metas):
            if tok != self._browse_token:
                return
            self.section_header.setText(i18n.t("search_results", query=query, count=len(metas)))
            self._populate_grid(metas)

        self._sig_s = run_async(
            do_search,
            on_ok,
            lambda e: self.section_header.setText(str(e)) if tok == self._browse_token else None,
        )

    def _clear_grid(self):
        while self.grid_layout.count():
            child = self.grid_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def _populate_grid(self, metas: list):
        self._clear_grid()
        self._grid_items = list(metas)
        avail = self.scroll.viewport().width() or 920
        cols = max(2, avail // (PosterCard.CARD_W + 14))
        for idx, meta in enumerate(self._grid_items):
            card = PosterCard(meta)
            card.clicked.connect(lambda m, i=idx: (self._set_item_context(m, self._grid_items, i), self.open_item(m)))
            card.favorite_toggled.connect(self._on_card_fav_toggled)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def _set_item_context(self, meta: dict, items: list, idx: int):
        self._context_items = list(items)
        self._context_index = idx

    def _sync_all_card_favs(self):
        for card in self.findChildren(PosterCard):
            card.sync_fav_icon()

    def _on_card_fav_toggled(self, meta: dict, is_fav: bool):
        if self._active_nav == "favorites" and self.stack.currentIndex() == self.PAGE_BROWSE:
            self.show_favorites()
        else:
            self._sync_all_card_favs()

    def _sync_detail_fav_btn(self):
        self.details_page.sync_fav_btn()

    def open_item(self, meta: dict):
        iid = str(meta.get("id", ""))
        if iid and custom_sources.mark_item_read(iid):
            self._refresh_catalog_item_styles()
            self.extensions_page._render_custom_strip()
        meta["_is_new"] = False
        self._played_from_matches = False
        self._played_from_live_tv = False

        self.status_pill.setText(i18n.t("fetching_details", name=meta.get("name", ""))[:36])
        self.current_meta = meta

        def on_ok(full_meta):
            data = full_meta or meta
            self.current_meta = data
            self.episodes_list = list(data.get("videos") or [])
            self.details_page.set_item(data, fallback=meta)
            self.channels_drawer.hide()
            self._enter_page(self.PAGE_DETAILS)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))

        def on_err(_):
            on_ok(meta)

        self._sig_d = run_async(
            lambda: self.client.get_meta(meta.get("type", "movie"), iid),
            on_ok, on_err,
        )

    def play_direct_item(self):
        self._played_from_matches = False
        self.fetch_and_play(
            self.current_meta.get("type", "movie"),
            self.current_meta.get("id", ""),
            self.current_meta.get("name", ""),
            playlist_items=self._context_items,
            playlist_index=self._context_index,
        )

    def _play_episode_from_details(self, ep: dict, episodes: list, ep_index: int):
        self._played_from_matches = False
        s = ep.get("_norm_season") or ep.get("season") or 1
        if s in (0, 999):
            s = 1
        e = ep.get("_norm_episode") or ep.get("episode") or (ep_index + 1)
        ep_title = ep.get("title") or ep.get("name") or ""
        series_name = self.current_meta.get("name", "")
        title = f"{series_name}  •  S{int(s):02d}:E{int(e):02d}" + (f" — {ep_title}" if ep_title else "")
        self.fetch_and_play(
            self.current_meta.get("type", "series"),
            ep.get("id", ""),
            title,
            episodes=episodes,
            ep_index=ep_index,
            playlist_items=self._context_items,
            playlist_index=self._context_index,
        )

    def _switch_player_item(self, meta: dict, items: list, idx: int):
        """Switch directly inside Player to another Channel, Match, Movie, or Series."""
        self._context_items = list(items)
        self._context_index = idx
        self.current_meta = meta
        iid = str(meta.get("id", ""))
        mtype = str(meta.get("type") or "movie")

        if mtype == "tv" or iid.startswith(("bein:", "yalla:", "m3u_", "direct_", "iptv:")) and (":live:" in iid or ":m3u:" in iid or ":stalker:" in iid or mtype == "tv"):
            self.fetch_and_play(
                mtype,
                iid,
                meta.get("name", ""),
                playlist_items=items,
                playlist_index=idx,
            )
            return

        # Movie or Series: fetch full meta so series auto-plays E1 with Episodes drawer!
        self.status_pill.setText(i18n.t("fetching_details", name=meta.get("name", ""))[:36])

        def on_meta_ok(full_meta):
            data = full_meta or meta
            self.current_meta = data
            videos = list(data.get("videos") or [])
            if videos:
                self.details_page.set_item(data, fallback=meta)
                ordered = list(self.details_page._ordered_episodes) or videos
                ep0 = ordered[0]
                self._play_episode_from_details(ep0, ordered, 0)
            else:
                self.fetch_and_play(
                    data.get("type", mtype),
                    data.get("id", iid),
                    data.get("name", meta.get("name", "")),
                    playlist_items=items,
                    playlist_index=idx,
                )

        self._sig_sw = run_async(
            lambda: self.client.get_meta(mtype, iid),
            on_meta_ok,
            lambda _: self.fetch_and_play(mtype, iid, meta.get("name", ""), playlist_items=items, playlist_index=idx),
        )

    def fetch_and_play(
        self,
        item_type: str,
        item_id: str,
        title: str,
        episodes: list | None = None,
        ep_index: int = -1,
        playlist_items: list | None = None,
        playlist_index: int = -1,
    ):
        self.status_pill.setText(i18n.t("fetching_streams"))

        def on_ok(streams):
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            self.channels_drawer.hide()
            self.rail.hide()
            self._enter_page(self.PAGE_PLAYER)
            self.player_widget.load_streams(
                title,
                streams,
                item_id=item_id,
                meta=self.current_meta,
                episodes=episodes,
                ep_index=ep_index,
                playlist_items=playlist_items if playlist_items is not None else self._context_items,
                playlist_index=playlist_index if playlist_items is not None else self._context_index,
            )

        def on_err(err):
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            QMessageBox.warning(self, i18n.t("error_playback"), f"{i18n.t('error_streams')}:\n{err}")

        self._sig_p = run_async(
            lambda: self.client.get_streams(item_type, item_id),
            on_ok, on_err,
        )

    def _play_offline_file(self, title: str, file_path: str, item_id: str):
        self.current_meta = {}
        self._played_from_matches = False
        self.channels_drawer.hide()
        self.rail.hide()
        self._enter_page(self.PAGE_PLAYER)
        self.player_widget.play_local_file(title, file_path, item_id=item_id)

    def _exit_player(self):
        if self._go_back_in_history():
            self._played_from_matches = False
            self._played_from_live_tv = False
            return
        if self._played_from_matches:
            self._played_from_matches = False
            self.show_matches()
        elif self._played_from_live_tv:
            self._played_from_live_tv = False
            self.show_live_tv()
        elif self.current_meta and str(self.current_meta.get("type", "")) != "tv":
            self.details_page.refresh_progress()
            self.stack.setCurrentIndex(self.PAGE_DETAILS)
            self._sync_detail_fav_btn()
            self._sync_all_card_favs()
            self._sync_global_back()
        elif self._active_nav == "channels":
            self.show_channels()
        else:
            self.show_home()

    def _handle_fullscreen(self, is_fs: bool):
        self.title_bar.setVisible(not is_fs)
        self.bottom_bar.setVisible(False if is_fs else self.stack.currentIndex() != self.PAGE_PLAYER)
        if is_fs:
            self._was_max_before_fs = self.isMaximized()
            self.update_banner.hide()
            self.showFullScreen()
        else:
            if getattr(self, "_was_max_before_fs", False):
                self.showMaximized()
            else:
                self.showNormal()

    # ══════════════════════════════════════════════════════════════════════
    #  GitHub Auto-Updater & In-App Notifications
    # ══════════════════════════════════════════════════════════════════════
    def check_app_updates(self, manual: bool = False):
        """Check GitHub Releases in a background thread and show banner/pill/dialog on new versions."""
        if self._checking_updates:
            return
        self._checking_updates = True
        if manual:
            self.settings_page.set_update_subtitle(i18n.t("upd_checking"))

        def worker():
            try:
                info = check_for_update(APP_VERSION, ignore_skipped=manual)
                self._upd_sig.finished.emit(info, manual)
            except Exception as exc:
                self._upd_sig.failed.emit(str(exc), manual)

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_check_done(self, info: UpdateInfo | None, manual: bool):
        self._checking_updates = False
        if info:
            self._latest_update = info
            self.btn_update_pill.setText(i18n.t("upd_pill_btn", version=info.version))
            self.btn_update_pill.show()
            self.update_banner.show_update(info)
            self.settings_page.set_update_subtitle(i18n.t("upd_banner_msg", version=info.version))
            if manual:
                self._open_update_dialog(auto_start=False)
        else:
            msg = i18n.t("upd_up_to_date", version=APP_VERSION)
            self.settings_page.set_update_subtitle(msg)
            if manual:
                QMessageBox.information(self, i18n.t("upd_dialog_title"), msg)

    def _on_update_check_failed(self, err: str, manual: bool):
        self._checking_updates = False
        msg = i18n.t("upd_check_failed", error=err)
        self.settings_page.set_update_subtitle(msg)
        if manual:
            QMessageBox.warning(self, i18n.t("upd_dialog_title"), msg)

    def _open_update_dialog(self, auto_start: bool = False):
        if not self._latest_update:
            return
        dlg = UpdateDialog(self._latest_update, self)
        dlg.restart_requested.connect(self.close)
        if auto_start:
            QTimer.singleShot(80, dlg.start_download)
        dlg.exec()
        if is_fs:
            self._was_max_before_fs = self.isMaximized()
            self.showFullScreen()
        else:
            if self._was_max_before_fs:
                self.showMaximized()
            else:
                self.showNormal()

    # ══════════════════════════════════════════════════════════════════════
    #  Frameless Edge Resize + Clean Shutdown
    # ══════════════════════════════════════════════════════════════════════
    _EDGE_SIZE = 6

    def _edge_at(self, pos: QPoint) -> Qt.Edges:
        r = self.rect()
        edges = Qt.Edges()
        if pos.x() <= self._EDGE_SIZE: edges |= Qt.Edge.LeftEdge
        if pos.x() >= r.width() - self._EDGE_SIZE: edges |= Qt.Edge.RightEdge
        if pos.y() <= self._EDGE_SIZE: edges |= Qt.Edge.TopEdge
        if pos.y() >= r.height() - self._EDGE_SIZE: edges |= Qt.Edge.BottomEdge
        return edges

    def event(self, ev):
        if ev.type() == QEvent.Type.HoverMove:
            edges = self._edge_at(ev.position().toPoint())
            if edges:
                if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif edges in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                elif Qt.Edge.LeftEdge in edges or Qt.Edge.RightEdge in edges:
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                else:
                    self.setCursor(Qt.CursorShape.SizeVerCursor)
            else:
                self.unsetCursor()
        elif ev.type() == QEvent.Type.MouseButtonPress:
            edges = self._edge_at(ev.position().toPoint())
            if edges and hasattr(self.windowHandle(), "startSystemResize"):
                self.windowHandle().startSystemResize(edges)
                return True
        return super().event(ev)

    def closeEvent(self, event):
        self.live_tv_page.shutdown()
        self.player_widget.shutdown()
        stop_embedded_bridge()
        super().closeEvent(event)
