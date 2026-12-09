import os
import sys
import threading
import urllib.parse
import requests

# إضافة مجلد المشروع لمسار النظام حتى يجد python-mpv ملف libmpv-2.dll تلقائياً
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] = BASE_DIR + os.pathsep + os.environ.get("PATH", "")

from PySide6.QtCore import Qt, QTimer, Signal, QObject, QSize
from PySide6.QtGui import QPixmap, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QLineEdit, QPushButton, QLabel,
    QScrollArea, QGridLayout, QStackedWidget, QSlider, QComboBox,
    QMessageBox, QFrame, QSplitter, QSizePolicy
)

try:
    import mpv
    MPV_AVAILABLE = True
    MPV_ERROR = ""
except Exception as e:
    MPV_AVAILABLE = False
    MPV_ERROR = str(e)

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8080"

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #12141a;
    color: #e6e8ef;
    font-family: "Segoe UI", Tahoma, Arial;
    font-size: 13px;
}
QListWidget {
    background-color: #181b24;
    border: 1px solid #252a38;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}
QListWidget::item {
    padding: 9px 12px;
    border-radius: 6px;
    margin: 2px 0;
}
QListWidget::item:selected {
    background-color: #e50914;
    color: #ffffff;
    font-weight: bold;
}
QListWidget::item:hover:!selected {
    background-color: #252a38;
}
QLineEdit, QComboBox {
    background-color: #1d212c;
    border: 1px solid #2e3446;
    border-radius: 6px;
    padding: 7px 10px;
    color: #ffffff;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid #e50914;
}
QPushButton {
    background-color: #252a38;
    border: none;
    border-radius: 6px;
    padding: 8px 14px;
    color: #ffffff;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #32394c;
}
QPushButton#PrimaryBtn {
    background-color: #e50914;
}
QPushButton#PrimaryBtn:hover {
    background-color: #f6121d;
}
QFrame#PosterCard {
    background-color: #181b24;
    border: 1px solid #252a38;
    border-radius: 10px;
}
QFrame#PosterCard:hover {
    border: 1px solid #e50914;
    background-color: #1f2330;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #2e3446;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #e50914;
    width: 14px;
    height: 14px;
    margin: -4px 0;
    border-radius: 7px;
}
QSlider::sub-page:horizontal {
    background: #e50914;
    border-radius: 3px;
}
"""


class AsyncSignals(QObject):
    finished = Signal(object)
    error = Signal(str)


def run_async(fn, on_success, on_error=None):
    signals = AsyncSignals()
    signals.finished.connect(on_success)
    if on_error:
        signals.error.connect(on_error)

    def task():
        try:
            result = fn()
            signals.finished.emit(result)
        except Exception as e:
            signals.error.emit(str(e))

    # الاحتفاظ بمرجع للإشارات حتى انتهاء التنفيذ
    t = threading.Thread(target=task, daemon=True)
    t._signals = signals
    t.start()
    return signals


class BridgeClient:
    """التواصل مع سيرفر CNCVerse-Bridge المحلي بصيغة Stremio Addon API"""
    def __init__(self, base_url=DEFAULT_BRIDGE_URL):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "3rabiDesktop/1.0"})

    def get_manifest(self):
        r = self.session.get(f"{self.base_url}/manifest.json", timeout=10)
        r.raise_for_status()
        return r.json()

    def get_catalog(self, cat_type, cat_id, search=None):
        t = urllib.parse.quote(str(cat_type), safe="")
        cid = urllib.parse.quote(str(cat_id), safe="")
        if search:
            q = urllib.parse.quote(search.strip(), safe="")
            url = f"{self.base_url}/catalog/{t}/{cid}/search={q}.json"
        else:
            url = f"{self.base_url}/catalog/{t}/{cid}.json"
        r = self.session.get(url, timeout=20)
        r.raise_for_status()
        return r.json().get("metas", [])

    def get_meta(self, item_type, item_id):
        t = urllib.parse.quote(str(item_type), safe="")
        iid = urllib.parse.quote(str(item_id), safe="")
        r = self.session.get(f"{self.base_url}/meta/{t}/{iid}.json", timeout=20)
        r.raise_for_status()
        return r.json().get("meta", {})

    def get_streams(self, item_type, item_id):
        t = urllib.parse.quote(str(item_type), safe="")
        iid = urllib.parse.quote(str(item_id), safe="")
        r = self.session.get(f"{self.base_url}/stream/{t}/{iid}.json", timeout=25)
        r.raise_for_status()
        return r.json().get("streams", [])


class PosterCard(QFrame):
    clicked = Signal(dict)

    def __init__(self, meta: dict):
        super().__init__()
        self.meta = meta
        self.setObjectName("PosterCard")
        self.setFixedSize(175, 290)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.img_label = QLabel("جاري التحميل...")
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_label.setFixedSize(159, 225)
        self.img_label.setStyleSheet("background-color: #101218; border-radius: 6px; color: #6c7388;")
        layout.addWidget(self.img_label)

        title = QLabel(meta.get("name", "بدون عنوان"))
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setMaximumHeight(42)
        title.setStyleSheet("font-weight: bold; font-size: 12px;")
        layout.addWidget(title)

        poster_url = meta.get("poster")
        if poster_url:
            self._load_poster(poster_url)
        else:
            self.img_label.setText("لا توجد صورة")

    def _load_poster(self, url):
        def fetch():
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            return r.content

        def done(data):
            img = QImage()
            if img.loadFromData(data):
                pix = QPixmap.fromImage(img).scaled(
                    159, 225,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation
                )
                self.img_label.setPixmap(pix)
            else:
                self.img_label.setText("تعذر العرض")

        self._img_sig = run_async(fetch, done, lambda _: self.img_label.setText("بدون صورة"))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.meta)
        super().mousePressEvent(event)


class ProVideoPlayerWidget(QWidget):
    """مشغّل فيديو احترافي مدمج يعتمد على libmpv"""
    back_requested = Signal()
    fullscreen_toggled = Signal(bool)

    def __init__(self):
        super().__init__()
        self.player = None
        self.streams = []
        self.is_fullscreen = False
        self.is_seeking = False
        self._build_ui()
        self._init_mpv()

        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._sync_ui)
        self.timer.start()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # شريط علوي داخل المشغل
        self.top_bar = QWidget()
        top_layout = QHBoxLayout(self.top_bar)
        top_layout.setContentsMargins(10, 8, 10, 4)

        btn_back = QPushButton("⬅ رجوع")
        btn_back.clicked.connect(self._on_back)
        top_layout.addWidget(btn_back)

        self.title_label = QLabel("المشغّل")
        self.title_label.setStyleSheet("font-size: 15px; font-weight: bold;")
        top_layout.addWidget(self.title_label, 1)

        top_layout.addWidget(QLabel("السيرفر / الجودة:"))
        self.server_combo = QComboBox()
        self.server_combo.setMinimumWidth(260)
        self.server_combo.currentIndexChanged.connect(self._on_server_changed)
        top_layout.addWidget(self.server_combo)

        root.addWidget(self.top_bar)

        # حاوية الفيديو الفعلية
        self.video_surface = QWidget()
        self.video_surface.setStyleSheet("background-color: #000000;")
        self.video_surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.video_surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.video_surface.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root.addWidget(self.video_surface, 1)

        # شريط التحكم الاحترافي السفلي
        self.controls_bar = QWidget()
        ctrl_root = QVBoxLayout(self.controls_bar)
        ctrl_root.setContentsMargins(12, 4, 12, 10)
        ctrl_root.setSpacing(6)

        # شريط التقديم والتأخير والوقت
        seek_row = QHBoxLayout()
        self.time_current = QLabel("00:00")
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "is_seeking", True))
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.time_total = QLabel("00:00")

        seek_row.addWidget(self.time_current)
        seek_row.addWidget(self.seek_slider, 1)
        seek_row.addWidget(self.time_total)
        ctrl_root.addLayout(seek_row)

        # أزرار التشغيل والترجمة والصوت والسرعة
        btn_row = QHBoxLayout()

        self.btn_play = QPushButton("⏸ إيقاف مؤقت")
        self.btn_play.setObjectName("PrimaryBtn")
        self.btn_play.clicked.connect(self.toggle_pause)
        btn_row.addWidget(self.btn_play)

        btn_bwd = QPushButton("⏪ -10ث")
        btn_bwd.clicked.connect(lambda: self.seek_relative(-10))
        btn_row.addWidget(btn_bwd)

        btn_fwd = QPushButton("+10ث ⏩")
        btn_fwd.clicked.connect(lambda: self.seek_relative(10))
        btn_row.addWidget(btn_fwd)

        btn_row.addSpacing(12)
        btn_row.addWidget(QLabel("🔊"))
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 130)
        self.vol_slider.setValue(100)
        self.vol_slider.setFixedWidth(100)
        self.vol_slider.valueChanged.connect(self._set_volume)
        btn_row.addWidget(self.vol_slider)

        btn_row.addStretch()

        btn_row.addWidget(QLabel("السرعة:"))
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x"])
        self.speed_combo.setCurrentText("1.0x")
        self.speed_combo.currentTextChanged.connect(self._set_speed)
        btn_row.addWidget(self.speed_combo)

        btn_row.addWidget(QLabel("الترجمة:"))
        self.sub_combo = QComboBox()
        self.sub_combo.setMinimumWidth(120)
        self.sub_combo.currentIndexChanged.connect(self._set_sub_track)
        btn_row.addWidget(self.sub_combo)

        btn_row.addWidget(QLabel("الصوت:"))
        self.audio_combo = QComboBox()
        self.audio_combo.setMinimumWidth(110)
        self.audio_combo.currentIndexChanged.connect(self._set_audio_track)
        btn_row.addWidget(self.audio_combo)

        btn_fs = QPushButton("⛶ ملء الشاشة")
        btn_fs.clicked.connect(self.toggle_fullscreen)
        btn_row.addWidget(btn_fs)

        ctrl_root.addLayout(btn_row)
        root.addWidget(self.controls_bar)

    def _init_mpv(self):
        if not MPV_AVAILABLE:
            return
        try:
            self.player = mpv.MPV(
                wid=str(int(self.video_surface.winId())),
                hwdec="auto-safe",
                vo="gpu",
                keep_open="yes",
                sub_auto="fuzzy",
                sub_font="Segoe UI",
                sub_font_size=42,
                cache="yes",
                demuxer_max_bytes="150MiB",
                network_timeout=30
            )
        except Exception as e:
            self.player = None
            QMessageBox.critical(self, "خطأ في المشغّل", f"تعذر تشغيل libmpv:\n{e}")

    def load_streams(self, title: str, streams: list):
        self.title_label.setText(title)
        self.streams = [s for s in streams if s.get("url")]

        self.server_combo.blockSignals(True)
        self.server_combo.clear()
        for i, s in enumerate(self.streams):
            label = f"{s.get('name', 'سيرفر')} - {s.get('title', f'رابط {i+1}')}".replace("\n", " | ")
            self.server_combo.addItem(label[:75])
        self.server_combo.blockSignals(False)

        if not self.streams:
            QMessageBox.warning(self, "لا توجد روابط", "لم يتم العثور على روابط تشغيل مباشرة لهذا المحتوى.")
            return

        self.play_stream_index(0)

    def play_stream_index(self, index: int):
        if not self.player:
            QMessageBox.critical(
                self, "ملف libmpv-2.dll غير موجود",
                f"يرجى وضع ملف libmpv-2.dll في مجلد التطبيق وإعادة تشغيله.\n\nالتفاصيل: {MPV_ERROR}"
            )
            return

        if index < 0 or index >= len(self.streams):
            return

        stream = self.streams[index]
        url = stream["url"]

        # إعداد HTTP Headers (Referer / User-Agent) المهمة لسيرفرات البث
        hints = stream.get("behaviorHints") or {}
        req_headers = (hints.get("proxyHeaders") or {}).get("request") or {}

        ua = req_headers.get("User-Agent") or req_headers.get("user-agent") or "Mozilla/5.0"
        ref = req_headers.get("Referer") or req_headers.get("referer") or ""

        self.player["user-agent"] = ua
        self.player["referrer"] = ref

        extra_headers = [
            f"{k}: {v}" for k, v in req_headers.items()
            if k.lower() not in ("user-agent", "referer")
        ]
        self.player["http-header-fields"] = extra_headers

        self.player.play(url)
        self.player.pause = False
        self.btn_play.setText("⏸ إيقاف مؤقت")

        # تحميل الترجمات الخارجية إن وُجدت بعد بدء التحميل
        subs = stream.get("subtitles") or []
        if subs:
            QTimer.singleShot(2500, lambda s_list=subs: self._attach_external_subs(s_list))

        QTimer.singleShot(3500, self._refresh_tracks)

    def _attach_external_subs(self, subs):
        if not self.player:
            return
        for sub in subs:
            sub_url = sub.get("url")
            if sub_url:
                try:
                    self.player.sub_add(sub_url, "auto", sub.get("lang", "Arabic"))
                except Exception:
                    pass
        self._refresh_tracks()

    def _refresh_tracks(self):
        if not self.player:
            return
        tracks = self.player.track_list or []

        self.sub_combo.blockSignals(True)
        self.sub_combo.clear()
        self.sub_combo.addItem("إيقاف", "no")
        for t in tracks:
            if t.get("type") == "sub":
                title = t.get("title") or t.get("lang") or f"ترجمة {t.get('id')}"
                self.sub_combo.addItem(str(title), t.get("id"))
        self.sub_combo.blockSignals(False)

        self.audio_combo.blockSignals(True)
        self.audio_combo.clear()
        for t in tracks:
            if t.get("type") == "audio":
                title = t.get("title") or t.get("lang") or f"صوت {t.get('id')}"
                self.audio_combo.addItem(str(title), t.get("id"))
        self.audio_combo.blockSignals(False)

    def _on_server_changed(self, idx):
        self.play_stream_index(idx)

    def toggle_pause(self):
        if not self.player:
            return
        self.player.pause = not self.player.pause
        self.btn_play.setText("▶ تشغيل" if self.player.pause else "⏸ إيقاف مؤقت")

    def seek_relative(self, seconds: int):
        if self.player:
            try:
                self.player.seek(seconds, "relative")
            except Exception:
                pass

    def _on_seek_released(self):
        self.is_seeking = False
        if not self.player:
            return
        dur = self.player.duration or 0
        if dur > 0:
            target = (self.seek_slider.value() / 1000.0) * dur
            try:
                self.player.seek(target, "absolute")
            except Exception:
                pass

    def _set_volume(self, value):
        if self.player:
            self.player.volume = value

    def _set_speed(self, text):
        if self.player:
            self.player.speed = float(text.replace("x", ""))

    def _set_sub_track(self, _):
        if self.player:
            val = self.sub_combo.currentData()
            self.player.sid = val if val is not None else "no"

    def _set_audio_track(self, _):
        if self.player:
            val = self.audio_combo.currentData()
            if val is not None:
                self.player.aid = val

    def toggle_fullscreen(self):
        self.is_fullscreen = not self.is_fullscreen
        self.top_bar.setVisible(not self.is_fullscreen)
        self.fullscreen_toggled.emit(self.is_fullscreen)

    def stop(self):
        if self.player:
            try:
                self.player.stop()
            except Exception:
                pass

    def _on_back(self):
        if self.is_fullscreen:
            self.toggle_fullscreen()
        self.stop()
        self.back_requested.emit()

    def _sync_ui(self):
        if not self.player or self.is_seeking:
            return
        pos = self.player.time_pos or 0
        dur = self.player.duration or 0
        self.time_current.setText(self._fmt_time(pos))
        self.time_total.setText("مباشر" if dur <= 0 else self._fmt_time(dur))
        if dur > 0:
            self.seek_slider.setValue(int((pos / dur) * 1000))

    @staticmethod
    def _fmt_time(sec: float) -> str:
        s = max(0, int(sec))
        h, m, s = s // 3600, (s % 3600) // 60, s % 60
        return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("3rabi Desktop - مشغّل المحتوى العربي للويندوز")
        self.resize(1280, 800)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        self.client = BridgeClient(DEFAULT_BRIDGE_URL)
        self.catalogs = []
        self.current_meta = {}
        self.episodes_list = []

        self._build_ui()
        self._bind_shortcuts()
        self.connect_bridge()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # القائمة الجانبية (الكتالوجات والإعدادات)
        self.sidebar = QWidget()
        self.sidebar.setFixedWidth(250)
        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(8)

        logo = QLabel("🎬 3rabi Desktop")
        logo.setStyleSheet("font-size: 20px; font-weight: bold; color: #e50914; padding: 6px;")
        side_layout.addWidget(logo)

        self.bridge_input = QLineEdit(DEFAULT_BRIDGE_URL)
        self.bridge_input.setPlaceholderText("رابط CNCVerse-Bridge")
        side_layout.addWidget(self.bridge_input)

        btn_connect = QPushButton("اتصال وتحديث المصادر")
        btn_connect.setObjectName("PrimaryBtn")
        btn_connect.clicked.connect(self.connect_bridge)
        side_layout.addWidget(btn_connect)

        side_layout.addWidget(QLabel("الأقسام والقنوات:"))
        self.catalog_list = QListWidget()
        self.catalog_list.itemClicked.connect(self.on_catalog_selected)
        side_layout.addWidget(self.catalog_list, 1)

        self.status_label = QLabel("جاهز...")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #8c93a8; font-size: 12px;")
        side_layout.addWidget(self.status_label)

        main_layout.addWidget(self.sidebar)

        # المنطقة الرئيسية (تصفح / تفاصيل / مشغل)
        self.stack = QStackedWidget()
        main_layout.addWidget(self.stack, 1)

        # --- الصفحة 0: التصفح والبحث ---
        browse_page = QWidget()
        browse_layout = QVBoxLayout(browse_page)
        browse_layout.setContentsMargins(0, 0, 0, 0)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("ابحث عن فيلم، مسلسل، أنمي، أو قناة...")
        self.search_input.returnPressed.connect(self.on_search)
        search_row.addWidget(self.search_input, 1)

        btn_search = QPushButton("🔍 بحث")
        btn_search.setObjectName("PrimaryBtn")
        btn_search.clicked.connect(self.on_search)
        search_row.addWidget(btn_search)
        browse_layout.addLayout(search_row)

        self.section_header = QLabel("اختر قسماً من القائمة الجانبية")
        self.section_header.setStyleSheet("font-size: 16px; font-weight: bold; padding: 6px 0;")
        browse_layout.addWidget(self.section_header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        self.scroll.setWidget(self.grid_container)
        browse_layout.addWidget(self.scroll, 1)

        self.stack.addWidget(browse_page)

        # --- الصفحة 1: التفاصيل والحلقات ---
        details_page = QWidget()
        det_layout = QVBoxLayout(details_page)

        btn_back_grid = QPushButton("⬅ العودة للتصفح")
        btn_back_grid.setFixedWidth(140)
        btn_back_grid.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        det_layout.addWidget(btn_back_grid)

        self.det_title = QLabel()
        self.det_title.setStyleSheet("font-size: 22px; font-weight: bold;")
        det_layout.addWidget(self.det_title)

        self.det_desc = QLabel()
        self.det_desc.setWordWrap(True)
        self.det_desc.setStyleSheet("color: #b5bccf; padding-bottom: 8px;")
        det_layout.addWidget(self.det_desc)

        self.btn_watch_direct = QPushButton("▶ مشاهدة الآن")
        self.btn_watch_direct.setObjectName("PrimaryBtn")
        self.btn_watch_direct.setFixedWidth(180)
        self.btn_watch_direct.clicked.connect(self.play_direct_item)
        det_layout.addWidget(self.btn_watch_direct)

        self.episodes_widget = QListWidget()
        self.episodes_widget.itemDoubleClicked.connect(self.on_episode_selected)
        det_layout.addWidget(self.episodes_widget, 1)

        self.stack.addWidget(details_page)

        # --- الصفحة 2: المشغّل الاحترافي ---
        self.player_widget = ProVideoPlayerWidget()
        self.player_widget.back_requested.connect(self._exit_player)
        self.player_widget.fullscreen_toggled.connect(self._handle_fullscreen)
        self.stack.addWidget(self.player_widget)

    def _bind_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._shortcut_space)
        QShortcut(QKeySequence(Qt.Key.Key_F), self, self._shortcut_fullscreen)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self._shortcut_escape)
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._shortcut_seek(10))
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._shortcut_seek(-10))

    def _shortcut_space(self):
        if self.stack.currentIndex() == 2:
            self.player_widget.toggle_pause()

    def _shortcut_fullscreen(self):
        if self.stack.currentIndex() == 2:
            self.player_widget.toggle_fullscreen()

    def _shortcut_escape(self):
        if self.stack.currentIndex() == 2 and self.player_widget.is_fullscreen:
            self.player_widget.toggle_fullscreen()

    def _shortcut_seek(self, sec):
        if self.stack.currentIndex() == 2:
            self.player_widget.seek_relative(sec)

    def connect_bridge(self):
        self.client = BridgeClient(self.bridge_input.text().strip() or DEFAULT_BRIDGE_URL)
        self.status_label.setText("جاري الاتصال بـ CNCVerse-Bridge...")
        self.catalog_list.clear()

        def on_ok(manifest):
            self.catalogs = manifest.get("catalogs", [])
            for cat in self.catalogs:
                label = f"{cat.get('name', cat.get('id'))} ({cat.get('type', '')})"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, cat)
                self.catalog_list.addItem(item)
            self.status_label.setText(f"متصل بنجاح ({len(self.catalogs)} قسم متاح)")
            if self.catalog_list.count() > 0:
                self.catalog_list.setCurrentRow(0)
                self.on_catalog_selected(self.catalog_list.item(0))

        def on_err(err):
            self.status_label.setText("تعذر الاتصال بالمحرك.")
            QMessageBox.warning(
                self, "تعذر الاتصال",
                "تأكد من تشغيل برنامج CNCVerse-Bridge وإضافة مستودع re-3arabi بداخله.\n\n"
                f"الرابط: {self.client.base_url}\nالخطأ: {err}"
            )

        self._sig_manifest = run_async(self.client.get_manifest, on_ok, on_err)

    def on_catalog_selected(self, item: QListWidgetItem):
        cat = item.data(Qt.ItemDataRole.UserRole)
        self.stack.setCurrentIndex(0)
        self.section_header.setText(f"جاري تحميل: {cat.get('name', '')}...")
        self._clear_grid()

        def on_ok(metas):
            self.section_header.setText(f"{cat.get('name', '')} ({len(metas)})")
            self._populate_grid(metas)

        def on_err(err):
            self.section_header.setText(f"خطأ في تحميل القسم: {err}")

        self._sig_cat = run_async(
            lambda: self.client.get_catalog(cat["type"], cat["id"]),
            on_ok, on_err
        )

    def on_search(self):
        query = self.search_input.text().strip()
        if not query or not self.catalogs:
            return
        self.stack.setCurrentIndex(0)
        self.section_header.setText(f"جاري البحث عن: {query}...")
        self._clear_grid()

        searchable = [
            c for c in self.catalogs
            if any(e.get("name") == "search" for e in (c.get("extra") or []))
        ] or self.catalogs[:3]

        def do_search():
            all_metas = []
            seen = set()
            for cat in searchable[:6]:
                try:
                    for m in self.client.get_catalog(cat["type"], cat["id"], search=query):
                        mid = m.get("id")
                        if mid and mid not in seen:
                            seen.add(mid)
                            all_metas.append(m)
                except Exception:
                    continue
            return all_metas

        def on_ok(metas):
            self.section_header.setText(f"نتائج البحث عن \"{query}\" ({len(metas)})")
            self._populate_grid(metas)

        self._sig_search = run_async(do_search, on_ok, lambda e: self.section_header.setText(e))

    def _clear_grid(self):
        while self.grid_layout.count():
            child = self.grid_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def _populate_grid(self, metas: list):
        self._clear_grid()
        cols = 5
        for idx, meta in enumerate(metas):
            card = PosterCard(meta)
            card.clicked.connect(self.open_item)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def open_item(self, meta: dict):
        self.status_label.setText(f"جاري جلب تفاصيل: {meta.get('name', '')}...")
        self.current_meta = meta

        def on_ok(full_meta):
            data = full_meta or meta
            self.current_meta = data
            self.det_title.setText(data.get("name", meta.get("name", "")))
            self.det_desc.setText(data.get("description") or "لا يوجد وصف متاح.")

            videos = data.get("videos") or []
            self.episodes_list = videos
            self.episodes_widget.clear()

            if videos:
                self.btn_watch_direct.hide()
                self.episodes_widget.show()
                for v in videos:
                    season = v.get("season")
                    ep = v.get("episode")
                    prefix = f"م{season} ح{ep} - " if season is not None and ep is not None else ""
                    title = f"{prefix}{v.get('title') or v.get('name') or 'حلقة'}"
                    it = QListWidgetItem(f"▶  {title}")
                    it.setData(Qt.ItemDataRole.UserRole, v)
                    self.episodes_widget.addItem(it)
                self.stack.setCurrentIndex(1)
            else:
                self.btn_watch_direct.show()
                self.episodes_widget.hide()
                self.stack.setCurrentIndex(1)

            self.status_label.setText("جاهز.")

        def on_err(_):
            # لو الإضافة لا تدعم صفحة تفاصيل (مثل بعض القنوات المباشرة) شغّل مباشرة
            self.fetch_and_play(meta.get("type", "tv"), meta.get("id", ""), meta.get("name", ""))

        self._sig_meta = run_async(
            lambda: self.client.get_meta(meta.get("type", "movie"), meta.get("id", "")),
            on_ok, on_err
        )

    def play_direct_item(self):
        self.fetch_and_play(
            self.current_meta.get("type", "movie"),
            self.current_meta.get("id", ""),
            self.current_meta.get("name", "")
        )

    def on_episode_selected(self, item: QListWidgetItem):
        v = item.data(Qt.ItemDataRole.UserRole)
        title = f"{self.current_meta.get('name', '')} - {v.get('title', '')}"
        self.fetch_and_play(self.current_meta.get("type", "series"), v.get("id", ""), title)

    def fetch_and_play(self, item_type: str, item_id: str, title: str):
        self.status_label.setText("جاري استخراج روابط البث...")

        def on_ok(streams):
            self.status_label.setText("جاهز.")
            self.stack.setCurrentIndex(2)
            self.player_widget.load_streams(title, streams)

        def on_err(err):
            self.status_label.setText("فشل جلب روابط البث.")
            QMessageBox.warning(self, "خطأ في التشغيل", f"تعذر استخراج السيرفرات:\n{err}")

        self._sig_streams = run_async(
            lambda: self.client.get_streams(item_type, item_id),
            on_ok, on_err
        )

    def _exit_player(self):
        self.stack.setCurrentIndex(1 if self.current_meta else 0)

    def _handle_fullscreen(self, is_fs: bool):
        self.sidebar.setVisible(not is_fs)
        if is_fs:
            self.showFullScreen()
        else:
            self.showNormal()

    def closeEvent(self, event):
        self.player_widget.stop()
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_STYLESHEET)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())