"""
MOOZATV — Dedicated Today's Matches Live Scoreboard Page (Yalla Shoot Ad-Free).
Displays live & upcoming football matches with team crests, live scores,
kickoff times, league/channel metadata, and 1-click live broadcaster launch.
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


def _load_team_crest(owner: QWidget, lbl: QLabel, url: str, sz: int = 50):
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
    """Broadcast-grade sports scoreboard card for a single match."""

    watch_clicked = Signal(dict)

    def __init__(self, match_meta: dict):
        super().__init__()
        self.meta = match_meta
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        is_live = bool(match_meta.get("_is_live"))

        if is_live:
            self.setStyleSheet(
                "QFrame#MatchCard {"
                "  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(16, 185, 129, 0.18), stop:1 rgba(6, 78, 59, 0.28));"
                "  border: 1.5px solid rgba(16, 185, 129, 0.72); border-radius: 18px;"
                "}"
                "QFrame#MatchCard:hover { border: 1.5px solid #6ee7b7; background: rgba(16, 185, 129, 0.26); }"
            )
        else:
            self.setStyleSheet(
                "QFrame#MatchCard {"
                "  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(255,255,255,0.075), stop:1 rgba(255,255,255,0.03));"
                "  border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 18px;"
                "}"
                "QFrame#MatchCard:hover { border: 1.5px solid rgba(16, 185, 129, 0.65); background: rgba(255,255,255,0.10); }"
            )
        self.setObjectName("MatchCard")

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 12)
        root.setSpacing(10)

        # Row 1: Team 1  ——  Score / Time Box  ——  Team 2
        board = QHBoxLayout()
        board.setSpacing(14)

        t1 = match_meta.get("_team1") or match_meta.get("name", "")
        t2 = match_meta.get("_team2") or ""
        logo1 = match_meta.get("_logo1") or match_meta.get("poster", "")
        logo2 = match_meta.get("_logo2") or ""

        # Team 1 cluster
        c1_lay = QHBoxLayout()
        c1_lay.setSpacing(12)
        crest1 = QLabel("⚽")
        crest1.setFixedSize(52, 52)
        crest1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        crest1.setStyleSheet("background: rgba(255,255,255,0.08); border-radius: 26px; font-size: 20px; border: 1px solid rgba(255,255,255,0.16);")
        _load_team_crest(self, crest1, logo1, 48)
        lbl_t1 = QLabel(t1)
        lbl_t1.setStyleSheet("font-size: 16px; font-weight: 800; color: #f8fafc; background: transparent;")
        lbl_t1.setWordWrap(True)
        c1_lay.addWidget(crest1)
        c1_lay.addWidget(lbl_t1, 1)
        board.addLayout(c1_lay, 3)

        # Center Score / Kickoff Pill
        mid_col = QVBoxLayout()
        mid_col.setSpacing(4)
        mid_col.setAlignment(Qt.AlignmentFlag.AlignCenter)

        score_txt = match_meta.get("_score") or match_meta.get("_time") or "VS"
        score_lbl = QLabel(score_txt)
        score_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        score_lbl.setMinimumWidth(116)
        score_lbl.setStyleSheet(
            "background: rgba(10, 14, 28, 0.78); border: 1px solid rgba(255,255,255,0.20);"
            "border-radius: 12px; padding: 6px 16px; font-size: 18px; font-weight: 900; color: #ffffff;"
        )
        mid_col.addWidget(score_lbl, 0, Qt.AlignmentFlag.AlignCenter)

        stat = match_meta.get("_stat") or ("LIVE" if is_live else match_meta.get("releaseInfo", ""))
        if stat:
            stat_lbl = QLabel(("🔴 " + stat) if is_live and "🔴" not in stat else stat)
            stat_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            stat_lbl.setStyleSheet(
                ("background: rgba(239,68,68,0.24); color: #fecaca; border: 1px solid #ef4444;" if is_live
                 else "background: rgba(255,255,255,0.07); color: #cbd5e1;")
                + " border-radius: 8px; padding: 2px 10px; font-size: 11px; font-weight: 800;"
            )
            mid_col.addWidget(stat_lbl, 0, Qt.AlignmentFlag.AlignCenter)
        board.addLayout(mid_col, 2)

        # Team 2 cluster
        c2_lay = QHBoxLayout()
        c2_lay.setSpacing(12)
        lbl_t2 = QLabel(t2)
        lbl_t2.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lbl_t2.setStyleSheet("font-size: 16px; font-weight: 800; color: #f8fafc; background: transparent;")
        lbl_t2.setWordWrap(True)
        crest2 = QLabel("⚽")
        crest2.setFixedSize(52, 52)
        crest2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        crest2.setStyleSheet("background: rgba(255,255,255,0.08); border-radius: 26px; font-size: 20px; border: 1px solid rgba(255,255,255,0.16);")
        _load_team_crest(self, crest2, logo2, 48)
        c2_lay.addWidget(lbl_t2, 1)
        c2_lay.addWidget(crest2)
        board.addLayout(c2_lay, 3)

        root.addLayout(board)

        # Row 2: League • Channel • Commentator  +  Watch Live Button
        foot = QHBoxLayout()
        foot.setSpacing(10)

        meta_bits = []
        if match_meta.get("_league"):
            meta_bits.append(f"🏆 {match_meta['_league']}")
        if match_meta.get("_channel"):
            meta_bits.append(f"📺 {match_meta['_channel']}")
        if match_meta.get("_commentator"):
            meta_bits.append(f"🎙 {match_meta['_commentator']}")
        if match_meta.get("_time") and match_meta.get("_score"):
            meta_bits.append(f"🕒 {match_meta['_time']}")

        info_lbl = QLabel("   •   ".join(meta_bits) or match_meta.get("description", ""))
        info_lbl.setStyleSheet("color: #9aa1bc; font-size: 12px; font-weight: 600; background: transparent;")
        foot.addWidget(info_lbl, 1)

        btn_watch = QPushButton(i18n.t("watch_match"))
        btn_watch.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_watch.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #059669);"
            "border: 1px solid rgba(255,255,255,0.34); border-radius: 12px; padding: 7px 18px;"
            "color: #ffffff; font-size: 12px; font-weight: 800; }"
            "QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #34d399, stop:1 #10b981); }"
        )
        btn_watch.clicked.connect(lambda: self.watch_clicked.emit(self.meta))
        foot.addWidget(btn_watch)
        root.addLayout(foot)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.watch_clicked.emit(self.meta)
        super().mousePressEvent(event)


class MatchesPage(QWidget):
    """Standalone Today's Matches (Yalla Shoot) live sports hub."""

    watch_match = Signal(dict)

    def __init__(self):
        super().__init__()
        self._matches: list[dict] = []
        self._filter: str = "all"
        self._loading: bool = False
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 14)
        root.setSpacing(14)

        # ── Stadium Emerald Hero Header ──────────────────────────────────
        hero = QFrame()
        hero.setStyleSheet(
            "QFrame { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 rgba(16, 185, 129, 0.26), stop:0.6 rgba(5, 150, 105, 0.16), stop:1 rgba(15, 23, 42, 0.40));"
            "border: 1px solid rgba(52, 211, 153, 0.38); border-radius: 20px; }"
        )
        h_lay = QHBoxLayout(hero)
        h_lay.setContentsMargins(18, 14, 18, 14)
        h_lay.setSpacing(14)

        crest_lbl = QLabel()
        crest_lbl.setPixmap(render_yalla_crest_pixmap(48, 14))
        crest_lbl.setStyleSheet("background: transparent; border: none;")
        h_lay.addWidget(crest_lbl)

        col = QVBoxLayout()
        col.setSpacing(2)
        self.title_lbl = QLabel(i18n.t("matches_title"))
        self.title_lbl.setStyleSheet("font-size: 20px; font-weight: 800; color: #ffffff; background: transparent; border: none;")
        col.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(i18n.t("matches_sub"))
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #a7f3d0; background: transparent; border: none;")
        col.addWidget(self.sub_lbl)
        h_lay.addLayout(col, 1)

        self.btn_refresh = QPushButton("  " + i18n.t("refresh"))
        self.btn_refresh.setObjectName("ConnectBtn")
        self.btn_refresh.setIcon(svg_icon("refresh", "#ffffff", 16))
        self.btn_refresh.setIconSize(QSize(16, 16))
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(lambda: self.refresh_matches(force=True))
        h_lay.addWidget(self.btn_refresh)
        root.addWidget(hero)

        # ── Filter & Search Bar ──────────────────────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        self.search_input.setMaximumWidth(320)
        self.search_input.textChanged.connect(lambda _: self._render_cards())
        bar.addWidget(self.search_input)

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

        bar.addStretch()
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet("color: #6ee7b7; font-size: 12px; font-weight: 800; background: transparent;")
        bar.addWidget(self.count_lbl)
        self._style_pills()
        root.addLayout(bar)

        # ── Scrollable Scoreboard List ───────────────────────────────────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.host = QWidget()
        self.cards_lay = QVBoxLayout(self.host)
        self.cards_lay.setContentsMargins(2, 2, 2, 18)
        self.cards_lay.setSpacing(12)
        self.cards_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)

    def _style_pills(self):
        for k, b in self._pills.items():
            b.setObjectName("TopNavPillActive" if k == self._filter else "TopNavPill")
            b.style().unpolish(b)
            b.style().polish(b)

    def _set_filter(self, key: str):
        self._filter = key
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
            self.btn_refresh.setText("  " + i18n.t("refresh"))
            self._matches = items or []
            self._render_cards()

        def on_err(_):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.btn_refresh.setText("  " + i18n.t("refresh"))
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

        q = self.search_input.text().strip().lower()
        filtered: list[dict] = []
        for m in self._matches:
            if self._filter == "live" and not m.get("_is_live"):
                continue
            if self._filter == "upcoming" and m.get("_is_live"):
                continue
            if q:
                blob = f"{m.get('name', '')} {m.get('description', '')}".lower()
                if q not in blob:
                    continue
            filtered.append(m)

        self.count_lbl.setText(f"{len(filtered)}")
        if not filtered:
            lbl = QLabel(i18n.t("loading") if self._loading else i18n.t("matches_empty"))
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("color: #9aa1bc; font-size: 14px; padding: 60px;")
            self.cards_lay.addWidget(lbl)
            return

        for m in filtered:
            card = MatchScoreCard(m)
            card.watch_clicked.connect(self.watch_match.emit)
            self.cards_lay.addWidget(card)

    def retranslate(self):
        self.title_lbl.setText(i18n.t("matches_title"))
        self.sub_lbl.setText(i18n.t("matches_sub"))
        self.btn_refresh.setText("  " + i18n.t("refresh"))
        self.search_input.setPlaceholderText(i18n.t("search_placeholder"))
        for key, tkey in [
            ("all", "matches_all"),
            ("live", "matches_live"),
            ("upcoming", "matches_upcoming"),
        ]:
            self._pills[key].setText(i18n.t(tkey))
        self._style_pills()
        self._render_cards()
