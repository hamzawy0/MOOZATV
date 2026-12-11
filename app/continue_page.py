"""
MOOZATV — Dedicated Continue Watching Tab (Standalone Morph Graphite Cards).
Shows recently watched movies & episodes with progress bars, resume CTA, and individual clear controls.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QGridLayout,
)

from app.cache import media_cache
from app.history import watch_history
from app.i18n import i18n
from app.icons import svg_icon
from app.widgets import _round_pixmap


class _CWPosterSig(QObject):
    loaded = Signal(bytes)


class _ContinueCard(QFrame):
    """Sleek Continue Watching card with poster, progress bar, Resume CTA, and Remove button."""

    resume_clicked = Signal(dict)
    remove_clicked = Signal(str)

    def __init__(self, entry: dict):
        super().__init__()
        self.entry = entry
        self.setFixedSize(316, 152)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QFrame { background: #252a33; border: 1px solid rgba(255,255,255,0.10); border-radius: 16px; }"
            "QFrame:hover { background: #2d3340; border: 1.5px solid rgba(255,255,255,0.55); }"
        )

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 12, 10)
        root.setSpacing(12)

        self.poster = QLabel("🎬")
        self.poster.setFixedSize(88, 130)
        self.poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster.setStyleSheet("background: #181b21; border-radius: 12px; font-size: 24px; color: #64748b;")
        url = entry.get("poster") or ""
        if url:
            self._load_poster(url)
        root.addWidget(self.poster)

        right = QVBoxLayout()
        right.setSpacing(6)

        top_r = QHBoxLayout()
        mtype = (entry.get("type") or "movie").upper()
        badge = QLabel(mtype)
        badge.setStyleSheet(
            "background: rgba(255,255,255,0.10); border-radius: 6px; padding: 2px 8px;"
            "color: #cbd5e1; font-size: 10px; font-weight: 800;"
        )
        top_r.addWidget(badge)
        top_r.addStretch(1)

        btn_rm = QPushButton("✕")
        btn_rm.setFixedSize(24, 24)
        btn_rm.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rm.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.06); border: none; border-radius: 12px;"
            "color: #94a3b8; font-size: 11px; font-weight: 800; }"
            "QPushButton:hover { background: #ef4444; color: #ffffff; }"
        )
        btn_rm.clicked.connect(lambda: self.remove_clicked.emit(str(entry.get("id") or "")))
        top_r.addWidget(btn_rm)
        right.addLayout(top_r)

        title = QLabel(entry.get("title") or i18n.t("untitled"))
        title.setWordWrap(True)
        title.setMaximumHeight(42)
        title.setStyleSheet("color: #ffffff; font-size: 13.5px; font-weight: 800; background: transparent; border: none;")
        right.addWidget(title)

        pos = float(entry.get("pos") or 0)
        dur = float(entry.get("duration") or 0)
        pct = min(100, max(5, int((pos / dur) * 100))) if (pos >= 5 and dur > 0) else 25

        pct_lbl = QLabel(i18n.t("cw_progress", pct=pct))
        pct_lbl.setStyleSheet("color: #9aa3b2; font-size: 11px; font-weight: 700; background: transparent; border: none;")
        right.addWidget(pct_lbl)

        bar_bg = QFrame()
        bar_bg.setFixedHeight(5)
        bar_bg.setStyleSheet("background: rgba(255,255,255,0.14); border-radius: 2px; border: none;")
        bar_fg = QFrame(bar_bg)
        bar_fg.setGeometry(0, 0, max(12, int(190 * (pct / 100.0))), 5)
        bar_fg.setStyleSheet("background: #eef2f6; border-radius: 2px; border: none;")
        right.addWidget(bar_bg)

        btn_res = QPushButton(i18n.t("cw_resume_btn"))
        btn_res.setFixedHeight(30)
        btn_res.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_res.setStyleSheet(
            "QPushButton { background: #eef2f6; border: none; border-radius: 10px;"
            "color: #14171d; font-size: 12px; font-weight: 800; }"
            "QPushButton:hover { background: #ffffff; }"
        )
        btn_res.clicked.connect(self._emit_resume)
        right.addWidget(btn_res)

        root.addLayout(right, 1)

    def _load_poster(self, url: str):
        def apply(data: bytes):
            img = QImage()
            if img.loadFromData(data) and img.width() >= 10:
                self.poster.setText("")
                self.poster.setPixmap(_round_pixmap(QPixmap.fromImage(img), 88, 130, 12))

        cached = media_cache.get_poster_cached(url)
        if cached is not None:
            apply(cached)
            return
        self._sig = _CWPosterSig(self)
        self._sig.loaded.connect(apply)
        media_cache.poster_pool.submit(
            lambda: self._sig.loaded.emit(media_cache.fetch_poster(url)) if media_cache.fetch_poster(url) else None
        )

    def _emit_resume(self):
        meta = {
            "id": self.entry.get("parent_id") or self.entry.get("id"),
            "type": self.entry.get("type", "movie"),
            "name": self.entry.get("title", ""),
            "poster": self.entry.get("poster", ""),
        }
        self.resume_clicked.emit(meta)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._emit_resume()
        super().mousePressEvent(ev)


class ContinueWatchingPage(QWidget):
    """Dedicated tab for resuming movies and series without cluttering the Home screen."""

    item_clicked = Signal(dict)
    item_clicked_with_context = Signal(dict, list, int)

    def __init__(self):
        super().__init__()
        self._filter = "all"  # "all" | "movie" | "series"
        self._pills: dict[str, QPushButton] = {}
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        root.setSpacing(14)

        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_title = QLabel(i18n.t("cw_title"))
        self.lbl_title.setStyleSheet("font-size: 22px; font-weight: 800; color: #ffffff; background: transparent;")
        title_col.addWidget(self.lbl_title)

        self.lbl_sub = QLabel(i18n.t("cw_sub"))
        self.lbl_sub.setStyleSheet("font-size: 12.5px; color: #9aa3b2; background: transparent;")
        title_col.addWidget(self.lbl_sub)
        hdr.addLayout(title_col, 1)

        for key, tkey in [("all", "filter_all"), ("movie", "filter_movie"), ("series", "filter_series")]:
            b = QPushButton(i18n.t(tkey))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self._set_filter(k))
            self._pills[key] = b
            hdr.addWidget(b)

        self.btn_clear = QPushButton("🗑  " + i18n.t("cw_clear_all"))
        self.btn_clear.setObjectName("DangerBtn")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self._clear_all)
        hdr.addWidget(self.btn_clear)
        root.addLayout(hdr)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.wrap = QWidget()
        self.grid = QGridLayout(self.wrap)
        self.grid.setContentsMargins(0, 4, 4, 12)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll.setWidget(self.wrap)
        root.addWidget(self.scroll, 1)

        self._style_pills()

    def _style_pills(self):
        for k, b in self._pills.items():
            b.setObjectName("TopNavPillActive" if k == self._filter else "BackBtn")
            b.style().unpolish(b)
            b.style().polish(b)

    def _set_filter(self, key: str):
        self._filter = key
        self._style_pills()
        self.refresh()

    def _clear_all(self):
        for r in list(watch_history.get_recent(200)):
            watch_history.remove(str(r.get("id") or ""))
        self.refresh()

    def _remove_one(self, iid: str):
        watch_history.remove(iid)
        self.refresh()

    def refresh(self):
        while self.grid.count():
            ch = self.grid.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        recent = watch_history.get_recent(60)
        if self._filter != "all":
            recent = [r for r in recent if (r.get("type") or "movie") == self._filter]

        self.lbl_title.setText(f"{i18n.t('cw_title')}  ({len(recent)})")
        if not recent:
            empty = QLabel(i18n.t("cw_empty"))
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setStyleSheet("color: #9aa3b2; font-size: 14px; padding: 60px 24px;")
            self.grid.addWidget(empty, 0, 0)
            return

        avail = self.scroll.viewport().width() or 1020
        cols = max(1, avail // 332)
        metas = [
            {
                "id": r.get("parent_id") or r.get("id"),
                "type": r.get("type", "movie"),
                "name": r.get("title", ""),
                "poster": r.get("poster", ""),
            }
            for r in recent
        ]
        for idx, r in enumerate(recent):
            card = _ContinueCard(r)
            card.resume_clicked.connect(
                lambda m, i=idx: (self.item_clicked_with_context.emit(m, metas, i), self.item_clicked.emit(m))
            )
            card.remove_clicked.connect(self._remove_one)
            self.grid.addWidget(card, idx // cols, idx % cols)

    def retranslate(self):
        self.lbl_sub.setText(i18n.t("cw_sub"))
        self.btn_clear.setText("🗑  " + i18n.t("cw_clear_all"))
        for k, tkey in [("all", "filter_all"), ("movie", "filter_movie"), ("series", "filter_series")]:
            self._pills[k].setText(i18n.t(tkey))
        self.refresh()
