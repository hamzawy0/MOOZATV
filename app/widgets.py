"""
MOOZATV custom widgets — Ultra-fast Rounded PosterCard (cached) & GlassPanel.
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal, QObject, QSize
from PySide6.QtGui import QPixmap, QImage, QPainter, QColor, QPainterPath
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QWidget,
    QGraphicsDropShadowEffect, QPushButton, QScrollArea,
)

from app.cache import media_cache
from app.custom_sources import custom_sources
from app.favorites import favorites
from app.history import watch_history
from app.i18n import i18n
from app.icons import svg_icon


class _PosterSignal(QObject):
    loaded = Signal(bytes)


def _round_pixmap(src: QPixmap, w: int, h: int, radius: int = 12) -> QPixmap:
    """Crop/scale *src* to (w, h) with smooth rounded corners."""
    scaled = src.scaled(
        w, h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() > w or scaled.height() > h:
        x = (scaled.width() - w) // 2
        y = (scaled.height() - h) // 2
        scaled = scaled.copy(x, y, w, h)

    out = QPixmap(w, h)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, w, h, radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, scaled)
    p.end()
    return out


class PosterCard(QFrame):
    """Sleek larger WATCH IT / Apple TV rounded poster card with cached image loading."""

    clicked = Signal(dict)
    favorite_toggled = Signal(dict, bool)

    CARD_W = 192
    CARD_H = 316
    IMG_W  = 184
    IMG_H  = 264

    def __init__(self, meta: dict):
        super().__init__()
        self.meta = meta
        self.setObjectName("PosterCard")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        is_new = bool(meta.get("_is_new")) or custom_sources.is_unread_item(str(meta.get("id", "")))
        self._is_new = is_new

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22 if is_new else 18)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(16, 185, 129, 140) if is_new else QColor(0, 0, 0, 125))
        self.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        if is_new:
            self.setStyleSheet(
                "QFrame#PosterCard { background: rgba(16, 185, 129, 0.14); border: 1.5px solid #10b981; border-radius: 16px; }"
                "QFrame#PosterCard:hover { background: rgba(16, 185, 129, 0.24); border: 2px solid #34d399; }"
            )

        self.img_label = QLabel()
        self.img_label.setObjectName("PosterImage")
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_label.setFixedSize(self.IMG_W, self.IMG_H - (18 if is_new else 0))
        self.img_label.setStyleSheet(
            "background: rgba(16, 19, 34, 0.72); border-radius: 14px; color: #6e7290; font-size: 22px;"
        )
        self.img_label.setText("◉")
        layout.addWidget(self.img_label, 0, Qt.AlignmentFlag.AlignCenter)

        if is_new:
            self.new_badge = QLabel(i18n.t("new_badge"))
            self.new_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.new_badge.setStyleSheet(
                "background: #10b981; color: #052e16; font-size: 10px; font-weight: 800;"
                "border-radius: 6px; padding: 1px 6px;"
            )
            layout.addWidget(self.new_badge, 0, Qt.AlignmentFlag.AlignCenter)

        title = QLabel(meta.get("name", ""))
        title.setObjectName("PosterTitle")
        if is_new:
            title.setStyleSheet("font-weight: 700; font-size: 12.5px; color: #a7f3d0; background: transparent;")
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setMaximumHeight(38)
        layout.addWidget(title)

        # Optional watch progress bar on poster bottom edge (for Continue Watching)
        iid = str(meta.get("id") or "")
        hist = watch_history._data.get(iid) if iid else None
        pct = meta.get("_progress_pct")
        if pct is None and hist and float(hist.get("pos", 0)) >= 10:
            dur = float(hist.get("duration", 0))
            pos = float(hist.get("pos", 0))
            pct = min(100, max(8, int((pos / dur) * 100))) if dur > 0 else 30
        if pct:
            bar_bg = QFrame(self.img_label)
            bar_bg.setGeometry(10, self.img_label.height() - 10, self.IMG_W - 20, 4)
            bar_bg.setStyleSheet("background: rgba(255,255,255,0.28); border-radius: 2px;")
            bar_fg = QFrame(bar_bg)
            fw = max(6, int((self.IMG_W - 20) * (pct / 100.0)))
            bar_fg.setGeometry(0, 0, fw, 4)
            bar_fg.setStyleSheet("background: #ef4444; border-radius: 2px;")

        # Floating Favorite heart button at top-right corner of poster
        self.btn_fav = QPushButton(self)
        self.btn_fav.setFixedSize(28, 28)
        self.btn_fav.move(self.CARD_W - 36, 10)
        self.btn_fav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav.clicked.connect(self._on_fav_clicked)
        self.sync_fav_icon()
        self.btn_fav.raise_()

        poster_url = meta.get("poster")
        if poster_url:
            self._load_poster(poster_url)

    def sync_fav_icon(self):
        is_fav = favorites.is_favorite(str(self.meta.get("id", "")))
        if is_fav:
            self.btn_fav.setIcon(svg_icon("heart", "#ef4444", 16))
            self.btn_fav.setToolTip(i18n.t("remove_favorite"))
            self.btn_fav.setStyleSheet(
                "QPushButton { background: rgba(15, 15, 28, 0.85); border: 1px solid rgba(239, 68, 68, 0.65); border-radius: 14px; }"
                "QPushButton:hover { background: rgba(239, 68, 68, 0.25); }"
            )
        else:
            self.btn_fav.setIcon(svg_icon("heart_outline", "#e2e8f0", 15))
            self.btn_fav.setToolTip(i18n.t("add_favorite"))
            self.btn_fav.setStyleSheet(
                "QPushButton { background: rgba(10, 10, 20, 0.68); border: 1px solid rgba(255, 255, 255, 0.16); border-radius: 14px; }"
                "QPushButton:hover { background: rgba(239, 68, 68, 0.35); border-color: #ef4444; }"
            )
        self.btn_fav.setIconSize(QSize(15, 15))

    def _on_fav_clicked(self):
        state = favorites.toggle(self.meta)
        self.sync_fav_icon()
        self.favorite_toggled.emit(self.meta, state)

    def _apply_bytes(self, data: bytes):
        img = QImage()
        if img.loadFromData(data):
            h = self.img_label.height()
            self.img_label.setPixmap(_round_pixmap(QPixmap.fromImage(img), self.IMG_W, h, 12))
            self.btn_fav.raise_()

    def clear_new_highlight(self):
        if self._is_new:
            self._is_new = False
            self.meta["_is_new"] = False
            self.setStyleSheet("")
            if hasattr(self, "new_badge"):
                self.new_badge.hide()

    def _load_poster(self, url: str):
        # Fast-path: instant RAM/disk hit with zero thread overhead
        cached = media_cache.get_poster_cached(url)
        if cached is not None:
            self._apply_bytes(cached)
            return

        sig = _PosterSignal(self)
        sig.loaded.connect(self._apply_bytes)
        self._sig = sig

        def task():
            try:
                data = media_cache.fetch_poster(url)
                if data:
                    sig.loaded.emit(data)
            except Exception:
                pass

        media_cache.poster_pool.submit(task)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clear_new_highlight()
            self.clicked.emit(self.meta)
        super().mousePressEvent(event)


class GlassPanel(QWidget):
    def __init__(self, parent=None, radius: int = 14,
                 bg: str = "rgba(255,255,255,0.035)",
                 border: str = "rgba(255,255,255,0.07)"):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            f"background: {bg}; border: 1px solid {border}; border-radius: {radius}px;"
        )


def clean_genre_label(text: str) -> str:
    """Strip inline HTML tags (e.g. <img> emoji spans inside CimaNow genres) for crisp UI labels."""
    return re.sub(r"<[^>]+>", "", str(text)).strip() or str(text)


def extract_catalog_genres(cat: dict | None) -> list[str]:
    """Extract sub-sections / genres declared by a Bridge provider or M3U playlist."""
    if not cat:
        return []
    for ex in cat.get("extra") or []:
        if ex.get("name") == "genre":
            opts = [str(o).strip() for o in (ex.get("options") or []) if str(o).strip()]
            if opts:
                return opts
    cid = str(cat.get("id", ""))
    if cid.startswith("m3u_"):
        return custom_sources.get_catalog_genres(cid)
    return []


class GenrePillStrip(QWidget):
    """Horizontally scrollable pill bar with ◀ / ▶ arrows for a site's sub-sections."""

    genre_selected = Signal(object)  # None (default/latest) or genre str

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(58)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self._strip_row = QWidget()
        self._strip_row.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        sr_lay = QHBoxLayout(self._strip_row)
        sr_lay.setContentsMargins(0, 0, 0, 0)
        sr_lay.setSpacing(6)

        arrow_css = (
            "QPushButton { background: rgba(155, 89, 240, 0.16); border: 1px solid rgba(155, 89, 240, 0.36);"
            "border-radius: 10px; color: #f0f0f8; font-size: 13px; font-weight: 800; }"
            "QPushButton:hover { background: rgba(155, 89, 240, 0.45); color: #ffffff; }"
        )
        self._btn_left = QPushButton("◀")
        self._btn_left.setFixedSize(28, 34)
        self._btn_left.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_left.setStyleSheet(arrow_css)
        self._btn_left.clicked.connect(lambda: self._nudge(-1))

        self._btn_right = QPushButton("▶")
        self._btn_right.setFixedSize(28, 34)
        self._btn_right.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_right.setStyleSheet(arrow_css)
        self._btn_right.clicked.connect(lambda: self._nudge(1))

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFixedHeight(56)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._container = QWidget()
        self._lay = QHBoxLayout(self._container)
        self._lay.setContentsMargins(2, 2, 2, 6)
        self._lay.setSpacing(8)
        self._scroll.setWidget(self._container)

        sr_lay.addWidget(self._btn_left, 0, Qt.AlignmentFlag.AlignTop)
        sr_lay.addWidget(self._scroll, 1)
        sr_lay.addWidget(self._btn_right, 0, Qt.AlignmentFlag.AlignTop)
        outer.addWidget(self._strip_row)

        self._buttons: list[tuple[object, QPushButton]] = []
        self._active: object = None
        self.hide()

    def horizontalScrollBar(self):
        return self._scroll.horizontalScrollBar()

    def _nudge(self, physical_dir: int):
        hbar = self._scroll.horizontalScrollBar()
        if not hbar:
            return
        # physical_dir = -1 means physical Left arrow (◀), +1 means physical Right arrow (▶)
        step = -260 * physical_dir if i18n.is_rtl else 260 * physical_dir
        hbar.setValue(hbar.value() + step)

    def set_genres(self, genres: list[str], active: object = None):
        self._scroll.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if i18n.is_rtl else Qt.LayoutDirection.LeftToRight
        )
        while self._lay.count():
            ch = self._lay.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()
        self._buttons.clear()
        self._active = active

        if not genres:
            self.hide()
            return

        items: list[tuple[object, str]] = [(None, i18n.t("all_default"))] + [
            (g, clean_genre_label(g)) for g in genres
        ]
        for val, label in items:
            btn = QPushButton(label)
            btn.setMinimumHeight(32)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, v=val: self._pick(v))
            self._buttons.append((val, btn))
            self._lay.addWidget(btn)
        self._lay.addStretch()
        self._style_buttons()
        self.show()

    def _pick(self, val: object):
        self._active = val
        self._style_buttons()
        self.genre_selected.emit(val)

    def _style_buttons(self):
        for val, btn in self._buttons:
            is_act = (val == self._active)
            if is_act:
                btn.setStyleSheet(
                    "QPushButton { background: #9b59f0; border: none; border-radius: 15px;"
                    "padding: 5px 14px; color: #ffffff; font-size: 12px; font-weight: 700; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.1);"
                    "border-radius: 15px; padding: 5px 14px; color: #cbd5e1; font-size: 12px; font-weight: 600; }"
                    "QPushButton:hover { background: rgba(155,89,240,0.28); border-color: #9b59f0; color: #ffffff; }"
                )

