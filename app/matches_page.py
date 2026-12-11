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
    QLineEdit, QScrollArea, QFrame, QDialog,
)

from app.apps_drawer_page import render_yalla_crest_pixmap
from app.cache import media_cache
from app.client import run_async
from app.custom_sources import custom_sources
from app.i18n import i18n
from app.icons import svg_icon
from app.iptv import iptv_manager
from app.preferences import preferences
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


class _BroadcasterPickerDialog(QDialog):
    """Smart Multi-Distributor Channel Chooser for a clicked Football Match."""

    def __init__(self, match_meta: dict, channels: list[dict], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("m_pick_broadcaster"))
        self.setMinimumSize(640, 500)
        self.setModal(True)
        self.setStyleSheet(
            "QDialog { background: #191c22; color: #f1f5f9; border: 1px solid rgba(255,255,255,0.16); border-radius: 16px; }"
        )
        self._match = match_meta
        self._all_channels = list(channels)
        self._matched_only = [c for c in channels if int(c.get("_match_score", 0)) >= 45]
        self._show_all = (len(self._matched_only) == 0)
        self.chosen_channel: dict | None = None
        self.chosen_builtin: bool = False
        self._build_ui()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        t1 = self._match.get("_team1") or self._match.get("name", "")
        t2 = self._match.get("_team2") or ""
        title_txt = f"{t1}  ×  {t2}" if t2 else t1
        hdr = QLabel(title_txt)
        hdr.setWordWrap(True)
        hdr.setStyleSheet("font-size: 18px; font-weight: 900; color: #ffffff; background: transparent;")
        lay.addWidget(hdr)

        ch_hint = self._match.get("_channel") or ", ".join(self._match.get("_broadcasters") or []) or "beIN Sports"
        subs_cnt = len({c.get("_sub_name") for c in self._matched_only if c.get("_sub_name")}) or len({c.get("_sub_name") for c in self._all_channels if c.get("_sub_name")})
        sub_lbl = QLabel(
            f"📺 {ch_hint}   •   " + i18n.t("m_pick_sub", count=len(self._matched_only) or len(self._all_channels), subs=max(1, subs_cnt))
        )
        sub_lbl.setWordWrap(True)
        sub_lbl.setStyleSheet("font-size: 12px; color: #94a3b8; background: transparent;")
        lay.addWidget(sub_lbl)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search_in = QLineEdit()
        self.search_in.setObjectName("SearchInput")
        self.search_in.setPlaceholderText(i18n.t("m_search_broadcasters"))
        self.search_in.textChanged.connect(lambda _: self._populate())
        tools.addWidget(self.search_in, 1)

        self.btn_all_sp = QPushButton(i18n.t("m_show_all_channels"))
        self.btn_all_sp.setObjectName("TopNavPillActive" if self._show_all else "BackBtn")
        self.btn_all_sp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all_sp.clicked.connect(self._toggle_show_all)
        tools.addWidget(self.btn_all_sp)

        self.btn_builtin = QPushButton("🌐 " + i18n.t("m_builtin_yalla"))
        self.btn_builtin.setObjectName("ConnectBtn")
        self.btn_builtin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_builtin.clicked.connect(self._pick_builtin)
        tools.addWidget(self.btn_builtin)
        lay.addLayout(tools)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.host = QWidget()
        self.list_lay = QVBoxLayout(self.host)
        self.list_lay.setContentsMargins(0, 2, 0, 8)
        self.list_lay.setSpacing(8)
        self.list_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll, 1)

        self._populate()

    def _toggle_show_all(self):
        self._show_all = not self._show_all
        self.btn_all_sp.setObjectName("TopNavPillActive" if self._show_all else "BackBtn")
        self.btn_all_sp.style().unpolish(self.btn_all_sp)
        self.btn_all_sp.style().polish(self.btn_all_sp)
        self._populate()

    def _pick_builtin(self):
        self.chosen_builtin = True
        self.accept()

    def _pick_channel(self, ch: dict):
        self.chosen_channel = ch
        self.accept()

    def _populate(self):
        while self.list_lay.count():
            it = self.list_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        q = self.search_in.text().strip().lower()
        base = self._all_channels if (self._show_all or q) else self._matched_only
        rows = [
            c for c in base
            if not q or q in f"{c.get('name','')} {c.get('_sub_name','')} {c.get('_quality_tag','')} {c.get('category_name','')}".lower()
        ]
        if not rows:
            lbl = QLabel(i18n.t("matches_empty"))
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("color: #94a3b8; font-size: 13px; padding: 40px;")
            self.list_lay.addWidget(lbl)
            return

        q_colors = {
            "4K": ("#fbbf24", "rgba(251,191,36,0.16)"),
            "FHD": ("#38bdf8", "rgba(56,189,248,0.16)"),
            "HD": ("#34d399", "rgba(52,211,153,0.16)"),
            "SD": ("#cbd5e1", "rgba(255,255,255,0.08)"),
            "LOW": ("#94a3b8", "rgba(255,255,255,0.06)"),
        }
        for ch in rows[:120]:
            f = QFrame()
            f.setStyleSheet(
                "QFrame { background: #252a33; border: 1px solid rgba(255,255,255,0.10); border-radius: 13px; }"
                "QFrame:hover { background: #2e3440; border: 1.5px solid #eef2f6; }"
            )
            rl = QHBoxLayout(f)
            rl.setContentsMargins(14, 9, 14, 9)
            rl.setSpacing(10)

            col = QVBoxLayout()
            col.setSpacing(2)
            nm = QLabel(str(ch.get("name") or ""))
            nm.setStyleSheet("font-size: 13.5px; font-weight: 800; color: #ffffff; background: transparent; border: none;")
            col.addWidget(nm)
            cat_l = QLabel(str(ch.get("category_name") or ""))
            cat_l.setStyleSheet("font-size: 11px; color: #94a3b8; background: transparent; border: none;")
            col.addWidget(cat_l)
            rl.addLayout(col, 1)

            qt = str(ch.get("_quality_tag") or "LIVE").upper()
            qc, qbg = q_colors.get(qt, ("#cbd5e1", "rgba(255,255,255,0.08)"))
            q_badge = QLabel(qt)
            q_badge.setStyleSheet(
                f"background: {qbg}; border: 1px solid {qc}; color: {qc}; border-radius: 8px;"
                "padding: 3px 9px; font-size: 11px; font-weight: 900;"
            )
            rl.addWidget(q_badge)

            dist_name = str(ch.get("_sub_name") or "IPTV")
            d_badge = QLabel(f"📡 {dist_name}")
            d_badge.setStyleSheet(
                "background: rgba(16,185,129,0.14); border: 1px solid rgba(52,211,153,0.55); color: #6ee7b7;"
                "border-radius: 9px; padding: 3px 10px; font-size: 11.5px; font-weight: 800;"
            )
            rl.addWidget(d_badge)

            btn_p = QPushButton("▶")
            btn_p.setFixedSize(36, 34)
            btn_p.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_p.setStyleSheet(
                "QPushButton { background: #eef2f6; border: none; border-radius: 17px; color: #14171d; font-size: 13px; font-weight: 900; padding-left: 2px; }"
                "QPushButton:hover { background: #ffffff; }"
            )
            btn_p.clicked.connect(lambda _, c=ch: self._pick_channel(c))
            rl.addWidget(btn_p)
            self.list_lay.addWidget(f)


_TEAM_ALIASES: dict[str, tuple[str, ...]] = {
    "الأهلي": ("ahly", "الأهلي", "الاهلي"),
    "الزمالك": ("zamalek", "الزمالك"),
    "بيراميدز": ("pyramids", "بيراميدز"),
    "الإسماعيلي": ("ismaily", "الإسماعيلي", "الاسماعيلي"),
    "المصري": ("masry", "المصري"),
    "ريال مدريد": ("real madrid", "ريال مدريد"),
    "برشلونة": ("barcelona", "برشلونة", "برشلونه"),
    "ليفربول": ("liverpool", "ليفربول"),
    "مانشستر سيتي": ("man city", "manchester city", "مانشستر سيتي"),
    "أرسنال": ("arsenal", "أرسنال", "ارسنال"),
    "الهلال": ("hilal", "الهلال"),
    "النصر": ("nassr", "النصر"),
}


def _match_matches_team(blob: str, team_key: str) -> bool:
    low = blob.lower()
    aliases = _TEAM_ALIASES.get(team_key, (team_key.lower(),))
    return any(a in low for a in aliases)


class MatchScoreCard(QFrame):
    """Sleek Morph horizontal scoreboard row for a single match."""

    watch_clicked = Signal(dict)

    def __init__(self, match_meta: dict, is_fav_team: bool = False):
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
        elif is_fav_team:
            self.setStyleSheet(
                "QFrame#MatchCard {"
                "  background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 rgba(250,204,21,0.16), stop:0.5 #252a33, stop:1 rgba(250,204,21,0.16));"
                "  border: 1.5px solid rgba(250,204,21,0.72); border-radius: 16px;"
                "}"
                "QFrame#MatchCard:hover { border: 1.5px solid #facc15; background: #2d3340; }"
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
    watch_sports_channel = Signal(dict, list, int)

    _LEAGUE_CHIPS = [
        ("all", "All Leagues", "كل الدوريات"),
        ("egy", "Egyptian League", "الدوري المصري"),
        ("caf", "CAF Champions", "أبطال إفريقيا"),
        ("ucl", "UCL Europe", "أبطال أوروبا"),
        ("epl", "Premier League", "الإنجليزي"),
        ("laliga", "La Liga", "الإسباني"),
        ("spl", "Saudi Pro", "السعودي"),
        ("seriea", "Serie A", "الإيطالي"),
        ("bundesliga", "Bundesliga", "الألماني"),
    ]

    _TEAM_CHIPS = [
        ("الأهلي", "الأهلي"),
        ("الزمالك", "الزمالك"),
        ("بيراميدز", "بيراميدز"),
        ("الإسماعيلي", "الإسماعيلي"),
        ("المصري", "المصري"),
        ("ريال مدريد", "Real Madrid"),
        ("برشلونة", "Barcelona"),
        ("ليفربول", "Liverpool"),
        ("مانشستر سيتي", "Man City"),
        ("أرسنال", "Arsenal"),
        ("الهلال", "Al Hilal"),
        ("النصر", "Al Nassr"),
    ]

    def __init__(self):
        super().__init__()
        self._matches: list[dict] = []
        self._sports_channels: list[dict] = []
        self._view_tab: str = "matches"  # "matches" | "sports_channels"
        self._filter: str = "all"
        self._league_filter: str = "all"
        self._fav_teams_only: bool = False
        self._loading: bool = False
        self._league_btns: dict[str, QPushButton] = {}
        self._team_btns: dict[str, QPushButton] = {}
        self._tab_btns: dict[str, QPushButton] = {}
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
        for tkey, key in [("m_tab_matches", "matches"), ("m_tab_iptv_sports", "sports_channels")]:
            tb = QPushButton(i18n.t(tkey))
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _, k=key: self._set_view_tab(k))
            self._tab_btns[key] = tb
            bar.addWidget(tb)

        bar.addSpacing(6)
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

        # ── Popular Egyptian & World Leagues Strip ───────────────────────
        leagues_scroll = QScrollArea()
        leagues_scroll.setWidgetResizable(True)
        leagues_scroll.setFrameShape(QFrame.Shape.NoFrame)
        leagues_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        leagues_scroll.setFixedHeight(42)
        lw = QWidget()
        leagues_row = QHBoxLayout(lw)
        leagues_row.setContentsMargins(0, 2, 0, 2)
        leagues_row.setSpacing(7)
        for lkey, en_lbl, ar_lbl in self._LEAGUE_CHIPS:
            lb = QPushButton(ar_lbl if i18n.is_rtl else en_lbl)
            lb.setCursor(Qt.CursorShape.PointingHandCursor)
            lb.clicked.connect(lambda _, k=lkey: self._set_league_filter(k))
            self._league_btns[lkey] = lb
            leagues_row.addWidget(lb)
        leagues_row.addStretch()
        leagues_scroll.setWidget(lw)
        self.leagues_bar_wrap = leagues_scroll
        root.addWidget(leagues_scroll)

        # ── Multi-Select Favorite Teams Strip (Choose >1 favorite team!) ─
        fav_bar_wrap = QWidget()
        fv_lay = QHBoxLayout(fav_bar_wrap)
        fv_lay.setContentsMargins(0, 0, 0, 0)
        fv_lay.setSpacing(8)

        self.btn_fav_teams_only = QPushButton(i18n.t("m_my_fav_teams"))
        self.btn_fav_teams_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav_teams_only.setToolTip(i18n.t("m_pick_fav_teams_hint"))
        self.btn_fav_teams_only.clicked.connect(self._toggle_fav_teams_only)
        fv_lay.addWidget(self.btn_fav_teams_only)

        teams_scroll = QScrollArea()
        teams_scroll.setWidgetResizable(True)
        teams_scroll.setFrameShape(QFrame.Shape.NoFrame)
        teams_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        teams_scroll.setFixedHeight(40)
        tw = QWidget()
        chips_row = QHBoxLayout(tw)
        chips_row.setContentsMargins(0, 2, 0, 2)
        chips_row.setSpacing(7)
        for key, label in self._TEAM_CHIPS:
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self._toggle_favorite_team(k))
            self._team_btns[key] = btn
            chips_row.addWidget(btn)
        chips_row.addStretch()
        teams_scroll.setWidget(tw)
        fv_lay.addWidget(teams_scroll, 1)
        self.teams_bar_wrap = fav_bar_wrap
        root.addWidget(fav_bar_wrap)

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
        for k, b in self._tab_btns.items():
            b.setObjectName("TopNavPillActive" if k == self._view_tab else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)
        for k, b in self._pills.items():
            b.setObjectName("TopNavPillActive" if k == self._filter else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)
            b.setVisible(self._view_tab == "matches")
        self.leagues_bar_wrap.setVisible(self._view_tab == "matches")
        self.teams_bar_wrap.setVisible(self._view_tab == "matches")
        for k, b in self._league_btns.items():
            b.setObjectName("TopNavPillActive" if k == self._league_filter else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)
        favs = set(preferences.get_favorite_teams())
        self.btn_fav_teams_only.setObjectName("TopNavPillActive" if self._fav_teams_only else "BackBtn")
        self.btn_fav_teams_only.setText(
            f"{i18n.t('m_my_fav_teams')} ({len(favs)})" if favs else i18n.t("m_my_fav_teams")
        )
        self.btn_fav_teams_only.style().unpolish(self.btn_fav_teams_only)
        self.btn_fav_teams_only.style().polish(self.btn_fav_teams_only)
        for key, label in self._TEAM_CHIPS:
            b = self._team_btns.get(key)
            if not b:
                continue
            disp = key if i18n.is_rtl else label
            is_on = key in favs
            b.setText(("★ " if is_on else "☆ ") + disp)
            if is_on:
                b.setStyleSheet(
                    "QPushButton { background: rgba(250,204,21,0.20); border: 1.5px solid #facc15;"
                    "border-radius: 14px; padding: 5px 12px; color: #fef08a; font-size: 12px; font-weight: 800; }"
                    "QPushButton:hover { background: rgba(250,204,21,0.32); }"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.14);"
                    "border-radius: 14px; padding: 5px 12px; color: #cbd5e1; font-size: 12px; font-weight: 700; }"
                    "QPushButton:hover { background: rgba(255,255,255,0.14); color: #ffffff; }"
                )

    def _set_view_tab(self, tab_key: str):
        self._view_tab = tab_key
        self._style_pills()
        if tab_key == "sports_channels" and not self._sports_channels:
            self._load_sports_channels()
        else:
            self._render_cards()

    def _load_sports_channels(self):
        self._sig_sp = run_async(
            iptv_manager.get_sports_channels,
            lambda chs: (setattr(self, "_sports_channels", chs or []), self._render_cards()),
            lambda _: self._render_cards(),
        )

    def _set_filter(self, key: str):
        self._filter = key
        self._style_pills()
        self._render_cards()

    def _set_league_filter(self, key: str):
        self._league_filter = key
        self._style_pills()
        self._render_cards()

    def _toggle_favorite_team(self, key: str):
        preferences.toggle_favorite_team(key)
        if not preferences.get_favorite_teams():
            self._fav_teams_only = False
        self._style_pills()
        self._render_cards()

    def _toggle_fav_teams_only(self):
        if not preferences.get_favorite_teams():
            self._fav_teams_only = False
            self._style_pills()
            return
        self._fav_teams_only = not self._fav_teams_only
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

        def fetch_all():
            ms = custom_sources.get_yalla_matches()
            chs = iptv_manager.get_sports_channels()
            return (ms or [], chs or [])

        def on_ok(res):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("  " + i18n.t("m_refresh_sched"))
            self._matches, self._sports_channels = res
            self._render_cards()

        def on_err(_):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("  " + i18n.t("m_refresh_sched"))
            self._render_cards()

        self._sig = run_async(fetch_all, on_ok, on_err)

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
        if self._view_tab == "sports_channels":
            rows = [
                c for c in self._sports_channels
                if not q or q in f"{c.get('name', '')} {c.get('category_name', '')} {c.get('_sub_name', '')}".lower()
            ]
            if not rows:
                lbl = QLabel(i18n.t("loading") if self._loading else i18n.t("matches_empty"))
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lbl.setStyleSheet("color: #9aa3b2; font-size: 14px; padding: 60px;")
                self.cards_lay.addWidget(lbl)
                return
            for idx, ch in enumerate(rows[:200]):
                f = QFrame()
                f.setStyleSheet(
                    "QFrame { background: #252a33; border: 1px solid rgba(255,255,255,0.09); border-radius: 14px; }"
                    "QFrame:hover { background: #2d3340; border: 1.5px solid #eef2f6; }"
                )
                hl = QHBoxLayout(f)
                hl.setContentsMargins(16, 10, 16, 10)
                hl.setSpacing(12)
                ico = QLabel("⚽")
                ico.setFixedSize(36, 36)
                ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
                ico.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 18px; font-size: 16px; border: none;")
                if ch.get("poster"):
                    _load_team_crest(f, ico, ch["poster"], 34)
                hl.addWidget(ico)
                col = QVBoxLayout()
                col.setSpacing(2)
                nm = QLabel(ch.get("name", ""))
                nm.setStyleSheet("font-size: 14px; font-weight: 800; color: #ffffff; background: transparent; border: none;")
                sub_t = QLabel(f"{ch.get('_sub_name', '')}  •  {ch.get('category_name', '')}")
                sub_t.setStyleSheet("font-size: 11.5px; color: #9aa3b2; background: transparent; border: none;")
                col.addWidget(nm)
                col.addWidget(sub_t)
                hl.addLayout(col, 1)
                bw = QPushButton(i18n.t("watch_match"))
                bw.setObjectName("ConnectBtn")
                bw.setCursor(Qt.CursorShape.PointingHandCursor)
                bw.clicked.connect(lambda _, c=ch, lst=rows[:200], i=idx: self.watch_sports_channel.emit(c, lst, i))
                hl.addWidget(bw)
                self.cards_lay.addWidget(f)
            return

        fav_teams = preferences.get_favorite_teams()
        from app.custom_sources import CustomSourcesManager
        filtered: list[tuple[dict, bool]] = []
        for m in self._matches:
            if self._filter == "live" and not m.get("_is_live"):
                continue
            if self._filter == "upcoming" and m.get("_is_live"):
                continue
            if self._league_filter != "all":
                lk = m.get("_league_key") or CustomSourcesManager.classify_league_key(str(m.get("_league") or ""))
                if lk != self._league_filter:
                    continue
            blob = f"{m.get('name', '')} {m.get('_team1', '')} {m.get('_team2', '')} {m.get('description', '')}".lower()
            is_fav_m = bool(fav_teams) and any(_match_matches_team(blob, tk) for tk in fav_teams)
            if self._fav_teams_only and not is_fav_m:
                continue
            if q and q not in blob and q not in str(m.get("_league") or "").lower():
                continue
            filtered.append((m, is_fav_m))

        filtered.sort(key=lambda t: (0 if t[0].get("_is_live") else 1, 0 if t[1] else 1))

        if not filtered:
            lbl = QLabel(i18n.t("loading") if self._loading else i18n.t("matches_empty"))
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("color: #9aa3b2; font-size: 14px; padding: 60px;")
            self.cards_lay.addWidget(lbl)
            return

        for m, is_fav_m in filtered:
            card = MatchScoreCard(m, is_fav_team=is_fav_m)
            card.watch_clicked.connect(self._on_match_clicked)
            self.cards_lay.addWidget(card)

    def _on_match_clicked(self, match_meta: dict):
        hints = match_meta.get("_broadcasters") or ([match_meta["_channel"]] if match_meta.get("_channel") else ["beIN Sports"])

        def resolve_candidates():
            return iptv_manager.match_broadcasters_across_subs(hints, include_all_sports=True)

        def on_ready(cands: list[dict]):
            if not cands:
                self.watch_match.emit(match_meta)
                return
            dlg = _BroadcasterPickerDialog(match_meta, cands, self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                if dlg.chosen_builtin:
                    self.watch_match.emit(match_meta)
                elif dlg.chosen_channel:
                    idx = next((i for i, c in enumerate(cands) if c.get("id") == dlg.chosen_channel.get("id")), 0)
                    self.watch_sports_channel.emit(dlg.chosen_channel, cands, idx)

        self._sig_pick = run_async(resolve_candidates, on_ready, lambda _: self.watch_match.emit(match_meta))

    def retranslate(self):
        self.title_lbl.setText(i18n.t("matches_title"))
        self.sub_lbl.setText(i18n.t("matches_sub"))
        self.box_upcoming[2].setText(i18n.t("m_upcoming_box"))
        self.box_live[2].setText(i18n.t("m_results_box"))
        self.btn_refresh.setText("  " + i18n.t("m_refresh_sched"))
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.count_lbl.setText(i18n.t("m_local_times_hint"))
        for key, tkey in [("matches", "m_tab_matches"), ("sports_channels", "m_tab_iptv_sports")]:
            if key in self._tab_btns:
                self._tab_btns[key].setText(i18n.t(tkey))
        for key, tkey in [
            ("all", "matches_all"),
            ("live", "matches_live"),
            ("upcoming", "matches_upcoming"),
        ]:
            self._pills[key].setText(i18n.t(tkey))
        for lkey, en_lbl, ar_lbl in self._LEAGUE_CHIPS:
            if lkey in self._league_btns:
                self._league_btns[lkey].setText(ar_lbl if i18n.is_rtl else en_lbl)
        self._style_pills()
        self._render_cards()
