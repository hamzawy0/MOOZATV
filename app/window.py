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

import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QPoint, QEvent, QTimer, QObject, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QPixmap, QColor, QBrush, QFont, QImage
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QLineEdit, QPushButton, QLabel,
    QScrollArea, QGridLayout, QStackedWidget, QMessageBox, QFrame,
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
from app.preferences import preferences
from app.styles import build_stylesheet, FALLBACK_BG
from app.client import BridgeClient, run_async, DEFAULT_BRIDGE_URL
from app.widgets import PosterCard, GenrePillStrip, extract_catalog_genres, clean_genre_label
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

        # App monogram icon + title
        self.logo_icon = QLabel()
        self._load_title_logo()
        tb.addWidget(self.logo_icon)

        self.logo_label = QLabel(f"MOOZATV • v{APP_VERSION}")
        self.logo_label.setStyleSheet("font-size: 15.5px; font-weight: 800; color: #ffffff; letter-spacing: 0.6px; background: transparent;")
        tb.addWidget(self.logo_label)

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

        # Centered Morph Floating Capsule Navigation Bar
        self.nav_capsule = QFrame()
        self.nav_capsule.setObjectName("MorphNavCapsule")
        self.nav_capsule.setFixedHeight(44)
        nc = QHBoxLayout(self.nav_capsule)
        nc.setContentsMargins(10, 4, 10, 4)
        nc.setSpacing(4)

        self._top_pills: dict[str, QPushButton] = {}
        self._icon_nav_keys = {"apps", "favorites", "search", "settings"}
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
            ("favorites", "heart", "favorites", self.show_favorites),
            ("search", "search", "search", self.show_channels_search),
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

        # Global Refresh right inside the Morph Capsule
        self.btn_global_refresh = QPushButton(i18n.t("refresh"))
        self.btn_global_refresh.setObjectName("TopNavPill")
        self.btn_global_refresh.setToolTip(i18n.t("refresh"))
        self.btn_global_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_global_refresh.clicked.connect(self._on_global_refresh)
        nc.addWidget(self.btn_global_refresh)

        sb = QPushButton()
        sb.setObjectName("NavIconPill")
        sb.setIcon(svg_icon("settings", "#cbd5e1", 16))
        sb.setIconSize(QSize(16, 16))
        sb.setToolTip(i18n.t("settings"))
        sb.setCursor(Qt.CursorShape.PointingHandCursor)
        sb.clicked.connect(self.show_settings)
        self._top_pills["settings"] = sb
        nc.addWidget(sb)

        tb.addWidget(self.nav_capsule)
        tb.addStretch(1)

        self.btn_update_pill = QPushButton()
        self.btn_update_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update_pill.setStyleSheet(
            "QPushButton { background: rgba(16,185,129,0.22); border: 1px solid #34d399;"
            "border-radius: 11px; padding: 4px 11px; color: #6ee7b7; font-size: 11px; font-weight: 900; }"
            "QPushButton:hover { background: rgba(16,185,129,0.38); color: #ffffff; }"
        )
        self.btn_update_pill.clicked.connect(lambda: self._open_update_dialog(auto_start=False))
        self.btn_update_pill.hide()
        tb.addWidget(self.btn_update_pill)

        self.status_pill = QLabel(i18n.t("starting_bridge"))
        self.status_pill.setStyleSheet(
            "background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12);"
            "border-radius: 11px; padding: 3px 10px; color: #9aa3b2; font-size: 11px; font-weight: 700;"
        )
        tb.addWidget(self.status_pill)

        # 1-Click Theme Style Switcher
        self.btn_quick_style = QPushButton()
        self.btn_quick_style.setObjectName("TitleBtn")
        self.btn_quick_style.setIcon(svg_icon("palette", "#eef2f6", 15))
        self.btn_quick_style.setIconSize(QSize(15, 15))
        self.btn_quick_style.setToolTip(i18n.t("btn_style_title"))
        self.btn_quick_style.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quick_style.clicked.connect(self._quick_cycle_button_style)
        tb.addWidget(self.btn_quick_style)

        # Stacked Smart TV Clock + Date
        clock_col = QVBoxLayout()
        clock_col.setContentsMargins(2, 0, 2, 0)
        clock_col.setSpacing(0)
        self.clock_lbl = QLabel(time.strftime("%H:%M"))
        self.clock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.clock_lbl.setStyleSheet("color: #ffffff; font-size: 15px; font-weight: 800; background: transparent;")
        self.date_lbl = QLabel(time.strftime("%a, %d %b"))
        self.date_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.date_lbl.setStyleSheet("color: #9aa3b2; font-size: 9.5px; font-weight: 600; background: transparent;")
        clock_col.addWidget(self.clock_lbl)
        clock_col.addWidget(self.date_lbl)
        tb.addLayout(clock_col)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(15000)
        self._clock_timer.timeout.connect(
            lambda: (self.clock_lbl.setText(time.strftime("%H:%M")), self.date_lbl.setText(time.strftime("%a, %d %b")))
        )
        self._clock_timer.start()

        self.lang_btn = QPushButton("عربي" if i18n.lang == "en" else "EN")
        self.lang_btn.setObjectName("TitleBtn")
        self.lang_btn.setFixedWidth(58)
        self.lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_btn.clicked.connect(self._toggle_language)
        tb.addWidget(self.lang_btn)

        btn_min = QPushButton("─")
        btn_min.setObjectName("TitleBtn")
        btn_min.clicked.connect(self.showMinimized)
        tb.addWidget(btn_min)

        self.btn_max = QPushButton("□")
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

        # 2. Collapsible Channels Drawer (shown when browsing Channels)
        self.channels_drawer = QWidget()
        self.channels_drawer.setObjectName("ChannelsDrawer")
        self.channels_drawer.setFixedWidth(self.CHANNELS_DRAWER_W)
        cd = QVBoxLayout(self.channels_drawer)
        cd.setContentsMargins(10, 12, 10, 10)
        cd.setSpacing(8)

        self.lbl_sections = QLabel(i18n.t("channels"))
        self.lbl_sections.setStyleSheet("font-size: 13px; font-weight: 700; color: #c4b5fd; padding: 2px 6px; background: transparent;")
        cd.addWidget(self.lbl_sections)

        self.cat_filter_input = QLineEdit()
        self.cat_filter_input.setObjectName("BridgeInput")
        self.cat_filter_input.setPlaceholderText(i18n.t("search"))
        self.cat_filter_input.textChanged.connect(self._filter_catalog_list)
        cd.addWidget(self.cat_filter_input)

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
        cd.addLayout(ord_row)

        self.channels_drawer.hide()
        body.addWidget(self.channels_drawer)

        # 3. Main Content Stack
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)

        # PAGE 0 — Home Feed + Smart Filters
        self.home_page = HomePage()
        self.home_page.item_clicked_with_context.connect(self._set_item_context)
        self.home_page.item_clicked.connect(self.open_item)
        self.home_page.see_all_catalog_with_genre.connect(self._open_catalog_with_genre)
        self.home_page.search_requested.connect(self._run_global_search)
        self.home_page.favorite_toggled.connect(self._on_card_fav_toggled)
        self.home_page.open_apps_drawer.connect(self.show_apps_drawer)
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
        self.btn_browse_back.clicked.connect(self.show_home)
        bb_lay.addWidget(self.btn_browse_back)
        bb_lay.addStretch()
        bp.addWidget(browse_back_wrap)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.search_input.returnPressed.connect(self.on_search)
        search_row.addWidget(self.search_input, 1)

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
        self.details_page.episode_selected.connect(self._play_episode_from_details)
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
        self.settings_page.button_style_changed.connect(lambda _: self.apply_visual_theme())
        self.settings_page.glass_mode_changed.connect(lambda _: self.apply_visual_theme())
        self.settings_page.check_updates_requested.connect(lambda: self.check_app_updates(manual=True))
        self.settings_page.open_extensions_requested.connect(self.show_extensions)
        self.settings_page.subscriptions_changed.connect(self._on_subscriptions_changed)
        self.stack.addWidget(self.settings_page)

        # PAGE 7 — Smart TV App Drawer
        self.apps_page = AppsDrawerPage()
        self.apps_page.app_launched.connect(self._open_library_home)
        self.apps_page.add_source_requested.connect(self.show_extensions)
        self.apps_page.pins_changed.connect(lambda: self.home_page.load_feed())
        self.stack.addWidget(self.apps_page)

        # PAGE 8 — Dedicated Today's Matches (Yalla Shoot) Live Scoreboard
        self.matches_page = MatchesPage()
        self.matches_page.watch_match.connect(self._watch_match_live)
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

        root.addLayout(body, 1)
        self._style_rail("home")

    def _load_title_logo(self):
        bases = [Path(sys.executable).parent] if getattr(sys, "frozen", False) else [Path(__file__).resolve().parent.parent]
        for b in bases:
            p = b / "assets" / "moozatv.png"
            if p.is_file():
                pix = QPixmap(str(p)).scaled(22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.logo_icon.setPixmap(pix)
                return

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

    def _sync_global_back(self):
        idx = self.stack.currentIndex()
        self.btn_global_back.setEnabled(idx != self.PAGE_HOME)

    def _on_global_back(self):
        idx = self.stack.currentIndex()
        if idx == self.PAGE_PLAYER:
            self.player_widget._on_back()
        elif idx == self.PAGE_DETAILS:
            self._back_from_details()
        elif idx != self.PAGE_HOME:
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
            self.catalogs = manifest.get("catalogs", [])
            self._populate_catalog_list(self.cat_filter_input.text())
            self.apps_page.set_catalogs(self.catalogs)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            self.home_page.set_data(self.client, self.catalogs, force_fresh=True)
            self.live_tv_page.set_data(self.client, self.catalogs, force=True)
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
        self._style_rail("home")
        self.channels_drawer.hide()
        if self.home_page._type_filter != "all":
            self.home_page._set_type_filter("all")
        self.stack.setCurrentIndex(self.PAGE_HOME)
        self._sync_all_card_favs()
        self._sync_global_back()

    def show_live_tv(self):
        self._style_rail("live_tv")
        self.channels_drawer.hide()
        self.stack.setCurrentIndex(self.PAGE_LIVE_TV)
        if not self.live_tv_page._all_channels:
            self.live_tv_page.set_data(self.client, self.catalogs)
        self._sync_global_back()

    def show_movies_filter(self):
        self._style_rail("movies")
        self.channels_drawer.hide()
        self.home_page._set_type_filter("movie")
        self.stack.setCurrentIndex(self.PAGE_HOME)
        self._sync_global_back()

    def show_series_filter(self):
        self._style_rail("series")
        self.channels_drawer.hide()
        self.home_page._set_type_filter("series")
        self.stack.setCurrentIndex(self.PAGE_HOME)
        self._sync_global_back()

    def show_channels_search(self):
        self._style_rail("search")
        self.channels_drawer.show()
        self.stack.setCurrentIndex(self.PAGE_BROWSE)
        self.search_input.setFocus()
        self._sync_global_back()

    def _watch_live_channel(self, ch: dict, playlist: list, idx: int):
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

    def _on_subscriptions_changed(self):
        self.live_tv_page.refresh_live_tv(force=True)
        self.refresh_manifest_only()

    def show_apps_drawer(self):
        self._style_rail("apps")
        self.channels_drawer.hide()
        self.apps_page.set_catalogs(self.catalogs)
        self.stack.setCurrentIndex(self.PAGE_APPS)
        self._sync_global_back()

    def show_matches(self):
        self._style_rail("matches")
        self.channels_drawer.hide()
        self.stack.setCurrentIndex(self.PAGE_MATCHES)
        if not self.matches_page._matches:
            self.matches_page.refresh_matches(force=False)
        self._sync_global_back()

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
        self._style_rail("channels")
        self.channels_drawer.show()
        self.stack.setCurrentIndex(self.PAGE_BROWSE)
        if self._active_cat is None:
            target = self._last_browse_cat or (self.catalogs[0] if self.catalogs else None)
            if target:
                self._load_catalog(target, genre=self._last_browse_genre if target == self._last_browse_cat else None)
                return
        self._sync_all_card_favs()
        self._sync_global_back()

    def show_favorites(self):
        self._browse_token += 1
        self._style_rail("favorites")
        self.channels_drawer.hide()
        self._active_cat = None
        self._active_genre = None
        self.genre_strip.hide()
        self._has_more = False
        self.btn_load_more.hide()
        self.stack.setCurrentIndex(self.PAGE_BROWSE)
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
        self._sync_global_back()

    def show_continue_watching(self):
        self._style_rail("history")
        self.channels_drawer.hide()
        self.continue_page.refresh()
        self.stack.setCurrentIndex(self.PAGE_CONTINUE)
        self._sync_global_back()

    def show_downloads(self):
        self._style_rail("downloads")
        self.channels_drawer.hide()
        self.downloads_page.refresh()
        self.stack.setCurrentIndex(self.PAGE_DOWNLOADS)
        self._sync_global_back()

    def show_extensions(self):
        self._style_rail("extensions")
        self.channels_drawer.hide()
        self.stack.setCurrentIndex(self.PAGE_EXTENSIONS)
        self._sync_global_back()

    def show_settings(self):
        self._style_rail("settings")
        self.channels_drawer.hide()
        self.stack.setCurrentIndex(self.PAGE_SETTINGS)
        self._sync_global_back()

    def _back_from_details(self):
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

    def _quick_cycle_button_style(self):
        preferences.cycle_button_style()
        self.settings_page.sync_theme_labels()
        self.apply_visual_theme()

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
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.btn_search.setText("  " + i18n.t("search"))
        self.btn_load_more.setText(i18n.t("load_more"))
        self.btn_browse_back.setText("←  " + i18n.t("back_to_browse"))
        self.btn_global_back.setText(" " + i18n.t("back"))
        self.btn_global_refresh.setText(i18n.t("refresh"))
        self.btn_quick_style.setToolTip(i18n.t("btn_style_title"))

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
            "search": i18n.t("search"),
            "settings": i18n.t("settings"),
        }
        for k, tip in tips.items():
            if k in self._top_pills:
                self._top_pills[k].setToolTip(tip)

        self.home_page.retranslate()
        self.live_tv_page.retranslate()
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
        self.status_pill.setText(i18n.t("starting_bridge"))
        self.catalog_list.clear()

        def _connect_task():
            ensure_bridge_running(wait_seconds=25.0)
            self.client.base_url = get_bridge_url()
            return self.client.get_manifest()

        def on_ok(manifest):
            self.catalogs = manifest.get("catalogs", [])
            self._populate_catalog_list(self.cat_filter_input.text())
            self.apps_page.set_catalogs(self.catalogs)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            self.home_page.set_data(self.client, self.catalogs, force_fresh=force_fresh)
            self.live_tv_page.set_data(self.client, self.catalogs, force=force_fresh)
            if self.stack.currentIndex() == self.PAGE_BROWSE and self._active_cat:
                self._load_catalog(self._active_cat, genre=self._active_genre)

        def on_err(err):
            self.status_pill.setText(i18n.t("connection_failed"))

        self._sig_m = run_async(_connect_task, on_ok, on_err)

    def refresh_manifest_only(self):
        """Immediately refresh catalogs & Home feed after adding M3U/Direct/beIN links."""
        media_cache.clear_all()
        custom_sources._m3u_cache.clear()
        self.client.base_url = get_bridge_url()

        def on_ok(manifest):
            self.catalogs = manifest.get("catalogs", [])
            self._populate_catalog_list(self.cat_filter_input.text())
            self.apps_page.set_catalogs(self.catalogs)
            self.status_pill.setText(i18n.t("connected_count", count=len(self.catalogs)))
            self.home_page.set_data(self.client, self.catalogs, force_fresh=True)
            self.live_tv_page.set_data(self.client, self.catalogs, force=True)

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

    def _populate_catalog_list(self, filter_text: str = ""):
        self.catalog_list.clear()
        q = filter_text.strip().lower()
        for cat in self.catalogs:
            name = cat.get("name", cat.get("id", ""))
            ctype = cat.get("type", "")
            if q and q not in str(name).lower() and q not in str(ctype).lower():
                continue
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, cat)
            self._style_catalog_item(item, cat, custom_sources.is_unread_catalog(str(cat.get("id", ""))))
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
        self.stack.setCurrentIndex(self.PAGE_BROWSE)
        self.scroll.verticalScrollBar().setValue(0)
        self._active_cat = cat
        self._active_genre = genre
        self._last_browse_cat = cat
        self._last_browse_genre = genre
        self._sync_catalog_selection(cat)
        self._sync_global_back()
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
        if not query or not self.catalogs:
            return
        self._browse_token += 1
        tok = self._browse_token
        self._style_rail("channels")
        self.channels_drawer.show()
        self.stack.setCurrentIndex(self.PAGE_BROWSE)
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
        ] or self.catalogs[:6]

        def do_search():
            all_metas, seen = [], set()
            for cat in searchable[:8]:
                try:
                    for m in self.client.get_catalog(cat["type"], cat["id"], search=query):
                        mid = m.get("id")
                        if mid and mid not in seen:
                            seen.add(mid)
                            all_metas.append(m)
                except Exception:
                    continue
            return all_metas

        def on_ok(metas):
            if tok != self._browse_token:
                return
            self.section_header.setText(i18n.t("search_results", query=query, count=len(metas)))
            self._populate_grid(metas)

        self._sig_s = run_async(
            do_search,
            on_ok,
            lambda e: self.section_header.setText(e) if tok == self._browse_token else None,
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
            self.stack.setCurrentIndex(self.PAGE_DETAILS)
            self._sync_global_back()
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
            self.stack.setCurrentIndex(self.PAGE_PLAYER)
            self._sync_global_back()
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
        self.stack.setCurrentIndex(self.PAGE_PLAYER)
        self._sync_global_back()
        self.player_widget.play_local_file(title, file_path, item_id=item_id)

    def _exit_player(self):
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
        self.player_widget.stop()
        stop_embedded_bridge()
        super().closeEvent(event)
