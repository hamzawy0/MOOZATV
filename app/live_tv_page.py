"""
MOOZATV — Morph 3-Pane Live TV Screen (Categories • Channels List/Grid • Preview & EPG).
Combines active IPTV Subscriptions (Xtream / M3U / Stalker) with Free/Custom Live Packs.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize, QObject
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame, QGridLayout,
)

from app.cache import media_cache
from app.client import BridgeClient, run_async
from app.custom_sources import custom_sources
from app.favorites import favorites
from app.i18n import i18n
from app.icons import svg_icon
from app.iptv import iptv_manager
from app.widgets import _round_pixmap


class _LogoSignal(QObject):
    loaded = Signal(bytes)


def _load_logo(owner: QWidget, lbl: QLabel, url: str, w: int, h: int, radius: int = 10):
    if not url:
        return

    def apply(data: bytes):
        img = QImage()
        if img.loadFromData(data) and img.width() >= 4:
            lbl.setText("")
            pix = QPixmap.fromImage(img).scaled(
                w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            lbl.setPixmap(pix)

    cached = media_cache.get_poster_cached(url)
    if cached is not None:
        apply(cached)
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
                sig.loaded.emit(d)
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
        self.setMinimumHeight(44)
        label = f"{title}  ({count_hint})" if count_hint else title
        self.setText(label)
        self.set_selected(False)

    def set_selected(self, active: bool):
        if active:
            self.setStyleSheet(
                "QPushButton { background: #eef2f6; border: 1.5px solid #ffffff; border-radius: 13px;"
                "padding: 10px 14px; color: #14171d; font-size: 13px; font-weight: 800; text-align: left; }"
            )
        else:
            self.setStyleSheet(
                "QPushButton { background: #252a33; border: 1px solid rgba(255,255,255,0.08); border-radius: 13px;"
                "padding: 10px 14px; color: #e2e8f0; font-size: 12.5px; font-weight: 700; text-align: left; }"
                "QPushButton:hover { background: #2f3542; border: 1px solid rgba(255,255,255,0.28); color: #ffffff; }"
            )


class _ChannelItemWidget(QFrame):
    """Single Live TV channel row/tile widget supporting click-select and double-click play."""

    selected = Signal(dict)
    activated = Signal(dict)

    def __init__(self, ch: dict, grid_mode: bool = False):
        super().__init__()
        self.ch = ch
        self._grid_mode = grid_mode
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        if grid_mode:
            self.setFixedHeight(104)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(10, 8, 10, 8)
            lay.setSpacing(6)
            logo_lbl = QLabel("📺")
            logo_lbl.setFixedSize(46, 46)
            logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            logo_lbl.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 10px; font-size: 18px;")
            if ch.get("poster"):
                _load_logo(self, logo_lbl, ch["poster"], 42, 42)
            lay.addWidget(logo_lbl, 0, Qt.AlignmentFlag.AlignCenter)
            nm = QLabel(ch.get("name", ""))
            nm.setAlignment(Qt.AlignmentFlag.AlignCenter)
            nm.setWordWrap(False)
            nm.setStyleSheet("font-size: 12px; font-weight: 700; color: #f1f4f9; background: transparent;")
            lay.addWidget(nm)
        else:
            self.setFixedHeight(50)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(14, 6, 14, 6)
            lay.setSpacing(10)
            logo_lbl = QLabel("📺")
            logo_lbl.setFixedSize(30, 30)
            logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            logo_lbl.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 8px; font-size: 14px;")
            if ch.get("poster"):
                _load_logo(self, logo_lbl, ch["poster"], 26, 26)
            lay.addWidget(logo_lbl)
            nm = QLabel(ch.get("name", ""))
            nm.setStyleSheet("font-size: 13px; font-weight: 700; color: #f1f4f9; background: transparent;")
            lay.addWidget(nm, 1)
            cat_badge = QLabel(ch.get("category_name") or ch.get("releaseInfo") or "")
            cat_badge.setStyleSheet("font-size: 11px; color: #94a3b8; background: transparent;")
            lay.addWidget(cat_badge)

        self.set_selected(False)

    def set_selected(self, is_sel: bool):
        if is_sel:
            self.setStyleSheet(
                "QFrame { background: #333a47; border: 1.5px solid #eef2f6; border-radius: 12px; }"
            )
        else:
            self.setStyleSheet(
                "QFrame { background: #252a33; border: 1px solid rgba(255,255,255,0.08); border-radius: 12px; }"
                "QFrame:hover { background: #2d3340; border: 1px solid rgba(255,255,255,0.28); }"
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
    """Morph IPTV 3-Pane Live TV Screen."""

    watch_channel = Signal(dict, list, int)  # channel_meta, playlist_items, index
    open_iptv_settings = Signal()

    def __init__(self):
        super().__init__()
        self._client: BridgeClient | None = None
        self._bridge_catalogs: list[dict] = []
        self._categories: list[dict] = []
        self._all_channels: list[dict] = []
        self._filtered_channels: list[dict] = []
        self._active_cat_id: str = "_all"
        self._selected_channel: dict | None = None
        self._view_mode: str = "list"  # "list" | "grid"
        self._sort_az: bool = False
        self._cat_btns: dict[str, _CategoryRowBtn] = {}
        self._ch_widgets: list[_ChannelItemWidget] = []
        self._load_tok: int = 0
        self._build_ui()

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(14)

        # ── Column 1: Categories Sidebar (250px) ─────────────────────────
        cat_panel = QFrame()
        cat_panel.setFixedWidth(256)
        cat_panel.setStyleSheet("background: transparent;")
        cp = QVBoxLayout(cat_panel)
        cp.setContentsMargins(0, 0, 0, 0)
        cp.setSpacing(8)

        # Smart top categories: Favorites / Recently Added / All Content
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

        root.addWidget(cat_panel)

        # ── Column 2: Channels Search + Sort/Grid/List + Rows ────────────
        mid_panel = QWidget()
        mp = QVBoxLayout(mid_panel)
        mp.setContentsMargins(0, 0, 0, 0)
        mp.setSpacing(10)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.ch_search = QLineEdit()
        self.ch_search.setObjectName("SearchInput")
        self.ch_search.setPlaceholderText(i18n.t("ltv_search_ch"))
        self.ch_search.textChanged.connect(lambda _: self._render_channels())
        ctrl_row.addWidget(self.ch_search, 1)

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

        root.addWidget(mid_panel, 3)

        # ── Column 3: Live Preview Box + Channel Info + Watch + EPG ──────
        preview_panel = QFrame()
        preview_panel.setFixedWidth(410)
        preview_panel.setStyleSheet("background: transparent;")
        pp = QVBoxLayout(preview_panel)
        pp.setContentsMargins(4, 2, 4, 4)
        pp.setSpacing(12)

        # 16:9 Matte Charcoal Preview Screen with centered white Play button
        self.preview_box = QFrame()
        self.preview_box.setFixedHeight(232)
        self.preview_box.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_box.setStyleSheet(
            "QFrame { background: #14171d; border: 1px solid rgba(255,255,255,0.12); border-radius: 16px; }"
            "QFrame:hover { border: 1.5px solid rgba(255,255,255,0.55); }"
        )
        pb_lay = QVBoxLayout(self.preview_box)
        pb_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_logo = QLabel()
        self.preview_logo.setFixedSize(96, 68)
        self.preview_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_logo.setStyleSheet("background: transparent; border: none;")
        pb_lay.addWidget(self.preview_logo, 0, Qt.AlignmentFlag.AlignCenter)

        self.btn_preview_play = QPushButton("▶")
        self.btn_preview_play.setFixedSize(56, 56)
        self.btn_preview_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview_play.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.92); border: none; border-radius: 28px;"
            "color: #14171d; font-size: 20px; font-weight: 900; padding-left: 3px; }"
            "QPushButton:hover { background: #ffffff; }"
        )
        self.btn_preview_play.clicked.connect(self._play_selected)
        pb_lay.addWidget(self.btn_preview_play, 0, Qt.AlignmentFlag.AlignCenter)
        pp.addWidget(self.preview_box)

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
        self.epg_box.setStyleSheet(
            "background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.09);"
            "border-radius: 12px; padding: 10px; color: #cbd5e1; font-size: 12px;"
        )
        self.epg_box.hide()
        pp.addWidget(self.epg_box)

        pp.addStretch(1)
        root.addWidget(preview_panel)

        self._style_view_btns()
        self._style_cat_btns()

    def _style_view_btns(self):
        for mode, btn in (("grid", self.btn_grid), ("list", self.btn_list)):
            act = (mode == self._view_mode)
            btn.setObjectName("TopNavPillActive" if act else "BackBtn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _style_cat_btns(self):
        for cid, btn in self._cat_btns.items():
            btn.set_selected(cid == self._active_cat_id)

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
        self.refresh_live_tv(force=force)

    def refresh_live_tv(self, force: bool = False):
        self._load_tok += 1
        tok = self._load_tok

        def fetch():
            cats: list[dict] = []
            channels: list[dict] = []

            # 1. Active IPTV Subscription channels (Xtream / M3U / Stalker)
            try:
                icats, ichs = iptv_manager.get_live_data(force=force)
                cats.extend(icats)
                channels.extend(ichs)
            except Exception:
                pass

            # 2. Custom Free / M3U / beIN Packs (fallback + alongside IPTV)
            live_custom_cats = [
                c for c in self._bridge_catalogs
                if not str(c.get("id", "")).startswith("iptv_sub_")
                and (
                    (c.get("type") or "").lower() in ("tv", "live", "channel")
                    or any(k in str(c.get("id", "")).lower() for k in ("bein", "m3u_", "direct_", "syrialive", "iptv", "tvgarden"))
                )
                and str(c.get("id", "")) != "moozatv_yallashoot"
            ]
            seen_ids = {str(ch.get("id")) for ch in channels}
            for c in live_custom_cats[:12]:
                cid = str(c.get("id", ""))
                cname = str(c.get("name") or cid)
                items = []
                try:
                    if custom_sources.get_catalog_items(c.get("type", "tv"), cid) is not None:
                        items = custom_sources.get_catalog_items(c.get("type", "tv"), cid) or []
                    elif self._client:
                        items = self._client.get_catalog(c.get("type", "tv"), cid, use_cache=not force) or []
                except Exception:
                    items = []
                if items:
                    cats.append({"category_id": f"src::{cid}", "category_name": cname})
                    for it in items:
                        iid = str(it.get("id") or "")
                        if iid in seen_ids:
                            continue
                        seen_ids.add(iid)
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
            elif self._active_cat_id == "_all" and cats and iptv_manager.get_active_subscription():
                self._active_cat_id = cats[0]["category_id"]
            self._style_cat_btns()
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

        if cid == "_fav":
            fav_ids = {str(f.get("id")) for f in favorites.get_all()}
            rows = [ch for ch in self._all_channels if str(ch.get("id")) in fav_ids]
        elif cid == "_recent":
            rows = sorted(self._all_channels, key=lambda x: int(x.get("added") or 0), reverse=True)[:120]
        elif cid == "_all":
            rows = list(self._all_channels)
        else:
            rows = [ch for ch in self._all_channels if str(ch.get("category_id") or "") == cid]

        if q:
            rows = [ch for ch in rows if q in str(ch.get("name") or "").lower()]
        if self._sort_az:
            rows = sorted(rows, key=lambda x: str(x.get("name") or "").lower())

        # Cap visible widgets cleanly for crisp FPS; search narrows full pool
        visible_rows = rows[:260]
        self._filtered_channels = visible_rows

        cols = 3 if self._view_mode == "grid" else 1
        for idx, ch in enumerate(visible_rows):
            w = _ChannelItemWidget(ch, grid_mode=(self._view_mode == "grid"))
            w.selected.connect(self._on_channel_selected)
            w.activated.connect(self._on_channel_activated)
            self._ch_widgets.append(w)
            self.ch_grid.addWidget(w, idx // cols, idx % cols)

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
        self._selected_channel = ch
        sel_id = ch.get("id")
        for w in self._ch_widgets:
            w.set_selected(w.ch.get("id") == sel_id)
        self.lbl_ch_cat.setText(ch.get("category_name") or ch.get("releaseInfo") or i18n.t("ltv_live_label"))
        self.lbl_ch_name.setText(ch.get("name") or "")
        self.epg_box.hide()
        self.preview_logo.clear()
        if ch.get("poster"):
            _load_logo(self, self.preview_logo, ch["poster"], 92, 64)
        self._sync_fav_btn()

    def _on_channel_activated(self, ch: dict):
        self._on_channel_selected(ch)
        self._play_selected()

    def _play_selected(self):
        if not self._selected_channel:
            return
        idx = next(
            (i for i, c in enumerate(self._filtered_channels) if c.get("id") == self._selected_channel.get("id")),
            0,
        )
        self.watch_channel.emit(self._selected_channel, self._filtered_channels, idx)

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
        self.btn_cat_fav.setText(i18n.t("ltv_favorites"))
        self.btn_cat_recent.setText(i18n.t("ltv_recent"))
        self.btn_cat_all.setText(f"{i18n.t('ltv_all_content')}  ({len(self._all_channels)})")
        self.btn_add_sub_hint.setText("+  " + i18n.t("iptv_add_tab"))
        self.ch_search.setPlaceholderText(i18n.t("ltv_search_ch"))
        self.btn_sort.setText("⇅ " + i18n.t("ltv_sort"))
        self.btn_grid.setText("⊞ " + i18n.t("ltv_grid"))
        self.btn_list.setText("☰ " + i18n.t("ltv_list"))
        self.btn_watch.setText(i18n.t("ltv_watch_btn"))
        self.btn_epg.setText(i18n.t("ltv_epg_btn"))
        self.lbl_ok_hint.setText(i18n.t("ltv_press_ok"))
        if not self._selected_channel:
            self.lbl_ch_cat.setText(i18n.t("ltv_live_label"))
            self.lbl_ch_name.setText(i18n.t("ltv_no_channel"))
