"""
MOOZATV — Sleek Modern Embedded mpv Video Player (LTR Always).
Features:
  - Always Left-to-Right layout regardless of app language.
  - Crisp SVG vector icons (no raw emojis).
  - Live Quality / Resolution badge (4K, 1080p FHD, 720p HD, etc.) in top bar.
  - Sleek centered modal popups for Subtitles (+ Load external .srt/.ass) & Audio.
  - VLC-style Effects & Filters drawer (Ctrl+E), Loop (L), 0-200% Volume, Wheel Volume.
  - 35+ keyboard & remote shortcuts + OSD overlay + Watch History + Offline Download.
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import (
    Qt, QTimer, Signal, QEvent, QSize, QPropertyAnimation, QEasingCurve,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
    QComboBox, QMessageBox, QSizePolicy, QGraphicsOpacityEffect,
    QFrame, QCheckBox, QFileDialog, QMenu, QStyleOptionSlider, QStyle,
    QListWidget, QListWidgetItem,
)

try:
    import mpv
    MPV_AVAILABLE = True
    MPV_ERROR = ""
except Exception as e:
    mpv = None
    MPV_AVAILABLE = False
    MPV_ERROR = str(e)

from app.i18n import i18n
from app.icons import svg_icon
from app.favorites import favorites
from app.history import watch_history
from app.downloader import download_manager


# ═══════════════════════════════════════════════════════════════════════════
#  Click-to-Seek Slider + Hover Time Preview
# ═══════════════════════════════════════════════════════════════════════════
class ClickSeekSlider(QSlider):
    """QSlider that jumps directly to clicked position and emits hover ratios for time preview."""

    clicked_seek = Signal(int)
    hovered_ratio = Signal(float, int)
    hover_left = Signal()

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self.setMouseTracking(True)

    def _groove_ratio(self, x_pos: float) -> float:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt,
            QStyle.SubControl.SC_SliderGroove, self,
        )
        if groove.width() <= 0:
            return 0.0
        return max(0.0, min(1.0, (x_pos - groove.x()) / groove.width()))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            ratio = self._groove_ratio(event.position().x())
            val = int(self.minimum() + ratio * (self.maximum() - self.minimum()))
            self.setValue(val)
            self.clicked_seek.emit(val)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        ratio = self._groove_ratio(event.position().x())
        self.hovered_ratio.emit(ratio, int(event.position().x()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.hover_left.emit()
        super().leaveEvent(event)


# ═══════════════════════════════════════════════════════════════════════════
#  OSD Overlay
# ═══════════════════════════════════════════════════════════════════════════
class OSDLabel(QLabel):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setStyleSheet(
            "background: rgba(10, 10, 20, 0.78); color: #ffffff;"
            'font-size: 15px; font-weight: 700; font-family: "Segoe UI Variable Display", "Segoe UI";'
            "border-radius: 12px; padding: 10px 20px; border: 1px solid rgba(255,255,255,0.12);"
        )
        self.setFixedHeight(52)
        self.setFixedWidth(360)
        self.hide()

        self._fade = QGraphicsOpacityEffect(self)
        self._fade.setOpacity(1.0)
        self.setGraphicsEffect(self._fade)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._anim: QPropertyAnimation | None = None

    def show_message(self, text: str, duration_ms: int = 1800):
        self.setText(text)
        self._fade.setOpacity(1.0)
        self.show()
        self.raise_()
        self._timer.start(duration_ms)

    def _fade_out(self):
        self._anim = QPropertyAnimation(self._fade, b"opacity")
        self._anim.setDuration(300)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self.hide)
        self._anim.start()


# ═══════════════════════════════════════════════════════════════════════════
#  Sleek Centered Track Modal (Subtitles / Audio / Quality — like Screenshot 4)
# ═══════════════════════════════════════════════════════════════════════════
class TrackModal(QFrame):
    """Dark glass centered popup for Subtitles, Audio, or Quality/Server selection."""

    track_selected = Signal(object)
    external_sub_requested = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("TrackModal")
        self.setFixedWidth(340)
        self.setStyleSheet(
            "QFrame#TrackModal {"
            "  background: rgba(16, 16, 28, 0.95);"
            "  border: 1px solid rgba(255, 255, 255, 0.12);"
            "  border-radius: 14px;"
            "}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self.title_lbl = QLabel("Subtitles")
        self.title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #ffffff; background: transparent;")
        lay.addWidget(self.title_lbl)

        self.btn_ext = QPushButton("  " + i18n.t("load_sub_file"))
        self.btn_ext.setIcon(svg_icon("folder", "#b07af5", 18))
        self.btn_ext.setStyleSheet(
            "QPushButton { background: rgba(155, 89, 240, 0.18); border: 1px solid rgba(155,89,240,0.4);"
            "border-radius: 8px; padding: 10px 12px; color: #f0f0f8; font-weight: 600; text-align: left; }"
            "QPushButton:hover { background: rgba(155, 89, 240, 0.3); }"
        )
        self.btn_ext.clicked.connect(self.external_sub_requested.emit)
        lay.addWidget(self.btn_ext)

        self.list_w = QListWidget()
        self.list_w.setMaximumHeight(240)
        self.list_w.setStyleSheet(
            "QListWidget { background: transparent; border: none; outline: none; }"
            "QListWidget::item { padding: 9px 12px; border-radius: 8px; color: #e0e0ec; font-size: 13px; margin: 2px 0; }"
            "QListWidget::item:selected { background: rgba(229, 9, 20, 0.85); color: white; font-weight: 700; }"
            "QListWidget::item:hover:!selected { background: rgba(255,255,255,0.07); }"
        )
        self.list_w.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self.list_w)

        bot = QHBoxLayout()
        bot.addStretch()
        self.btn_close = QPushButton(i18n.t("close"))
        self.btn_close.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.08); border: none; border-radius: 7px;"
            "padding: 6px 18px; color: #f0f0f8; font-weight: 600; }"
            "QPushButton:hover { background: rgba(255,255,255,0.15); }"
        )
        self.btn_close.clicked.connect(self.hide)
        bot.addWidget(self.btn_close)
        lay.addLayout(bot)

        for cls in (QPushButton, QListWidget):
            for w in self.findChildren(cls):
                w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def open_tracks(
        self,
        title: str,
        items: list[tuple[str, object]],
        current_data: object,
        show_ext_btn: bool = False,
        wide: bool = False,
    ):
        self.setFixedWidth(440 if wide else 340)
        self.list_w.setMaximumHeight(320 if wide else 240)
        self.title_lbl.setText(title)
        self.btn_ext.setVisible(show_ext_btn)
        self.btn_ext.setText("  " + i18n.t("load_sub_file"))
        self.btn_close.setText(i18n.t("close"))
        self.list_w.clear()
        sel_row = 0
        for i, (label, data) in enumerate(items):
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, data)
            self.list_w.addItem(it)
            if data == current_data:
                sel_row = i
        if self.list_w.count() > 0:
            self.list_w.setCurrentRow(sel_row)
            self.list_w.scrollToItem(self.list_w.item(sel_row), QListWidget.ScrollHint.PositionAtCenter)
        self.adjustSize()
        self.show()
        self.raise_()

    def _on_item_clicked(self, item: QListWidgetItem):
        self.track_selected.emit(item.data(Qt.ItemDataRole.UserRole))
        self.hide()


# ═══════════════════════════════════════════════════════════════════════════
#  Effects & Filters Drawer (Ctrl+E)
# ═══════════════════════════════════════════════════════════════════════════
class EffectsPanel(QFrame):
    def __init__(self, parent: QWidget, pw: "PlayerWidget"):
        super().__init__(parent)
        self.pw = pw
        self.setObjectName("EffectsPanel")
        self.setStyleSheet(
            "QFrame#EffectsPanel { background: rgba(14, 14, 28, 0.94); border: 1px solid rgba(155,89,240,0.45); border-radius: 14px; }"
            "QLabel { color: #e6e6f0; font-size: 12px; background: transparent; }"
            "QCheckBox { color: #e6e6f0; font-size: 12px; background: transparent; }"
        )
        self.setFixedWidth(330)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        self.lbl_title = QLabel(i18n.t("effects_title"))
        self.lbl_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #b07af5;")
        hdr.addWidget(self.lbl_title, 1)
        btn_x = QPushButton("✕")
        btn_x.setObjectName("PlayerBtn")
        btn_x.setFixedSize(28, 28)
        btn_x.clicked.connect(self.pw._toggle_effects)
        hdr.addWidget(btn_x)
        lay.addLayout(hdr)

        self._sliders: dict[str, tuple[QLabel, QSlider, QLabel]] = {}
        self._add_slider(lay, "brightness", -100, 100, 0, lambda v: self._set_mpv("brightness", v))
        self._add_slider(lay, "contrast", -100, 100, 0, lambda v: self._set_mpv("contrast", v))
        self._add_slider(lay, "saturation", -100, 100, 0, lambda v: self._set_mpv("saturation", v))
        self._add_slider(lay, "gamma", -100, 100, 0, lambda v: self._set_mpv("gamma", v))
        self._add_slider(lay, "zoom", -5, 15, 0, lambda v: self._set_mpv("video-zoom", v / 10.0))

        rot_row = QHBoxLayout()
        self.lbl_rot = QLabel(i18n.t("rotation"))
        rot_row.addWidget(self.lbl_rot)
        self.rot_combo = QComboBox()
        self.rot_combo.setObjectName("PlayerCombo")
        self.rot_combo.addItems(["0°", "90°", "180°", "270°"])
        self.rot_combo.currentTextChanged.connect(lambda t: self._set_mpv("video-rotate", int(t.replace("°", ""))))
        rot_row.addWidget(self.rot_combo)
        lay.addLayout(rot_row)

        self.chk_deint = QCheckBox(i18n.t("deinterlace"))
        self.chk_deint.toggled.connect(lambda c: self._set_mpv("deinterlace", "yes" if c else "no"))
        lay.addWidget(self.chk_deint)

        self.btn_reset = QPushButton(i18n.t("reset_effects"))
        self.btn_reset.setObjectName("PlayerPrimaryBtn")
        self.btn_reset.clicked.connect(self.reset_all)
        lay.addWidget(self.btn_reset)

        for cls in (QPushButton, QComboBox, QSlider, QCheckBox):
            for w in self.findChildren(cls):
                w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def _add_slider(self, parent_lay, key: str, mn: int, mx: int, val: int, cb):
        row = QHBoxLayout()
        lbl = QLabel(i18n.t(key))
        lbl.setFixedWidth(90)
        val_lbl = QLabel(str(val))
        val_lbl.setFixedWidth(32)
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setObjectName("SeekSlider")
        sl.setRange(mn, mx)
        sl.setValue(val)
        sl.valueChanged.connect(lambda v, vl=val_lbl, fn=cb: (vl.setText(str(v)), fn(v)))
        row.addWidget(lbl)
        row.addWidget(sl, 1)
        row.addWidget(val_lbl)
        parent_lay.addLayout(row)
        self._sliders[key] = (lbl, sl, val_lbl)

    def _set_mpv(self, prop: str, value):
        if self.pw.player:
            try: self.pw.player[prop] = value
            except Exception: pass

    def reset_all(self):
        for _, (_, sl, _) in self._sliders.items():
            sl.setValue(0)
        self.rot_combo.setCurrentIndex(0)
        self.chk_deint.setChecked(False)

    def retranslate(self):
        self.lbl_title.setText(i18n.t("effects_title"))
        self.lbl_rot.setText(i18n.t("rotation"))
        self.chk_deint.setText(i18n.t("deinterlace"))
        self.btn_reset.setText(i18n.t("reset_effects"))
        for key, (lbl, _, _) in self._sliders.items():
            lbl.setText(i18n.t(key))


# ═══════════════════════════════════════════════════════════════════════════
#  Shortcuts Help Panel
# ═══════════════════════════════════════════════════════════════════════════
class ShortcutsPanel(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setStyleSheet("background: rgba(0, 0, 0, 0.88);")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setStyleSheet(
            "color: #e8e8f2; font-size: 13px; font-weight: 500;"
            'font-family: "Cascadia Code", "Consolas", monospace; background: transparent;'
        )
        layout.addWidget(self._label)
        self.refresh_text()
        self.hide()

    def refresh_text(self):
        self._label.setText(
            "MOOZATV Shortcuts\n\n"
            "Space: Play/Pause  •  ← / →: ±10s (Shift ±5s, Ctrl ±60s)\n"
            "1–9: Jump 10%–90%  •  ↑ / ↓ / Wheel: Volume 0–200%  •  M: Mute\n"
            "[ / ]: Speed ±0.25x  •  Backspace: 1.0x  •  L: Loop\n"
            "V / Shift+V: Subtitles  •  A: Audio  •  Q: Quality/Server\n"
            "D / Shift+D: Sub Delay ±0.5s  •  J / Shift+J: Audio Delay ±0.5s\n"
            "Z / Shift+Z: Sub Size ±2  •  R: Aspect Ratio  •  Ctrl+E: Effects\n"
            "F / F11 / Double-Click: Fullscreen  •  P: Screenshot  •  I: Info\n"
            "Right-Click: Quick Menu  •  H: Close Help"
        )


# ═══════════════════════════════════════════════════════════════════════════
#  Player Widget (Always LTR, Crisp SVG Icons, Quality Badge, Track Modals)
# ═══════════════════════════════════════════════════════════════════════════
class PlayerWidget(QWidget):
    back_requested = Signal()
    fullscreen_toggled = Signal(bool)
    favorite_toggled = Signal(bool)
    episode_requested = Signal(dict, list, int)
    item_switch_requested = Signal(dict, list, int)

    ASPECT_RATIOS = ["no", "16:9", "4:3", "2.35:1", "1:1"]
    ASPECT_LABELS = ["Auto", "16:9", "4:3", "2.35:1", "1:1"]

    def __init__(self):
        super().__init__()
        # ALWAYS Left-to-Right for video player controls & timeline!
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        self.player = None
        self.streams: list[dict] = []
        self._episodes: list[dict] = []
        self._ep_index: int = -1
        self._playlist_items: list[dict] = []
        self._playlist_index: int = -1
        self._stream_start_ts: float = 0.0
        self.is_fullscreen = False
        self.is_seeking = False
        self._current_item_id: str = ""
        self._current_meta: dict = {}
        self._current_stream_idx: int = 0
        self._pending_resume_pos: float = 0.0
        self._last_history_save: float = 0.0
        self._is_local_file: bool = False

        self._sub_delay = 0.0
        self._audio_delay = 0.0
        self._sub_size = 42
        self._aspect_idx = 0
        self._is_muted = False
        self._vol_before_mute = 100
        self._is_loop = False
        self._show_remaining = False
        self._help_visible = False
        self._effects_visible = False
        self._modal_mode = ""  # "sub" | "audio" | "quality"
        self._cur_sid: object = "no"
        self._cur_aid: object = None

        self._build_ui()
        self._init_mpv()

        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._sync_ui)
        self._timer.start()

        self._fs_hide_timer = QTimer(self)
        self._fs_hide_timer.setSingleShot(True)
        self._fs_hide_timer.setInterval(3000)
        self._fs_hide_timer.timeout.connect(self._auto_hide_fs_controls)

    # ── Icon button helper ────────────────────────────────────────────────
    @staticmethod
    def _icon_btn(icon_name: str, tooltip: str = "", size: int = 36, icon_px: int = 20) -> QPushButton:
        btn = QPushButton()
        btn.setIcon(svg_icon(icon_name, "#e8e8f2", icon_px))
        btn.setIconSize(QSize(icon_px, icon_px))
        btn.setFixedSize(size, size)
        if tooltip:
            btn.setToolTip(tooltip)
        btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 18px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.12); }"
        )
        return btn

    # ══════════════════════════════════════════════════════════════════════
    #  UI construction (Always LTR)
    # ══════════════════════════════════════════════════════════════════════
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Top Bar ──────────────────────────────────────────────────────
        self.top_bar = QWidget()
        self.top_bar.setStyleSheet("background: rgba(8, 8, 18, 0.72); border-bottom: 1px solid rgba(255,255,255,0.06);")
        top = QHBoxLayout(self.top_bar)
        top.setContentsMargins(14, 8, 14, 8)
        top.setSpacing(10)

        self.btn_back = QPushButton("  " + i18n.t("back"))
        self.btn_back.setIcon(svg_icon("back", "#ffffff", 18))
        self.btn_back.setIconSize(QSize(18, 18))
        self.btn_back.setFixedHeight(36)
        self.btn_back.setMinimumWidth(92)
        self.btn_back.setToolTip(i18n.t("back") + " (Esc)")
        self.btn_back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_back.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.12); border: 1px solid rgba(255,255,255,0.22);"
            "border-radius: 8px; padding: 4px 14px; color: #ffffff; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(155, 89, 240, 0.45); border-color: #9b59f0; }"
        )
        self.btn_back.clicked.connect(self._on_back)
        top.addWidget(self.btn_back)

        self.title_label = QLabel(i18n.t("player"))
        self.title_label.setStyleSheet("font-size: 15px; font-weight: 700; color: #ffffff; background: transparent;")
        top.addWidget(self.title_label, 1)

        # Live Quality / Resolution Badge (e.g. 1080p FHD • H264)
        self.quality_badge = QLabel("AUTO")
        self.quality_badge.setStyleSheet(
            "background: rgba(155, 89, 240, 0.22); border: 1px solid rgba(155, 89, 240, 0.5);"
            "border-radius: 6px; padding: 3px 10px; color: #d8b4fe; font-size: 11px; font-weight: 700;"
        )
        top.addWidget(self.quality_badge)

        # In-Player Channels / More Movies & Series Quick-Switcher Drawer button
        self.btn_channels_list = QPushButton("  " + i18n.t("other_channels"))
        self.btn_channels_list.setIcon(svg_icon("channels", "#f0f0f8", 17))
        self.btn_channels_list.setIconSize(QSize(17, 17))
        self.btn_channels_list.setStyleSheet(
            "QPushButton { background: rgba(16, 185, 129, 0.22); border: 1px solid rgba(16, 185, 129, 0.55);"
            "border-radius: 8px; padding: 5px 12px; color: #d1fae5; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(16, 185, 129, 0.38); }"
        )
        self.btn_channels_list.clicked.connect(self._open_playlist_modal)
        self.btn_channels_list.hide()
        top.addWidget(self.btn_channels_list)

        # In-Player Series Episodes Drawer button
        self.btn_episodes = QPushButton("  " + i18n.t("episodes_drawer"))
        self.btn_episodes.setIcon(svg_icon("episodes", "#f0f0f8", 18))
        self.btn_episodes.setIconSize(QSize(18, 18))
        self.btn_episodes.setStyleSheet(
            "QPushButton { background: rgba(168, 85, 247, 0.22); border: 1px solid rgba(168, 85, 247, 0.55);"
            "border-radius: 8px; padding: 5px 12px; color: #f3e8ff; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(168, 85, 247, 0.38); }"
        )
        self.btn_episodes.clicked.connect(self._open_episodes_modal)
        self.btn_episodes.hide()
        top.addWidget(self.btn_episodes)

        # Server/Quality selector pill
        self.btn_quality = QPushButton("  " + i18n.t("video_quality"))
        self.btn_quality.setIcon(svg_icon("quality", "#f0f0f8", 18))
        self.btn_quality.setIconSize(QSize(18, 18))
        self.btn_quality.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.12);"
            "border-radius: 8px; padding: 5px 12px; color: #f0f0f8; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(255,255,255,0.16); }"
        )
        self.btn_quality.clicked.connect(self._open_quality_modal)
        top.addWidget(self.btn_quality)

        # Download button
        self.btn_download = QPushButton("  " + i18n.t("download").replace("⬇ ", ""))
        self.btn_download.setIcon(svg_icon("download", "#ffffff", 17))
        self.btn_download.setIconSize(QSize(17, 17))
        self.btn_download.setStyleSheet(
            "QPushButton { background: #9b59f0; border: none; border-radius: 8px;"
            "padding: 6px 14px; color: white; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background: #b07af5; }"
        )
        self.btn_download.clicked.connect(self._download_current)
        top.addWidget(self.btn_download)

        # Favorite button inside Player top bar
        self.btn_fav_player = self._icon_btn("heart_outline", i18n.t("add_favorite"), 36, 19)
        self.btn_fav_player.clicked.connect(self._toggle_player_favorite)
        top.addWidget(self.btn_fav_player)

        root.addWidget(self.top_bar)

        # ── Video Surface + Overlays ─────────────────────────────────────
        self.video_container = QWidget()
        self.video_container.setStyleSheet("background: #000;")
        self.video_container.setMouseTracking(True)
        vc_layout = QVBoxLayout(self.video_container)
        vc_layout.setContentsMargins(0, 0, 0, 0)
        vc_layout.setSpacing(0)

        self.video_surface = QWidget()
        self.video_surface.setStyleSheet("background: #000;")
        self.video_surface.setMouseTracking(True)
        self.video_surface.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.video_surface.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.video_surface.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_surface.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.video_surface.customContextMenuRequested.connect(self._show_context_menu)
        self.video_surface.installEventFilter(self)
        vc_layout.addWidget(self.video_surface)

        root.addWidget(self.video_container, 1)

        self.osd = OSDLabel(self.video_container)
        self.track_modal = TrackModal(self.video_container)
        self.track_modal.track_selected.connect(self._on_modal_track_selected)
        self.track_modal.external_sub_requested.connect(self._load_external_sub_dialog)
        self.help_panel = ShortcutsPanel(self.video_container)
        self.effects_panel = EffectsPanel(self.video_container, self)

        # Center Connecting / Buffering Pill + Next Server Failover
        self.center_loader = QFrame(self.video_container)
        self.center_loader.setObjectName("CenterLoader")
        self.center_loader.setFixedWidth(300)
        self.center_loader.setStyleSheet(
            "QFrame#CenterLoader {"
            "  background: rgba(10, 12, 24, 0.88);"
            "  border: 1px solid rgba(229, 9, 20, 0.55);"
            "  border-radius: 16px;"
            "}"
        )
        cl_lay = QVBoxLayout(self.center_loader)
        cl_lay.setContentsMargins(18, 14, 18, 14)
        cl_lay.setSpacing(8)
        self.lbl_center_status = QLabel("⏳  " + i18n.t("buffering_stream"))
        self.lbl_center_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_center_status.setStyleSheet("color: #ffffff; font-size: 13.5px; font-weight: 800; background: transparent;")
        cl_lay.addWidget(self.lbl_center_status)

        self.btn_try_next_srv = QPushButton(i18n.t("next_server_try"))
        self.btn_try_next_srv.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_try_next_srv.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.12); border: 1px solid rgba(255,255,255,0.25);"
            "border-radius: 9px; padding: 6px 14px; color: #f8fafc; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(229, 9, 20, 0.72); border-color: #ffffff; }"
        )
        self.btn_try_next_srv.clicked.connect(self._cycle_quality)
        cl_lay.addWidget(self.btn_try_next_srv)
        self.center_loader.hide()

        # Netflix / Shahid Floating "Next Episode" Prompt (appears near end of episode)
        self.btn_up_next_pill = QPushButton("⏭  " + i18n.t("next_episode"), self.video_container)
        self.btn_up_next_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_up_next_pill.setFixedHeight(42)
        self.btn_up_next_pill.setMinimumWidth(190)
        self.btn_up_next_pill.setStyleSheet(
            "QPushButton { background: rgba(255, 255, 255, 0.94); border: 2px solid #e50914;"
            "border-radius: 10px; padding: 6px 18px; color: #0f172a; font-size: 13px; font-weight: 900; }"
            "QPushButton:hover { background: #e50914; color: #ffffff; }"
        )
        self.btn_up_next_pill.clicked.connect(self._play_next_episode)
        self.btn_up_next_pill.hide()

        # Floating Timeline Hover Preview Tooltip
        self.seek_preview_lbl = QLabel("00:00", self)
        self.seek_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.seek_preview_lbl.setFixedSize(78, 28)
        self.seek_preview_lbl.setStyleSheet(
            "background: rgba(12, 12, 24, 0.96); border: 1px solid rgba(229, 9, 20, 0.80);"
            "border-radius: 7px; color: #ffffff; font-size: 12px; font-weight: 800; font-family: Consolas, monospace;"
        )
        self.seek_preview_lbl.hide()

        self.video_container.installEventFilter(self)

        # ── Sleek Bottom Transport Bar (Netflix / Shahid VIP HUD) ────────
        self.controls_bar = QWidget()
        self.controls_bar.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
            "  stop:0 rgba(8, 8, 18, 0.72), stop:1 rgba(5, 5, 14, 0.94));"
            "border-top: 1px solid rgba(255,255,255,0.08);"
        )
        ctrl = QVBoxLayout(self.controls_bar)
        ctrl.setContentsMargins(18, 6, 18, 10)
        ctrl.setSpacing(6)

        # Row 1: Timeline (Left time — Seek bar — Right time)
        seek = QHBoxLayout()
        seek.setSpacing(10)
        self.time_cur = QLabel("00:00")
        self.time_cur.setStyleSheet("color: #d0d0e0; font-size: 12px; font-weight: 600; font-family: Consolas, monospace; background: transparent;")

        self.seek_slider = ClickSeekSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 7px; background: rgba(255,255,255,0.24); border-radius: 3px; }"
            "QSlider::sub-page:horizontal { background: #e50914; border-radius: 3px; }"
            "QSlider::handle:horizontal { background: #ffffff; width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; border: 2px solid rgba(155,89,240,0.4); }"
            "QSlider::handle:horizontal:hover { background: #e50914; border-color: #ffffff; width: 18px; height: 18px; margin: -6px 0; border-radius: 9px; }"
        )
        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "is_seeking", True))
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.clicked_seek.connect(self._on_click_seek)
        self.seek_slider.hovered_ratio.connect(self._on_seek_hovered)
        self.seek_slider.hover_left.connect(self.seek_preview_lbl.hide)

        self.time_total = QLabel("00:00")
        self.time_total.setCursor(Qt.CursorShape.PointingHandCursor)
        self.time_total.setStyleSheet("color: #d0d0e0; font-size: 12px; font-weight: 600; font-family: Consolas, monospace; background: transparent;")
        self.time_total.mousePressEvent = lambda _: self._toggle_remaining_time()

        seek.addWidget(self.time_cur)
        seek.addWidget(self.seek_slider, 1)
        seek.addWidget(self.time_total)
        ctrl.addLayout(seek)

        # Row 2: Left Controls | Centered Play Cluster | Right Controls
        r2 = QHBoxLayout()
        r2.setSpacing(6)

        # Left cluster: Subtitles, Audio, Aspect, Speed
        self.btn_sub = self._icon_btn("subtitles", i18n.t("subtitles") + " (V)", 36, 20)
        self.btn_sub.clicked.connect(self._open_sub_modal)
        r2.addWidget(self.btn_sub)

        self.btn_audio = self._icon_btn("audio", i18n.t("audio") + " (A)", 36, 20)
        self.btn_audio.clicked.connect(self._open_audio_modal)
        r2.addWidget(self.btn_audio)

        self.btn_aspect = self._icon_btn("aspect", "Aspect Ratio (R)", 36, 20)
        self.btn_aspect.clicked.connect(self._cycle_aspect)
        r2.addWidget(self.btn_aspect)

        self.speed_combo = QComboBox()
        self.speed_combo.setObjectName("PlayerCombo")
        self.speed_combo.addItems(["0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x"])
        self.speed_combo.setCurrentText("1.0x")
        self.speed_combo.setFixedWidth(68)
        self.speed_combo.currentTextChanged.connect(self._set_speed)
        r2.addWidget(self.speed_combo)

        r2.addStretch(1)

        # Center cluster: Prev Ep | Stop | Rewind | BIG Circular Play/Pause | Forward | Next Server | Next Ep
        self.btn_prev_ep = self._icon_btn("skip_back", i18n.t("prev_episode") + " (B)", 36, 20)
        self.btn_prev_ep.clicked.connect(self._play_prev_episode)
        self.btn_prev_ep.hide()
        r2.addWidget(self.btn_prev_ep)

        self.btn_stop = self._icon_btn("stop", i18n.t("stop"), 36, 18)
        self.btn_stop.clicked.connect(self._on_back)
        r2.addWidget(self.btn_stop)

        self.btn_bwd = self._icon_btn("rewind", "-10s (←)", 38, 22)
        self.btn_bwd.clicked.connect(lambda: self.seek_relative(-10))
        r2.addWidget(self.btn_bwd)

        self.btn_play = QPushButton()
        self.btn_play.setIcon(svg_icon("pause", "#10101c", 22))
        self.btn_play.setIconSize(QSize(22, 22))
        self.btn_play.setFixedSize(46, 46)
        self.btn_play.setToolTip("Play / Pause (Space)")
        self.btn_play.setStyleSheet(
            "QPushButton { background: #ffffff; border: none; border-radius: 23px; }"
            "QPushButton:hover { background: #e6d8ff; }"
        )
        self.btn_play.clicked.connect(self.toggle_pause)
        r2.addWidget(self.btn_play)

        self.btn_fwd = self._icon_btn("forward", "+10s (→)", 38, 22)
        self.btn_fwd.clicked.connect(lambda: self.seek_relative(10))
        r2.addWidget(self.btn_fwd)

        self.btn_next_srv = self._icon_btn("quality", "Next Server (Q)", 36, 19)
        self.btn_next_srv.clicked.connect(self._cycle_quality)
        r2.addWidget(self.btn_next_srv)

        self.btn_next_ep = self._icon_btn("skip_next", i18n.t("next_episode") + " (N)", 36, 20)
        self.btn_next_ep.clicked.connect(self._play_next_episode)
        self.btn_next_ep.hide()
        r2.addWidget(self.btn_next_ep)

        r2.addStretch(1)

        # Right cluster: Loop, Effects, Screenshot, Help, Volume + Slider + %, Fullscreen
        self.btn_loop = self._icon_btn("loop", "Loop (L)", 34, 18)
        self.btn_loop.clicked.connect(self._toggle_loop)
        r2.addWidget(self.btn_loop)

        self.btn_effects = self._icon_btn("effects", "Effects (Ctrl+E)", 34, 18)
        self.btn_effects.clicked.connect(self._toggle_effects)
        r2.addWidget(self.btn_effects)

        self.btn_ss = self._icon_btn("camera", "Screenshot (P)", 34, 18)
        self.btn_ss.clicked.connect(self._take_screenshot)
        r2.addWidget(self.btn_ss)

        self.btn_help = self._icon_btn("keyboard", "Shortcuts (H)", 34, 18)
        self.btn_help.clicked.connect(self._toggle_help)
        r2.addWidget(self.btn_help)

        self.btn_mute = self._icon_btn("volume", "Mute (M)", 34, 19)
        self.btn_mute.clicked.connect(self._toggle_mute)
        r2.addWidget(self.btn_mute)

        self.vol_slider = ClickSeekSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 200)
        self.vol_slider.setValue(100)
        self.vol_slider.setFixedWidth(90)
        self.vol_slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 4px; background: rgba(255,255,255,0.2); border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #22c55e; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #ffffff; width: 11px; height: 11px; margin: -4px 0; border-radius: 5px; }"
        )
        self.vol_slider.valueChanged.connect(self._set_volume)
        r2.addWidget(self.vol_slider)

        self.vol_pct_label = QLabel("100%")
        self.vol_pct_label.setFixedWidth(38)
        self.vol_pct_label.setStyleSheet("color: #c8c8d8; font-size: 11px; font-weight: 600; font-family: Consolas, monospace; background: transparent;")
        r2.addWidget(self.vol_pct_label)

        self.btn_fs = self._icon_btn("fullscreen", "Fullscreen (F)", 36, 20)
        self.btn_fs.clicked.connect(self.toggle_fullscreen)
        r2.addWidget(self.btn_fs)

        ctrl.addLayout(r2)
        root.addWidget(self.controls_bar)

        for cls in (QPushButton, QComboBox, QSlider):
            for w in self.findChildren(cls):
                w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    # ══════════════════════════════════════════════════════════════════════
    #  mpv initialisation
    # ══════════════════════════════════════════════════════════════════════
    def _init_mpv(self):
        if not MPV_AVAILABLE:
            return
        try:
            ss_dir = os.path.join(os.path.expanduser("~"), "Pictures", "MOOZATV")
            os.makedirs(ss_dir, exist_ok=True)
            self.player = mpv.MPV(
                wid=str(int(self.video_surface.winId())),
                hwdec="auto-safe",
                vo="gpu",
                ytdl=False,
                tls_verify="no",
                keep_open="yes",
                sub_auto="fuzzy",
                sub_font="Segoe UI",
                sub_font_size=self._sub_size,
                volume_max=200,
                cache="yes",
                cache_secs=45,
                demuxer_readahead_secs=35,
                demuxer_max_bytes="400MiB",
                demuxer_max_back_bytes="100MiB",
                cache_pause="yes",
                cache_pause_initial="no",
                cache_pause_wait=2,
                network_timeout=45,
                hls_bitrate="max",
                framedrop="vo",
                user_agent="VLC/3.0.20 LibVLC/3.0.20",
                stream_lavf_o="reconnect=1,reconnect_streamed=1,reconnect_delay_max=5,rw_timeout=15000000",
                demuxer_lavf_o="reconnect=1,reconnect_streamed=1,reconnect_delay_max=5",
                screenshot_directory=ss_dir,
                screenshot_template="MOOZATV_%tY%tm%td_%tH%tM%tS",
            )
        except Exception:
            self.player = None

    # ══════════════════════════════════════════════════════════════════════
    #  Event filter
    # ══════════════════════════════════════════════════════════════════════
    def eventFilter(self, obj, event):
        t = event.type()
        if obj is self.video_container and t == QEvent.Type.Resize:
            self._reposition_overlays()
        elif obj is self.video_surface:
            if t == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                self.toggle_fullscreen()
                return True
            if t == QEvent.Type.Wheel:
                self._adjust_volume(5 if event.angleDelta().y() > 0 else -5)
                return True
            if t == QEvent.Type.MouseMove and self.is_fullscreen:
                self.video_surface.unsetCursor()
                self.top_bar.setVisible(True)
                self.controls_bar.setVisible(True)
                self._fs_hide_timer.start()
        return super().eventFilter(obj, event)

    def _auto_hide_fs_controls(self):
        if self.is_fullscreen and not self._effects_visible and not self._help_visible and not self.track_modal.isVisible():
            self.seek_preview_lbl.hide()
            self.top_bar.setVisible(False)
            self.controls_bar.setVisible(False)
            self.video_surface.setCursor(Qt.CursorShape.BlankCursor)

    def _reposition_overlays(self):
        cw = self.video_container.width()
        ch = self.video_container.height()
        ow = min(380, max(200, cw - 40))
        self.osd.setFixedWidth(ow)
        self.osd.move((cw - ow) // 2, 20)
        self.help_panel.setGeometry(0, 0, cw, ch)
        self.track_modal.move((cw - self.track_modal.width()) // 2, max(20, (ch - self.track_modal.height()) // 2))
        self.center_loader.adjustSize()
        self.center_loader.move(max(10, (cw - self.center_loader.width()) // 2), max(20, (ch - self.center_loader.height()) // 2))
        self.btn_up_next_pill.adjustSize()
        self.btn_up_next_pill.move(max(16, cw - self.btn_up_next_pill.width() - 26), max(16, ch - self.btn_up_next_pill.height() - 22))
        self.effects_panel.adjustSize()
        self.effects_panel.move(max(10, cw - self.effects_panel.width() - 16), max(10, ch - self.effects_panel.height() - 16))

    # ══════════════════════════════════════════════════════════════════════
    #  Track Modals (Subtitles / Audio / Quality)
    # ══════════════════════════════════════════════════════════════════════
    def _open_sub_modal(self):
        if self._modal_mode == "sub" and self.track_modal.isVisible():
            self.track_modal.hide()
            return
        self._modal_mode = "sub"
        tracks = (self.player.track_list or []) if self.player else []
        items: list[tuple[str, object]] = [(i18n.t("sub_off"), "no")]
        for t in tracks:
            if t.get("type") == "sub":
                lbl = t.get("title") or t.get("lang") or f"Subtitle {t.get('id')}"
                items.append((str(lbl), t.get("id")))
        self.track_modal.open_tracks(i18n.t("subtitles").rstrip(":"), items, self._cur_sid, show_ext_btn=True)
        self._reposition_overlays()

    def _open_audio_modal(self):
        if self._modal_mode == "audio" and self.track_modal.isVisible():
            self.track_modal.hide()
            return
        self._modal_mode = "audio"
        tracks = (self.player.track_list or []) if self.player else []
        items: list[tuple[str, object]] = []
        for t in tracks:
            if t.get("type") == "audio":
                lbl = t.get("title") or t.get("lang") or f"Audio {t.get('id')}"
                items.append((str(lbl), t.get("id")))
        if not items:
            items = [("Default", None)]
        self.track_modal.open_tracks(i18n.t("audio").rstrip(":"), items, self._cur_aid, show_ext_btn=False)
        self._reposition_overlays()

    def _open_quality_modal(self):
        if self._modal_mode == "quality" and self.track_modal.isVisible():
            self.track_modal.hide()
            return
        self._modal_mode = "quality"
        items: list[tuple[str, object]] = []
        for i, s in enumerate(self.streams):
            name = s.get("name", i18n.t("server_label"))
            stitle = s.get("title", i18n.t("link_label", i=i + 1))
            items.append((f"{name} — {stitle}".replace("\n", " | ")[:65], i))
        self.track_modal.open_tracks(i18n.t("server_quality").rstrip(":"), items, self._current_stream_idx, show_ext_btn=False)
        self._reposition_overlays()

    def _open_episodes_modal(self):
        if not self._episodes:
            return
        if self._modal_mode == "episodes" and self.track_modal.isVisible():
            self.track_modal.hide()
            return
        self._modal_mode = "episodes"
        items: list[tuple[str, object]] = []
        for i, ep in enumerate(self._episodes):
            s = ep.get("_norm_season") or ep.get("season") or 1
            if s in (0, 999):
                s = 1
            e = ep.get("_norm_episode") or ep.get("episode") or (i + 1)
            raw = (ep.get("title") or ep.get("name") or f"{i18n.t('episodes')} {e}").replace("\n", " ").strip()
            prefix = "▶ " if i == self._ep_index else ""
            items.append((f"{prefix}S{int(s):02d}•E{int(e):02d} — {raw}"[:76], i))
        self.track_modal.open_tracks(i18n.t("episodes_drawer"), items, self._ep_index, show_ext_btn=False, wide=True)
        self._reposition_overlays()

    def _open_playlist_modal(self):
        if not self._playlist_items:
            return
        if self._modal_mode == "playlist" and self.track_modal.isVisible():
            self.track_modal.hide()
            return
        self._modal_mode = "playlist"
        items: list[tuple[str, object]] = []
        for i, m in enumerate(self._playlist_items):
            nm = (m.get("name") or f"Item {i + 1}").replace("\n", " ").strip()
            prefix = "▶ " if i == self._playlist_index else ""
            items.append((f"{prefix}{nm}"[:72], i))
        is_live = self._is_live_playlist()
        title = i18n.t("other_channels") if is_live else i18n.t("more_in_section")
        self.track_modal.open_tracks(title, items, self._playlist_index, show_ext_btn=False, wide=True)
        self._reposition_overlays()

    def _is_live_playlist(self) -> bool:
        m = self._current_meta or {}
        iid = str(m.get("id") or self._current_item_id or "")
        return m.get("type") == "tv" or iid.startswith(("bein:", "yalla:", "m3u_", "direct_")) or (iid.startswith("iptv:") and (":live:" in iid or ":m3u:" in iid or ":stalker:" in iid))

    def _on_modal_track_selected(self, data):
        if self._modal_mode == "sub" and self.player:
            self._cur_sid = data
            self.player.sid = data if data is not None else "no"
        elif self._modal_mode == "audio" and self.player and data is not None:
            self._cur_aid = data
            self.player.aid = data
        elif self._modal_mode == "quality" and isinstance(data, int):
            self.play_stream_index(data)
        elif self._modal_mode == "episodes" and isinstance(data, int):
            if 0 <= data < len(self._episodes) and data != self._ep_index:
                self._save_watch_position()
                self.episode_requested.emit(self._episodes[data], self._episodes, data)
        elif self._modal_mode == "playlist" and isinstance(data, int):
            if 0 <= data < len(self._playlist_items) and data != self._playlist_index:
                self._save_watch_position()
                self.item_switch_requested.emit(self._playlist_items[data], self._playlist_items, data)

    def _sync_episode_controls(self):
        has_eps = len(self._episodes) > 1 and 0 <= self._ep_index < len(self._episodes)
        has_pl = len(self._playlist_items) > 1 and 0 <= self._playlist_index < len(self._playlist_items)
        self.btn_episodes.setVisible(has_eps)
        self.btn_channels_list.setVisible(has_pl)
        if has_pl:
            is_live = self._is_live_playlist()
            self.btn_channels_list.setText("  " + i18n.t("other_channels" if is_live else "more_in_section"))

        show_nav = has_eps or has_pl
        self.btn_prev_ep.setVisible(show_nav)
        self.btn_next_ep.setVisible(show_nav)
        if has_eps:
            self.btn_prev_ep.setEnabled(self._ep_index > 0)
            self.btn_next_ep.setEnabled(self._ep_index + 1 < len(self._episodes))
            self.btn_prev_ep.setToolTip(i18n.t("prev_episode") + " (B)")
            self.btn_next_ep.setToolTip(i18n.t("next_episode") + " (N)")
        elif has_pl:
            self.btn_prev_ep.setEnabled(self._playlist_index > 0)
            self.btn_next_ep.setEnabled(self._playlist_index + 1 < len(self._playlist_items))
            self.btn_prev_ep.setToolTip(i18n.t("prev_item") + " (B)")
            self.btn_next_ep.setToolTip(i18n.t("next_item") + " (N)")
        if not has_eps:
            self.btn_up_next_pill.hide()

    def _play_prev_episode(self):
        if self._episodes and self._ep_index > 0:
            self._save_watch_position()
            nxt = self._ep_index - 1
            self.episode_requested.emit(self._episodes[nxt], self._episodes, nxt)
        elif self._playlist_items and self._playlist_index > 0:
            self._save_watch_position()
            nxt = self._playlist_index - 1
            self.item_switch_requested.emit(self._playlist_items[nxt], self._playlist_items, nxt)

    def _play_next_episode(self):
        if self._episodes and 0 <= self._ep_index + 1 < len(self._episodes):
            self._save_watch_position()
            nxt = self._ep_index + 1
            self.btn_up_next_pill.hide()
            self.episode_requested.emit(self._episodes[nxt], self._episodes, nxt)
        elif self._playlist_items and 0 <= self._playlist_index + 1 < len(self._playlist_items):
            self._save_watch_position()
            nxt = self._playlist_index + 1
            self.item_switch_requested.emit(self._playlist_items[nxt], self._playlist_items, nxt)

    # ══════════════════════════════════════════════════════════════════════
    #  Right-Click Context Menu
    # ══════════════════════════════════════════════════════════════════════
    def _show_context_menu(self, pos):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #16162a; color: #f0f0f8; border: 1px solid rgba(155,89,240,0.4); border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 7px 22px; border-radius: 5px; }"
            "QMenu::item:selected { background: #9b59f0; color: white; }"
        )
        paused = self.player.pause if self.player else False
        menu.addAction(("▶ " + i18n.t("play")) if paused else ("⏸ " + i18n.t("pause")), self.toggle_pause)
        menu.addAction("⏹ " + i18n.t("stop"), self._on_back)
        menu.addSeparator()
        menu.addAction(i18n.t("subtitles").rstrip(":") + "...", self._open_sub_modal)
        menu.addAction(i18n.t("audio").rstrip(":") + "...", self._open_audio_modal)
        if self.streams:
            menu.addAction(i18n.t("video_quality") + "...", self._open_quality_modal)
        menu.addSeparator()
        menu.addAction(i18n.t("effects_title") + " (Ctrl+E)", self._toggle_effects)
        menu.addAction(i18n.t("loop_on") if self._is_loop else i18n.t("loop_off"), self._toggle_loop)
        menu.addAction("Screenshot (P)", self._take_screenshot)
        menu.addAction(i18n.t("fullscreen") + " (F)", self.toggle_fullscreen)
        menu.exec(self.video_surface.mapToGlobal(pos))

    # ══════════════════════════════════════════════════════════════════════
    #  OSD & Keyboard Shortcuts (35+)
    # ══════════════════════════════════════════════════════════════════════
    def _osd(self, text: str, duration: int = 1800):
        self.osd.show_message(text, duration)

    @staticmethod
    def _vol_bar(vol: int) -> str:
        filled = max(0, min(14, int(vol / 15)))
        return "█" * filled + "░" * (14 - filled)

    def handle_key(self, event) -> bool:
        key = event.key()
        mod = event.modifiers()
        shift = bool(mod & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mod & Qt.KeyboardModifier.ControlModifier)
        K = Qt.Key

        if key == K.Key_E and ctrl:
            self._toggle_effects(); return True
        if key == K.Key_L and not ctrl:
            self._toggle_loop(); return True
        if key == K.Key_Space:
            self.toggle_pause(); return True

        if key == K.Key_Left:
            sec = -60 if ctrl else (-5 if shift else -10)
            self.seek_relative(sec)
            pos = (self.player.time_pos or 0) + sec if self.player else 0
            self._osd(f"⏪  {sec:+d}s  →  {self._fmt(max(0, pos))}"); return True
        if key == K.Key_Right:
            sec = 60 if ctrl else (5 if shift else 10)
            self.seek_relative(sec)
            pos = (self.player.time_pos or 0) + sec if self.player else 0
            self._osd(f"⏩  {sec:+d}s  →  {self._fmt(max(0, pos))}"); return True
        if key == K.Key_Home and self.player:
            try: self.player.seek(0, "absolute")
            except Exception: pass
            self._osd("⏮  " + i18n.t("start")); return True
        if key == K.Key_End and self.player and self.player.duration:
            try: self.player.seek(self.player.duration - 2, "absolute")
            except Exception: pass
            self._osd("⏭  " + i18n.t("end")); return True
        if key == K.Key_PageUp:
            self.seek_relative(300); self._osd("⏩  +5 min"); return True
        if key == K.Key_PageDown:
            self.seek_relative(-300); self._osd("⏪  −5 min"); return True
        if K.Key_1 <= key <= K.Key_9 and not ctrl and not shift:
            pct = (key - K.Key_1 + 1) * 10
            if self.player and self.player.duration:
                target = self.player.duration * pct / 100
                try: self.player.seek(target, "absolute")
                except Exception: pass
                self._osd(f"⏩  {pct}%  →  {self._fmt(target)}")
            return True

        if key == K.Key_Period and self.player:
            try: self.player.frame_step()
            except Exception: pass
            self._osd("⏭  Frame →"); return True
        if key == K.Key_Comma and self.player:
            try: self.player.frame_back_step()
            except Exception: pass
            self._osd("⏮  ← Frame"); return True

        if key in (K.Key_Up, K.Key_VolumeUp):
            self._adjust_volume(5); return True
        if key in (K.Key_Down, K.Key_VolumeDown):
            self._adjust_volume(-5); return True
        if key in (K.Key_M, K.Key_VolumeMute):
            self._toggle_mute(); return True
        if key == K.Key_0 and not ctrl:
            self.vol_slider.setValue(100); self._osd(f"🔊  100%"); return True

        if key == K.Key_BracketRight:
            self._adjust_speed(0.25); return True
        if key == K.Key_BracketLeft:
            self._adjust_speed(-0.25); return True
        if key == K.Key_Backspace:
            self._set_speed_value(1.0); self._osd("⏱  Speed  1.0x"); return True

        if key == K.Key_V:
            self._subs_off() if shift else self._cycle_subs(); return True
        if key == K.Key_D:
            self._adjust_sub_delay(0.5 if not shift else -0.5); return True
        if key == K.Key_Z:
            self._adjust_sub_size(2 if not shift else -2); return True
        if key == K.Key_A:
            self._cycle_audio(); return True
        if key == K.Key_J:
            self._adjust_audio_delay(0.5 if not shift else -0.5); return True
        if key == K.Key_Q:
            self._cycle_quality(); return True
        if key == K.Key_N and not ctrl:
            self._play_next_episode(); return True
        if key == K.Key_B and not ctrl:
            self._play_prev_episode(); return True
        if key in (K.Key_F, K.Key_F11):
            self.toggle_fullscreen(); return True
        if key == K.Key_R:
            self._cycle_aspect(); return True
        if key == K.Key_P:
            self._take_screenshot(); return True
        if key == K.Key_I:
            self._show_info(); return True
        if key in (K.Key_H, K.Key_Question):
            self._toggle_help(); return True
        if key in (K.Key_MediaTogglePlayPause, K.Key_MediaPlay, K.Key_MediaPause):
            self.toggle_pause(); return True
        if key == K.Key_MediaStop:
            self._on_back(); return True

        if key == K.Key_Escape:
            if self.track_modal.isVisible():
                self.track_modal.hide(); return True
            if self._help_visible:
                self._toggle_help(); return True
            if self._effects_visible:
                self._toggle_effects(); return True
            if self.is_fullscreen:
                self.toggle_fullscreen(); return True
            self._on_back(); return True

        return False

    # ══════════════════════════════════════════════════════════════════════
    #  Actions
    # ══════════════════════════════════════════════════════════════════════
    def _adjust_volume(self, delta: int):
        new_vol = max(0, min(200, self.vol_slider.value() + delta))
        self.vol_slider.setValue(new_vol)
        if self._is_muted and new_vol > 0:
            self._is_muted = False
        self._osd(f"🔊  {new_vol}%  {self._vol_bar(new_vol)}")

    def _toggle_mute(self):
        if self._is_muted:
            self._is_muted = False
            self.vol_slider.setValue(self._vol_before_mute)
            self._osd(f"🔊  {self._vol_before_mute}%")
        else:
            self._vol_before_mute = self.vol_slider.value()
            self._is_muted = True
            self.vol_slider.setValue(0)
            self._osd("🔇  Muted")

    def _adjust_speed(self, delta: float):
        if not self.player:
            return
        new_speed = round(max(0.25, min(3.0, (self.player.speed or 1.0) + delta)), 2)
        self._set_speed_value(new_speed)
        self._osd(f"⏱  Speed  {new_speed}x")

    def _set_speed_value(self, speed: float):
        if self.player:
            self.player.speed = speed
        text = f"{speed}x"
        self.speed_combo.blockSignals(True)
        idx = self.speed_combo.findText(text)
        if idx >= 0:
            self.speed_combo.setCurrentIndex(idx)
        self.speed_combo.blockSignals(False)

    def _cycle_subs(self):
        if not self.player:
            return
        tracks = [t for t in (self.player.track_list or []) if t.get("type") == "sub"]
        ids: list[object] = ["no"] + [t.get("id") for t in tracks]
        if len(ids) <= 1:
            self._osd("💬  " + i18n.t("sub_off")); return
        cur = ids.index(self._cur_sid) if self._cur_sid in ids else 0
        nxt = ids[(cur + 1) % len(ids)]
        self._cur_sid = nxt
        self.player.sid = nxt
        name = i18n.t("sub_off") if nxt == "no" else next((t.get("title") or t.get("lang") or f"Sub {nxt}" for t in tracks if t.get("id") == nxt), str(nxt))
        self._osd(f"💬  {name}")

    def _subs_off(self):
        if self.player:
            self.player.sid = "no"
        self._cur_sid = "no"
        self._osd("💬  " + i18n.t("sub_off"))

    def _load_external_sub_dialog(self):
        if not self.player:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, i18n.t("load_sub_file"), "",
            "Subtitles (*.srt *.ass *.ssa *.vtt *.sub);;All Files (*.*)",
        )
        if path:
            try:
                self.player.sub_add(path, "select")
                self.track_modal.hide()
                self._osd(f"💬  {os.path.basename(path)}")
            except Exception as e:
                self._osd(f"Error: {e}")

    def _cycle_audio(self):
        if not self.player:
            return
        tracks = [t for t in (self.player.track_list or []) if t.get("type") == "audio"]
        if len(tracks) <= 1:
            return
        ids = [t.get("id") for t in tracks]
        cur = ids.index(self._cur_aid) if self._cur_aid in ids else 0
        nxt = ids[(cur + 1) % len(ids)]
        self._cur_aid = nxt
        self.player.aid = nxt
        name = next((t.get("title") or t.get("lang") or f"Audio {nxt}" for t in tracks if t.get("id") == nxt), str(nxt))
        self._osd(f"🔊  {name}")

    def _cycle_quality(self):
        if len(self.streams) <= 1:
            return
        nxt = (self._current_stream_idx + 1) % len(self.streams)
        self.play_stream_index(nxt)
        self._osd(f"📡  {self.streams[nxt].get('name', '')}")

    def _cycle_aspect(self):
        self._aspect_idx = (self._aspect_idx + 1) % len(self.ASPECT_RATIOS)
        if self.player:
            self.player["video-aspect-override"] = self.ASPECT_RATIOS[self._aspect_idx]
        self._osd(f"⬛  Aspect  {self.ASPECT_LABELS[self._aspect_idx]}")

    def _toggle_loop(self):
        self._is_loop = not self._is_loop
        if self.player:
            self.player["loop-file"] = "inf" if self._is_loop else "no"
        self.btn_loop.setIcon(svg_icon("loop", "#b07af5" if self._is_loop else "#e8e8f2", 18))
        self._osd(i18n.t("loop_on") if self._is_loop else i18n.t("loop_off"))

    def _toggle_effects(self):
        self._effects_visible = not self._effects_visible
        if self._effects_visible:
            self._reposition_overlays()
            self.effects_panel.show()
            self.effects_panel.raise_()
        else:
            self.effects_panel.hide()

    def _toggle_remaining_time(self):
        self._show_remaining = not self._show_remaining
        self._sync_ui()

    def _adjust_sub_delay(self, delta: float):
        if not self.player: return
        self._sub_delay = round(self._sub_delay + delta, 1)
        self.player["sub-delay"] = self._sub_delay
        self._osd(f"Sub Delay  {self._sub_delay:+.1f}s")

    def _adjust_audio_delay(self, delta: float):
        if not self.player: return
        self._audio_delay = round(self._audio_delay + delta, 1)
        self.player["audio-delay"] = self._audio_delay
        self._osd(f"Audio Delay  {self._audio_delay:+.1f}s")

    def _adjust_sub_size(self, delta: int):
        if not self.player: return
        self._sub_size = max(16, min(80, self._sub_size + delta))
        self.player["sub-font-size"] = self._sub_size
        self._osd(f"Sub Size  {self._sub_size}")

    def _take_screenshot(self):
        if not self.player: return
        try:
            self.player.screenshot("video")
            self._osd(f"Screenshot saved → Pictures\\MOOZATV", 2500)
        except Exception as e:
            self._osd(f"Screenshot failed: {e}")

    def _show_info(self):
        if not self.player: return
        try:
            pos = self._fmt(self.player.time_pos or 0)
            dur = self._fmt(self.player.duration or 0) if (self.player.duration or 0) > 0 else "LIVE"
            fps = f"{self.player.container_fps or 0:.1f}"
            w, h = self.player.width or "?", self.player.height or "?"
            codec = self.player.video_codec or "?"
            br = self.player.video_bitrate
            br_str = f"{br // 1000}kbps" if br else "?"
            self._osd(f"{pos}/{dur}  •  {w}×{h}  •  {fps}fps  •  {codec}  •  {br_str}", 3500)
        except Exception:
            pass

    def _toggle_help(self):
        self._help_visible = not self._help_visible
        if self._help_visible:
            self._reposition_overlays()
            self.help_panel.show()
            self.help_panel.raise_()
        else:
            self.help_panel.hide()

    # ══════════════════════════════════════════════════════════════════════
    #  Public API
    # ══════════════════════════════════════════════════════════════════════
    def _sync_fav_btn(self):
        fav_id = str((self._current_meta or {}).get("id") or self._current_item_id or "")
        is_fav = favorites.is_favorite(fav_id)
        self.btn_fav_player.setIcon(svg_icon("heart" if is_fav else "heart_outline", "#ef4444" if is_fav else "#e8e8f2", 19))
        self.btn_fav_player.setToolTip(i18n.t("remove_favorite") if is_fav else i18n.t("add_favorite"))

    def _toggle_player_favorite(self):
        meta = dict(self._current_meta or {})
        if not meta.get("id"):
            meta["id"] = self._current_item_id
        if not meta.get("name"):
            meta["name"] = self.title_label.text()
        state = favorites.toggle(meta)
        self._sync_fav_btn()
        self.favorite_toggled.emit(state)
        self._osd(i18n.t("remove_favorite" if state else "add_favorite"))

    def load_streams(
        self,
        title: str,
        streams: list[dict],
        item_id: str = "",
        meta: dict | None = None,
        episodes: list[dict] | None = None,
        ep_index: int = -1,
        playlist_items: list[dict] | None = None,
        playlist_index: int = -1,
    ):
        self.title_label.setText(title)
        self._is_local_file = False
        self._current_item_id = item_id or title
        self._current_meta = meta or {}
        self._episodes = list(episodes) if episodes else []
        self._ep_index = ep_index if episodes else -1
        self._playlist_items = list(playlist_items) if playlist_items else []
        self._playlist_index = playlist_index if playlist_items else -1
        self._pending_resume_pos = watch_history.get_position(self._current_item_id)
        self.btn_download.setVisible(True)
        self.btn_quality.setVisible(True)
        self.quality_badge.setText("...")
        self.btn_up_next_pill.hide()
        self._sync_episode_controls()
        self._sync_fav_btn()

        self.streams = [s for s in streams if s.get("url")]
        if not self.streams:
            self.center_loader.hide()
            QMessageBox.warning(self, i18n.t("no_streams_title"), i18n.t("no_streams"))
            return

        self._sub_delay = 0.0
        self._audio_delay = 0.0
        self._aspect_idx = 0
        self._auto_failover_count = 0
        self.play_stream_index(0)

    def play_local_file(self, title: str, file_path: str, item_id: str = ""):
        if not self.player:
            QMessageBox.critical(self, i18n.t("mpv_missing"), f"{i18n.t('mpv_missing_detail')}\n\n{MPV_ERROR}")
            return
        self.title_label.setText(title)
        self._is_local_file = True
        self._current_item_id = item_id or file_path
        self._current_meta = {"name": title, "type": "offline"}
        self._episodes = []
        self._ep_index = -1
        self._playlist_items = []
        self._playlist_index = -1
        self._sync_episode_controls()
        self.center_loader.hide()
        self._pending_resume_pos = watch_history.get_position(self._current_item_id)
        self.streams = []
        self.btn_download.setVisible(False)
        self.btn_quality.setVisible(False)
        self.quality_badge.setText("OFFLINE")

        self.player["user-agent"] = "Mozilla/5.0"
        self.player["referrer"] = ""
        self.player["http-header-fields"] = []
        self.player.play(file_path)
        self.player.pause = False
        self.btn_play.setIcon(svg_icon("pause", "#10101c", 22))

    def _download_current(self):
        if self._is_local_file or not self.streams:
            return
        idx = self._current_stream_idx if 0 <= self._current_stream_idx < len(self.streams) else 0
        stream = self.streams[idx]
        url = stream.get("url")
        if not url:
            return
        hints = stream.get("behaviorHints") or {}
        req_h = (hints.get("proxyHeaders") or {}).get("request") or {}
        download_manager.start_download(
            title=self.title_label.text() or "video",
            url=url,
            headers=req_h,
            poster=self._current_meta.get("poster", ""),
            item_id=self._current_item_id,
        )
        self._osd(i18n.t("download_started"), 2500)

    def play_stream_index(self, index: int):
        if not self.player:
            QMessageBox.critical(self, i18n.t("mpv_missing"), f"{i18n.t('mpv_missing_detail')}\n\n{MPV_ERROR}")
            return
        if index < 0 or index >= len(self.streams):
            return

        self._current_stream_idx = index
        self._stream_start_ts = time.time()
        stream = self.streams[index]
        self.btn_quality.setText("  " + (stream.get("name") or i18n.t("video_quality"))[:18])
        self.lbl_center_status.setText("⏳  " + i18n.t("buffering_stream"))
        self.btn_try_next_srv.setText(i18n.t("next_server_try"))
        self.btn_try_next_srv.setVisible(len(self.streams) > 1)
        self._reposition_overlays()
        self.center_loader.show()
        self.center_loader.raise_()

        hints = stream.get("behaviorHints") or {}
        req_h = (hints.get("proxyHeaders") or {}).get("request") or {}
        ua = req_h.get("User-Agent") or req_h.get("user-agent") or "VLC/3.0.20 LibVLC/3.0.20"
        self.player["user-agent"] = ua
        self.player["referrer"] = req_h.get("Referer") or req_h.get("referer") or ""
        self.player["http-header-fields"] = [
            f"{k}: {v}" for k, v in req_h.items()
            if k.lower() not in ("user-agent", "referer")
        ]
        # Fast zap buffer settings for Live TV channels vs larger cache for VOD
        is_live = self._is_live_playlist() or str(stream.get("url", "")).lower().endswith((".ts", ".m3u8"))
        try:
            self.player["tls-verify"] = "no"
            self.player["ytdl"] = "no"
            self.player["cache-secs"] = 12 if is_live else 45
            self.player["demuxer-readahead-secs"] = 6 if is_live else 35
            self.player["cache-pause-wait"] = 1 if is_live else 2
            self.player["stream-lavf-o"] = (
                "seekable=0,reconnect=1,reconnect_streamed=1,reconnect_delay_max=5,rw_timeout=15000000"
                if is_live else
                "reconnect=1,reconnect_streamed=1,reconnect_delay_max=5,rw_timeout=15000000"
            )
            self.player.mute = self._is_muted
            self.player.command("stop")
            self.player.command("playlist-clear")
        except Exception:
            pass

        self.player.play(stream["url"])
        self.player.pause = False
        self.btn_play.setIcon(svg_icon("pause", "#10101c", 22))

        subs = stream.get("subtitles") or []
        if subs:
            QTimer.singleShot(2500, lambda sl=subs: self._attach_subs(sl))

    def _save_watch_position(self):
        if not self.player or not self._current_item_id:
            return
        try:
            pos = self.player.time_pos or 0
            dur = self.player.duration or 0
            if pos >= 5:
                watch_history.update_position(
                    item_id=self._current_item_id,
                    pos=pos,
                    duration=dur,
                    title=self.title_label.text(),
                    item_type=self._current_meta.get("type", "movie"),
                    poster=self._current_meta.get("poster", ""),
                    parent_id=self._current_meta.get("id", ""),
                )
        except Exception:
            pass

    def stop(self):
        self._save_watch_position()
        self.center_loader.hide()
        self.btn_up_next_pill.hide()
        self.seek_preview_lbl.hide()
        self.video_surface.unsetCursor()
        if self.player:
            try:
                self.player.mute = True
                self.player.pause = True
                self.player.command("stop")
                self.player.command("playlist-clear")
            except Exception:
                try: self.player.stop()
                except Exception: pass

    def shutdown(self):
        try:
            self._timer.stop()
            self._fs_hide_timer.stop()
        except Exception:
            pass
        p = self.player
        self.player = None
        if p:
            try: p.stop()
            except Exception: pass
            try: p.terminate()
            except Exception: pass

    def toggle_pause(self):
        if not self.player:
            return
        self.player.pause = not self.player.pause
        if self.player.pause:
            self.btn_play.setIcon(svg_icon("play", "#10101c", 22))
            self._osd(i18n.t("pause"))
        else:
            self.btn_play.setIcon(svg_icon("pause", "#10101c", 22))
            self._osd(i18n.t("play"))

    def seek_relative(self, seconds: int):
        if self.player:
            try: self.player.seek(seconds, "relative")
            except Exception: pass

    def toggle_fullscreen(self):
        self.is_fullscreen = not self.is_fullscreen
        self.top_bar.setVisible(not self.is_fullscreen)
        self.controls_bar.setVisible(True)
        self.btn_fs.setIcon(svg_icon("fullscreen_exit" if self.is_fullscreen else "fullscreen", "#e8e8f2", 20))
        if self.is_fullscreen:
            self._fs_hide_timer.start()
        else:
            self._fs_hide_timer.stop()
        self.fullscreen_toggled.emit(self.is_fullscreen)

    def _attach_subs(self, subs: list):
        if not self.player:
            return
        for sub in subs:
            if sub.get("url"):
                try: self.player.sub_add(sub["url"], "auto", sub.get("lang", "Arabic"))
                except Exception: pass

    def _on_seek_hovered(self, ratio: float, slider_local_x: int):
        dur = (self.player.duration or 0) if self.player else 0
        if dur <= 0:
            self.seek_preview_lbl.hide()
            return
        preview_sec = ratio * dur
        self.seek_preview_lbl.setText(self._fmt(preview_sec))
        pt = self.seek_slider.mapTo(self, self.seek_slider.rect().topLeft())
        px = max(8, min(self.width() - self.seek_preview_lbl.width() - 8, pt.x() + slider_local_x - self.seek_preview_lbl.width() // 2))
        py = max(4, pt.y() - self.seek_preview_lbl.height() - 6)
        self.seek_preview_lbl.move(px, py)
        self.seek_preview_lbl.show()
        self.seek_preview_lbl.raise_()

    def _on_click_seek(self, val: int):
        if not self.player:
            return
        dur = self.player.duration or 0
        if dur > 0:
            try: self.player.seek((val / 1000.0) * dur, "absolute")
            except Exception: pass

    def _on_seek_released(self):
        self.is_seeking = False
        self._on_click_seek(self.seek_slider.value())

    def _set_volume(self, value: int):
        if self.player:
            self.player.volume = value
        self.vol_pct_label.setText(f"{value}%")
        self.btn_mute.setIcon(svg_icon("mute" if value == 0 else "volume", "#e8e8f2", 19))

    def _set_speed(self, text: str):
        if self.player:
            try: self.player.speed = float(text.replace("x", ""))
            except ValueError: pass

    def _on_back(self):
        if self.track_modal.isVisible():
            self.track_modal.hide(); return
        if self._help_visible:
            self._toggle_help(); return
        if self._effects_visible:
            self._toggle_effects(); return
        if self.is_fullscreen:
            self.toggle_fullscreen(); return
        self.stop()
        self.back_requested.emit()

    def _update_quality_badge(self):
        if not self.player:
            return
        try:
            h = self.player.height or 0
            if h >= 2160: q = "4K UHD"
            elif h >= 1440: q = "2K QHD"
            elif h >= 1080: q = "1080p FHD"
            elif h >= 720: q = "720p HD"
            elif h >= 480: q = "480p SD"
            elif h > 0: q = f"{h}p"
            else: q = "LIVE" if self.player.duration == 0 else "..."
            codec = (self.player.video_codec or "").upper()
            if codec and h > 0:
                q = f"{q} • {codec[:6]}"
            buf = self.player.demuxer_cache_duration
            paused_cache = getattr(self.player, "paused_for_cache", False)
            if paused_cache:
                q = f"{q} • ⏳ Buffering..."
            elif buf is not None and buf > 1:
                q = f"{q} • {int(buf)}s buf"
            self.quality_badge.setText(q)
        except Exception:
            pass

    def _sync_ui(self):
        if not self.player or self.is_seeking:
            return
        try:
            pos = self.player.time_pos or 0
            dur = self.player.duration or 0
            h = self.player.height or 0
            paused_cache = bool(getattr(self.player, "paused_for_cache", False))
        except Exception:
            return

        self._update_quality_badge()

        # Center Connecting / Buffering Pill visibility
        now = time.time()
        elapsed = now - self._stream_start_ts
        idle_now = False
        try:
            idle_now = bool(getattr(self.player, "idle_active", False))
        except Exception:
            pass
        if (
            (not self._is_local_file)
            and len(self.streams) > 1
            and h == 0
            and pos <= 0.05
            and (idle_now or elapsed > 6.5)
            and getattr(self, "_auto_failover_count", 0) < len(self.streams) - 1
        ):
            self._auto_failover_count = getattr(self, "_auto_failover_count", 0) + 1
            nxt_idx = (self._current_stream_idx + 1) % len(self.streams)
            self._osd(f"↻  {i18n.t('next_server_try')}", 2000)
            self.play_stream_index(nxt_idx)
            return

        # Center Connecting / Buffering Pill visibility
        connecting = (not self._is_local_file) and bool(self.streams) and (pos <= 0.1 and h == 0) and (elapsed < 12.0)
        if paused_cache or connecting:
            if not self.center_loader.isVisible():
                self.lbl_center_status.setText("⏳  " + i18n.t("buffering_stream"))
                self.btn_try_next_srv.setVisible(len(self.streams) > 1)
                self._reposition_overlays()
                self.center_loader.show()
                self.center_loader.raise_()
        elif self.center_loader.isVisible():
            self.center_loader.hide()

        # Netflix / Shahid Floating "Next Episode" Prompt during last 25s
        has_next_ep = bool(self._episodes) and (0 <= self._ep_index + 1 < len(self._episodes))
        if has_next_ep and dur > 90 and 0.5 < (dur - pos) <= 25.0:
            if not self.btn_up_next_pill.isVisible():
                self.btn_up_next_pill.setText("⏭  " + i18n.t("next_episode"))
                self._reposition_overlays()
                self.btn_up_next_pill.show()
                self.btn_up_next_pill.raise_()
        elif self.btn_up_next_pill.isVisible():
            self.btn_up_next_pill.hide()

        if self._pending_resume_pos > 10 and dur > 0:
            target = self._pending_resume_pos
            self._pending_resume_pos = 0.0
            if target < dur * 0.95:
                try:
                    self.player.seek(target, "absolute")
                    self._osd(i18n.t("resumed_from", time=self._fmt(target)), 3000)
                except Exception:
                    pass

        if pos >= 5 and (now - self._last_history_save >= 5.0):
            self._last_history_save = now
            self._save_watch_position()

        self.time_cur.setText(self._fmt(pos))
        if dur <= 0:
            self.time_total.setText(i18n.t("live"))
        elif self._show_remaining:
            self.time_total.setText("-" + self._fmt(max(0, dur - pos)))
        else:
            self.time_total.setText(self._fmt(dur))
        if dur > 0:
            self.seek_slider.setValue(int((pos / dur) * 1000))

    @staticmethod
    def _fmt(sec: float) -> str:
        s = max(0, int(sec))
        h, m, s = s // 3600, (s % 3600) // 60, s % 60
        return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    def retranslate(self):
        self.btn_back.setText("  " + i18n.t("back"))
        self.btn_back.setToolTip(i18n.t("back") + " (Esc)")
        self.btn_episodes.setText("  " + i18n.t("episodes_drawer"))
        self._sync_episode_controls()
        self.btn_up_next_pill.setText("⏭  " + i18n.t("next_episode"))
        self.lbl_center_status.setText("⏳  " + i18n.t("buffering_stream"))
        self.btn_try_next_srv.setText(i18n.t("next_server_try"))
        self.btn_download.setText("  " + i18n.t("download").replace("⬇ ", ""))
        self._sync_fav_btn()
        self.effects_panel.retranslate()
