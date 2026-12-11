"""
MOOZATV — Netflix / Plex-Style Movie & Series Details Page.
Features:
  - Full vertical scroll so Poster, Synopsis, Cast, Seasons, and Episodes never crush or overlap.
  - Side-by-side Glass Hero Card (200x290 rounded poster, metadata badges, genre chips, full synopsis,
    smart Watch / Resume Episode button, Favorites button).
  - Cast & Stars horizontal shelf with circular actor headshots (auto-enriched via TVMaze / Cinemeta
    + Arabic description cast parser).
  - Season selector tabs, live episode search, Asc/Desc sort toggle, and rich Episode cards with
    16:9 thumbnails, watch-progress bars, and 1-click playback.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from PySide6.QtCore import Qt, Signal, QSize, QObject, QUrl
from PySide6.QtGui import QImage, QPixmap, QPainter, QLinearGradient, QColor, QFont, QPainterPath, QDesktopServices
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame, QProgressBar, QSizePolicy,
)

from app.cache import media_cache
from app.client import run_async
from app.favorites import favorites
from app.history import watch_history
from app.home_page import HorizontalShelfScroll
from app.i18n import i18n
from app.icons import svg_icon
from app.widgets import _round_pixmap, clean_genre_label


_ENRICH_CACHE: dict[str, dict] = {}

_AR_STRIP_RE = re.compile(
    r"\b(?:مشاهدة|مشاهده|تحميل|مسلسل|فيلم|انمي|أنمي|برنامج|مترجم|مدبلج|كامل|اون\s*لاين|أون\s*لاين|"
    r"بجودة\s*عالية|جودة\s*عالية|الموسم\s*\S+|جزء\s*\S+|حلقات|HD|FHD|4K|WEB-DL|BluRay|1080p|720p)\b",
    flags=re.IGNORECASE,
)


class _ImgSignal(QObject):
    loaded = Signal(bytes)


def _bind_async_image(owner: QWidget, lbl: QLabel, url: str, w: int, h: int, radius: int):
    if not url:
        return

    def apply_bytes(data: bytes):
        img = QImage()
        if img.loadFromData(data) and img.width() >= 8:
            lbl.setText("")
            lbl.setPixmap(_round_pixmap(QPixmap.fromImage(img), w, h, radius))

    cached = media_cache.get_poster_cached(url)
    if cached is not None:
        apply_bytes(cached)
        return

    sig = _ImgSignal(owner)
    sig.loaded.connect(apply_bytes)
    if not hasattr(owner, "_img_sigs"):
        owner._img_sigs = []
    owner._img_sigs.append(sig)

    def task():
        try:
            d = media_cache.fetch_poster(url)
            if d:
                sig.loaded.emit(d)
        except Exception:
            pass

    media_cache.poster_pool.submit(task)


def _render_avatar_initials(name: str, sz: int = 68) -> QPixmap:
    """Render a crisp circular gradient avatar with actor initials."""
    parts = [p for p in re.split(r"\s+", (name or "?").strip()) if p]
    if len(parts) >= 2:
        initials = (parts[0][0] + parts[-1][0]).upper()
    elif parts:
        initials = parts[0][:2].upper()
    else:
        initials = "★"

    palettes = [
        ("#7c3aed", "#4f46e5"),
        ("#e11d48", "#9333ea"),
        ("#0ea5e9", "#2563eb"),
        ("#10b981", "#059669"),
        ("#f59e0b", "#ea580c"),
    ]
    c1, c2 = palettes[sum(ord(c) for c in name) % len(palettes)]

    dpr = 2.0
    px = int(sz * dpr)
    pix = QPixmap(px, px)
    pix.fill(Qt.GlobalColor.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    path = QPainterPath()
    path.addEllipse(2, 2, px - 4, px - 4)
    p.setClipPath(path)

    grad = QLinearGradient(0, 0, px, px)
    grad.setColorAt(0.0, QColor(c1))
    grad.setColorAt(1.0, QColor(c2))
    p.fillRect(0, 0, px, px, grad)

    p.setClipping(False)
    p.setPen(QColor(255, 255, 255, 70))
    p.drawEllipse(2, 2, px - 4, px - 4)

    font = QFont("Segoe UI", int(18 * dpr), QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    p.drawText(0, 0, px, px, Qt.AlignmentFlag.AlignCenter, initials)
    p.end()
    pix.setDevicePixelRatio(dpr)
    return pix


def _clean_lookup_title(raw_title: str) -> str:
    t = raw_title or ""
    t = re.sub(r"\[[^\]]*\]|\([^\)]*\)", " ", t)
    t = re.sub(r"\b(19|20)\d{2}\b", " ", t)
    t = re.sub(r"\bS\d{1,2}(?:E\d{1,3})?\b", " ", t, flags=re.IGNORECASE)
    t = _AR_STRIP_RE.sub(" ", t)
    t = re.sub(r"[-_:–—|•]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _extract_cast_from_description(desc: str) -> list[dict]:
    """Parse actor names mentioned inside Arabic or English descriptions."""
    if not desc:
        return []
    patterns = [
        r"(?:بطولة|تمثيل|بطوله|يشارك في البطولة|نجوم العمل)\s*[:：\-]?\s*([^\n.،؛]{5,180}(?:[،,][^\n.]{2,60}){0,8})",
        r"(?:Starring|Cast)\s*[:：\-]\s*([^\n.]{5,200})",
    ]
    for pat in patterns:
        m = re.search(pat, desc, flags=re.IGNORECASE)
        if m:
            chunk = m.group(1)
            chunk = re.split(r"(?:\bتدور\b|\bقصة\b|\bحيث\b|\bوتدور\b|\bإخراج\b|\bتأليف\b)", chunk)[0]
            raw_names = re.split(r"[،,؛/•|-]|\s+و(?=[أإآابجحخدذرزسشصضطظعغفقكلمنهوي])", chunk)
            actors = []
            seen = set()
            for n in raw_names:
                clean = n.strip(" .،:：-()[]«»\"'")
                if 3 <= len(clean) <= 36 and len(clean.split()) <= 4 and clean.lower() not in seen:
                    seen.add(clean.lower())
                    actors.append({"name": clean, "role": "", "photo": ""})
            if actors:
                return actors[:14]
    return []


def _fetch_json_url(url: str, timeout: float = 4.0) -> object:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 MOOZATV/2.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def enrich_public_metadata(title: str, item_type: str = "movie") -> dict:
    """Query free public TVMaze / Stremio Cinemeta APIs for Cast headshots, Plot, Director, Rating, Trailer & Backdrop."""
    q = _clean_lookup_title(title)
    if len(q) < 2:
        return {}
    ck = f"{item_type}::{q.lower()}"
    if ck in _ENRICH_CACHE:
        return _ENRICH_CACHE[ck]

    result: dict = {
        "cast": [], "genres": [], "imdbRating": "", "year": "",
        "runtime": "", "director": [], "description": "", "background": "", "trailer": "",
    }

    # 1. Try TVMaze for series/shows (gives real actor headshot photos + character names + plot!)
    if item_type in ("series", "anime", "tv"):
        try:
            u = f"https://api.tvmaze.com/singlesearch/shows?q={urllib.parse.quote(q)}&embed=cast"
            data = _fetch_json_url(u, timeout=3.8)
            if isinstance(data, dict) and data.get("name"):
                q_lat = re.sub(r"[^a-z0-9]", "", q.lower())
                d_lat = re.sub(r"[^a-z0-9]", "", str(data.get("name", "")).lower())
                if (not q_lat) or (q_lat in d_lat or d_lat in q_lat):
                    rating = (data.get("rating") or {}).get("average")
                    if rating:
                        result["imdbRating"] = str(rating)
                    if data.get("genres"):
                        result["genres"] = list(data["genres"])
                    if data.get("premiered"):
                        result["year"] = str(data["premiered"])[:4]
                    if data.get("runtime"):
                        result["runtime"] = f"{data['runtime']} min"
                    if data.get("summary"):
                        result["description"] = re.sub(r"<[^>]+>", " ", str(data["summary"])).strip()
                    img_d = data.get("image") or {}
                    if img_d.get("original"):
                        result["background"] = str(img_d["original"])
                    emb_cast = ((data.get("_embedded") or {}).get("cast")) or []
                    for c in emb_cast[:16]:
                        person = c.get("person") or {}
                        char = c.get("character") or {}
                        img = (person.get("image") or {}).get("medium") or (person.get("image") or {}).get("original") or ""
                        if person.get("name"):
                            result["cast"].append({
                                "name": str(person["name"]),
                                "role": str(char.get("name") or ""),
                                "photo": str(img),
                            })
        except Exception:
            pass

    # 2. Query Stremio Cinemeta for Movies or missing metadata (director, synopsis, rating, trailer, backdrop, cast)
    need_cm = (
        not result["cast"] or not result["director"] or not result["description"]
        or not result["imdbRating"] or not result["runtime"] or not result["genres"]
    )
    if need_cm:
        ctype = "series" if item_type in ("series", "anime") else "movie"
        try:
            su = f"https://v3-cinemeta.strem.io/catalog/{ctype}/top/search={urllib.parse.quote(q)}.json"
            sdata = _fetch_json_url(su, timeout=3.8)
            metas = (sdata.get("metas") if isinstance(sdata, dict) else None) or []
            if metas:
                top = metas[0]
                imdb_id = top.get("imdb_id") or top.get("id")
                if imdb_id:
                    mu = f"https://v3-cinemeta.strem.io/meta/{ctype}/{urllib.parse.quote(str(imdb_id))}.json"
                    mdata = _fetch_json_url(mu, timeout=3.8)
                    m = (mdata.get("meta") if isinstance(mdata, dict) else None) or {}
                    if m.get("imdbRating") and not result["imdbRating"]:
                        result["imdbRating"] = str(m["imdbRating"])
                    if m.get("genres") and not result["genres"]:
                        result["genres"] = list(m["genres"])
                    if m.get("releaseInfo") and not result["year"]:
                        result["year"] = str(m["releaseInfo"])
                    if m.get("runtime") and not result["runtime"]:
                        result["runtime"] = str(m["runtime"])
                    if m.get("description") and not result["description"]:
                        result["description"] = str(m["description"])
                    if m.get("background") and not result["background"]:
                        result["background"] = str(m["background"])
                    if m.get("director") and not result["director"]:
                        dval = m["director"]
                        result["director"] = [str(d) for d in (dval if isinstance(dval, list) else [dval]) if d]
                    trs = m.get("trailers") or m.get("trailerStreams") or []
                    if trs and isinstance(trs, list) and not result["trailer"]:
                        t0 = trs[0] or {}
                        src = str(t0.get("source") or t0.get("ytId") or "")
                        if src:
                            result["trailer"] = src
                    if not result["cast"]:
                        for actor in (m.get("cast") or [])[:16]:
                            result["cast"].append({"name": str(actor), "role": "", "photo": ""})
        except Exception:
            pass

    _ENRICH_CACHE[ck] = result
    return result


# ═══════════════════════════════════════════════════════════════════════════
#  Actor Card (Cast & Stars Shelf)
# ═══════════════════════════════════════════════════════════════════════════
class ActorCard(QFrame):
    """Compact glass card displaying an actor's circular photo, name, and character."""

    def __init__(self, actor: dict):
        super().__init__()
        self.setObjectName("ActorCard")
        self.setFixedSize(122, 152)
        self.setStyleSheet(
            "QFrame#ActorCard {"
            "  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.12), stop:0.25 rgba(44,50,62,0.62), stop:1 rgba(26,30,39,0.74));"
            "  border: 1px solid rgba(255, 255, 255, 0.18);"
            "  border-top: 1px solid rgba(255, 255, 255, 0.30);"
            "  border-radius: 18px;"
            "}"
            "QFrame#ActorCard:hover {"
            "  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.22), stop:0.3 rgba(66,76,94,0.78), stop:1 rgba(38,44,56,0.86));"
            "  border: 1.5px solid rgba(255, 255, 255, 0.65);"
            "}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(5)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        name = str(actor.get("name") or "")
        role = str(actor.get("role") or "")
        photo = str(actor.get("photo") or "")

        avatar = QLabel()
        avatar.setFixedSize(68, 68)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setPixmap(_render_avatar_initials(name, 68))
        avatar.setStyleSheet("background: transparent; border: none;")
        if photo:
            _bind_async_image(self, avatar, photo, 68, 68, 34)
        lay.addWidget(avatar, 0, Qt.AlignmentFlag.AlignHCenter)

        lbl_name = QLabel(name)
        lbl_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_name.setWordWrap(True)
        lbl_name.setMaximumHeight(34)
        lbl_name.setStyleSheet("font-size: 12px; font-weight: 700; color: #f1f5f9; background: transparent;")
        lay.addWidget(lbl_name)

        if role:
            lbl_role = QLabel(role)
            lbl_role.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_role.setWordWrap(True)
            lbl_role.setMaximumHeight(26)
            lbl_role.setStyleSheet("font-size: 10.5px; font-weight: 600; color: #c4b5fd; background: transparent;")
            lay.addWidget(lbl_role)


class _BackdropHeroFrame(QFrame):
    """WATCH IT-style full-bleed atmospheric backdrop card with cinematic gradient scrim."""

    def __init__(self):
        super().__init__()
        self._backdrop_pix: QPixmap | None = None
        self.setObjectName("DetailsHeroCard")
        self.setMinimumHeight(336)

    def set_backdrop(self, data: bytes | None):
        if data:
            img = QImage()
            if img.loadFromData(data) and img.width() >= 16:
                self._backdrop_pix = QPixmap.fromImage(img)
                self.update()
                return
        self._backdrop_pix = None
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = self.rect()
        path = QPainterPath()
        path.addRoundedRect(rect.x(), rect.y(), rect.width(), rect.height(), 22, 22)
        p.setClipPath(path)

        if self._backdrop_pix and not self._backdrop_pix.isNull():
            scaled = self._backdrop_pix.scaled(
                rect.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - rect.width()) // 2)
            sy = max(0, (scaled.height() - rect.height()) // 3)
            p.drawPixmap(0, 0, scaled, sx, sy, rect.width(), rect.height())

            # Directional cinematic scrim so text is crisp while art shines through
            horiz = QLinearGradient(0, 0, rect.width(), 0)
            if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
                horiz.setColorAt(0.0, QColor(8, 10, 20, 95))
                horiz.setColorAt(0.45, QColor(8, 10, 20, 175))
                horiz.setColorAt(1.0, QColor(8, 10, 20, 242))
            else:
                horiz.setColorAt(0.0, QColor(8, 10, 20, 242))
                horiz.setColorAt(0.55, QColor(8, 10, 20, 175))
                horiz.setColorAt(1.0, QColor(8, 10, 20, 95))
            p.fillRect(rect, horiz)

            vert = QLinearGradient(0, 0, 0, rect.height())
            vert.setColorAt(0.0, QColor(8, 10, 20, 70))
            vert.setColorAt(0.75, QColor(8, 10, 20, 145))
            vert.setColorAt(1.0, QColor(8, 10, 20, 232))
            p.fillRect(rect, vert)
        else:
            bg = QLinearGradient(0, 0, rect.width(), rect.height())
            bg.setColorAt(0.0, QColor(24, 20, 48, 220))
            bg.setColorAt(1.0, QColor(10, 12, 24, 235))
            p.fillRect(rect, bg)

        p.setClipping(False)
        # Liquid Glass subtle top-edge specular highlight glaze
        glaze = QLinearGradient(0, 0, 0, 42)
        glaze.setColorAt(0.0, QColor(255, 255, 255, 42))
        glaze.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(rect.adjusted(2, 1, -2, -(rect.height() - 42)), glaze)

        p.setPen(QColor(255, 255, 255, 62))
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 22, 22)
        p.end()


# ═══════════════════════════════════════════════════════════════════════════
#  Episode Card (WATCH IT / Netflix Horizontal Episode Row)
# ═══════════════════════════════════════════════════════════════════════════
class EpisodeCard(QFrame):
    """Rich WATCH IT episode row with large 16:9 thumbnail, bold episode #, Watching Now pill & progress."""

    clicked_play = Signal()
    clicked_download = Signal()

    def __init__(self, ep: dict, norm_season: int, ep_num: int, fallback_poster: str = "", is_active: bool = False):
        super().__init__()
        self.ep = ep
        self.setObjectName("EpisodeCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(130)

        border_col = "#ffffff" if is_active else "rgba(255, 255, 255, 0.16)"
        border_w = "2px" if is_active else "1px"
        bg_col = (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:1 rgba(48,56,70,0.78))"
            if is_active
            else "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.09), stop:0.22 rgba(26,31,42,0.68), stop:1 rgba(16,19,27,0.78))"
        )
        self.setStyleSheet(
            f"QFrame#EpisodeCard {{ background: {bg_col}; border: {border_w} solid {border_col}; border-top: 1px solid rgba(255,255,255,0.28); border-radius: 18px; }}"
            "QFrame#EpisodeCard:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:1 rgba(48,55,68,0.82)); border: 2px solid rgba(255, 255, 255, 0.85); }"
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 18, 10)
        row.setSpacing(18)

        # 1. Large 16:9 WATCH IT Thumbnail with bold corner Episode # & Watching Now pill
        thumb_wrap = QLabel(f"E{ep_num:02d}")
        thumb_wrap.setFixedSize(204, 114)
        thumb_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb_wrap.setStyleSheet(
            "background: rgba(15, 18, 34, 0.90); border: 1.5px solid "
            + ("#ffffff;" if is_active else "rgba(255,255,255,0.16);")
            + " border-radius: 12px; color: #e2e8f0; font-size: 20px; font-weight: 900;"
        )
        thumb_url = ep.get("thumbnail") or fallback_poster
        if thumb_url:
            _bind_async_image(self, thumb_wrap, str(thumb_url), 204, 114, 12)

        num_badge = QLabel(str(ep_num), thumb_wrap)
        num_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        num_badge.setMinimumWidth(34)
        num_badge.setStyleSheet(
            "background: rgba(8, 10, 20, 0.78); color: #ffffff; font-size: 22px; font-weight: 900;"
            "border-radius: 8px; padding: 0px 8px;"
        )
        num_badge.adjustSize()
        num_badge.move(10, 114 - num_badge.height() - 8)
        num_badge.raise_()

        if is_active:
            now_lbl = QLabel(i18n.t("ext_watching_now"), thumb_wrap)
            now_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            now_lbl.setStyleSheet(
                "background: rgba(8, 10, 20, 0.76); color: #ffffff; border: 1px solid rgba(255,255,255,0.45);"
                "border-radius: 10px; font-size: 12px; font-weight: 800; padding: 4px 12px;"
            )
            now_lbl.adjustSize()
            now_lbl.move((204 - now_lbl.width()) // 2, (114 - now_lbl.height()) // 2)
            now_lbl.raise_()

        row.addWidget(thumb_wrap)

        # 2. Episode Title + Storyline + Progress Bar
        mid = QVBoxLayout()
        mid.setSpacing(6)
        mid.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        raw_title = (ep.get("title") or ep.get("name") or "").strip()
        ep_head = raw_title if raw_title else f"{i18n.t('episodes')} {ep_num}"
        if str(ep_num) not in ep_head[:12] and "الحلقة" not in ep_head[:12]:
            ep_head = f"{i18n.t('episodes')} {ep_num}  •  {ep_head}"

        lbl_title = QLabel(ep_head)
        lbl_title.setWordWrap(True)
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #ffffff; background: transparent;")
        mid.addWidget(lbl_title)

        overview = (ep.get("overview") or ep.get("description") or "").strip()
        if overview:
            lbl_ov = QLabel(overview[:165] + ("…" if len(overview) > 165 else ""))
            lbl_ov.setWordWrap(True)
            lbl_ov.setStyleSheet("font-size: 13px; color: #cbd5e1; line-height: 1.4; background: transparent;")
            mid.addWidget(lbl_ov)

        ep_id = str(ep.get("id") or "")
        hist_entry = watch_history._data.get(ep_id) if ep_id else None
        if hist_entry and float(hist_entry.get("pos", 0)) >= 10:
            pos = float(hist_entry.get("pos", 0))
            dur = float(hist_entry.get("duration", 0))
            pct = min(100, max(4, int((pos / dur) * 100))) if dur > 0 else 35
            prog = QProgressBar()
            prog.setFixedHeight(5)
            prog.setMaximumWidth(320)
            prog.setRange(0, 100)
            prog.setValue(pct)
            prog.setTextVisible(False)
            prog.setStyleSheet(
                "QProgressBar { background: rgba(255,255,255,0.16); border: none; border-radius: 2px; }"
                "QProgressBar::chunk { background: #ef4444; border-radius: 2px; }"
            )
            mid.addWidget(prog)

        row.addLayout(mid, 1)

        # 3. Runtime / Date + Crisp Play Button
        right_col = QVBoxLayout()
        right_col.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_col.setSpacing(8)
        released = str(ep.get("released") or "")[:10]
        if released:
            lbl_rel = QLabel(released)
            lbl_rel.setStyleSheet("font-size: 12px; font-weight: 700; color: #94a3b8; background: transparent;")
            right_col.addWidget(lbl_rel, 0, Qt.AlignmentFlag.AlignCenter)

        btn_play = QPushButton()
        btn_play.setIcon(svg_icon("play", "#0b0f19", 18))
        btn_play.setIconSize(QSize(18, 18))
        btn_play.setFixedSize(44, 44)
        btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_play.setStyleSheet(
            "QPushButton { background: #ffffff; border: none; border-radius: 22px; }"
            "QPushButton:hover { background: #e2e8f0; }"
        )
        btn_play.clicked.connect(self.clicked_play.emit)
        right_col.addWidget(btn_play, 0, Qt.AlignmentFlag.AlignCenter)

        btn_ep_dl = QPushButton()
        btn_ep_dl.setIcon(svg_icon("download", "#eef2f6", 15))
        btn_ep_dl.setIconSize(QSize(15, 15))
        btn_ep_dl.setFixedSize(36, 36)
        btn_ep_dl.setToolTip(i18n.t("download"))
        btn_ep_dl.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ep_dl.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.22); border-radius: 18px; }"
            "QPushButton:hover { background: #10b981; border-color: #34d399; }"
        )
        btn_ep_dl.clicked.connect(self.clicked_download.emit)
        right_col.addWidget(btn_ep_dl, 0, Qt.AlignmentFlag.AlignCenter)
        row.addLayout(right_col)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked_play.emit()
        super().mousePressEvent(event)


# ═══════════════════════════════════════════════════════════════════════════
#  Main Netflix / Plex Details Page
# ═══════════════════════════════════════════════════════════════════════════
class DetailsPage(QWidget):
    """Scrollable Netflix/Plex Details & Episodes Page."""

    back_requested = Signal()
    play_direct_requested = Signal()
    download_direct_requested = Signal()
    episode_selected = Signal(dict, list, int)  # (ep_dict, ordered_episodes, ep_index)
    episode_download_requested = Signal(dict)
    favorite_toggled = Signal()

    def __init__(self):
        super().__init__()
        self._meta: dict = {}
        self._item_token: int = 0
        self._ordered_episodes: list[dict] = []
        self._seasons_map: dict[int, list[tuple[int, int, dict]]] = {}  # season -> [(ep_num, global_idx, ep)]
        self._active_season: int = 1
        self._sort_desc: bool = False
        self._target_ep_idx: int = 0
        self._cast_list: list[dict] = []
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Sticky Top Bar (Back Button + Breadcrumb Pill) ───────────────
        top_bar = QWidget()
        top_bar.setFixedHeight(48)
        top_bar.setStyleSheet("background: rgba(8, 10, 22, 0.55); border-bottom: 1px solid rgba(255,255,255,0.08);")
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(14, 6, 16, 6)
        tb.setSpacing(12)

        back_wrap = QWidget()
        back_wrap.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        bw = QHBoxLayout(back_wrap)
        bw.setContentsMargins(0, 0, 0, 0)
        self.btn_back_browse = QPushButton("←  " + i18n.t("back_to_browse"))
        self.btn_back_browse.setObjectName("BackBtn")
        self.btn_back_browse.setMinimumWidth(112)
        self.btn_back_browse.setFixedHeight(34)
        self.btn_back_browse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back_browse.clicked.connect(self.back_requested.emit)
        bw.addWidget(self.btn_back_browse)
        tb.addWidget(back_wrap)

        self.det_type_pill = QLabel("📺 MOOZATV")
        self.det_type_pill.setStyleSheet("color: #c4b5fd; font-size: 12.5px; font-weight: 700; background: transparent;")
        tb.addWidget(self.det_type_pill, 1)
        root.addWidget(top_bar)

        # ── Full-Page Smooth Vertical ScrollArea ─────────────────────────
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(24, 18, 24, 30)
        self.body_lay.setSpacing(22)
        self.body_lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 1. Cinematic WATCH IT Backdrop Hero Card
        self.hero_card = _BackdropHeroFrame()
        hero_row = QHBoxLayout(self.hero_card)
        hero_row.setContentsMargins(28, 24, 28, 24)
        hero_row.setSpacing(28)

        # Poster Column
        self.det_poster = QLabel("🎬")
        self.det_poster.setFixedSize(205, 296)
        self.det_poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.det_poster.setStyleSheet(
            "background: rgba(255,255,255,0.06); border-radius: 16px;"
            "border: 1px solid rgba(255,255,255,0.22); font-size: 42px; color: #94a3b8;"
        )
        hero_row.addWidget(self.det_poster, 0, Qt.AlignmentFlag.AlignTop)

        # Info Column
        info_col = QVBoxLayout()
        info_col.setSpacing(11)
        info_col.setAlignment(Qt.AlignmentFlag.AlignTop)

        hdr_meta_row = QHBoxLayout()
        hdr_meta_row.setContentsMargins(0, 0, 0, 0)
        hdr_meta_row.setSpacing(12)
        self.det_title = QLabel()
        self.det_title.setWordWrap(True)
        self.det_title.setStyleSheet("font-size: 32px; font-weight: 900; color: #ffffff; background: transparent;")
        hdr_meta_row.addWidget(self.det_title, 1)

        self.det_provider_pill = QLabel("")
        self.det_provider_pill.setStyleSheet(
            "background: rgba(255,255,255,0.12); border: 1px solid rgba(255,255,255,0.24);"
            "border-radius: 10px; padding: 4px 12px; color: #f1f5f9; font-size: 11.5px; font-weight: 800;"
        )
        self.det_provider_pill.hide()
        hdr_meta_row.addWidget(self.det_provider_pill, 0, Qt.AlignmentFlag.AlignTop)
        info_col.addLayout(hdr_meta_row)

        # Badges Row (Rating / 10 • Genres • Runtime • Year • Seasons/Episodes)
        self.badges_wrap = QWidget()
        self.badges_lay = QHBoxLayout(self.badges_wrap)
        self.badges_lay.setContentsMargins(0, 0, 0, 0)
        self.badges_lay.setSpacing(8)
        info_col.addWidget(self.badges_wrap)

        # Genre Chips Row
        self.genres_wrap = QWidget()
        self.genres_lay = QHBoxLayout(self.genres_wrap)
        self.genres_lay.setContentsMargins(0, 0, 0, 0)
        self.genres_lay.setSpacing(6)
        self.genres_wrap.hide()
        info_col.addWidget(self.genres_wrap)

        # Storyline / Synopsis
        self.det_desc = QLabel()
        self.det_desc.setWordWrap(True)
        self.det_desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.det_desc.setStyleSheet(
            "font-size: 14.5px; color: #eef2f8; line-height: 1.55; background: transparent; padding: 2px 0;"
        )
        info_col.addWidget(self.det_desc)

        # Director credit line (just like Morph IPTV card)
        self.det_director = QLabel("")
        self.det_director.setWordWrap(True)
        self.det_director.setStyleSheet(
            "font-size: 13px; font-weight: 700; color: #cbd5e1; background: transparent;"
        )
        self.det_director.hide()
        info_col.addWidget(self.det_director)

        info_col.addSpacing(6)

        # Action Buttons Row (Liquid Glass Pills: White Play + Trailer + Episodes + Favorites + Download)
        act_row = QHBoxLayout()
        act_row.setSpacing(10)

        self.btn_watch = QPushButton(i18n.t("watch_from_start"))
        self.btn_watch.setMinimumWidth(190)
        self.btn_watch.setFixedHeight(46)
        self.btn_watch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_watch.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #dde6f2);"
            "border: 1px solid #ffffff; border-radius: 22px;"
            "padding: 8px 24px; color: #0f172a; font-size: 14px; font-weight: 900; }"
            "QPushButton:hover { background: #ffffff; }"
        )
        self.btn_watch.clicked.connect(self._on_primary_watch_clicked)
        act_row.addWidget(self.btn_watch)

        self._trailer_url: str = ""
        self.btn_trailer = QPushButton("▶  " + i18n.t("trailer"))
        self.btn_trailer.setFixedHeight(46)
        self.btn_trailer.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_trailer.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:0.25 rgba(48,55,68,0.72), stop:1 rgba(28,33,43,0.82));"
            "border: 1px solid rgba(255,255,255,0.26); border-top: 1px solid rgba(255,255,255,0.42);"
            "border-radius: 22px; padding: 8px 18px; color: #ffffff; font-size: 13.5px; font-weight: 800; }"
            "QPushButton:hover { background: rgba(239,68,68,0.34); border-color: #f87171; }"
        )
        self.btn_trailer.clicked.connect(self._open_trailer)
        act_row.addWidget(self.btn_trailer)

        self.btn_jump_episodes = QPushButton("  " + i18n.t("episodes"))
        self.btn_jump_episodes.setIcon(svg_icon("episodes", "#ffffff", 18))
        self.btn_jump_episodes.setIconSize(QSize(18, 18))
        self.btn_jump_episodes.setFixedHeight(46)
        self.btn_jump_episodes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_jump_episodes.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:0.25 rgba(48,55,68,0.72), stop:1 rgba(28,33,43,0.82));"
            "border: 1px solid rgba(255,255,255,0.26); border-top: 1px solid rgba(255,255,255,0.42);"
            "border-radius: 22px; padding: 8px 18px; color: #ffffff; font-size: 13.5px; font-weight: 800; }"
            "QPushButton:hover { background: rgba(255,255,255,0.26); }"
        )
        self.btn_jump_episodes.clicked.connect(lambda: self.scroll.ensureWidgetVisible(self.episodes_section))
        self.btn_jump_episodes.hide()
        act_row.addWidget(self.btn_jump_episodes)

        self.btn_fav_detail = QPushButton(i18n.t("add_short"))
        self.btn_fav_detail.setMinimumWidth(148)
        self.btn_fav_detail.setFixedHeight(46)
        self.btn_fav_detail.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav_detail.clicked.connect(self._toggle_favorite)
        act_row.addWidget(self.btn_fav_detail)

        self.btn_dl_detail = QPushButton("  " + i18n.t("download").replace("⬇ ", ""))
        self.btn_dl_detail.setIcon(svg_icon("download", "#ffffff", 18))
        self.btn_dl_detail.setIconSize(QSize(18, 18))
        self.btn_dl_detail.setFixedHeight(46)
        self.btn_dl_detail.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dl_detail.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(52,211,153,0.28), stop:1 rgba(16,185,129,0.20));"
            "border: 1px solid rgba(52,211,153,0.55); border-top: 1px solid rgba(110,231,183,0.75);"
            "border-radius: 22px; padding: 8px 18px; color: #ffffff; font-size: 13.5px; font-weight: 800; }"
            "QPushButton:hover { background: rgba(16,185,129,0.42); border-color: #6ee7b7; }"
        )
        self.btn_dl_detail.clicked.connect(self._on_primary_download_clicked)
        act_row.addWidget(self.btn_dl_detail)

        act_row.addStretch(1)
        info_col.addLayout(act_row)
        hero_row.addLayout(info_col, 1)

        self.body_lay.addWidget(self.hero_card)

        # 2. Cast & Stars Horizontal Strip
        self.cast_section = QFrame()
        self.cast_section.setStyleSheet("background: transparent; border: none;")
        cast_v = QVBoxLayout(self.cast_section)
        cast_v.setContentsMargins(0, 0, 0, 0)
        cast_v.setSpacing(10)

        cast_hdr = QHBoxLayout()
        self.lbl_cast_hdr = QLabel("⭐  " + i18n.t("cast_crew"))
        self.lbl_cast_hdr.setStyleSheet("font-size: 17px; font-weight: 800; color: #f8fafc; background: transparent;")
        cast_hdr.addWidget(self.lbl_cast_hdr, 1)

        btn_c_left = QPushButton("◀")
        btn_c_left.setObjectName("BackBtn")
        btn_c_left.setFixedSize(32, 30)
        btn_c_right = QPushButton("▶")
        btn_c_right.setObjectName("BackBtn")
        btn_c_right.setFixedSize(32, 30)
        cast_hdr.addWidget(btn_c_left)
        cast_hdr.addWidget(btn_c_right)
        cast_v.addLayout(cast_hdr)

        self.cast_scroll = HorizontalShelfScroll()
        self.cast_scroll.setWidgetResizable(True)
        self.cast_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.cast_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cast_scroll.setFixedHeight(170)

        btn_c_left.clicked.connect(lambda: self.cast_scroll.horizontalScrollBar().setValue(self.cast_scroll.horizontalScrollBar().value() - 360))
        btn_c_right.clicked.connect(lambda: self.cast_scroll.horizontalScrollBar().setValue(self.cast_scroll.horizontalScrollBar().value() + 360))

        self.cast_container = QWidget()
        self.cast_lay = QHBoxLayout(self.cast_container)
        self.cast_lay.setContentsMargins(2, 2, 2, 6)
        self.cast_lay.setSpacing(12)
        self.cast_lay.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.cast_scroll.setWidget(self.cast_container)
        cast_v.addWidget(self.cast_scroll)
        self.cast_section.hide()
        self.body_lay.addWidget(self.cast_section)

        # 3. Seasons & Episodes Section
        self.episodes_section = QFrame()
        self.episodes_section.setStyleSheet("background: transparent; border: none;")
        ep_v = QVBoxLayout(self.episodes_section)
        ep_v.setContentsMargins(0, 0, 0, 0)
        ep_v.setSpacing(12)

        # Top Episodes Toolbar: Title + Count | Season Pills | Search | Sort
        ep_top = QHBoxLayout()
        ep_top.setSpacing(10)

        self.lbl_ep_hdr = QLabel(i18n.t("episodes"))
        self.lbl_ep_hdr.setStyleSheet("font-size: 18px; font-weight: 800; color: #f8fafc; background: transparent;")
        ep_top.addWidget(self.lbl_ep_hdr)

        self.lbl_ep_count = QLabel("")
        self.lbl_ep_count.setStyleSheet(
            "background: rgba(168,85,247,0.18); border: 1px solid rgba(168,85,247,0.45);"
            "border-radius: 10px; padding: 3px 10px; color: #e9d5ff; font-size: 12px; font-weight: 700;"
        )
        ep_top.addWidget(self.lbl_ep_count)
        ep_top.addStretch(1)

        self.ep_search_input = QLineEdit()
        self.ep_search_input.setObjectName("SearchInput")
        self.ep_search_input.setPlaceholderText(i18n.t("ep_search_ph"))
        self.ep_search_input.setMaximumWidth(250)
        self.ep_search_input.textChanged.connect(lambda _: self._render_episodes_list())
        ep_top.addWidget(self.ep_search_input)

        self.btn_ep_sort = QPushButton(i18n.t("sort_asc"))
        self.btn_ep_sort.setObjectName("BackBtn")
        self.btn_ep_sort.setFixedHeight(34)
        self.btn_ep_sort.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ep_sort.clicked.connect(self._toggle_sort_order)
        ep_top.addWidget(self.btn_ep_sort)
        ep_v.addLayout(ep_top)

        # Season Tabs Scroll Strip
        self.season_scroll = HorizontalShelfScroll()
        self.season_scroll.setWidgetResizable(True)
        self.season_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.season_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.season_scroll.setFixedHeight(46)
        self.season_wrap = QWidget()
        self.season_lay = QHBoxLayout(self.season_wrap)
        self.season_lay.setContentsMargins(0, 2, 0, 4)
        self.season_lay.setSpacing(8)
        self.season_lay.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.season_scroll.setWidget(self.season_wrap)
        ep_v.addWidget(self.season_scroll)

        # Episodes Cards Vertical Container
        self.ep_cards_wrap = QWidget()
        self.ep_cards_lay = QVBoxLayout(self.ep_cards_wrap)
        self.ep_cards_lay.setContentsMargins(0, 0, 0, 0)
        self.ep_cards_lay.setSpacing(10)
        ep_v.addWidget(self.ep_cards_wrap)

        self.episodes_section.hide()
        self.body_lay.addWidget(self.episodes_section)

        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)

    # ══════════════════════════════════════════════════════════════════════
    #  Data Binding & Enrichment
    # ══════════════════════════════════════════════════════════════════════
    @staticmethod
    def _clear_layout(lay):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def set_item(self, data: dict, fallback: dict | None = None):
        """Populate Hero, Cast, Seasons, and Episodes for a Movie, Series, or Channel."""
        self._item_token += 1
        tok = self._item_token

        fb = fallback or {}
        merged = dict(fb)
        merged.update({k: v for k, v in (data or {}).items() if v is not None and v != ""})
        self._meta = merged
        self.scroll.verticalScrollBar().setValue(0)
        self.ep_search_input.blockSignals(True)
        self.ep_search_input.clear()
        self.ep_search_input.blockSignals(False)
        self._sort_desc = False
        self.btn_ep_sort.setText(i18n.t("sort_asc"))

        title = str(merged.get("name") or fb.get("name") or i18n.t("untitled"))
        desc = str(merged.get("description") or fb.get("description") or i18n.t("no_description"))
        mtype = str(merged.get("type") or fb.get("type") or "movie")
        poster_url = str(merged.get("poster") or fb.get("poster") or "")

        self.det_title.setText(title)
        self.det_desc.setText(desc)
        self.det_type_pill.setText(f"📺  {title}  •  {mtype.upper()}")

        prov_txt = str(merged.get("_sub_name") or merged.get("_provider_name") or "").strip()
        if prov_txt:
            self.det_provider_pill.setText(prov_txt)
            self.det_provider_pill.show()
        else:
            self.det_provider_pill.hide()

        self._trailer_url = str(merged.get("trailer") or "")
        self._sync_director_label(merged)

        # Poster + Atmospheric Backdrop
        self.det_poster.setPixmap(QPixmap())
        self.det_poster.setText("🎬" if mtype != "tv" else "📺")
        if poster_url:
            _bind_async_image(self, self.det_poster, poster_url, 205, 296, 16)

        bg_url = str(merged.get("background") or fb.get("background") or poster_url or "")
        self._load_hero_backdrop(bg_url, tok)

        # Episodes & Seasons normalization
        raw_videos = list(merged.get("videos") or [])
        self._prepare_seasons_and_episodes(raw_videos)
        self.btn_jump_episodes.setVisible(bool(self._ordered_episodes))

        # Render Badges & Genres
        self._render_badges_and_genres(merged)

        # Sync Primary Watch / Resume button & Favorite button
        self._sync_watch_button()
        self.sync_fav_btn()

        # Immediate Cast (from meta or description regex)
        initial_cast = self._extract_meta_cast(merged, desc)
        self._set_cast_cards(initial_cast)

        # Render Seasons & Episodes if series
        if self._ordered_episodes:
            self.episodes_section.show()
            self._render_season_tabs()
            self._render_episodes_list()
        else:
            self.episodes_section.hide()

        # Async Public Enrichment (TVMaze / Cinemeta) for plot, director, trailer, headshots, ratings & genres
        if mtype != "tv":
            def bg_enrich():
                return enrich_public_metadata(title, mtype)

            def on_enriched(extra: dict):
                if tok != self._item_token or not extra:
                    return
                changed_badges = False
                if extra.get("imdbRating") and not self._meta.get("imdbRating"):
                    self._meta["imdbRating"] = extra["imdbRating"]
                    changed_badges = True
                if extra.get("year") and not (self._meta.get("releaseInfo") or self._meta.get("year")):
                    self._meta["releaseInfo"] = extra["year"]
                    changed_badges = True
                if extra.get("runtime") and not self._meta.get("runtime"):
                    self._meta["runtime"] = extra["runtime"]
                    changed_badges = True
                if extra.get("genres") and not self._meta.get("genres"):
                    self._meta["genres"] = extra["genres"]
                    changed_badges = True
                if extra.get("description") and (not self._meta.get("description") or self._meta.get("description") == i18n.t("no_description")):
                    self._meta["description"] = extra["description"]
                    self.det_desc.setText(extra["description"])
                if extra.get("director") and not self._meta.get("director"):
                    self._meta["director"] = extra["director"]
                    self._sync_director_label(self._meta)
                if extra.get("trailer") and not self._trailer_url:
                    self._trailer_url = extra["trailer"]
                if extra.get("background") and not self._meta.get("background"):
                    self._meta["background"] = extra["background"]
                    self._load_hero_backdrop(extra["background"], tok)
                if changed_badges:
                    self._render_badges_and_genres(self._meta)
                if extra.get("cast"):
                    has_photos = any(c.get("photo") for c in extra["cast"])
                    if has_photos or not self._cast_list:
                        self._set_cast_cards(extra["cast"])

            self._sig_enrich = run_async(bg_enrich, on_enriched, lambda _: None)

    def _load_hero_backdrop(self, bg_url: str, tok: int):
        if not bg_url:
            self.hero_card.set_backdrop(None)
            return
        cached = media_cache.get_poster_cached(bg_url)
        if cached is not None:
            self.hero_card.set_backdrop(cached)
            return
        self.hero_card.set_backdrop(None)

        def _fetch_bg():
            return media_cache.fetch_poster(bg_url)

        def _apply_bg(d):
            if tok == self._item_token and d:
                self.hero_card.set_backdrop(d)

        self._sig_bg = run_async(_fetch_bg, _apply_bg, lambda _: None)

    def _sync_director_label(self, meta: dict):
        d_val = meta.get("director") or meta.get("directors") or []
        if isinstance(d_val, str):
            d_list = [x.strip() for x in re.split(r"[,/|،]+", d_val) if x.strip()]
        else:
            d_list = [str(x).strip() for x in (d_val or []) if str(x).strip()]
        if d_list:
            self.det_director.setText(f"{i18n.t('director_label')}  {', '.join(d_list[:3])}")
            self.det_director.show()
        else:
            self.det_director.hide()

    def _open_trailer(self):
        raw = (self._trailer_url or "").strip()
        if raw.startswith(("http://", "https://")):
            url = raw
        elif raw and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", raw):
            url = f"https://www.youtube.com/watch?v={raw}"
        else:
            t = _clean_lookup_title(str(self._meta.get("name") or ""))
            y = str(self._meta.get("releaseInfo") or self._meta.get("year") or "")[:4]
            q = urllib.parse.quote(f"{t} {y} official trailer".strip())
            url = f"https://www.youtube.com/results?search_query={q}"
        QDesktopServices.openUrl(QUrl(url))

    @staticmethod
    def _extract_meta_cast(meta: dict, desc: str) -> list[dict]:
        raw = meta.get("cast") or meta.get("actors") or []
        out = []
        for item in raw:
            if isinstance(item, dict) and item.get("name"):
                out.append({
                    "name": str(item["name"]),
                    "role": str(item.get("character") or item.get("role") or ""),
                    "photo": str(item.get("photo") or item.get("image") or ""),
                })
            elif isinstance(item, str) and item.strip():
                out.append({"name": item.strip(), "role": "", "photo": ""})
        if out:
            return out[:16]
        return _extract_cast_from_description(desc)

    def _set_cast_cards(self, cast: list[dict]):
        self._cast_list = cast
        self._clear_layout(self.cast_lay)
        if not cast:
            self.cast_section.hide()
            return
        for actor in cast[:16]:
            self.cast_lay.addWidget(ActorCard(actor))
        self.cast_section.show()

    def _render_badges_and_genres(self, meta: dict):
        self._clear_layout(self.badges_lay)
        mtype = str(meta.get("type") or "movie").upper()
        self._add_badge(mtype, bg="rgba(168, 85, 247, 0.24)", border="#a855f7", fg="#f3e8ff")

        year = str(meta.get("releaseInfo") or meta.get("year") or "").strip()
        if year:
            self._add_badge(f"📅 {year}")

        rating = str(meta.get("imdbRating") or "").strip()
        if rating and rating.lower() not in ("0", "0.0", "none", "null", "n/a"):
            r_disp = f"{rating} / 10" if "/" not in rating else rating
            self._add_badge(f"★ {r_disp}  {i18n.t('rating_label')}", bg="rgba(245, 158, 11, 0.24)", border="#fbbf24", fg="#fef3c7")

        runtime = str(meta.get("runtime") or "").strip()
        if runtime:
            self._add_badge(f"⏱ {runtime}")

        if self._ordered_episodes:
            ns = len(self._seasons_map)
            ne = len(self._ordered_episodes)
            ep_txt = f"{ns} {i18n.t('season_label', s='').strip()} • " if ns > 1 else ""
            self._add_badge(f"🎞 {ep_txt}{i18n.t('episodes_count', count=ne)}", bg="rgba(16, 185, 129, 0.18)", border="#10b981", fg="#a7f3d0")

        self.badges_lay.addStretch(1)

        # Genres
        self._clear_layout(self.genres_lay)
        genres = [clean_genre_label(str(g)) for g in (meta.get("genres") or []) if str(g).strip()]
        if genres:
            for g in genres[:7]:
                gl = QLabel(g)
                gl.setStyleSheet(
                    "background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.14);"
                    "border-radius: 11px; padding: 3px 11px; color: #cbd5e1; font-size: 11.5px; font-weight: 600;"
                )
                self.genres_lay.addWidget(gl)
            self.genres_lay.addStretch(1)
            self.genres_wrap.show()
        else:
            self.genres_wrap.hide()

    def _add_badge(self, text: str, bg: str = "rgba(255,255,255,0.12)", border: str = "rgba(255,255,255,0.28)", fg: str = "#f8fafc"):
        b = QLabel(text)
        b.setStyleSheet(
            f"background: {bg}; border: 1px solid {border}; border-radius: 12px;"
            f"padding: 4px 12px; color: {fg}; font-size: 12px; font-weight: 800;"
        )
        self.badges_lay.addWidget(b)

    # ══════════════════════════════════════════════════════════════════════
    #  Seasons & Episodes Grouping + Controls
    # ══════════════════════════════════════════════════════════════════════
    def _prepare_seasons_and_episodes(self, raw_videos: list[dict]):
        self._ordered_episodes = []
        self._seasons_map = {}
        if not raw_videos:
            return

        # Determine if seasons are real or dummy (0 / None / 999)
        raw_seasons = set()
        for v in raw_videos:
            s = v.get("season")
            try:
                si = int(s) if s is not None else 0
            except (ValueError, TypeError):
                si = 0
            raw_seasons.add(si)

        only_dummy = raw_seasons.issubset({0, 999})

        temp_groups: dict[int, list[tuple[int, int, dict]]] = {}
        for orig_i, v in enumerate(raw_videos):
            s = v.get("season")
            try:
                si = int(s) if s is not None else 1
            except (ValueError, TypeError):
                si = 1
            if only_dummy or si in (0, 999):
                si = 1

            e = v.get("episode")
            try:
                ei = int(e) if e is not None else (orig_i + 1)
            except (ValueError, TypeError):
                ei = orig_i + 1

            temp_groups.setdefault(si, []).append((ei, orig_i, v))

        for si in sorted(temp_groups.keys()):
            sorted_eps = sorted(temp_groups[si], key=lambda t: (t[0], t[1]))
            season_entries: list[tuple[int, int, dict]] = []
            for ei, _, v in sorted_eps:
                v_copy = dict(v)
                v_copy["_norm_season"] = si
                v_copy["_norm_episode"] = ei
                g_idx = len(self._ordered_episodes)
                self._ordered_episodes.append(v_copy)
                season_entries.append((ei, g_idx, v_copy))
            self._seasons_map[si] = season_entries

        self._active_season = sorted(self._seasons_map.keys())[0]

    def _sync_watch_button(self):
        if not self._ordered_episodes:
            self.btn_watch.setText(i18n.t("watch_now"))
            self._target_ep_idx = -1
            return

        # Find most recently watched episode for this series if any
        best_idx = 0
        best_ts = 0
        has_resume = False
        for idx, ep in enumerate(self._ordered_episodes):
            eid = str(ep.get("id") or "")
            entry = watch_history._data.get(eid) if eid else None
            if entry and int(entry.get("updated_at", 0)) > best_ts:
                best_ts = int(entry.get("updated_at", 0))
                best_idx = idx
                has_resume = True

        self._target_ep_idx = best_idx
        ep = self._ordered_episodes[best_idx]
        sn = ep.get("_norm_season", 1)
        en = ep.get("_norm_episode", best_idx + 1)
        if has_resume:
            self.btn_watch.setText(i18n.t("resume_ep_btn", s=sn, e=en))
            if sn in self._seasons_map:
                self._active_season = sn
        else:
            self.btn_watch.setText(i18n.t("play_ep_btn", s=sn, e=en))

    def _on_primary_watch_clicked(self):
        if self._ordered_episodes and 0 <= self._target_ep_idx < len(self._ordered_episodes):
            ep = self._ordered_episodes[self._target_ep_idx]
            self.episode_selected.emit(ep, self._ordered_episodes, self._target_ep_idx)
        else:
            self.play_direct_requested.emit()

    def _on_primary_download_clicked(self):
        if self._ordered_episodes and 0 <= self._target_ep_idx < len(self._ordered_episodes):
            self.episode_download_requested.emit(self._ordered_episodes[self._target_ep_idx])
        else:
            self.download_direct_requested.emit()

    def _render_season_tabs(self):
        self._clear_layout(self.season_lay)
        seasons = sorted(self._seasons_map.keys())
        if len(seasons) <= 1:
            self.season_scroll.hide()
            return
        self.season_scroll.show()
        for s in seasons:
            active = (s == self._active_season)
            btn = QPushButton(f"{i18n.t('season_label', s=s)}  ({len(self._seasons_map[s])})")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if active:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.12); border: none;"
                    "border-left: 4px solid #f59e0b; border-radius: 10px;"
                    "padding: 7px 16px; color: #ffffff; font-size: 13px; font-weight: 900; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.10);"
                    "border-radius: 10px; padding: 7px 14px; color: #94a3b8; font-size: 12.5px; font-weight: 700; }"
                    "QPushButton:hover { background: rgba(255,255,255,0.10); color: #ffffff; }"
                )
            btn.clicked.connect(lambda _, sn=s: self._select_season(sn))
            self.season_lay.addWidget(btn)
        self.season_lay.addStretch(1)

    def _select_season(self, season_num: int):
        self._active_season = season_num
        self._render_season_tabs()
        self._render_episodes_list()

    def _toggle_sort_order(self):
        self._sort_desc = not self._sort_desc
        self.btn_ep_sort.setText(i18n.t("sort_desc") if self._sort_desc else i18n.t("sort_asc"))
        self._render_episodes_list()

    def _render_episodes_list(self):
        self._clear_layout(self.ep_cards_lay)
        entries = list(self._seasons_map.get(self._active_season) or [])
        if self._sort_desc:
            entries.reverse()

        q = self.ep_search_input.text().strip().lower()
        if q:
            filtered = []
            for ei, g_idx, ep in entries:
                hay = f"{ei} e{ei:02d} {ep.get('title', '')} {ep.get('name', '')}".lower()
                if q in hay:
                    filtered.append((ei, g_idx, ep))
            entries = filtered

        self.lbl_ep_count.setText(i18n.t("episodes_count", count=len(entries)))
        fallback_poster = str(self._meta.get("poster") or "")

        for ei, g_idx, ep in entries:
            card = EpisodeCard(
                ep,
                self._active_season,
                ei,
                fallback_poster=fallback_poster,
                is_active=(g_idx == self._target_ep_idx and bool(watch_history._data.get(str(ep.get("id") or "")))),
            )
            card.clicked_play.connect(
                lambda ep_d=ep, idx=g_idx: self.episode_selected.emit(ep_d, self._ordered_episodes, idx)
            )
            card.clicked_download.connect(
                lambda ep_d=ep: self.episode_download_requested.emit(ep_d)
            )
            self.ep_cards_lay.addWidget(card)

    # ══════════════════════════════════════════════════════════════════════
    #  Favorites & Language Sync
    # ══════════════════════════════════════════════════════════════════════
    def sync_fav_btn(self):
        iid = str(self._meta.get("id") or "")
        is_fav = favorites.is_favorite(iid)
        self.btn_fav_detail.setText(i18n.t("favorited_short") if is_fav else i18n.t("add_short"))
        if is_fav:
            self.btn_fav_detail.setStyleSheet(
                "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(248,113,113,0.34), stop:1 rgba(239,68,68,0.24));"
                "border: 1.5px solid #ef4444; border-top: 1px solid #fca5a5;"
                "border-radius: 22px; padding: 8px 20px; color: #fecaca; font-size: 13.5px; font-weight: 800; }"
                "QPushButton:hover { background: rgba(239, 68, 68, 0.45); }"
            )
        else:
            self.btn_fav_detail.setStyleSheet(
                "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:0.25 rgba(48,55,68,0.72), stop:1 rgba(28,33,43,0.82));"
                "border: 1px solid rgba(255,255,255,0.26); border-top: 1px solid rgba(255,255,255,0.42);"
                "border-radius: 22px; padding: 8px 20px; color: #ffffff; font-size: 13.5px; font-weight: 800; }"
                "QPushButton:hover { background: rgba(255,255,255,0.26); border-color: rgba(255,255,255,0.58); }"
            )

    def _toggle_favorite(self):
        if not self._meta:
            return
        favorites.toggle(self._meta)
        self.sync_fav_btn()
        self.favorite_toggled.emit()

    def refresh_progress(self):
        """Refresh watch button & episode progress bars when returning from Player."""
        if not self._meta:
            return
        self._sync_watch_button()
        if self._ordered_episodes:
            self._render_season_tabs()
            self._render_episodes_list()

    def retranslate(self):
        self.btn_back_browse.setText("←  " + i18n.t("back_to_browse"))
        self.btn_trailer.setText("▶  " + i18n.t("trailer"))
        self.btn_jump_episodes.setText("  " + i18n.t("episodes"))
        self.lbl_cast_hdr.setText("⭐  " + i18n.t("cast_crew"))
        self.lbl_ep_hdr.setText(i18n.t("episodes"))
        self.ep_search_input.setPlaceholderText(i18n.t("ep_search_ph"))
        self.btn_ep_sort.setText(i18n.t("sort_desc") if self._sort_desc else i18n.t("sort_asc"))
        self._sync_watch_button()
        self.sync_fav_btn()
        if self._meta:
            self._sync_director_label(self._meta)
            self._render_badges_and_genres(self._meta)
        if self._ordered_episodes:
            self._render_season_tabs()
            self._render_episodes_list()
