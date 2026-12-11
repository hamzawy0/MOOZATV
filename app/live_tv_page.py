"""
MOOZATV — Morph 3-Pane Live TV Screen (Source Switcher • Resizable/Auto-Fit Categories • Channels List/Grid • Preview & EPG).
Keeps each IPTV subscription & free source strictly separated via the Source Switcher so channels never mix.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize, QObject, QTimer
from PySide6.QtGui import QFontMetrics, QImage, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame, QGridLayout, QMenu, QStackedWidget, QSizePolicy,
)

from app.cache import media_cache
from app.client import BridgeClient, run_async
from app.custom_sources import custom_sources
from app.favorites import favorites
from app.i18n import i18n
from app.icons import svg_icon
from app.iptv import iptv_manager
from app.player import MPV_AVAILABLE, mpv
from app.preferences import preferences
from app.widgets import AutoFitSplitter, fit_sidebar_width, make_clear_search_btn, ActiveProviderCard


class _LogoSignal(QObject):
    loaded = Signal(object)


_LOGO_PIX_CACHE: dict[tuple[str, int, int], QPixmap] = {}


def _iptv_font_px() -> int:
    sz = str(preferences.get("iptv_font_size", "normal"))
    return 11 if sz == "compact" else (15 if sz == "large" else 13)


def _load_logo(owner: QWidget, lbl: QLabel, url: str, w: int, h: int):
    if not url:
        return
    ck = (url, w, h)
    hit = _LOGO_PIX_CACHE.get(ck)
    if hit is not None:
        lbl.setText("")
        lbl.setPixmap(hit)
        return
    if media_cache.is_bad_url(url):
        return

    def apply(img_obj):
        try:
            if isinstance(img_obj, QImage) and not img_obj.isNull():
                pix = QPixmap.fromImage(img_obj)
                if len(_LOGO_PIX_CACHE) > 500:
                    _LOGO_PIX_CACHE.clear()
                _LOGO_PIX_CACHE[ck] = pix
                lbl.setText("")
                lbl.setPixmap(pix)
        except RuntimeError:
            pass

    ram = media_cache.get_poster_ram(url)
    if ram is not None:
        img = QImage()
        if img.loadFromData(ram) and img.width() >= 4:
            apply(img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            return

    sig = _LogoSignal(owner)
    sig.loaded.connect(apply)
    if not hasattr(owner, "_logo_sigs"):
        owner._logo_sigs = []
    owner._logo_sigs.append(sig)

    def task():
        try:
            d = media_cache.fetch_poster(url)
            if d:
                img = QImage()
                if img.loadFromData(d) and img.width() >= 4:
                    sig.loaded.emit(
                        img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    )
        except Exception:
            pass

    media_cache.poster_pool.submit(task)


class _CategoryRowBtn(QPushButton):
    """Rounded dark category pill that turns crisp off-white when selected."""

    def __init__(self, cat_id: str, title: str, count_hint: str = ""):
        super().__init__()
        self.cat_id = cat_id
        self.raw_title = title
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(42)
        label = f"{title}  ({count_hint})" if count_hint else title
        self.setText(label)
        self.set_selected(False)

    def set_selected(self, active: bool):
        fpx = _iptv_font_px()
        if active:
            self.setStyleSheet(
                f"QPushButton {{ background: #eef2f6; border: 1.5px solid #ffffff; border-radius: 13px;"
                f"padding: 9px 14px; color: #14171d; font-size: {fpx}px; font-weight: 800; text-align: left; }}"
            )
        else:
            self.setStyleSheet(
                f"QPushButton {{ background: #252a33; border: 1px solid rgba(255,255,255,0.08); border-radius: 13px;"
                f"padding: 9px 14px; color: #e2e8f0; font-size: {fpx}px; font-weight: 700; text-align: left; }}"
                "QPushButton:hover { background: #2f3542; border: 1px solid rgba(255,255,255,0.28); color: #ffffff; }"
            )


class _ChannelItemWidget(QFrame):
    """Single Live TV channel row/tile widget supporting click-select and double-click play."""

    selected = Signal(dict)
    activated = Signal(dict)

    def __init__(self, ch: dict, grid_mode: bool = False):
        super().__init__()
        self.setObjectName("ChannelRow")
        self.ch = ch
        self._grid_mode = grid_mode
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        fpx = _iptv_font_px()

        if grid_mode:
            self.setFixedHeight(104)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(10, 8, 10, 8)
            lay.setSpacing(6)
            logo_lbl = QLabel("📺")
            logo_lbl.setFixedSize(46, 46)
            logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            logo_lbl.setStyleSheet("background: rgba(255,255,255,0.06); border: none; border-radius: 10px; font-size: 18px;")
            if ch.get("poster"):
                _load_logo(self, logo_lbl, ch["poster"], 42, 42)
            lay.addWidget(logo_lbl, 0, Qt.AlignmentFlag.AlignCenter)
            nm = QLabel(ch.get("name", ""))
            nm.setAlignment(Qt.AlignmentFlag.AlignCenter)
            nm.setWordWrap(False)
            nm.setStyleSheet(f"font-size: {max(11, fpx - 1)}px; font-weight: 700; color: #f1f4f9; background: transparent; border: none;")
            lay.addWidget(nm)
        else:
            self.setFixedHeight(50)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(14, 6, 14, 6)
            lay.setSpacing(10)
            logo_lbl = QLabel("📺")
            logo_lbl.setFixedSize(30, 30)
            logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            logo_lbl.setStyleSheet("background: rgba(255,255,255,0.06); border: none; border-radius: 8px; font-size: 14px;")
            if ch.get("poster"):
                _load_logo(self, logo_lbl, ch["poster"], 26, 26)
            lay.addWidget(logo_lbl)
            nm = QLabel(ch.get("name", ""))
            nm.setStyleSheet(f"font-size: {fpx}px; font-weight: 700; color: #f1f4f9; background: transparent; border: none;")
            lay.addWidget(nm, 1)
            cat_badge = QLabel(ch.get("category_name") or ch.get("releaseInfo") or "")
            cat_badge.setStyleSheet("font-size: 11px; color: #94a3b8; background: transparent; border: none;")
            lay.addWidget(cat_badge)

        self.set_selected(False)

    def set_selected(self, is_sel: bool):
        if is_sel:
            self.setStyleSheet("QFrame#ChannelRow { background: #333a47; border: 1.5px solid #eef2f6; border-radius: 12px; }")
        else:
            self.setStyleSheet(
                "QFrame#ChannelRow { background: #252a33; border: 1px solid rgba(255,255,255,0.08); border-radius: 12px; }"
                "QFrame#ChannelRow:hover { background: #2d3340; border: 1px solid rgba(255,255,255,0.28); }"
            )

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.ch)
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(self.ch)
        super().mouseDoubleClickEvent(ev)


class LiveTVPage(QWidget):
    """Morph IPTV 3-Pane Live TV Screen with Isolated Source Switcher & Resizable QSplitter."""

    watch_channel = Signal(dict, list, int)
    open_iptv_settings = Signal()

    def __init__(self):
        super().__init__()
        self._client: BridgeClient | None = None
        self._bridge_catalogs: list[dict] = []
        self._categories: list[dict] = []
        self._all_channels: list[dict] = []
        self._filtered_channels: list[dict] = []
        self._active_cat_id: str = "_all"
        self._active_source_key: str = str(preferences.get("active_live_source", "") or "")
        self._selected_channel: dict | None = None
        self._view_mode: str = "list"
        self._sort_az: bool = False
        self._fav_only: bool = False
        self._fav_providers_only: bool = False
        self._cat_btns: dict[str, _CategoryRowBtn] = {}
        self._ch_widgets: list[_ChannelItemWidget] = []
        self._load_tok: int = 0
        self._mini_mpv = None
        self._mini_playing: bool = False
        self._mini_muted: bool = False
        self._mini_fill: bool = False
        self._mini_streams: list[dict] = []
        self._mini_stream_idx: int = 0
        self._mini_tok: int = 0
        self._mini_start_ts: float = 0.0
        self._mini_timer = QTimer(self)
        self._mini_timer.setInterval(900)
        self._mini_timer.timeout.connect(self._poll_mini_preview)
        self._build_ui()

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(0)

        self.splitter = AutoFitSplitter(Qt.Orientation.Horizontal)
        self.splitter.setStyleSheet(
            "QSplitter::handle { background: rgba(255,255,255,0.05); border-radius: 3px; margin: 6px 2px; }"
            "QSplitter::handle:hover { background: rgba(255,255,255,0.34); }"
        )
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        self.splitter.handle_double_clicked.connect(lambda _: self.apply_column_sizing(force_auto=True))

        # ── Column 1: Source Switcher + Auto/Manual Resizable Categories Sidebar ─
        self.cat_panel = QFrame()
        self.cat_panel.setMinimumWidth(200)
        self.cat_panel.setMaximumWidth(480)
        self.cat_panel.setStyleSheet("background: transparent;")
        cp = QVBoxLayout(self.cat_panel)
        cp.setContentsMargins(2, 0, 4, 0)
        cp.setSpacing(7)

        # Morph Highlighted Active Provider Card
        self.active_provider_card = ActiveProviderCard()
        self.active_provider_card.switch_clicked.connect(self._open_source_menu)
        self.active_provider_card.star_clicked.connect(self._toggle_current_provider_star)
        self.btn_source_switch = self.active_provider_card.btn_source_switch
        self.btn_star_source = self.active_provider_card.btn_star
        cp.addWidget(self.active_provider_card)

        # Fixed smart categories: Favorites / Recently Added / All Content
        self._fixed_cat_ids = ("_fav", "_recent", "_all")
        self.btn_cat_fav = _CategoryRowBtn("_fav", i18n.t("ltv_favorites"))
        self.btn_cat_recent = _CategoryRowBtn("_recent", i18n.t("ltv_recent"))
        self.btn_cat_all = _CategoryRowBtn("_all", i18n.t("ltv_all_content"))
        for b in (self.btn_cat_fav, self.btn_cat_recent, self.btn_cat_all):
            b.clicked.connect(lambda _, cid=b.cat_id: self._select_category(cid))
            self._cat_btns[b.cat_id] = b
            cp.addWidget(b)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background: rgba(255,255,255,0.08); margin: 2px 4px;")
        cp.addWidget(sep)

        self.cat_scroll = QScrollArea()
        self.cat_scroll.setWidgetResizable(True)
        self.cat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        cat_wrap = QWidget()
        self.cat_list_lay = QVBoxLayout(cat_wrap)
        self.cat_list_lay.setContentsMargins(0, 0, 2, 6)
        self.cat_list_lay.setSpacing(6)
        self.cat_list_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.cat_scroll.setWidget(cat_wrap)
        cp.addWidget(self.cat_scroll, 1)

        self.btn_add_sub_hint = QPushButton("+  " + i18n.t("iptv_add_tab"))
        self.btn_add_sub_hint.setObjectName("BackBtn")
        self.btn_add_sub_hint.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_sub_hint.clicked.connect(self.open_iptv_settings.emit)
        cp.addWidget(self.btn_add_sub_hint)

        self.splitter.addWidget(self.cat_panel)

        # ── Column 2: Channels Search + Sort/Grid/List + Rows ────────────
        mid_panel = QWidget()
        mid_panel.setMinimumWidth(300)
        mp = QVBoxLayout(mid_panel)
        mp.setContentsMargins(6, 0, 6, 0)
        mp.setSpacing(10)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.ch_search = QLineEdit()
        self.ch_search.setObjectName("SearchInput")
        self.ch_search.setPlaceholderText(i18n.t("ltv_search_ch"))
        self._ch_search_timer = QTimer(self)
        self._ch_search_timer.setSingleShot(True)
        self._ch_search_timer.setInterval(160)
        self._ch_search_timer.timeout.connect(self._render_channels)
        self.ch_search.textChanged.connect(lambda _: self._ch_search_timer.start())
        ctrl_row.addWidget(self.ch_search, 1)

        self.btn_ch_clear = make_clear_search_btn(self.ch_search, self._render_channels)
        ctrl_row.addWidget(self.btn_ch_clear)

        self.btn_fav_only = QPushButton(i18n.t("fav_only"))
        self.btn_fav_only.setObjectName("BackBtn")
        self.btn_fav_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav_only.clicked.connect(self._toggle_fav_only)
        ctrl_row.addWidget(self.btn_fav_only)

        self.btn_sort = QPushButton("⇅ " + i18n.t("ltv_sort"))
        self.btn_sort.setObjectName("BackBtn")
        self.btn_sort.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sort.clicked.connect(self._toggle_sort)
        ctrl_row.addWidget(self.btn_sort)

        self.btn_grid = QPushButton("⊞ " + i18n.t("ltv_grid"))
        self.btn_grid.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_grid.clicked.connect(lambda: self._set_view_mode("grid"))
        ctrl_row.addWidget(self.btn_grid)

        self.btn_list = QPushButton("☰ " + i18n.t("ltv_list"))
        self.btn_list.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_list.clicked.connect(lambda: self._set_view_mode("list"))
        ctrl_row.addWidget(self.btn_list)

        mp.addLayout(ctrl_row)

        self.ch_scroll = QScrollArea()
        self.ch_scroll.setWidgetResizable(True)
        self.ch_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.ch_wrap = QWidget()
        self.ch_grid = QGridLayout(self.ch_wrap)
        self.ch_grid.setContentsMargins(0, 2, 4, 8)
        self.ch_grid.setSpacing(8)
        self.ch_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.ch_scroll.setWidget(self.ch_wrap)
        mp.addWidget(self.ch_scroll, 1)

        self.splitter.addWidget(mid_panel)

        # ── Column 3: Live Preview Box + Info + Watch + EPG ──────────────
        self.preview_panel = QFrame()
        self.preview_panel.setMinimumWidth(290)
        self.preview_panel.setStyleSheet("background: transparent;")
        pp = QVBoxLayout(self.preview_panel)
        pp.setContentsMargins(6, 2, 2, 4)
        pp.setSpacing(12)

        self.preview_box = QFrame()
        self.preview_box.setObjectName("MiniPreviewBox")
        self.preview_box.setMinimumHeight(230)
        self.preview_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.preview_box.setStyleSheet(
            "QFrame#MiniPreviewBox { background: #14171d; border: 1px solid rgba(255,255,255,0.14); border-radius: 16px; }"
            "QFrame#MiniPreviewBox:hover { border: 1.5px solid rgba(255,255,255,0.45); }"
        )
        pb_lay = QVBoxLayout(self.preview_box)
        pb_lay.setContentsMargins(0, 0, 0, 0)
        pb_lay.setSpacing(0)

        self.preview_stack = QStackedWidget()
        self.preview_stack.setStyleSheet("background: #0d1016; border-top-left-radius: 15px; border-top-right-radius: 15px;")

        # Page 0: Logo + Inline Preview Play button + Status
        idle_w = QWidget()
        idle_w.setStyleSheet("background: transparent;")
        idle_lay = QVBoxLayout(idle_w)
        idle_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        idle_lay.setSpacing(8)
        self.preview_logo = QLabel()
        self.preview_logo.setFixedSize(118, 86)
        self.preview_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_logo.setStyleSheet("background: transparent; border: none;")
        idle_lay.addWidget(self.preview_logo, 0, Qt.AlignmentFlag.AlignCenter)

        self.btn_preview_play = QPushButton("▶")
        self.btn_preview_play.setFixedSize(50, 50)
        self.btn_preview_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview_play.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.92); border: none; border-radius: 25px;"
            "color: #14171d; font-size: 18px; font-weight: 900; padding-left: 3px; }"
            "QPushButton:hover { background: #ffffff; }"
        )
        self.btn_preview_play.clicked.connect(self.toggle_preview)
        idle_lay.addWidget(self.btn_preview_play, 0, Qt.AlignmentFlag.AlignCenter)

        self.lbl_preview_status = QLabel("")
        self.lbl_preview_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview_status.setStyleSheet("color: #cbd5e1; font-size: 11px; font-weight: 700; background: transparent;")
        self.lbl_preview_status.hide()
        idle_lay.addWidget(self.lbl_preview_status, 0, Qt.AlignmentFlag.AlignCenter)
        self.preview_stack.addWidget(idle_w)

        # Page 1: Native HWND video surface for embedded inline libmpv mini-player
        self.preview_video = QWidget()
        self.preview_video.setStyleSheet("background: #000000;")
        self.preview_video.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.preview_video.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.preview_stack.addWidget(self.preview_video)
        pb_lay.addWidget(self.preview_stack, 1)

        # Compact bottom mini-player control strip
        ctrl_bar = QFrame()
        ctrl_bar.setFixedHeight(36)
        ctrl_bar.setStyleSheet(
            "background: #10131a; border-top: 1px solid rgba(255,255,255,0.08);"
            "border-bottom-left-radius: 15px; border-bottom-right-radius: 15px;"
        )
        mc = QHBoxLayout(ctrl_bar)
        mc.setContentsMargins(10, 4, 10, 4)
        mc.setSpacing(6)

        self.btn_mini_play = QPushButton("▶")
        self.btn_mini_play.setFixedSize(28, 26)
        self.btn_mini_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_play.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.10); border: none; border-radius: 7px; color: #f8fafc; font-size: 12px; font-weight: 900; }"
            "QPushButton:hover { background: #eef2f6; color: #14171d; }"
        )
        self.btn_mini_play.clicked.connect(self.toggle_preview)
        mc.addWidget(self.btn_mini_play)

        self.btn_mini_mute = QPushButton("🔊")
        self.btn_mini_mute.setFixedSize(28, 26)
        self.btn_mini_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_mute.setToolTip(i18n.t("mini_mute"))
        self.btn_mini_mute.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.08); border: none; border-radius: 7px; color: #f8fafc; font-size: 12px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.20); }"
        )
        self.btn_mini_mute.clicked.connect(self._toggle_mini_mute)
        mc.addWidget(self.btn_mini_mute)

        self.lbl_mini_live = QLabel("● PREVIEW")
        self.lbl_mini_live.setStyleSheet("color: #94a3b8; font-size: 10.5px; font-weight: 800; background: transparent; border: none;")
        mc.addWidget(self.lbl_mini_live, 1)

        self.btn_mini_fill = QPushButton("⊞")
        self.btn_mini_fill.setFixedSize(28, 26)
        self.btn_mini_fill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_fill.setToolTip("Fill / Fit")
        self.btn_mini_fill.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.08); border: none; border-radius: 7px; color: #f8fafc; font-size: 12px; font-weight: 900; }"
            "QPushButton:hover { background: rgba(255,255,255,0.22); }"
        )
        self.btn_mini_fill.clicked.connect(self._toggle_mini_fill)
        mc.addWidget(self.btn_mini_fill)

        self.btn_mini_fs = QPushButton("⛶")
        self.btn_mini_fs.setFixedSize(28, 26)
        self.btn_mini_fs.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_fs.setToolTip(i18n.t("mini_expand"))
        self.btn_mini_fs.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.08); border: none; border-radius: 7px; color: #f8fafc; font-size: 13px; font-weight: 900; }"
            "QPushButton:hover { background: #eef2f6; color: #14171d; }"
        )
        self.btn_mini_fs.clicked.connect(self._play_selected)
        mc.addWidget(self.btn_mini_fs)

        pb_lay.addWidget(ctrl_bar)
        pp.addWidget(self.preview_box, 1)

        meta_row = QHBoxLayout()
        meta_col = QVBoxLayout()
        meta_col.setSpacing(3)
        self.lbl_ch_cat = QLabel(i18n.t("ltv_live_label"))
        self.lbl_ch_cat.setStyleSheet("color: #9aa3b2; font-size: 12px; font-weight: 700; background: transparent;")
        meta_col.addWidget(self.lbl_ch_cat)

        self.lbl_ch_name = QLabel(i18n.t("ltv_no_channel"))
        self.lbl_ch_name.setWordWrap(True)
        self.lbl_ch_name.setStyleSheet("color: #ffffff; font-size: 17px; font-weight: 800; background: transparent;")
        meta_col.addWidget(self.lbl_ch_name)
        meta_row.addLayout(meta_col, 1)

        self.btn_fav = QPushButton()
        self.btn_fav.setFixedSize(36, 36)
        self.btn_fav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav.setStyleSheet(
            "QPushButton { background: #252a33; border: 1px solid rgba(255,255,255,0.12); border-radius: 18px; }"
            "QPushButton:hover { border-color: #ef4444; }"
        )
        self.btn_fav.clicked.connect(self._toggle_fav)
        meta_row.addWidget(self.btn_fav)
        pp.addLayout(meta_row)

        self.lbl_ok_hint = QLabel(i18n.t("ltv_press_ok"))
        self.lbl_ok_hint.setWordWrap(True)
        self.lbl_ok_hint.setStyleSheet("color: #9aa3b2; font-size: 11.5px; background: transparent;")
        pp.addWidget(self.lbl_ok_hint)

        self.btn_watch = QPushButton(i18n.t("ltv_watch_btn"))
        self.btn_watch.setFixedHeight(44)
        self.btn_watch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_watch.setStyleSheet(
            "QPushButton { background: #313744; border: 1px solid rgba(255,255,255,0.18); border-radius: 22px;"
            "color: #ffffff; font-size: 14px; font-weight: 800; }"
            "QPushButton:hover { background: #eef2f6; color: #14171d; }"
        )
        self.btn_watch.clicked.connect(self._play_selected)
        pp.addWidget(self.btn_watch)

        self.btn_epg = QPushButton(i18n.t("ltv_epg_btn"))
        self.btn_epg.setObjectName("BackBtn")
        self.btn_epg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_epg.clicked.connect(self._load_epg)
        pp.addWidget(self.btn_epg, 0, Qt.AlignmentFlag.AlignCenter)

        self.epg_box = QLabel()
        self.epg_box.setWordWrap(True)
        self.epg_box.setMaximumHeight(130)
        self.epg_box.setStyleSheet(
            "background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.09);"
            "border-radius: 12px; padding: 10px; color: #cbd5e1; font-size: 12px;"
        )
        self.epg_box.hide()
        pp.addWidget(self.epg_box)

        self.splitter.addWidget(self.preview_panel)

        # Initial / saved column proportions
        saved_sizes = preferences.get("live_splitter_sizes", [])
        if isinstance(saved_sizes, list) and len(saved_sizes) == 3 and sum(saved_sizes) > 400:
            self.splitter.setSizes([int(x) for x in saved_sizes])
        else:
            self.splitter.setSizes([270, 620, 410])

        outer.addWidget(self.splitter, 1)
        self._style_view_btns()
        self._style_cat_btns()
        self._sync_source_btn_label()

    # ── Source Switcher (Strict Separation of Subscriptions & Free Packs) ──
    def _available_sources(self) -> list[tuple[str, str, dict | None]]:
        """Return list of (source_key, display_label, meta_obj)."""
        out: list[tuple[str, str, dict | None]] = []
        for s in iptv_manager.list_subscriptions():
            kind = str(s.get("kind", "xtream")).upper()
            out.append((f"iptv:{s['id']}", f"📡 {s['name']} ({kind})", s))

        free_cats = [
            c for c in self._bridge_catalogs
            if not str(c.get("id", "")).startswith("iptv_sub_")
            and (
                (c.get("type") or "").lower() in ("tv", "live", "channel")
                or any(k in str(c.get("id", "")).lower() for k in ("bein", "m3u_", "direct_", "syrialive", "iptv", "tvgarden"))
            )
            and str(c.get("id", "")) != "moozatv_yallashoot"
        ]
        for c in free_cats:
            out.append((f"cat:{c.get('type','tv')}::{c.get('id','')}", f"📺 {c.get('name') or c.get('id')}", c))
        if len(free_cats) > 1:
            out.append(("free_all", f"🌐 {i18n.t('ltv_free_pack')} ({len(free_cats)})", None))
        return out

    def _resolve_active_source_key(self) -> str:
        avail = self._available_sources()
        valid_keys = {k for k, _, _ in avail}
        if self._active_source_key in valid_keys:
            return self._active_source_key
        sub = iptv_manager.get_active_subscription()
        if sub and f"iptv:{sub['id']}" in valid_keys:
            return f"iptv:{sub['id']}"
        if avail:
            return avail[0][0]
        return ""

    def _sync_source_btn_label(self):
        key = self._resolve_active_source_key()
        avail = dict((k, lbl) for k, lbl, _ in self._available_sources())
        raw_lbl = avail.get(key, i18n.t("iptv_none_src"))
        clean_lbl = raw_lbl.lstrip("📡📺🌐★☆ ").strip()
        is_star = bool(key) and preferences.is_favorite_provider(key)
        self.active_provider_card.set_provider_state(clean_lbl, is_starred=is_star, show_star=bool(key))

    def _toggle_current_provider_star(self):
        key = self._resolve_active_source_key()
        if key:
            preferences.toggle_favorite_provider(key)
            self._sync_source_btn_label()

    def _toggle_fav_providers_filter(self):
        self._fav_providers_only = not self._fav_providers_only

    def _open_source_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #232730; border: 1px solid rgba(255,255,255,0.20); border-radius: 10px; padding: 6px; }"
            "QMenu::item { padding: 8px 18px; color: #f1f4f9; border-radius: 7px; font-weight: 700; }"
            "QMenu::item:selected { background: #eef2f6; color: #14171d; }"
        )
        cur = self._resolve_active_source_key()
        all_sources = self._available_sources()
        fav_keys = set(preferences.get_favorite_providers())

        act_fav_only = menu.addAction(
            ("✓  " if self._fav_providers_only else "    ") + i18n.t("fav_providers_only")
        )
        act_fav_only.triggered.connect(self._toggle_fav_providers_filter)
        if cur:
            is_cur_fav = cur in fav_keys
            act_star = menu.addAction(f"{'★' if is_cur_fav else '☆'}  {i18n.t('star_provider')}")
            act_star.triggered.connect(self._toggle_current_provider_star)
        menu.addSeparator()

        display_sources = [s for s in all_sources if (s[0] in fav_keys)] if self._fav_providers_only else all_sources
        if self._fav_providers_only and not display_sources:
            act_empty = menu.addAction(i18n.t("fav_providers_empty"))
            act_empty.setEnabled(False)
        for key, lbl, _ in display_sources:
            mark = "✓  " if key == cur else "    "
            star = "★ " if key in fav_keys else ""
            act = menu.addAction(f"{mark}{star}{lbl}")
            act.triggered.connect(lambda _, k=key: self._select_source(k))
        menu.addSeparator()
        act_add = menu.addAction("+  " + i18n.t("iptv_add_tab"))
        act_add.triggered.connect(self.open_iptv_settings.emit)
        menu.exec(self.btn_source_switch.mapToGlobal(self.btn_source_switch.rect().bottomLeft()))

    def _select_source(self, source_key: str):
        self.stop_preview()
        self._active_source_key = source_key
        preferences.set("active_live_source", source_key)
        if source_key.startswith("iptv:"):
            iptv_manager.set_active_subscription(source_key.split(":", 1)[1])
        self._active_cat_id = "_all"
        self._sync_source_btn_label()
        self.refresh_live_tv(force=False)

    # ── Auto-fit / Configurable Sidebar Column Sizing + Splitter ──────────
    def _on_splitter_moved(self, _pos: int, _idx: int):
        preferences.set("live_splitter_sizes", list(self.splitter.sizes()))

    def apply_column_sizing(self, force_auto: bool = False):
        mode = "auto" if force_auto else str(preferences.get("sidebar_width_mode", "auto"))
        if mode == "auto":
            font = self.font()
            font.setPointSize(max(10, _iptv_font_px() - 1))
            candidates = [self.btn_source_switch.text()] + [b.text() for b in self._cat_btns.values()]
            target_w = fit_sidebar_width(candidates, font, min_w=220, max_w=430, pad=56, default_w=265)
        elif mode.isdigit():
            target_w = max(200, min(460, int(mode)))
        else:
            target_w = 270

        cur = self.splitter.sizes()
        total = sum(cur) or 1300
        right_w = cur[2] if len(cur) == 3 and cur[2] >= 290 else 400
        mid_w = max(320, total - target_w - right_w)
        self.splitter.setSizes([target_w, mid_w, right_w])

    def refresh_display_layout(self):
        self._style_cat_btns()
        self.apply_column_sizing()
        self._render_channels()

    # ── Styling & Navigation ──────────────────────────────────────────────
    def _style_view_btns(self):
        for mode, btn in (("grid", self.btn_grid), ("list", self.btn_list)):
            act = (mode == self._view_mode)
            btn.setObjectName("TopNavPillActive" if act else "BackBtn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _style_cat_btns(self):
        for cid, btn in self._cat_btns.items():
            btn.set_selected(cid == self._active_cat_id)

    def _toggle_fav_only(self):
        self._fav_only = not self._fav_only
        self.btn_fav_only.setObjectName("TopNavPillActive" if self._fav_only else "BackBtn")
        self.btn_fav_only.style().unpolish(self.btn_fav_only)
        self.btn_fav_only.style().polish(self.btn_fav_only)
        self._render_channels()

    def _toggle_sort(self):
        self._sort_az = not self._sort_az
        self.btn_sort.setObjectName("TopNavPillActive" if self._sort_az else "BackBtn")
        self.btn_sort.style().unpolish(self.btn_sort)
        self.btn_sort.style().polish(self.btn_sort)
        self._render_channels()

    def _set_view_mode(self, mode: str):
        self._view_mode = mode
        self._style_view_btns()
        self._render_channels()

    def set_data(self, client: BridgeClient | None, catalogs: list[dict], force: bool = False):
        self._client = client
        self._bridge_catalogs = list(catalogs or [])
        self._sync_source_btn_label()
        self.refresh_live_tv(force=force)

    def refresh_live_tv(self, force: bool = False):
        self._load_tok += 1
        tok = self._load_tok
        src_key = self._resolve_active_source_key()
        self._sync_source_btn_label()

        def fetch():
            cats: list[dict] = []
            channels: list[dict] = []

            if src_key.startswith("iptv:"):
                sid = src_key.split(":", 1)[1]
                icats, ichs = iptv_manager.get_live_data(sid, force=force)
                cats.extend(icats)
                channels.extend(ichs)
                return cats, channels

            if src_key.startswith("cat:"):
                rest = src_key[4:]
                ctype, cid = rest.split("::", 1) if "::" in rest else ("tv", rest)
                items = []
                if custom_sources.get_catalog_items(ctype, cid) is not None:
                    items = custom_sources.get_catalog_items(ctype, cid) or []
                elif self._client:
                    items = self._client.get_catalog(ctype, cid, use_cache=not force) or []
                # Group by releaseInfo / group-title cleanly
                grp_map: dict[str, str] = {}
                for it in items:
                    gname = str(it.get("category_name") or it.get("releaseInfo") or "Live TV")
                    gid = gname.lower()
                    grp_map[gid] = gname
                    entry = dict(it)
                    entry["category_id"] = gid
                    entry["category_name"] = gname
                    channels.append(entry)
                cats = [{"category_id": k, "category_name": v} for k, v in grp_map.items()]
                return cats, channels

            # free_all fallback if explicitly selected
            avail = self._available_sources()
            for k, _, c in avail:
                if not k.startswith("cat:") or not c:
                    continue
                cid = str(c.get("id", ""))
                cname = str(c.get("name") or cid)
                try:
                    items = custom_sources.get_catalog_items(c.get("type", "tv"), cid)
                    if items is None and self._client:
                        items = self._client.get_catalog(c.get("type", "tv"), cid, use_cache=not force)
                except Exception:
                    items = []
                if items:
                    cats.append({"category_id": f"src::{cid}", "category_name": cname})
                    for it in items:
                        entry = dict(it)
                        entry["category_id"] = f"src::{cid}"
                        entry["category_name"] = cname
                        channels.append(entry)
            return cats, channels

        def on_ok(res):
            if tok != self._load_tok:
                return
            cats, chs = res
            self._categories = cats
            self._all_channels = chs
            self._rebuild_category_list()
            if self._active_cat_id not in self._cat_btns:
                self._active_cat_id = cats[0]["category_id"] if cats else "_all"
            elif self._active_cat_id == "_all" and cats and src_key.startswith("iptv:"):
                self._active_cat_id = cats[0]["category_id"]
            self._style_cat_btns()
            if str(preferences.get("sidebar_width_mode", "auto")) == "auto":
                self.apply_column_sizing()
            self._render_channels()

        self._sig = run_async(fetch, on_ok, lambda _: None)

    def _rebuild_category_list(self):
        for cid in list(self._cat_btns.keys()):
            if cid not in self._fixed_cat_ids:
                btn = self._cat_btns.pop(cid)
                self.cat_list_lay.removeWidget(btn)
                btn.deleteLater()

        counts: dict[str, int] = {}
        for ch in self._all_channels:
            cid = str(ch.get("category_id") or "")
            counts[cid] = counts.get(cid, 0) + 1

        self.btn_cat_all.setText(f"{i18n.t('ltv_all_content')}  ({len(self._all_channels)})")

        for c in self._categories:
            cid = str(c.get("category_id") or "")
            cname = str(c.get("category_name") or cid)
            cnt = counts.get(cid, 0)
            b = _CategoryRowBtn(cid, cname, str(cnt) if cnt else "")
            b.clicked.connect(lambda _, k=cid: self._select_category(k))
            self._cat_btns[cid] = b
            self.cat_list_lay.addWidget(b)

    def _select_category(self, cid: str):
        self._active_cat_id = cid
        self._style_cat_btns()
        self.ch_scroll.verticalScrollBar().setValue(0)
        self._render_channels()

    def _render_channels(self):
        while self.ch_grid.count():
            it = self.ch_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._ch_widgets.clear()

        cid = self._active_cat_id
        q = self.ch_search.text().strip().lower()
        fav_ids = {str(f.get("id")) for f in favorites.get_all()}

        if cid == "_fav":
            rows = [ch for ch in self._all_channels if str(ch.get("id")) in fav_ids]
        elif cid == "_recent":
            rows = sorted(self._all_channels, key=lambda x: int(x.get("added") or 0), reverse=True)[:120]
        elif cid == "_all":
            rows = list(self._all_channels)
        else:
            rows = [ch for ch in self._all_channels if str(ch.get("category_id") or "") == cid]

        if self._fav_only:
            rows = [ch for ch in rows if str(ch.get("id")) in fav_ids]
        if q:
            rows = [ch for ch in rows if q in str(ch.get("name") or "").lower()]
        sort_pref = str(preferences.get("title_sort", "default"))
        if self._sort_az or sort_pref == "az":
            rows = sorted(rows, key=lambda x: str(x.get("name") or "").lower())
        elif sort_pref == "za":
            rows = sorted(rows, key=lambda x: str(x.get("name") or "").lower(), reverse=True)

        self._style_cat_btns()

        visible_rows = rows[:160]
        self._filtered_channels = visible_rows

        cols = 3 if self._view_mode == "grid" else 1
        self.ch_wrap.setUpdatesEnabled(False)
        try:
            for idx, ch in enumerate(visible_rows):
                w = _ChannelItemWidget(ch, grid_mode=(self._view_mode == "grid"))
                w.selected.connect(self._on_channel_selected)
                w.activated.connect(self._on_channel_activated)
                self._ch_widgets.append(w)
                self.ch_grid.addWidget(w, idx // cols, idx % cols)
        finally:
            self.ch_wrap.setUpdatesEnabled(True)

        if visible_rows:
            cur_id = self._selected_channel.get("id") if self._selected_channel else None
            match = next((c for c in visible_rows if c.get("id") == cur_id), visible_rows[0])
            self._on_channel_selected(match)
        else:
            self._selected_channel = None
            self.lbl_ch_cat.setText(i18n.t("ltv_live_label"))
            self.lbl_ch_name.setText(i18n.t("ltv_no_channel"))
            self.preview_logo.clear()
            self.epg_box.hide()

    def _on_channel_selected(self, ch: dict):
        was_id = self._selected_channel.get("id") if self._selected_channel else None
        self._selected_channel = ch
        sel_id = ch.get("id")
        for w in self._ch_widgets:
            w.set_selected(w.ch.get("id") == sel_id)
        self.lbl_ch_cat.setText(ch.get("category_name") or ch.get("releaseInfo") or i18n.t("ltv_live_label"))
        self.lbl_ch_name.setText(ch.get("name") or "")
        self.epg_box.hide()
        self.preview_logo.clear()
        if ch.get("poster"):
            _load_logo(self, self.preview_logo, ch["poster"], 114, 82)
        self._sync_fav_btn()
        if sel_id != was_id:
            # Always stop any playing preview immediately when switching to another channel
            self.stop_preview()

    def _on_channel_activated(self, ch: dict):
        self._on_channel_selected(ch)
        self._play_selected()

    def _play_selected(self):
        if not self._selected_channel:
            return
        self.stop_preview()
        idx = next(
            (i for i, c in enumerate(self._filtered_channels) if c.get("id") == self._selected_channel.get("id")),
            0,
        )
        self.watch_channel.emit(self._selected_channel, self._filtered_channels, idx)

    # ── Inline Embedded Mini-Player ────────────────────────────────────────
    def _ensure_mini_mpv(self) -> bool:
        if self._mini_mpv is not None:
            return True
        if not MPV_AVAILABLE or mpv is None:
            return False
        try:
            self._mini_mpv = mpv.MPV(
                wid=str(int(self.preview_video.winId())),
                hwdec="auto-safe",
                vo="gpu",
                ytdl=False,
                tls_verify="no",
                keep_open="no",
                volume=85,
                volume_max=100,
                cache="yes",
                cache_secs=10,
                demuxer_readahead_secs=5,
                cache_pause="yes",
                cache_pause_initial="no",
                cache_pause_wait=1,
                network_timeout=20,
                framedrop="vo",
                user_agent="VLC/3.0.20 LibVLC/3.0.20",
                stream_lavf_o="seekable=0,reconnect=1,reconnect_streamed=1,reconnect_delay_max=5,rw_timeout=15000000",
                demuxer_lavf_o="reconnect=1,reconnect_streamed=1,reconnect_delay_max=5",
            )
            self._mini_mpv.mute = self._mini_muted
            return True
        except Exception:
            self._mini_mpv = None
            return False

    def toggle_preview(self):
        if self._mini_playing:
            self.stop_preview()
        else:
            self.start_preview()

    def start_preview(self, ch: dict | None = None):
        target = ch or self._selected_channel
        if not target:
            return
        # Hard-stop any currently running preview immediately before fetching next channel
        self.stop_preview()
        self._mini_tok += 1
        tok = self._mini_tok
        self._mini_playing = True
        self.btn_mini_play.setText("⏹")
        self.lbl_preview_status.setText(i18n.t("mini_connecting"))
        self.lbl_preview_status.show()
        self.lbl_mini_live.setText("● CONNECTING...")
        self.lbl_mini_live.setStyleSheet("color: #facc15; font-size: 10.5px; font-weight: 800; background: transparent; border: none;")

        item_type = str(target.get("type") or "tv")
        item_id = str(target.get("id") or "")

        def fetch():
            if self._client:
                return self._client.get_streams(item_type, item_id) or []
            return iptv_manager.get_streams_for_item(item_type, item_id) or []

        def on_ok(streams: list[dict]):
            if tok != self._mini_tok or not self._mini_playing:
                return
            valid = [s for s in streams if s.get("url")]
            if not valid:
                self.stop_preview()
                return
            self._mini_streams = valid
            self._mini_stream_idx = 0
            if not self._ensure_mini_mpv():
                # Fallback gracefully if headless / missing libmpv
                self.stop_preview()
                return
            self._play_mini_idx(0)

        self._sig_mini = run_async(fetch, on_ok, lambda _: self.stop_preview())

    def _play_mini_idx(self, idx: int):
        if not self._mini_mpv or idx < 0 or idx >= len(self._mini_streams):
            return
        import time as _t
        self._mini_stream_idx = idx
        self._mini_start_ts = _t.time()
        s = self._mini_streams[idx]
        hints = s.get("behaviorHints") or {}
        req_h = (hints.get("proxyHeaders") or {}).get("request") or {}
        try:
            self._mini_mpv["tls-verify"] = "no"
            self._mini_mpv["ytdl"] = "no"
            self._mini_mpv["panscan"] = 1.0 if self._mini_fill else 0.0
            self._mini_mpv["user-agent"] = req_h.get("User-Agent") or req_h.get("user-agent") or "VLC/3.0.20 LibVLC/3.0.20"
            self._mini_mpv["referrer"] = req_h.get("Referer") or req_h.get("referer") or ""
            self._mini_mpv.mute = self._mini_muted
            self._mini_mpv.command("stop")
            self._mini_mpv.play(s["url"])
            self._mini_mpv.pause = False
        except Exception:
            return
        self.preview_stack.setCurrentIndex(1)
        self.lbl_preview_status.hide()
        self.lbl_mini_live.setText("● LIVE")
        self.lbl_mini_live.setStyleSheet("color: #22c55e; font-size: 10.5px; font-weight: 800; background: transparent; border: none;")
        self._mini_timer.start()

    def _poll_mini_preview(self):
        if not self._mini_playing or not self._mini_mpv:
            self._mini_timer.stop()
            return
        import time as _t
        try:
            idle = bool(getattr(self._mini_mpv, "idle_active", False))
            h = self._mini_mpv.height or 0
            pos = self._mini_mpv.time_pos or 0
            if (idle or (_t.time() - self._mini_start_ts > 6.5)) and h == 0 and pos <= 0.05:
                nxt = self._mini_stream_idx + 1
                if nxt < len(self._mini_streams):
                    self._play_mini_idx(nxt)
        except Exception:
            pass

    def _toggle_mini_fill(self):
        self._mini_fill = not self._mini_fill
        if self._mini_mpv:
            try:
                self._mini_mpv["panscan"] = 1.0 if self._mini_fill else 0.0
            except Exception:
                pass

    def _toggle_mini_mute(self):
        self._mini_muted = not self._mini_muted
        self.btn_mini_mute.setText("🔇" if self._mini_muted else "🔊")
        if self._mini_mpv:
            try:
                self._mini_mpv.mute = self._mini_muted
            except Exception:
                pass

    def stop_preview(self, destroy: bool = True):
        self._mini_tok += 1
        self._mini_playing = False
        self._mini_timer.stop()
        self.btn_mini_play.setText("▶")
        self.lbl_preview_status.hide()
        self.lbl_mini_live.setText("● PREVIEW")
        self.lbl_mini_live.setStyleSheet("color: #94a3b8; font-size: 10.5px; font-weight: 800; background: transparent; border: none;")
        self.preview_stack.setCurrentIndex(0)
        mp = self._mini_mpv
        if destroy:
            self._mini_mpv = None
        if mp:
            try:
                mp.mute = True
                mp.command("stop")
                mp.command("playlist-clear")
            except Exception:
                try:
                    mp.stop()
                except Exception:
                    pass
            if destroy:
                try:
                    mp.terminate()
                except Exception:
                    pass

    def shutdown(self):
        self.stop_preview(destroy=True)

    def clear_search(self):
        if self.ch_search.text():
            self.ch_search.clear()

    def hideEvent(self, ev):
        self.stop_preview()
        self.clear_search()
        super().hideEvent(ev)

    def _sync_fav_btn(self):
        if not self._selected_channel:
            self.btn_fav.setIcon(svg_icon("heart_outline", "#cbd5e1", 16))
            return
        is_fav = favorites.is_favorite(str(self._selected_channel.get("id", "")))
        self.btn_fav.setIcon(svg_icon("heart" if is_fav else "heart_outline", "#ef4444" if is_fav else "#cbd5e1", 16))

    def _toggle_fav(self):
        if not self._selected_channel:
            return
        favorites.toggle(self._selected_channel)
        self._sync_fav_btn()
        if self._active_cat_id == "_fav":
            self._render_channels()

    def _load_epg(self):
        if not self._selected_channel:
            return
        ch = self._selected_channel
        if self.epg_box.isVisible():
            self.epg_box.hide()
            return
        self.epg_box.setText(i18n.t("loading"))
        self.epg_box.show()

        def task():
            return iptv_manager.get_short_epg(ch)

        def on_ok(listings: list[dict]):
            if not listings:
                self.epg_box.setText(i18n.t("ltv_epg_empty"))
                return
            lines = []
            for row in listings[:4]:
                t = str(row.get("title") or "").strip()
                st = str(row.get("start") or "")[:16]
                en = str(row.get("end") or "")[11:16]
                if t:
                    lines.append(f"• {st}–{en}: {t}")
            self.epg_box.setText("\n".join(lines) if lines else i18n.t("ltv_epg_empty"))

        self._epg_sig = run_async(task, on_ok, lambda _: self.epg_box.setText(i18n.t("ltv_epg_empty")))

    def retranslate(self):
        self.active_provider_card.retranslate()
        self._sync_source_btn_label()
        self.btn_cat_fav.setText(i18n.t("ltv_favorites"))
        self.btn_cat_recent.setText(i18n.t("ltv_recent"))
        self.btn_cat_all.setText(f"{i18n.t('ltv_all_content')}  ({len(self._all_channels)})")
        self.btn_add_sub_hint.setText("+  " + i18n.t("iptv_add_tab"))
        self.ch_search.setPlaceholderText(i18n.t("ltv_search_ch"))
        self.btn_ch_clear.setToolTip(i18n.t("clear_search"))
        self.btn_fav_only.setText(i18n.t("fav_only"))
        self.btn_star_source.setToolTip(i18n.t("star_provider"))
        self.btn_mini_mute.setToolTip(i18n.t("mini_mute"))
        self.btn_mini_fs.setToolTip(i18n.t("mini_expand"))
        self.btn_sort.setText("⇅ " + i18n.t("ltv_sort"))
        self.btn_grid.setText("⊞ " + i18n.t("ltv_grid"))
        self.btn_list.setText("☰ " + i18n.t("ltv_list"))
        self.btn_watch.setText(i18n.t("ltv_watch_btn"))
        self.btn_epg.setText(i18n.t("ltv_epg_btn"))
        self.lbl_ok_hint.setText(i18n.t("ltv_press_ok"))
        if not self._selected_channel:
            self.lbl_ch_cat.setText(i18n.t("ltv_live_label"))
            self.lbl_ch_name.setText(i18n.t("ltv_no_channel"))
