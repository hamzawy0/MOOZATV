"""
MOOZATV — Settings Page with Live Button Style, AeroGlass Mode, Language,
Cache/History Management, and InstaPay Support Card for Designer Eng. Hamzawy.
"""
from __future__ import annotations

import os
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QHBoxLayout,
    QLabel, QFrame, QMessageBox, QApplication, QScrollArea,
)

from app.cache import media_cache
from app.downloader import get_downloads_dir
from app.history import watch_history
from app.i18n import i18n
from app.icons import svg_icon
from app.preferences import preferences
from app.version import APP_VERSION


class SettingsCard(QFrame):
    """Clickable AeroGlass card for a single setting."""

    clicked = Signal()

    def __init__(self, icon_name: str, title: str, subtitle: str = "", highlight: bool = False):
        super().__init__()
        self.setObjectName("SettingsCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(86)
        if highlight:
            self.setStyleSheet(
                "QFrame#SettingsCard {"
                "  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(124, 58, 237, 0.28), stop:1 rgba(219, 39, 119, 0.24));"
                "  border: 1px solid rgba(216, 180, 254, 0.65);"
                "  border-radius: 16px;"
                "}"
                "QFrame#SettingsCard:hover {"
                "  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(124, 58, 237, 0.44), stop:1 rgba(219, 39, 119, 0.38));"
                "  border: 1.5px solid #f0abfc;"
                "}"
            )
        else:
            self.setStyleSheet(
                "QFrame#SettingsCard {"
                "  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(255,255,255,0.085), stop:1 rgba(255,255,255,0.03));"
                "  border: 1px solid rgba(255, 255, 255, 0.14);"
                "  border-radius: 16px;"
                "}"
                "QFrame#SettingsCard:hover {"
                "  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(155, 89, 240, 0.22), stop:1 rgba(59, 130, 246, 0.14));"
                "  border: 1.5px solid rgba(216, 180, 254, 0.72);"
                "}"
            )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 12, 18, 12)
        lay.setSpacing(14)

        self.icon_lbl = QLabel()
        self.icon_lbl.setPixmap(svg_icon(icon_name, "#f0abfc" if highlight else "#c4b5fd", 24).pixmap(24, 24))
        self.icon_lbl.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self.icon_lbl)

        txt = QVBoxLayout()
        txt.setSpacing(3)
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet("font-size: 14px; font-weight: 800; color: #f5f7ff; background: transparent; border: none;")
        txt.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setStyleSheet(
            ("font-size: 11px; color: #e2e8f0;" if highlight else "font-size: 11px; color: #9aa1bc;")
            + " background: transparent; border: none;"
        )
        txt.addWidget(self.sub_lbl)
        lay.addLayout(txt, 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class SettingsPage(QWidget):
    """Modern AeroGlass card-grid Settings page."""

    refresh_requested = Signal()
    language_toggled = Signal()
    open_downloads_requested = Signal()
    button_style_changed = Signal(str)
    glass_mode_changed = Signal(str)
    check_updates_requested = Signal()

    INSTAPAY_NUMBER = "01092610862"

    def __init__(self):
        super().__init__()
        self._build_ui()

    @staticmethod
    def _style_label(style_key: str) -> str:
        return i18n.t(f"style_{style_key}")

    @staticmethod
    def _glass_label(mode_key: str) -> str:
        return i18n.t(f"glass_{mode_key}")

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 20, 26, 18)
        outer.setSpacing(16)

        self.header = QLabel(i18n.t("settings"))
        self.header.setStyleSheet("font-size: 24px; font-weight: 800; color: #f5f7ff; background: transparent;")
        outer.addWidget(self.header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(0, 0, 0, 12)

        self.grid = QGridLayout()
        self.grid.setSpacing(14)

        # Row 0: Button Style + AeroGlass Mode
        self.card_btn_style = SettingsCard(
            "palette",
            i18n.t("btn_style_title"),
            i18n.t("btn_style_sub", style=self._style_label(preferences.button_style)),
        )
        self.card_btn_style.clicked.connect(self._cycle_btn_style)
        self.grid.addWidget(self.card_btn_style, 0, 0)

        self.card_glass_mode = SettingsCard(
            "sparkles",
            i18n.t("glass_mode_title"),
            i18n.t("glass_mode_sub", mode=self._glass_label(preferences.glass_mode)),
        )
        self.card_glass_mode.clicked.connect(self._cycle_glass_mode)
        self.grid.addWidget(self.card_glass_mode, 0, 1)

        # Row 1: Language + Refresh
        self.card_lang = SettingsCard("lang", i18n.t("set_lang_title"), i18n.t("set_lang_sub"))
        self.card_lang.clicked.connect(self.language_toggled.emit)
        self.grid.addWidget(self.card_lang, 1, 0)

        self.card_refresh = SettingsCard("refresh", i18n.t("set_refresh_title"), i18n.t("set_refresh_sub"))
        self.card_refresh.clicked.connect(self.refresh_requested.emit)
        self.grid.addWidget(self.card_refresh, 1, 1)

        # Row 2: Watch History + Clear Cache
        self.card_history = SettingsCard("trash", i18n.t("set_clear_hist_title"), i18n.t("set_clear_hist_sub"))
        self.card_history.clicked.connect(self._clear_history)
        self.grid.addWidget(self.card_history, 2, 0)

        self.card_cache = SettingsCard("refresh", i18n.t("clear_cache_title"), i18n.t("clear_cache_sub"))
        self.card_cache.clicked.connect(self._clear_cache)
        self.grid.addWidget(self.card_cache, 2, 1)

        # Row 3: Downloads Folder + Downloads Manager
        self.card_folder = SettingsCard("folder", i18n.t("set_dl_folder_title"), str(get_downloads_dir()))
        self.card_folder.clicked.connect(self._open_dl_folder)
        self.grid.addWidget(self.card_folder, 3, 0)

        self.card_downloads = SettingsCard("download", i18n.t("downloads"), i18n.t("set_dl_mgr_sub"))
        self.card_downloads.clicked.connect(self.open_downloads_requested.emit)
        self.grid.addWidget(self.card_downloads, 3, 1)

        # Row 4: Check for Updates (GitHub Releases)
        self.card_check_update = SettingsCard(
            "refresh",
            i18n.t("set_check_update_title"),
            i18n.t("set_check_update_sub", version=APP_VERSION),
        )
        self.card_check_update.clicked.connect(self.check_updates_requested.emit)
        self.grid.addWidget(self.card_check_update, 4, 0, 1, 2)

        # Row 5: Highlighted InstaPay Support Card for Designer Eng. Hamzawy
        self.card_instapay = SettingsCard(
            "info", i18n.t("instapay_title"), i18n.t("instapay_sub"), highlight=True
        )
        self.card_instapay.clicked.connect(self._copy_instapay)
        self.grid.addWidget(self.card_instapay, 5, 0, 1, 2)

        root.addLayout(self.grid)
        root.addStretch()
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

    def sync_theme_labels(self):
        self.card_btn_style.sub_lbl.setText(
            i18n.t("btn_style_sub", style=self._style_label(preferences.button_style))
        )
        self.card_glass_mode.sub_lbl.setText(
            i18n.t("glass_mode_sub", mode=self._glass_label(preferences.glass_mode))
        )

    def _cycle_btn_style(self):
        new_style = preferences.cycle_button_style()
        self.sync_theme_labels()
        self.button_style_changed.emit(new_style)

    def _cycle_glass_mode(self):
        new_mode = preferences.cycle_glass_mode()
        self.sync_theme_labels()
        self.glass_mode_changed.emit(new_mode)

    def _clear_history(self):
        watch_history._data.clear()
        watch_history._save()
        QMessageBox.information(self, i18n.t("settings"), i18n.t("set_hist_cleared"))

    def _clear_cache(self):
        media_cache.clear_all()
        QMessageBox.information(self, i18n.t("settings"), i18n.t("cache_cleared"))

    def _open_dl_folder(self):
        try:
            os.startfile(str(get_downloads_dir()))
        except Exception:
            pass

    def _copy_instapay(self):
        cb = QApplication.clipboard()
        if cb:
            cb.setText(self.INSTAPAY_NUMBER)
        QMessageBox.information(self, i18n.t("instapay_title"), i18n.t("instapay_copied"))

    def retranslate(self):
        self.header.setText(i18n.t("settings"))
        self.card_btn_style.title_lbl.setText(i18n.t("btn_style_title"))
        self.card_glass_mode.title_lbl.setText(i18n.t("glass_mode_title"))
        self.sync_theme_labels()
        self.card_lang.title_lbl.setText(i18n.t("set_lang_title"))
        self.card_lang.sub_lbl.setText(i18n.t("set_lang_sub"))
        self.card_refresh.title_lbl.setText(i18n.t("set_refresh_title"))
        self.card_refresh.sub_lbl.setText(i18n.t("set_refresh_sub"))
        self.card_history.title_lbl.setText(i18n.t("set_clear_hist_title"))
        self.card_history.sub_lbl.setText(i18n.t("set_clear_hist_sub"))
        self.card_cache.title_lbl.setText(i18n.t("clear_cache_title"))
        self.card_cache.sub_lbl.setText(i18n.t("clear_cache_sub"))
        self.card_folder.title_lbl.setText(i18n.t("set_dl_folder_title"))
        self.card_downloads.title_lbl.setText(i18n.t("downloads"))
        self.card_downloads.sub_lbl.setText(i18n.t("set_dl_mgr_sub"))
        self.card_check_update.title_lbl.setText(i18n.t("set_check_update_title"))
        self.card_check_update.sub_lbl.setText(i18n.t("set_check_update_sub", version=APP_VERSION))
        self.card_instapay.title_lbl.setText(i18n.t("instapay_title"))
        self.card_instapay.sub_lbl.setText(i18n.t("instapay_sub"))

    def set_update_subtitle(self, text: str):
        """Update the subtitle shown on the GitHub Updates card."""
        self.card_check_update.sub_lbl.setText(text)
