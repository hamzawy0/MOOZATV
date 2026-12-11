"""
MOOZATV custom widgets — Ultra-fast Rounded PosterCard (cached) & GlassPanel.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from urllib.parse import quote
import requests

from PySide6.QtCore import Qt, Signal, QObject, QSize, QVariantAnimation, QEasingCurve, QRect
from PySide6.QtGui import QPixmap, QImage, QPainter, QColor, QPainterPath, QFontMetrics
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QWidget,
    QPushButton, QScrollArea,
    QSplitter, QSplitterHandle,
)

from app.cache import media_cache
from app.custom_sources import custom_sources
from app.favorites import favorites
from app.history import watch_history
from app.i18n import i18n
from app.icons import svg_icon
from app.preferences import preferences
from app.ui_sound import play_hover_tick, play_select_tick


class _PosterSignal(QObject):
    loaded = Signal(bytes)
    loaded_img = Signal(object)


_SCALED_PIX_CACHE: OrderedDict[tuple[str, int, int, int], QPixmap] = OrderedDict()
_SCALED_PIX_LOCK = threading.Lock()
_MAX_SCALED_PIX = 650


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


def extract_meta_rating(meta: dict) -> str:
    """Extract clean numeric site/IMDb rating from meta fields, description, or cached website meta."""
    for key in ("imdbRating", "rating", "vote_average"):
        val = str(meta.get(key) or "").strip()
        if val and val.lower() not in ("0", "0.0", "none", "null", "n/a", "nan"):
            m = re.search(r"(\d+(?:\.\d+)?)", val)
            if m:
                try:
                    num = float(m.group(1))
                    if 0.5 <= num <= 10.0:
                        return f"{num:.1f}"
                except ValueError:
                    pass
    blob = f"{meta.get('releaseInfo', '')} {meta.get('description', '')}"
    m2 = re.search(r"(?:IMDb|تقييم|التقييم)\s*[:：\-]?\s*(\d+(?:\.\d+)?)", blob, re.IGNORECASE)
    if m2:
        try:
            num = float(m2.group(1))
            if 0.5 <= num <= 10.0:
                return f"{num:.1f}"
        except ValueError:
            pass
    iid = str(meta.get("id") or "")
    if iid:
        cached = media_cache.get_meta(str(meta.get("type") or "movie"), iid)
        if cached and cached is not meta:
            for key in ("imdbRating", "rating"):
                v2 = str(cached.get(key) or "").strip()
                m3 = re.search(r"(\d+(?:\.\d+)?)", v2)
                if m3:
                    try:
                        num = float(m3.group(1))
                        if 0.5 <= num <= 10.0:
                            return f"{num:.1f}"
                    except ValueError:
                        pass
    return ""


_RATING_CACHE: dict[str, str] = {}
_BACKDROP_CACHE: dict[str, str] = {}
_RATING_LOCK = threading.Lock()


def _query_cinemeta_entry(title: str, kind: str = "movie") -> tuple[str, str]:
    """Query Cinemeta catalog once and cache both IMDb rating and widescreen backdrop URL."""
    raw = str(title or "").strip()
    if not raw:
        return ("", "")
    clean = re.sub(r"\s*[\(\[].*?[\)\]]", " ", raw)
    clean = re.sub(r"\b(19|20)\d{2}\b", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean or not re.search(r"[A-Za-z]{2,}", clean):
        return ("", "")
    k = "series" if str(kind or "").lower() == "series" else "movie"
    cache_key = f"{k}:{clean.lower()}"
    with _RATING_LOCK:
        if cache_key in _RATING_CACHE:
            return (_RATING_CACHE[cache_key], _BACKDROP_CACHE.get(cache_key, ""))

    rating_found = ""
    backdrop_found = ""
    try:
        r = requests.get(
            f"https://v3-cinemeta.strem.io/catalog/{k}/top/search={quote(clean)}.json",
            timeout=5,
        )
        if r.ok:
            metas = (r.json() or {}).get("metas") or []
            cl = clean.lower()
            best = next((m for m in metas if str(m.get("name") or "").strip().lower() == cl), metas[0] if metas else None)
            if best:
                rv = str(best.get("imdbRating") or "").strip()
                m_num = re.search(r"(\d+(?:\.\d+)?)", rv)
                if m_num:
                    val = float(m_num.group(1))
                    if 0.5 <= val <= 10.0:
                        rating_found = f"{val:.1f}"
                backdrop_found = str(best.get("background") or "").strip()
    except Exception:
        pass

    with _RATING_LOCK:
        _RATING_CACHE[cache_key] = rating_found
        _BACKDROP_CACHE[cache_key] = backdrop_found
    return (rating_found, backdrop_found)


def lookup_public_rating(title: str, kind: str = "movie") -> str:
    """Resolve IMDb rating cleanly for foreign movies/series via Cinemeta public API (cached)."""
    return _query_cinemeta_entry(title, kind)[0]


def lookup_public_backdrop(title: str, kind: str = "movie") -> str:
    """Resolve crisp HD landscape backdrop artwork URL for foreign movies/series (cached)."""
    return _query_cinemeta_entry(title, kind)[1]


class PosterCard(QFrame):
    """Sleek larger WATCH IT / Apple TV rounded poster card with cached image loading."""

    clicked = Signal(dict)
    hovered = Signal(dict)
    favorite_toggled = Signal(dict, bool)

    CARD_W = 192
    CARD_H = 316
    IMG_W  = 184
    IMG_H  = 264

    @classmethod
    def apply_size_mode(cls, mode: str = "comfortable"):
        """Adjust global poster card proportions cleanly from Preferences."""
        if mode == "compact":
            cls.CARD_W, cls.CARD_H, cls.IMG_W, cls.IMG_H = 164, 274, 156, 224
        elif mode == "large":
            cls.CARD_W, cls.CARD_H, cls.IMG_W, cls.IMG_H = 220, 356, 212, 304
        else:
            cls.CARD_W, cls.CARD_H, cls.IMG_W, cls.IMG_H = 192, 316, 184, 264

    def __init__(self, meta: dict):
        self.apply_size_mode(str(preferences.get("poster_size", "comfortable")))
        super().__init__()
        self.meta = meta
        self.setObjectName("PosterCard")
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        is_new = bool(meta.get("_is_new")) or custom_sources.is_unread_item(str(meta.get("id", "")))
        self._is_new = is_new
        self._focus_css_on: bool | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 7, 4, 4)
        layout.setSpacing(6)

        if is_new:
            self.setStyleSheet(
                "QFrame#PosterCard { background: rgba(16, 185, 129, 0.14); border: 1.5px solid #10b981; border-radius: 16px; }"
                "QFrame#PosterCard:hover { background: rgba(16, 185, 129, 0.24); border: 2px solid #34d399; }"
            )

        img_h = self.IMG_H - (19 if is_new else 1)
        self._img_slot_w = self.IMG_W
        self._img_slot_h = img_h
        self._rest_rect = QRect(4, 7, self.IMG_W, img_h)
        self._hover_rect = QRect(0, 0, self.IMG_W + 8, img_h + 7)

        # Spacer preserves exact card grid/shelf alignment while _img_frame animates freely above it
        slot_spacer = QWidget()
        slot_spacer.setFixedSize(self.IMG_W, img_h)
        slot_spacer.setStyleSheet("background: transparent;")
        layout.addWidget(slot_spacer, 0, Qt.AlignmentFlag.AlignCenter)

        self._img_frame = QFrame(self)
        self._img_frame.setObjectName("PosterFocusFrame")
        self._img_frame.setGeometry(self._rest_rect)
        flay = QVBoxLayout(self._img_frame)
        flay.setContentsMargins(2, 2, 2, 2)
        flay.setSpacing(0)

        self.img_label = QLabel()
        self.img_label.setObjectName("PosterImage")
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_label.setScaledContents(True)
        self.img_label.setStyleSheet(
            "background: rgba(16, 19, 34, 0.72); border-radius: 13px; border: none; color: #6e7290; font-size: 22px;"
        )
        self.img_label.setText("◉")
        flay.addWidget(self.img_label)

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
        self.title_label = title
        if is_new:
            title.setStyleSheet("font-weight: 700; font-size: 13px; color: #a7f3d0; background: transparent;")
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setMaximumHeight(38)
        layout.addWidget(title)

        prov_name = str(meta.get("_provider_name") or "").strip()
        if prov_name:
            self.setFixedHeight(self.CARD_H + 16)
            self.provider_lbl = QLabel(prov_name)
            self.provider_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.provider_lbl.setStyleSheet("font-size: 10.5px; font-weight: 600; color: #94a3b8; background: transparent;")
            layout.addWidget(self.provider_lbl)

        # Optional watch progress bar on poster bottom edge (for Continue Watching)
        self._bar_bg = None
        iid = str(meta.get("id") or "")
        hist = watch_history._data.get(iid) if iid else None
        pct = meta.get("_progress_pct")
        if pct is None and hist and float(hist.get("pos", 0)) >= 10:
            dur = float(hist.get("duration", 0))
            pos = float(hist.get("pos", 0))
            pct = min(100, max(8, int((pos / dur) * 100))) if dur > 0 else 30
        if pct:
            bar_bg = QFrame(self._img_frame)
            bar_bg.setGeometry(12, img_h - 12, self.IMG_W - 24, 4)
            bar_bg.setStyleSheet("background: rgba(255,255,255,0.28); border-radius: 2px; border: none;")
            bar_fg = QFrame(bar_bg)
            fw = max(6, int((self.IMG_W - 24) * (pct / 100.0)))
            bar_fg.setGeometry(0, 0, fw, 4)
            bar_fg.setStyleSheet("background: #ef4444; border-radius: 2px; border: none;")
            self._bar_bg = bar_bg

        # Floating Favorite heart button at top-right corner inside zooming poster frame
        self.btn_fav = QPushButton(self._img_frame)
        self.btn_fav.setFixedSize(28, 28)
        self.btn_fav.move(self.IMG_W - 36, 8)
        self.btn_fav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav.clicked.connect(self._on_fav_clicked)
        self.sync_fav_icon()
        self.btn_fav.raise_()

        # Website / IMDb Rating pill badge at top-left corner inside zooming poster frame
        self.rating_badge = QLabel(self._img_frame)
        self.rating_badge.setStyleSheet(
            "background: rgba(12, 15, 20, 0.86); border: 1px solid rgba(251, 191, 36, 0.55);"
            "border-radius: 9px; padding: 2px 7px; color: #fbbf24; font-size: 11px; font-weight: 900;"
        )
        self.rating_badge.move(8, 8)
        self.set_rating(extract_meta_rating(meta))

        self._hover_prog: float = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_anim_step)
        self._apply_focus_visual(0.0)

        poster_url = meta.get("poster")
        if poster_url:
            self._load_poster(poster_url)

    def _on_hover_anim_step(self, val):
        self._apply_focus_visual(float(val))

    def _apply_focus_visual(self, p: float):
        self._hover_prog = p
        r0, r1 = self._rest_rect, self._hover_rect
        cur = QRect(
            round(r0.x() + (r1.x() - r0.x()) * p),
            round(r0.y() + (r1.y() - r0.y()) * p),
            round(r0.width() + (r1.width() - r0.width()) * p),
            round(r0.height() + (r1.height() - r0.height()) * p),
        )
        self._img_frame.setGeometry(cur)
        self.btn_fav.move(max(8, cur.width() - 36), 8)
        if self._bar_bg is not None:
            self._bar_bg.move(12, max(8, cur.height() - 12))

        want_css = (p > 0.08)
        if want_css != self._focus_css_on:
            self._focus_css_on = want_css
            if want_css:
                self._img_frame.setStyleSheet(
                    "QFrame#PosterFocusFrame { background: rgba(255,255,255,0.06);"
                    "border: 2px solid rgba(248, 250, 252, 235); border-radius: 15px; }"
                )
                if not self._is_new:
                    self.title_label.setStyleSheet("font-weight: 800; font-size: 12.5px; color: #ffffff; background: transparent;")
            else:
                if self._is_new:
                    self._img_frame.setStyleSheet(
                        "QFrame#PosterFocusFrame { background: transparent; border: 1.5px solid rgba(16,185,129,0.65); border-radius: 15px; }"
                    )
                else:
                    self._img_frame.setStyleSheet(
                        "QFrame#PosterFocusFrame { background: transparent; border: none; border-radius: 15px; }"
                    )
                if not self._is_new:
                    self.title_label.setStyleSheet("font-weight: 600; font-size: 13px; color: #e2e8f0; background: transparent;")

    def _animate_focus(self, focused: bool):
        target = 1.0 if focused else 0.0
        if preferences.get("reduce_motion", False):
            self._hover_anim.stop()
            self._apply_focus_visual(target)
            return
        self._hover_anim.stop()
        self._hover_anim.setDuration(110 if focused else 95)
        self._hover_anim.setStartValue(self._hover_prog)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def set_rating(self, rating: str):
        val = (rating or "").strip()
        if val:
            self.rating_badge.setText(f"★ {val}")
            self.rating_badge.adjustSize()
            self.rating_badge.show()
            self.rating_badge.raise_()
        else:
            self.rating_badge.hide()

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
            tw, th = self.IMG_W + 8, self._img_slot_h + 7
            pix = _round_pixmap(QPixmap.fromImage(img), tw, th, 13)
            self.img_label.setPixmap(pix)
            self.btn_fav.raise_()
            if self.rating_badge.isVisible():
                self.rating_badge.raise_()

    def _apply_qimage(self, url: str, img: QImage):
        if img.isNull():
            return
        try:
            tw, th = self.IMG_W + 8, self._img_slot_h + 7
            pix = _round_pixmap(QPixmap.fromImage(img), tw, th, 13)
            ck = (url, tw, th, 13)
            with _SCALED_PIX_LOCK:
                _SCALED_PIX_CACHE[ck] = pix
                _SCALED_PIX_CACHE.move_to_end(ck)
                while len(_SCALED_PIX_CACHE) > _MAX_SCALED_PIX:
                    _SCALED_PIX_CACHE.popitem(last=False)
            self.img_label.setPixmap(pix)
            self.btn_fav.raise_()
            if self.rating_badge.isVisible():
                self.rating_badge.raise_()
        except RuntimeError:
            pass

    def clear_new_highlight(self):
        if self._is_new:
            self._is_new = False
            self.meta["_is_new"] = False
            self.setStyleSheet("")
            if hasattr(self, "new_badge"):
                self.new_badge.hide()

    def _load_poster(self, url: str):
        tw, th = self.IMG_W + 8, self._img_slot_h + 7
        ck = (url, tw, th, 13)
        with _SCALED_PIX_LOCK:
            pix_hit = _SCALED_PIX_CACHE.get(ck)
            if pix_hit is not None:
                _SCALED_PIX_CACHE.move_to_end(ck)
                self.img_label.setPixmap(pix_hit)
                self.btn_fav.raise_()
                if self.rating_badge.isVisible():
                    self.rating_badge.raise_()
                return

        if media_cache.is_bad_url(url):
            return

        ram = media_cache.get_poster_ram(url)
        if ram is not None:
            img = QImage()
            if img.loadFromData(ram):
                self._apply_qimage(url, img)
                return

        sig = _PosterSignal(self)
        sig.loaded_img.connect(lambda im, u=url: self._apply_qimage(u, im))
        self._sig = sig

        def task():
            try:
                data = media_cache.fetch_poster(url)
                if not data:
                    return
                img = QImage()
                if img.loadFromData(data):
                    scaled = img.scaled(
                        tw, th,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    if scaled.width() > tw or scaled.height() > th:
                        sx = (scaled.width() - tw) // 2
                        sy = (scaled.height() - th) // 2
                        scaled = scaled.copy(sx, sy, tw, th)
                    sig.loaded_img.emit(scaled)
            except Exception:
                pass

        media_cache.poster_pool.submit(task)

    def enterEvent(self, event):
        self.raise_()
        self._animate_focus(True)
        play_hover_tick()
        self.hovered.emit(self.meta)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_focus(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            play_select_tick()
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
            "QPushButton { background: rgba(255, 255, 255, 0.10); border: 1px solid rgba(255, 255, 255, 0.18);"
            "border-radius: 10px; color: #f0f0f8; font-size: 13px; font-weight: 800; }"
            "QPushButton:hover { background: #eef2f6; color: #14171d; }"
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


def fit_sidebar_width(texts: list[str], font, min_w: int = 210, max_w: int = 440, pad: int = 56, default_w: int = 260) -> int:
    """Measure pixel width of the longest text item using QFontMetrics for auto-fit columns."""
    fm = QFontMetrics(font)
    max_px = max((fm.horizontalAdvance(str(t)) for t in texts if t), default=default_w - pad)
    return max(min_w, min(max_w, max_px + pad))


class _AutoFitHandle(QSplitterHandle):
    """QSplitterHandle that emits a double-click signal on its parent AutoFitSplitter."""

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            sp = self.splitter()
            if sp is not None and hasattr(sp, "handle_double_clicked"):
                idx = -1
                for i in range(1, sp.count()):
                    if sp.handle(i) is self:
                        idx = i
                        break
                sp.handle_double_clicked.emit(idx)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)


class AutoFitSplitter(QSplitter):
    """QSplitter supporting double-click on any divider handle to auto-fit column width to content."""

    handle_double_clicked = Signal(int)

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: QWidget | None = None):
        super().__init__(orientation, parent)
        self.setHandleWidth(6)
        self.setChildrenCollapsible(False)

    def createHandle(self) -> QSplitterHandle:
        return _AutoFitHandle(self.orientation(), self)


def make_clear_search_btn(line_edit, on_clear=None) -> QPushButton:
    """Create a sleek clickable '✕' button paired with a search input to clear everything."""
    btn = QPushButton("✕")
    btn.setObjectName("BackBtn")
    btn.setFixedSize(36, 36)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolTip(i18n.t("clear_search"))
    btn.setStyleSheet(
        "QPushButton { background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.14);"
        "border-radius: 10px; color: #cbd5e1; font-size: 13px; font-weight: 900; padding: 0; }"
        "QPushButton:hover { background: rgba(239,68,68,0.28); border-color: #ef4444; color: #ffffff; }"
    )

    def _clear():
        line_edit.clear()
        line_edit.setFocus()
        if callable(on_clear):
            on_clear()

    btn.clicked.connect(_clear)
    return btn


class ActiveProviderCard(QFrame):
    """Distinct highlighted box showing the currently running IPTV/Website provider with Switch & Star controls."""

    switch_clicked = Signal()
    star_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ActiveProviderCard")
        self.setStyleSheet(
            "QFrame#ActiveProviderCard {"
            "  background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 rgba(16,185,129,0.20), stop:1 rgba(52,211,153,0.06));"
            "  border: 1.5px solid rgba(52,211,153,0.82);"
            "  border-radius: 14px;"
            "}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 9)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_tag = QLabel(i18n.t("active_provider_hdr"))
        self.lbl_tag.setStyleSheet(
            "color: #6ee7b7; font-size: 10.5px; font-weight: 900; background: transparent; border: none;"
        )
        hdr.addWidget(self.lbl_tag, 1)

        self.btn_switch_pill = QPushButton(i18n.t("switch_short"))
        self.btn_switch_pill.setFixedHeight(22)
        self.btn_switch_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_switch_pill.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.12); border: 1px solid rgba(255,255,255,0.20);"
            "border-radius: 8px; padding: 1px 8px; color: #f8fafc; font-size: 10.5px; font-weight: 800; }"
            "QPushButton:hover { background: #eef2f6; color: #14171d; }"
        )
        self.btn_switch_pill.clicked.connect(self.switch_clicked.emit)
        hdr.addWidget(self.btn_switch_pill)

        self.btn_star = QPushButton("☆")
        self.btn_star.setFixedSize(26, 22)
        self.btn_star.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_star.setToolTip(i18n.t("star_provider"))
        self.btn_star.clicked.connect(self.star_clicked.emit)
        hdr.addWidget(self.btn_star)
        lay.addLayout(hdr)

        self.btn_source_switch = QPushButton("...")
        self.btn_source_switch.setMinimumHeight(30)
        self.btn_source_switch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_source_switch.setStyleSheet(
            "QPushButton { background: rgba(15,20,26,0.55); border: 1px solid rgba(255,255,255,0.12);"
            "border-radius: 9px; padding: 4px 10px; color: #ffffff; font-size: 13px; font-weight: 900; text-align: left; }"
            "QPushButton:hover { background: rgba(255,255,255,0.12); border-color: #6ee7b7; }"
        )
        self.btn_source_switch.clicked.connect(self.switch_clicked.emit)
        lay.addWidget(self.btn_source_switch)

    def set_provider_state(self, display_name: str, is_starred: bool = False, show_star: bool = True):
        self.btn_source_switch.setText(display_name or "...")
        self.btn_star.setVisible(show_star)
        self.btn_star.setText("★" if is_starred else "☆")
        self.btn_star.setStyleSheet(
            "QPushButton { background: rgba(250,204,21,0.22); border: 1px solid #facc15; border-radius: 7px; color: #facc15; font-size: 13px; font-weight: 900; padding: 0; }"
            if is_starred else
            "QPushButton { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14); border-radius: 7px; color: #cbd5e1; font-size: 13px; font-weight: 900; padding: 0; }"
            "QPushButton:hover { border-color: #facc15; color: #facc15; }"
        )

    def retranslate(self):
        self.lbl_tag.setText(i18n.t("active_provider_hdr"))
        self.btn_switch_pill.setText(i18n.t("switch_short"))
        self.btn_star.setToolTip(i18n.t("star_provider"))

