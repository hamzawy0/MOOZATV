"""
MOOZATV — Morph-Styled Today's Matches Scoreboard Page (Yalla Shoot Ad-Free).
Matches the clean Morph Graphite scoreboard rows, dual stat counters, filter pills,
favorite-team filter chips, and 1-click ad-free live broadcaster launch.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize, QObject
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame,
)

from app.apps_drawer_page import render_yalla_crest_pixmap
from app.cache import media_cache
from app.client import run_async
from app.custom_sources import custom_sources
from app.i18n import i18n
from app.icons import svg_icon
from app.widgets import _round_pixmap


class _CrestSignal(QObject):
    loaded = Signal(bytes)


def _load_team_crest(owner: QWidget, lbl: QLabel, url: str, sz: int = 44):
    if not url:
        return

    def apply_img(data: bytes):
        img = QImage()
        if img.loadFromData(data) and img.width() >= 8:
            lbl.setText("")
            lbl.setPixmap(_round_pixmap(QPixmap.fromImage(img), sz, sz, sz // 2))

    cached = media_cache.get_poster_cached(url)
    if cached is not None:
        apply_img(cached)
        return

    sig = _CrestSignal(owner)
    sig.loaded.connect(apply_img)
    if not hasattr(owner, "_crest_sigs"):
        owner._crest_sigs = []
    owner._crest_sigs.append(sig)

    def task():
        try:
            d = media_cache.fetch_poster(url)
            if d:
                sig.loaded.emit(d)
        except Exception:
            pass

    media_cache.poster_pool.submit(task)


class MatchScoreCard(QFrame):
    """Sleek Morph horizontal scoreboard row for a single match."""

    watch_clicked = Signal(dict)

    def __init__(self, match_meta: dict):
        super().__init__()
        self.meta = match_meta
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("MatchCard")
        self.setMinimumHeight(82)
        is_live = bool(match_meta.get("_is_live"))

        if is_live:
            self.setStyleSheet(
                "QFrame#MatchCard {"
                "  background: #252b34; border: 1.5px solid rgba(16, 185, 129, 0.72); border-radius: 16px;"
                "}"
                "QFrame#MatchCard:hover { border: 1.5px solid #6ee7b7; background: #2c333e; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#MatchCard {"
                "  background: #252a33; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 16px;"
                "}"
                "QFrame#MatchCard:hover { border: 1.5px solid rgba(255, 255, 255, 0.55); background: #2d3340; }"
            )

        board = QHBoxLayout(self)
        board.setContentsMargins(20, 12, 20, 12)
        board.setSpacing(14)

        t1 = match_meta.get("_team1") or match_meta.get("name", "")
        t2 = match_meta.get("_team2") or ""
        logo1 = match_meta.get("_logo1") or match_meta.get("poster", "")
        logo2 = match_meta.get("_logo2") or ""

        # Team 1 cluster
        c1_lay = QHBoxLayout()
        c1_lay.setSpacing(12)
        crest1 = QLabel("⚽")
        crest1.setFixedSize(46, 46)
        crest1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        crest1.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 23px; font-size: 18px; border: none;")
        _load_team_crest(self, crest1, logo1, 44)
        lbl_t1 = QLabel(t1)
        lbl_t1.setStyleSheet("font-size: 15.5px; font-weight: 800; color: #f8fafc; background: transparent; border: none;")
        lbl_t1.setWordWrap(True)
        c1_lay.addWidget(crest1)
        c1_lay.addWidget(lbl_t1, 1)
        board.addLayout(c1_lay, 3)

        # Center Time / Score + League + Channel
        vsep1 = QFrame()
        vsep1.setFixedSize(1, 44)
        vsep1.setStyleSheet("background: rgba(255,255,255,0.08); border: none;")
        board.addWidget(vsep1)

        mid_col = QVBoxLayout()
        mid_col.setSpacing(3)
        mid_col.setAlignment(Qt.AlignmentFlag.AlignCenter)

        score_txt = match_meta.get("_score") or match_meta.get("_time") or "VS"
        score_lbl = QLabel(score_txt)
        score_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        score_lbl.setMinimumWidth(92)
        score_lbl.setStyleSheet(
            ("background: rgba(16,185,129,0.22); border: 1px solid #34d399; color: #ffffff;"
             if is_live else "background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.12); color: #ffffff;")
            + " border-radius: 12px; padding: 3px 14px; font-size: 14.5px; font-weight: 900;"
        )
        mid_col.addWidget(score_lbl, 0, Qt.AlignmentFlag.AlignCenter)

        league_parts = [p for p in (match_meta.get("_league"), match_meta.get("_channel")) if p]
        if is_live and match_meta.get("_stat"):
            league_parts.insert(0, "🔴 " + match_meta["_stat"])
        sub_txt = "  •  ".join(league_parts) or match_meta.get("releaseInfo", "")
        if sub_txt:
            sub_lbl = QLabel(sub_txt)
            sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sub_lbl.setStyleSheet("color: #9aa3b2; font-size: 11px; font-weight: 600; background: transparent; border: none;")
            mid_col.addWidget(sub_lbl, 0, Qt.AlignmentFlag.AlignCenter)
        board.addLayout(mid_col, 2)

        vsep2 = QFrame()
        vsep2.setFixedSize(1, 44)
        vsep2.setStyleSheet("background: rgba(255,255,255,0.08); border: none;")
        board.addWidget(vsep2)

        # Team 2 cluster + Watch icon CTA
        c2_lay = QHBoxLayout()
        c2_lay.setSpacing(12)
        lbl_t2 = QLabel(t2)
        lbl_t2.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lbl_t2.setStyleSheet("font-size: 15.5px; font-weight: 800; color: #f8fafc; background: transparent; border: none;")
        lbl_t2.setWordWrap(True)
        crest2 = QLabel("⚽")
        crest2.setFixedSize(46, 46)
        crest2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        crest2.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 23px; font-size: 18px; border: none;")
        _load_team_crest(self, crest2, logo2, 44)
        c2_lay.addWidget(lbl_t2, 1)
        c2_lay.addWidget(crest2)

        btn_watch = QPushButton("▶")
        btn_watch.setFixedSize(34, 34)
        btn_watch.setToolTip(i18n.t("watch_match"))
        btn_watch.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_watch.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.16);"
            "border-radius: 17px; color: #ffffff; font-size: 13px; font-weight: 900; padding-left: 2px; }"
            "QPushButton:hover { background: #eef2f6; color: #14171d; }"
        )
        btn_watch.clicked.connect(lambda: self.watch_clicked.emit(self.meta))
        c2_lay.addWidget(btn_watch)
        board.addLayout(c2_lay, 3)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.watch_clicked.emit(self.meta)
        super().mousePressEvent(event)


class MatchesPage(QWidget):
    """Morph Graphite Sports Scoreboard hub."""

    watch_match = Signal(dict)

    _TEAM_CHIPS = [
        ("all", "★"),
        ("الأهلي", "الأهلي"),
        ("الزمالك", "الزمالك"),
        ("ريال مدريد", "Real Madrid"),
        ("برشلونة", "Barcelona"),
        ("ليفربول", "Liverpool"),
        ("أرسنال", "Arsenal"),
    ]

    def __init__(self):
        super().__init__()
        self._matches: list[dict] = []
        self._filter: str = "all"
        self._team_chip: str = "all"
        self._loading: bool = False
        self._team_btns: dict[str, QPushButton] = {}
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 14, 24, 14)
        root.setSpacing(12)

        # ── Top Action Row + Dual Morph Stat Boxes ──────────────────────
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        crest_lbl = QLabel()
        crest_lbl.setPixmap(render_yalla_crest_pixmap(42, 12))
        crest_lbl.setStyleSheet("background: transparent;")
        top_row.addWidget(crest_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.title_lbl = QLabel(i18n.t("matches_title"))
        self.title_lbl.setStyleSheet("font-size: 20px; font-weight: 800; color: #ffffff; background: transparent;")
        title_col.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(i18n.t("matches_sub"))
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #9aa3b2; background: transparent;")
        title_col.addWidget(self.sub_lbl)
        top_row.addLayout(title_col, 1)

        # Dual dark stat capsules matching Screenshot 1
        self.box_upcoming = self._make_stat_box("0", i18n.t("m_upcoming_box"))
        self.box_live = self._make_stat_box("0", i18n.t("m_results_box"))
        top_row.addWidget(self.box_upcoming[0])
        top_row.addWidget(self.box_live[0])

        self.btn_refresh = QPushButton("  " + i18n.t("m_refresh_sched"))
        self.btn_refresh.setObjectName("BackBtn")
        self.btn_refresh.setIcon(svg_icon("refresh", "#eef2f6", 15))
        self.btn_refresh.setIconSize(QSize(15, 15))
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(lambda: self.refresh_matches(force=True))
        top_row.addWidget(self.btn_refresh)
        root.addLayout(top_row)

        # ── Filter Pills + Search Row ────────────────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(8)

        self._pills: dict[str, QPushButton] = {}
        for key, tkey in [
            ("all", "matches_all"),
            ("live", "matches_live"),
            ("upcoming", "matches_upcoming"),
        ]:
            b = QPushButton(i18n.t(tkey))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self._set_filter(k))
            self._pills[key] = b
            bar.addWidget(b)

        bar.addSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.search_input.setMaximumWidth(320)
        self.search_input.textChanged.connect(lambda _: self._render_cards())
        bar.addWidget(self.search_input)

        bar.addStretch()
        self.count_lbl = QLabel(i18n.t("m_local_times_hint"))
        self.count_lbl.setStyleSheet("color: #9aa3b2; font-size: 11.5px; font-weight: 600; background: transparent;")
        bar.addWidget(self.count_lbl)
        root.addLayout(bar)

        # ── Quick Favorite Teams Chip Strip ─────────────────────────────
        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        for key, label in self._TEAM_CHIPS:
            btn = QPushButton(i18n.t("filter_all") if key == "all" else label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self._set_team_chip(k))
            self._team_btns[key] = btn
            chips_row.addWidget(btn)
        chips_row.addStretch()
        root.addLayout(chips_row)

        self._style_pills()

        # ── Scrollable Match Rows ────────────────────────────────────────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.host = QWidget()
        self.cards_lay = QVBoxLayout(self.host)
        self.cards_lay.setContentsMargins(0, 2, 0, 16)
        self.cards_lay.setSpacing(10)
        self.cards_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)

    @staticmethod
    def _make_stat_box(val: str, label: str) -> tuple[QFrame, QLabel, QLabel]:
        f = QFrame()
        f.setStyleSheet(
            "QFrame { background: #252a33; border: 1px solid rgba(255,255,255,0.10); border-radius: 14px; }"
        )
        lay = QHBoxLayout(f)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(8)
        v_lbl = QLabel(val)
        v_lbl.setStyleSheet("font-size: 18px; font-weight: 900; color: #ffffff; background: transparent; border: none;")
        t_lbl = QLabel(label)
        t_lbl.setStyleSheet("font-size: 11.5px; font-weight: 700; color: #9aa3b2; background: transparent; border: none;")
        lay.addWidget(v_lbl)
        lay.addWidget(t_lbl)
        return f, v_lbl, t_lbl

    def _style_pills(self):
        for k, b in self._pills.items():
            b.setObjectName("TopNavPillActive" if k == self._filter else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)
        for k, b in self._team_btns.items():
            b.setObjectName("TopNavPillActive" if k == self._team_chip else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)

    def _set_filter(self, key: str):
        self._filter = key
        self._style_pills()
        self._render_cards()

    def _set_team_chip(self, key: str):
        self._team_chip = key
        self._style_pills()
        self._render_cards()

    def ensure_loaded(self):
        if not self._matches and not self._loading:
            self.refresh_matches(force=True)

    def refresh_matches(self, force: bool = True):
        if self._loading:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("  " + i18n.t("refreshing"))

        def on_ok(items: list[dict]):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("  " + i18n.t("m_refresh_sched"))
            self._matches = items or []
            self._render_cards()

        def on_err(_):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("  " + i18n.t("m_refresh_sched"))
            self._render_cards()

        self._sig = run_async(custom_sources.get_yalla_matches, on_ok, on_err)

    def _render_cards(self):
        while self.cards_lay.count():
            ch = self.cards_lay.takeAt(0)
            w = ch.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        live_cnt = sum(1 for m in self._matches if m.get("_is_live"))
        up_cnt = len(self._matches) - live_cnt
        self.box_upcoming[1].setText(str(up_cnt))
        self.box_live[1].setText(str(len(self._matches)))

        q = self.search_input.text().strip().lower()
        tc = self._team_chip.lower()
        filtered: list[dict] = []
        for m in self._matches:
            if self._filter == "live" and not m.get("_is_live"):
                continue
            if self._filter == "upcoming" and m.get("_is_live"):
                continue
            blob = f"{m.get('name', '')} {m.get('_team1', '')} {m.get('_team2', '')} {m.get('description', '')}".lower()
            if tc != "all" and tc not in blob:
                # also allow common English aliases for Arabic chips
                alias = {
                    "الأهلي": ("ahly", "الأهلي"),
                    "الزمالك": ("zamalek", "الزمالك"),
                    "ريال مدريد": ("real madrid", "ريال"),
                    "برشلونة": ("barcelona", "برشلونة"),
                    "ليفربول": ("liverpool", "ليفربول"),
                    "أرسنال": ("arsenal", "أرسنال", "ارسنال"),
                }.get(self._team_chip, (tc,))
                if not any(a in blob for a in alias):
                    continue
            if q and q not in blob:
                continue
            filtered.append(m)

        if not filtered:
            lbl = QLabel(i18n.t("loading") if self._loading else i18n.t("matches_empty"))
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("color: #9aa3b2; font-size: 14px; padding: 60px;")
            self.cards_lay.addWidget(lbl)
            return

        for m in filtered:
            card = MatchScoreCard(m)
            card.watch_clicked.connect(self.watch_match.emit)
            self.cards_lay.addWidget(card)

    def retranslate(self):
        self.title_lbl.setText(i18n.t("matches_title"))
        self.sub_lbl.setText(i18n.t("matches_sub"))
        self.box_upcoming[2].setText(i18n.t("m_upcoming_box"))
        self.box_live[2].setText(i18n.t("m_results_box"))
        self.btn_refresh.setText("  " + i18n.t("m_refresh_sched"))
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.count_lbl.setText(i18n.t("m_local_times_hint"))
        for key, tkey in [
            ("all", "matches_all"),
            ("live", "matches_live"),
            ("upcoming", "matches_upcoming"),
        ]:
            self._pills[key].setText(i18n.t(tkey))
        if "all" in self._team_btns:
            self._team_btns["all"].setText(i18n.t("filter_all"))
        self._style_pills()
        self._render_cards()
