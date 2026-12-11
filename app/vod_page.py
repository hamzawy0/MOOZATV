"""
MOOZATV — Morph 2-Pane VOD Library Screen (Movies / Series).
Matches Screenshot 4 layout:
  - Resizable Left Categories Sidebar (Source Switcher • Favorites • Recently Added • Continue Watching • All • Native Categories)
  - Right High-Density Poster Grid with Search, Sort, Top Rated, My List, and 60fps Chunk Rendering.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QObject, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame, QGridLayout, QSplitter, QMenu,
)

from app.cache import media_cache
from app.client import BridgeClient, run_async
from app.custom_sources import custom_sources
from app.favorites import favorites
from app.history import watch_history
from app.i18n import i18n
from app.iptv import iptv_manager
from app.preferences import preferences
from app.widgets import (
    PosterCard, AutoFitSplitter, fit_sidebar_width, make_clear_search_btn,
    ActiveProviderCard, extract_catalog_genres, clean_genre_label, extract_meta_rating,
    lookup_public_rating,
)


class _VODRatingSig(QObject):
    rated = Signal(object, str)


class _VODCatBtn(QPushButton):
    """Category row button inside the Movies/Series left panel."""

    def __init__(self, cat_id: str, title: str, count_hint: str = ""):
        super().__init__()
        self.cat_id = cat_id
        self.raw_title = title
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(40)
        self.setText(f"{title}  ({count_hint})" if count_hint else title)
        self.set_selected(False)

    def set_selected(self, active: bool):
        fpx = 11 if preferences.get("iptv_font_size") == "compact" else (15 if preferences.get("iptv_font_size") == "large" else 13)
        if active:
            self.setStyleSheet(
                f"QPushButton {{ background: #eef2f6; border: 1.5px solid #ffffff; border-radius: 13px;"
                f"padding: 8px 14px; color: #14171d; font-size: {fpx}px; font-weight: 800; text-align: left; }}"
            )
        else:
            self.setStyleSheet(
                f"QPushButton {{ background: #252a33; border: 1px solid rgba(255,255,255,0.08); border-radius: 13px;"
                f"padding: 8px 14px; color: #e2e8f0; font-size: {fpx}px; font-weight: 700; text-align: left; }}"
                "QPushButton:hover { background: #2f3542; border: 1px solid rgba(255,255,255,0.28); color: #ffffff; }"
            )


class VODBrowsePage(QWidget):
    """Dedicated Morph 2-Pane Split View for Movies ('movie') or Series ('series')."""

    item_clicked = Signal(dict)
    item_clicked_with_context = Signal(dict, list, int)
    favorite_toggled = Signal(dict, bool)
    open_iptv_settings = Signal()

    def __init__(self, kind: str = "movie"):
        super().__init__()
        self.kind = kind  # "movie" | "series"
        self._pref_key = "active_movies_source" if kind == "movie" else "active_series_source"
        self._client: BridgeClient | None = None
        self._catalogs: list[dict] = []
        self._categories: list[dict] = []
        self._all_items: list[dict] = []
        self._filtered_items: list[dict] = []
        self._render_limit: int = 120
        self._active_cat_id: str = "_all"
        self._active_source_key: str = str(preferences.get(self._pref_key, "all") or "all")
        self._sort_az: bool = False
        self._top_rated: bool = False
        self._my_list_only: bool = False
        self._fav_providers_only: bool = False
        self._cat_btns: dict[str, _VODCatBtn] = {}
        self._fixed_ids = ("_fav", "_recent", "_cw", "_all")
        self._load_tok: int = 0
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
        self.splitter.handle_double_clicked.connect(lambda _: self.apply_column_sizing(force_auto=True))

        # ── Left Resizable Category Sidebar ──────────────────────────────
        self.cat_panel = QFrame()
        self.cat_panel.setMinimumWidth(205)
        self.cat_panel.setMaximumWidth(460)
        cp = QVBoxLayout(self.cat_panel)
        cp.setContentsMargins(2, 0, 4, 0)
        cp.setSpacing(7)

        self.active_provider_card = ActiveProviderCard()
        self.active_provider_card.switch_clicked.connect(self._open_source_menu)
        self.active_provider_card.star_clicked.connect(self._toggle_current_provider_star)
        self.btn_source_switch = self.active_provider_card.btn_source_switch
        self.btn_star_source = self.active_provider_card.btn_star
        cp.addWidget(self.active_provider_card)

        self.btn_cat_fav = _VODCatBtn("_fav", i18n.t("ltv_favorites"))
        self.btn_cat_recent = _VODCatBtn("_recent", i18n.t("ltv_recent"))
        self.btn_cat_cw = _VODCatBtn("_cw", i18n.t("vod_cw"))
        self.btn_cat_all = _VODCatBtn("_all", i18n.t("ltv_all_content"))
        for b in (self.btn_cat_fav, self.btn_cat_recent, self.btn_cat_cw, self.btn_cat_all):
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
        self.cat_lay = QVBoxLayout(cat_wrap)
        self.cat_lay.setContentsMargins(0, 0, 2, 6)
        self.cat_lay.setSpacing(6)
        self.cat_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.cat_scroll.setWidget(cat_wrap)
        cp.addWidget(self.cat_scroll, 1)

        self.splitter.addWidget(self.cat_panel)

        # ── Right Poster Grid Workspace ──────────────────────────────────
        right_panel = QWidget()
        rp = QVBoxLayout(right_panel)
        rp.setContentsMargins(10, 0, 2, 0)
        rp.setSpacing(10)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("ltv_search_ch"))
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(lambda: self._render_grid(reset_limit=True))
        self.search_input.textChanged.connect(lambda _: self._search_timer.start())
        ctrl.addWidget(self.search_input, 1)

        self.btn_search_clear = make_clear_search_btn(self.search_input, lambda: self._render_grid(reset_limit=True))
        ctrl.addWidget(self.btn_search_clear)

        self.btn_sort = QPushButton("⇅ " + i18n.t("ltv_sort"))
        self.btn_sort.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sort.clicked.connect(self._toggle_sort)
        ctrl.addWidget(self.btn_sort)

        self.btn_top_rated = QPushButton("★ " + i18n.t("vod_top_rated"))
        self.btn_top_rated.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_top_rated.clicked.connect(self._toggle_top_rated)
        ctrl.addWidget(self.btn_top_rated)

        self.btn_my_list = QPushButton(i18n.t("vod_my_list"))
        self.btn_my_list.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_my_list.clicked.connect(self._toggle_my_list)
        ctrl.addWidget(self.btn_my_list)

        rp.addLayout(ctrl)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)

        grid_host = QWidget()
        gh_lay = QVBoxLayout(grid_host)
        gh_lay.setContentsMargins(0, 2, 2, 16)
        gh_lay.setSpacing(14)

        self.grid_w = QWidget()
        self.grid = QGridLayout(self.grid_w)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        gh_lay.addWidget(self.grid_w)

        self.btn_more = QPushButton(i18n.t("load_more"))
        self.btn_more.setObjectName("ConnectBtn")
        self.btn_more.setFixedWidth(220)
        self.btn_more.clicked.connect(self._load_more)
        self.btn_more.hide()
        gh_lay.addWidget(self.btn_more, 0, Qt.AlignmentFlag.AlignCenter)

        self.scroll.setWidget(grid_host)
        rp.addWidget(self.scroll, 1)

        self.splitter.addWidget(right_panel)
        self.splitter.setSizes([270, 1110])
        outer.addWidget(self.splitter, 1)

        self._style_toolbar()
        self._style_cat_btns()
        self._sync_source_btn_label()

    # ── Provider / Subscription Isolation + All Combined Switcher ────────
    def _available_sources(self) -> list[tuple[str, str, dict | None]]:
        out: list[tuple[str, str, dict | None]] = [
            ("all", f"🌐 {i18n.t('vod_all_providers')}", None)
        ]
        for s in iptv_manager.list_subscriptions():
            if s.get("kind") == "xtream":
                out.append((f"iptv:{s['id']}", f"📡 {s['name']}", s))

        # Website / Bridge providers that expose Movies or Series
        for c in self._catalogs:
            cid = str(c.get("id") or "")
            ctype = str(c.get("type") or "").lower()
            if cid.startswith("iptv_sub_") or cid == "moozatv_yallashoot":
                continue
            blob = f"{cid} {c.get('name', '')}".lower()
            if any(k in blob for k in ("bein", "m3u_", "direct_", "syrialive", "yalla", "tvgarden")):
                continue
            if ctype == self.kind or ctype == "other":
                out.append((f"cat:{ctype}::{cid}", f"🎬 {c.get('name') or cid}", c))
        return out

    def _resolve_source_key(self) -> str:
        avail = {k for k, _, _ in self._available_sources()}
        if self._active_source_key in avail:
            return self._active_source_key
        return "all"

    def _sync_source_btn_label(self):
        key = self._resolve_source_key()
        lbl_map = dict((k, l) for k, l, _ in self._available_sources())
        raw = lbl_map.get(key, i18n.t("vod_all_providers")).lstrip("🌐📡🎬★☆ ").strip()
        can_star = bool(key and key != "all")
        is_star = can_star and preferences.is_favorite_provider(key)
        self.active_provider_card.set_provider_state(raw, is_starred=is_star, show_star=can_star)

    def _toggle_current_provider_star(self):
        key = self._resolve_source_key()
        if key and key != "all":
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
        cur = self._resolve_source_key()
        fav_keys = set(preferences.get_favorite_providers())

        act_fav_only = menu.addAction(("✓  " if self._fav_providers_only else "    ") + i18n.t("fav_providers_only"))
        act_fav_only.triggered.connect(self._toggle_fav_providers_filter)
        if cur and cur != "all":
            act_star = menu.addAction(f"{'★' if cur in fav_keys else '☆'}  {i18n.t('star_provider')}")
            act_star.triggered.connect(self._toggle_current_provider_star)
        menu.addSeparator()

        all_src = self._available_sources()
        display_src = [s for s in all_src if s[0] == "all" or s[0] in fav_keys] if self._fav_providers_only else all_src
        if self._fav_providers_only and len(display_src) <= 1:
            act_empty = menu.addAction(i18n.t("fav_providers_empty"))
            act_empty.setEnabled(False)
        for key, lbl, _ in display_src:
            mark = "✓  " if key == cur else "    "
            star = "★ " if key in fav_keys else ""
            act = menu.addAction(f"{mark}{star}{lbl}")
            act.triggered.connect(lambda _, k=key: self.select_source(k))
        menu.addSeparator()
        act_add = menu.addAction("+  " + i18n.t("iptv_add_tab"))
        act_add.triggered.connect(self.open_iptv_settings.emit)
        menu.exec(self.btn_source_switch.mapToGlobal(self.btn_source_switch.rect().bottomLeft()))

    def select_source(self, key: str):
        self._active_source_key = key
        preferences.set(self._pref_key, key)
        self._active_cat_id = "_all"
        self._sync_source_btn_label()
        self.refresh_data(force=False)

    # ── Styling & Resizing ───────────────────────────────────────────────
    def _style_toolbar(self):
        self.btn_sort.setObjectName("TopNavPillActive" if self._sort_az else "BackBtn")
        self.btn_top_rated.setObjectName("TopNavPillActive" if self._top_rated else "BackBtn")
        self.btn_my_list.setObjectName("TopNavPillActive" if self._my_list_only else "BackBtn")
        for b in (self.btn_sort, self.btn_top_rated, self.btn_my_list):
            b.style().unpolish(b)
            b.style().polish(b)

    def _style_cat_btns(self):
        for cid, b in self._cat_btns.items():
            b.set_selected(cid == self._active_cat_id)

    def apply_column_sizing(self, force_auto: bool = False):
        mode = "auto" if force_auto else str(preferences.get("sidebar_width_mode", "auto"))
        if mode == "auto":
            candidates = [self.btn_source_switch.text()] + [b.text() for b in self._cat_btns.values()]
            target_w = fit_sidebar_width(candidates, self.font(), min_w=215, max_w=430, pad=56, default_w=265)
        elif mode.isdigit():
            target_w = max(200, min(460, int(mode)))
        else:
            target_w = 270
        cur = self.splitter.sizes()
        tot = sum(cur) or 1380
        self.splitter.setSizes([target_w, max(450, tot - target_w)])

    def _toggle_sort(self):
        self._sort_az = not self._sort_az
        self._style_toolbar()
        self._render_grid(reset_limit=True)

    def _toggle_top_rated(self):
        self._top_rated = not self._top_rated
        self._style_toolbar()
        self._render_grid(reset_limit=True)

    def _toggle_my_list(self):
        self._my_list_only = not self._my_list_only
        self._style_toolbar()
        self._render_grid(reset_limit=True)

    # ── Data Fetching ────────────────────────────────────────────────────
    def set_data(self, client: BridgeClient | None, catalogs: list[dict], force: bool = False):
        self._client = client
        self._catalogs = list(catalogs or [])
        self._sync_source_btn_label()
        self.refresh_data(force=force)

    def refresh_data(self, force: bool = False):
        self._load_tok += 1
        tok = self._load_tok
        src_key = self._resolve_source_key()
        self._sync_source_btn_label()

        def fetch():
            cats: list[dict] = []
            items: list[dict] = []

            if src_key.startswith("iptv:"):
                sid = src_key.split(":", 1)[1]
                icats, iitems = iptv_manager.get_vod_categories_and_items(sid, self.kind, force=force)
                return icats, iitems

            if src_key.startswith("cat:"):
                rest = src_key[4:]
                ctype, cid = rest.split("::", 1) if "::" in rest else (self.kind, rest)
                cat_obj = next((c for c in self._catalogs if c.get("id") == cid and c.get("type") == ctype), None)
                genres = extract_catalog_genres(cat_obj)
                cats = [{"category_id": f"g::{g}", "category_name": clean_genre_label(g)} for g in genres]
                if self._client:
                    try:
                        raw = self._client.get_catalog(ctype, cid, use_cache=not force) or []
                        for it in raw:
                            copy_it = dict(it)
                            copy_it["category_id"] = "_all"
                            items.append(copy_it)
                    except Exception:
                        pass
                return cats, items

            # "all": Combine across all IPTV subscriptions (cached or fast) + Bridge sites
            seen_ids: set[str] = set()
            for sub in iptv_manager.list_subscriptions():
                if sub.get("kind") != "xtream":
                    continue
                try:
                    scats, sitems = iptv_manager.get_vod_categories_and_items(sub["id"], self.kind, force=force)
                    for sc in scats:
                        cats.append({
                            "category_id": f"sub::{sub['id']}::{sc['category_id']}",
                            "category_name": f"{sc['category_name']} • {sub['name']}",
                        })
                    for it in sitems:
                        iid = str(it.get("id") or "")
                        if iid not in seen_ids:
                            seen_ids.add(iid)
                            copy_it = dict(it)
                            copy_it["category_id"] = f"sub::{sub['id']}::{it.get('category_id', '')}"
                            items.append(copy_it)
                except Exception:
                    continue

            if self._client:
                for c in self._catalogs:
                    cid = str(c.get("id") or "")
                    ctype = str(c.get("type") or "").lower()
                    if cid.startswith("iptv_sub_") or cid == "moozatv_yallashoot":
                        continue
                    if ctype != self.kind:
                        continue
                    cat_key = f"bridge::{cid}"
                    cats.append({"category_id": cat_key, "category_name": str(c.get("name") or cid)})
                    try:
                        raw = self._client.get_catalog(ctype, cid, use_cache=not force) or []
                        for it in raw:
                            iid = str(it.get("id") or "")
                            if iid not in seen_ids:
                                seen_ids.add(iid)
                                copy_it = dict(it)
                                copy_it["category_id"] = cat_key
                                items.append(copy_it)
                    except Exception:
                        continue
            return cats, items

        def on_ok(res):
            if tok != self._load_tok:
                return
            cats, items = res
            self._categories = cats
            self._all_items = items
            self._rebuild_cat_list()
            if self._active_cat_id not in self._cat_btns:
                self._active_cat_id = cats[0]["category_id"] if (cats and src_key.startswith("iptv:")) else "_all"
            self._style_cat_btns()
            if str(preferences.get("sidebar_width_mode", "auto")) == "auto":
                self.apply_column_sizing()
            self._render_grid(reset_limit=True)

        self._sig = run_async(fetch, on_ok, lambda _: None)

    def _rebuild_cat_list(self):
        for cid in list(self._cat_btns.keys()):
            if cid not in self._fixed_ids:
                b = self._cat_btns.pop(cid)
                self.cat_lay.removeWidget(b)
                b.deleteLater()

        counts: dict[str, int] = {}
        for it in self._all_items:
            cid = str(it.get("category_id") or "")
            counts[cid] = counts.get(cid, 0) + 1

        self.btn_cat_all.setText(f"{i18n.t('ltv_all_content')}  ({len(self._all_items)})")
        for c in self._categories:
            cid = str(c.get("category_id") or "")
            cname = str(c.get("category_name") or cid)
            cnt = counts.get(cid, 0)
            b = _VODCatBtn(cid, cname, str(cnt) if cnt else "")
            b.clicked.connect(lambda _, k=cid: self._select_category(k))
            self._cat_btns[cid] = b
            self.cat_lay.addWidget(b)

    def _select_category(self, cid: str):
        self._active_cat_id = cid
        self._style_cat_btns()
        self.scroll.verticalScrollBar().setValue(0)
        # If selecting a website genre inside a single Bridge source, fetch dynamically
        src_key = self._resolve_source_key()
        if src_key.startswith("cat:") and cid.startswith("g::") and self._client:
            genre = cid[3:]
            rest = src_key[4:]
            ctype, cat_id = rest.split("::", 1) if "::" in rest else (self.kind, rest)
            tok = self._load_tok

            def fetch_g():
                return self._client.get_catalog(ctype, cat_id, genre=genre, use_cache=True) or []

            def on_g(metas):
                if tok != self._load_tok:
                    return
                self._filtered_items = list(metas)
                self._render_cards_list(self._filtered_items)

            self._sig_g = run_async(fetch_g, on_g, lambda _: None)
            return

        self._render_grid(reset_limit=True)

    def _render_grid(self, reset_limit: bool = True):
        if reset_limit:
            self._render_limit = 48
        cid = self._active_cat_id
        q = self.search_input.text().strip().lower()
        src_key = self._resolve_source_key()
        fav_ids = {str(f.get("id")) for f in favorites.get_all()}

        if cid == "_fav":
            rows = [it for it in self._all_items if str(it.get("id")) in fav_ids]
        elif cid == "_cw":
            sub_prefix = f"iptv:{src_key.split(':',1)[1]}:" if src_key.startswith("iptv:") else ""
            recent = watch_history.get_recent(60)
            rows = []
            for r in recent:
                if (r.get("type") or "movie") != self.kind:
                    continue
                rid = str(r.get("parent_id") or r.get("id") or "")
                if sub_prefix and not rid.startswith(sub_prefix):
                    continue
                rows.append({
                    "id": rid,
                    "type": self.kind,
                    "name": r.get("title", ""),
                    "poster": r.get("poster", ""),
                })
        elif cid == "_recent":
            rows = sorted(self._all_items, key=lambda x: int(x.get("added") or 0), reverse=True)[:180]
        elif cid == "_all":
            rows = list(self._all_items)
        else:
            rows = [it for it in self._all_items if str(it.get("category_id") or "") == cid]

        if self._my_list_only:
            rows = [it for it in rows if str(it.get("id")) in fav_ids]
        if q:
            rows = [it for it in rows if q in str(it.get("name") or "").lower()]

        def _rate_val(m: dict) -> float:
            try:
                return float(extract_meta_rating(m) or 0.0)
            except ValueError:
                return 0.0

        sort_pref = str(preferences.get("title_sort", "default"))
        if self._top_rated:
            rows.sort(key=_rate_val, reverse=True)
        elif self._sort_az or sort_pref == "az":
            rows.sort(key=lambda x: str(x.get("name") or "").lower())
        elif sort_pref == "za":
            rows.sort(key=lambda x: str(x.get("name") or "").lower(), reverse=True)

        self._filtered_items = rows
        self._render_cards_list(rows)

    def _render_cards_list(self, rows: list[dict]):
        self.grid_w.setUpdatesEnabled(False)
        try:
            while self.grid.count():
                ch = self.grid.takeAt(0)
                if ch.widget():
                    ch.widget().deleteLater()

            PosterCard.apply_size_mode(str(preferences.get("poster_size", "comfortable")))
            avail = self.scroll.viewport().width() or 1000
            cols = max(2, avail // (PosterCard.CARD_W + 14))
            visible = rows[:self._render_limit]

            need_rating: list[tuple[PosterCard, dict]] = []
            for idx, m in enumerate(visible):
                card = PosterCard(m)
                card.clicked.connect(
                    lambda d, lst=visible, i=idx: (
                        self.item_clicked_with_context.emit(d, lst, i),
                        self.item_clicked.emit(d),
                    )
                )
                card.favorite_toggled.connect(self.favorite_toggled.emit)
                self.grid.addWidget(card, idx // cols, idx % cols)
                if not extract_meta_rating(m) and idx < 24:
                    need_rating.append((card, m))

            self.btn_more.setVisible(len(rows) > self._render_limit)
            if need_rating:
                self._enrich_visible_ratings(need_rating[:14])
        finally:
            self.grid_w.setUpdatesEnabled(True)

    def _enrich_visible_ratings(self, pairs: list[tuple[PosterCard, dict]]):
        sig = _VODRatingSig(self)
        tok = self._load_tok

        def _apply(card, r_str: str):
            try:
                if card and not card.isHidden():
                    card.set_rating(r_str)
            except RuntimeError:
                pass

        sig.rated.connect(_apply)
        if not hasattr(self, "_r_sigs"):
            self._r_sigs = []
        self._r_sigs.append(sig)

        def worker():
            for card, m in pairs:
                if tok != self._load_tok:
                    return
                try:
                    r = lookup_public_rating(str(m.get("name") or ""), self.kind)
                    if r:
                        m["imdbRating"] = r
                        sig.rated.emit(card, r)
                except Exception:
                    continue

        media_cache.poster_pool.submit(worker)

    def _load_more(self):
        self._render_limit += 48
        self._render_cards_list(self._filtered_items)

    def _on_scroll(self, val: int):
        vbar = self.scroll.verticalScrollBar()
        if vbar.maximum() > 0 and val >= vbar.maximum() - 260 and len(self._filtered_items) > self._render_limit:
            self._load_more()

    def clear_search(self):
        if self.search_input.text():
            self.search_input.clear()

    def hideEvent(self, ev):
        self.clear_search()
        super().hideEvent(ev)

    def refresh_display_layout(self):
        self._style_cat_btns()
        self.apply_column_sizing()
        self._render_grid(reset_limit=False)

    def retranslate(self):
        self.active_provider_card.retranslate()
        self._sync_source_btn_label()
        self.btn_cat_fav.setText(i18n.t("ltv_favorites"))
        self.btn_cat_recent.setText(i18n.t("ltv_recent"))
        self.btn_cat_cw.setText(i18n.t("vod_cw"))
        self.btn_cat_all.setText(f"{i18n.t('ltv_all_content')}  ({len(self._all_items)})")
        self.search_input.setPlaceholderText(i18n.t("ltv_search_ch"))
        self.btn_search_clear.setToolTip(i18n.t("clear_search"))
        self.btn_star_source.setToolTip(i18n.t("star_provider"))
        self.btn_sort.setText("⇅ " + i18n.t("ltv_sort"))
        self.btn_top_rated.setText("★ " + i18n.t("vod_top_rated"))
        self.btn_my_list.setText(i18n.t("vod_my_list"))
        self.btn_more.setText(i18n.t("load_more"))
