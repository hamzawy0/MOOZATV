"""
MOOZATV — 2-Column Morph IPTV Subscriptions & App Settings Hub.
Matches Screenshot 3 layout:
  - Sidebar categories (Subscriptions, Switch Source, Add Subscription [Xtream / M3U URL / Stalker MAC / M3U File],
    Theme & Language, Extensions & Library, Updates, Cache & Storage)
  - Right workspace pane with live Connection Testing, Subscription Management, and App Controls.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame,
    QMessageBox, QApplication, QScrollArea, QPushButton, QLineEdit,
    QComboBox, QStackedWidget, QFileDialog, QCheckBox,
)

from app.cache import media_cache
from app.client import run_async
from app.downloader import get_downloads_dir
from app.history import watch_history, get_app_data_dir
from app.i18n import i18n
from app.icons import svg_icon
from app.iptv import iptv_manager
from app.preferences import preferences
from app.version import APP_VERSION
from app.widgets import PosterCard


class SettingsCard(QFrame):
    """Clickable Morph Graphite card for settings & tools."""

    clicked = Signal()

    def __init__(self, icon_name: str, title: str, subtitle: str = "", highlight: bool = False):
        super().__init__()
        self.setObjectName("SettingsCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(80)
        if highlight:
            self.setStyleSheet(
                "QFrame#SettingsCard { background: rgba(16, 185, 129, 0.14); border: 1.5px solid rgba(52, 211, 153, 0.55); border-radius: 14px; }"
                "QFrame#SettingsCard:hover { background: rgba(16, 185, 129, 0.24); border: 1.5px solid #6ee7b7; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#SettingsCard { background: #252a33; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 14px; }"
                "QFrame#SettingsCard:hover { background: #2e3440; border: 1.5px solid rgba(255, 255, 255, 0.45); }"
            )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)

        ico = QLabel()
        ico.setPixmap(svg_icon(icon_name, "#6ee7b7" if highlight else "#eef2f6", 24).pixmap(24, 24))
        ico.setFixedSize(40, 40)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 11px; border: none;")
        lay.addWidget(ico)

        col = QVBoxLayout()
        col.setSpacing(2)
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet("font-size: 14.5px; font-weight: 800; color: #f8fafc; background: transparent; border: none;")
        col.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #9aa3b2; background: transparent; border: none;")
        self.sub_lbl.setWordWrap(True)
        col.addWidget(self.sub_lbl)
        lay.addLayout(col, 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class SettingsPage(QWidget):
    """2-Column Morph IPTV Subscriptions & App Settings Hub."""

    refresh_requested = Signal()
    language_toggled = Signal()
    open_downloads_requested = Signal()
    open_extensions_requested = Signal()
    button_style_changed = Signal(str)
    glass_mode_changed = Signal(str)
    check_updates_requested = Signal()
    subscriptions_changed = Signal()
    library_display_changed = Signal()

    def __init__(self):
        super().__init__()
        self._active_tab = "add_sub"
        self._nav_btns: dict[str, QPushButton] = {}
        self._add_mode = "xtream"
        self._mode_btns: dict[str, QPushButton] = {}
        self._fav_subs_only: bool = False
        self._build_ui()

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(20, 14, 20, 14)
        outer.setSpacing(18)

        # ── Sidebar Panel (265px) ────────────────────────────────────────
        side_box = QFrame()
        side_box.setFixedWidth(265)
        side_box.setStyleSheet(
            "QFrame { background: rgba(34, 38, 47, 0.85); border: 1px solid rgba(255,255,255,0.09); border-radius: 18px; }"
        )
        side_lay = QVBoxLayout(side_box)
        side_lay.setContentsMargins(12, 16, 12, 14)
        side_lay.setSpacing(6)

        self.lbl_sec_daily = QLabel(i18n.t("iptv_sec_daily"))
        self.lbl_sec_daily.setStyleSheet("color: #9aa3b2; font-size: 11px; font-weight: 700; padding: 2px 8px; border: none;")
        side_lay.addWidget(self.lbl_sec_daily)

        for key, ico, tkey in [
            ("subs", "channels", "iptv_subs_tab"),
            ("switch", "refresh", "iptv_switch_tab"),
            ("add_sub", "apps", "iptv_add_tab"),
            ("playback", "palette", "iptv_playback_tab"),
        ]:
            side_lay.addWidget(self._make_nav_btn(key, ico, tkey))

        side_lay.addSpacing(8)
        self.lbl_sec_apps = QLabel(i18n.t("iptv_sec_apps"))
        self.lbl_sec_apps.setStyleSheet("color: #9aa3b2; font-size: 11px; font-weight: 700; padding: 2px 8px; border: none;")
        side_lay.addWidget(self.lbl_sec_apps)

        for key, ico, tkey in [
            ("library", "extensions", "iptv_library_tab"),
            ("updates", "sparkles", "iptv_updates_tab"),
        ]:
            side_lay.addWidget(self._make_nav_btn(key, ico, tkey))

        side_lay.addSpacing(8)
        self.lbl_sec_diag = QLabel(i18n.t("iptv_sec_diag"))
        self.lbl_sec_diag.setStyleSheet("color: #9aa3b2; font-size: 11px; font-weight: 700; padding: 2px 8px; border: none;")
        side_lay.addWidget(self.lbl_sec_diag)

        side_lay.addWidget(self._make_nav_btn("perf", "info", "iptv_perf_tab"))
        side_lay.addStretch(1)
        outer.addWidget(side_box)

        # ── Main Workspace Column ────────────────────────────────────────
        main_col = QVBoxLayout()
        main_col.setSpacing(12)

        hdr = QHBoxLayout()
        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(2)
        self.header = QLabel(i18n.t("iptv_settings_title"))
        self.header.setStyleSheet("font-size: 22px; font-weight: 800; color: #ffffff; background: transparent;")
        hdr_text.addWidget(self.header)

        self.sub_header = QLabel(self._current_source_text())
        self.sub_header.setStyleSheet("font-size: 12.5px; color: #9aa3b2; background: transparent;")
        hdr_text.addWidget(self.sub_header)
        hdr.addLayout(hdr_text, 1)
        main_col.addLayout(hdr)

        self.pages = QStackedWidget()
        main_col.addWidget(self.pages, 1)
        outer.addLayout(main_col, 1)

        # Build Stack Pages
        self._page_map: dict[str, int] = {}
        self._page_map["subs"] = self.pages.addWidget(self._build_subs_page())
        self._page_map["switch"] = self.pages.addWidget(self._build_switch_page())
        self._page_map["add_sub"] = self.pages.addWidget(self._build_add_sub_page())
        self._page_map["playback"] = self.pages.addWidget(self._build_playback_page())
        self._page_map["library"] = self.pages.addWidget(self._build_library_page())
        self._page_map["updates"] = self.pages.addWidget(self._build_updates_page())
        self._page_map["perf"] = self.pages.addWidget(self._build_perf_page())

        self.open_section("add_sub")

    def _make_nav_btn(self, key: str, icon_name: str, tkey: str) -> QPushButton:
        b = QPushButton("  " + i18n.t(tkey))
        b.setIcon(svg_icon(icon_name, "#cbd5e1", 17))
        b.setFixedHeight(42)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _, k=key: self.open_section(k))
        self._nav_btns[key] = b
        return b

    def open_section(self, key: str):
        if key not in self._page_map:
            return
        self._active_tab = key
        self.pages.setCurrentIndex(self._page_map[key])
        for k, b in self._nav_btns.items():
            if k == key:
                b.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.11); border: 1.5px solid #eef2f6;"
                    "border-radius: 12px; padding: 6px 12px; color: #ffffff; font-size: 13px; font-weight: 800; text-align: left; }"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background: transparent; border: 1px solid transparent;"
                    "border-radius: 12px; padding: 6px 12px; color: #cbd5e1; font-size: 13px; font-weight: 700; text-align: left; }"
                    "QPushButton:hover { background: rgba(255,255,255,0.06); color: #ffffff; }"
                )
        if key in ("subs", "switch"):
            self._refresh_subs_views()

    def _current_source_text(self) -> str:
        active = iptv_manager.get_active_subscription()
        name = active["name"] if active else i18n.t("iptv_none_src")
        return i18n.t("iptv_current_src", name=name)

    # ── Page 0: Subscriptions Manager ────────────────────────────────────
    def _build_subs_page(self) -> QWidget:
        wrap = QWidget()
        outer = QVBoxLayout(wrap)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        self.btn_subs_fav_only = QPushButton(i18n.t("fav_providers_only"))
        self.btn_subs_fav_only.setObjectName("BackBtn")
        self.btn_subs_fav_only.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_subs_fav_only.clicked.connect(self._toggle_subs_fav_filter)
        outer.addWidget(self.btn_subs_fav_only, 0, Qt.AlignmentFlag.AlignLeft)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        w = QWidget()
        self._subs_lay = QVBoxLayout(w)
        self._subs_lay.setSpacing(10)
        self._subs_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(w)
        outer.addWidget(scroll, 1)
        return wrap

    # ── Page 1: Quick Source Switcher ────────────────────────────────────
    def _build_switch_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        w = QWidget()
        self._switch_lay = QVBoxLayout(w)
        self._switch_lay.setSpacing(10)
        self._switch_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(w)
        return scroll

    def _toggle_subs_fav_filter(self):
        self._fav_subs_only = not self._fav_subs_only
        self.btn_subs_fav_only.setObjectName("TopNavPillActive" if self._fav_subs_only else "BackBtn")
        self.btn_subs_fav_only.style().unpolish(self.btn_subs_fav_only)
        self.btn_subs_fav_only.style().polish(self.btn_subs_fav_only)
        self._refresh_subs_views()

    def _refresh_subs_views(self):
        self.sub_header.setText(self._current_source_text())
        for lay in (self._subs_lay, self._switch_lay):
            while lay.count():
                ch = lay.takeAt(0)
                if ch.widget():
                    ch.widget().deleteLater()

        subs = iptv_manager.list_subscriptions(include_disabled=True)
        if self._fav_subs_only:
            subs_main = [s for s in subs if preferences.is_favorite_provider(f"iptv:{s['id']}")]
        else:
            subs_main = subs
        active = iptv_manager.get_active_subscription()
        active_id = active["id"] if active else ""

        if not subs:
            for lay in (self._subs_lay, self._switch_lay):
                empty = QLabel(i18n.t("iptv_no_subs"))
                empty.setWordWrap(True)
                empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
                empty.setStyleSheet("color: #9aa3b2; font-size: 13.5px; padding: 48px 20px;")
                lay.addWidget(empty)
            return

        if not subs_main:
            empty = QLabel(i18n.t("fav_providers_empty"))
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #9aa3b2; font-size: 13.5px; padding: 36px 20px;")
            self._subs_lay.addWidget(empty)
        else:
            for s in subs_main:
                is_act = (s["id"] == active_id)
                self._subs_lay.addWidget(self._make_sub_row_card(s, is_act, show_delete=True))

        for s in subs:
            is_act = (s["id"] == active_id)
            self._switch_lay.addWidget(self._make_sub_row_card(s, is_act, show_delete=False))

    def _make_sub_row_card(self, s: dict, is_act: bool, show_delete: bool = True) -> QFrame:
        f = QFrame()
        f.setStyleSheet(
            ("QFrame { background: rgba(16,185,129,0.12); border: 1.5px solid #34d399; border-radius: 14px; }"
             if is_act else "QFrame { background: #252a33; border: 1px solid rgba(255,255,255,0.09); border-radius: 14px; }")
        )
        lay = QHBoxLayout(f)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        col = QVBoxLayout()
        col.setSpacing(3)
        nm = QLabel(f"{s['name']}   [{s.get('kind', 'xtream').upper()}]")
        nm.setStyleSheet("font-size: 14.5px; font-weight: 800; color: #ffffff; background: transparent; border: none;")
        col.addWidget(nm)

        sub_url = s.get("server") or s.get("url") or s.get("file_path") or ""
        info_txt = f"{sub_url}" + (f"  •  {s['status_note']}" if s.get("status_note") else "")
        sub_l = QLabel(info_txt)
        sub_l.setStyleSheet("font-size: 11.5px; color: #9aa3b2; background: transparent; border: none;")
        col.addWidget(sub_l)
        lay.addLayout(col, 1)

        is_en = s.get("enabled", True)
        if not is_en:
            off_lbl = QLabel(i18n.t("srv_disconnected"))
            off_lbl.setStyleSheet(
                "background: rgba(239,68,68,0.16); color: #fca5a5; border: 1px solid rgba(239,68,68,0.45);"
                "border-radius: 9px; padding: 5px 10px; font-size: 11px; font-weight: 800;"
            )
            lay.addWidget(off_lbl)
            btn_en = QPushButton(i18n.t("srv_connect"))
            btn_en.setObjectName("ConnectBtn")
            btn_en.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_en.clicked.connect(lambda _, sid=s["id"]: self._enable_sub(sid))
            lay.addWidget(btn_en)
        elif is_act:
            act_lbl = QLabel("✓ " + i18n.t("iptv_active_badge"))
            act_lbl.setStyleSheet(
                "background: #10b981; color: #052e16; border-radius: 9px; padding: 5px 12px; font-size: 11.5px; font-weight: 900; border: none;"
            )
            lay.addWidget(act_lbl)
        else:
            btn_act = QPushButton(i18n.t("iptv_set_active"))
            btn_act.setObjectName("ConnectBtn")
            btn_act.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_act.clicked.connect(lambda _, sid=s["id"]: self._activate_sub(sid))
            lay.addWidget(btn_act)

        is_fav = preferences.is_favorite_provider(f"iptv:{s['id']}")
        btn_star = QPushButton("★" if is_fav else "☆")
        btn_star.setFixedSize(36, 36)
        btn_star.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_star.setToolTip(i18n.t("star_provider"))
        btn_star.setStyleSheet(
            "QPushButton { background: rgba(250,204,21,0.18); border: 1.5px solid #facc15; border-radius: 10px; color: #facc15; font-size: 16px; font-weight: 900; padding: 0; }"
            if is_fav else
            "QPushButton { background: #1e222a; border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; color: #94a3b8; font-size: 16px; font-weight: 900; padding: 0; }"
            "QPushButton:hover { border-color: #facc15; color: #facc15; }"
        )
        btn_star.clicked.connect(lambda _, sid=s["id"]: (preferences.toggle_favorite_provider(f"iptv:{sid}"), self._refresh_subs_views()))
        lay.addWidget(btn_star)

        if show_delete:
            btn_del = QPushButton("🗑")
            btn_del.setObjectName("DangerBtn")
            btn_del.setFixedWidth(40)
            btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_del.clicked.connect(lambda _, sid=s["id"]: self._delete_sub(sid))
            lay.addWidget(btn_del)
        return f

    def _enable_sub(self, sid: str):
        iptv_manager.set_subscription_enabled(sid, True)
        iptv_manager.set_active_subscription(sid)
        self._refresh_subs_views()
        self.subscriptions_changed.emit()

    def _activate_sub(self, sid: str):
        iptv_manager.set_subscription_enabled(sid, True)
        iptv_manager.set_active_subscription(sid)
        self._refresh_subs_views()
        self.subscriptions_changed.emit()

    def _delete_sub(self, sid: str):
        iptv_manager.remove_subscription(sid)
        self._refresh_subs_views()
        self.subscriptions_changed.emit()

    # ── Page 2: Add IPTV Subscription (Screenshot 3 Layout!) ─────────────
    def _build_add_sub_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 2, 4, 16)
        lay.setSpacing(12)

        # 4 Top Mode Tabs: Xtream | M3U URL | Stalker MAC | M3U File
        tab_row = QHBoxLayout()
        tab_row.setSpacing(8)
        for mode, tkey in [
            ("xtream", "iptv_xtream"),
            ("m3u_url", "iptv_m3u_url"),
            ("stalker", "iptv_stalker"),
            ("m3u_file", "iptv_m3u_file"),
        ]:
            b = QPushButton(i18n.t(tkey))
            b.setFixedHeight(40)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, m=mode: self._set_add_mode(m))
            self._mode_btns[mode] = b
            tab_row.addWidget(b, 1)
        lay.addLayout(tab_row)

        self.lbl_add_title = QLabel(i18n.t("iptv_add_xtream_title"))
        self.lbl_add_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_add_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #ffffff; margin-top: 4px;")
        lay.addWidget(self.lbl_add_title)

        self.lbl_add_sub = QLabel(i18n.t("iptv_add_xtream_sub"))
        self.lbl_add_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_add_sub.setStyleSheet("font-size: 12px; color: #9aa3b2;")
        lay.addWidget(self.lbl_add_sub)

        # Library Name (Shared across all 4 modes)
        self.lbl_lib_name = QLabel(i18n.t("iptv_lib_name"))
        self.lbl_lib_name.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        lay.addWidget(self.lbl_lib_name)

        self.in_name = QLineEdit()
        self.in_name.setObjectName("BridgeInput")
        self.in_name.setPlaceholderText("My TV")
        self.in_name.setText("My TV")
        lay.addWidget(self.in_name)

        # Mode-specific fields container
        self.xtream_box = QWidget()
        xg = QGridLayout(self.xtream_box)
        xg.setContentsMargins(0, 0, 0, 0)
        xg.setSpacing(10)

        self.lbl_srv = QLabel(i18n.t("iptv_server"))
        self.lbl_srv.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_server = QLineEdit()
        self.in_server.setObjectName("BridgeInput")
        self.in_server.setPlaceholderText("http://provider.example")

        self.lbl_port = QLabel(i18n.t("iptv_port"))
        self.lbl_port.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_port = QLineEdit()
        self.in_port.setObjectName("BridgeInput")
        self.in_port.setPlaceholderText("8080")

        xg.addWidget(self.lbl_srv, 0, 0)
        xg.addWidget(self.lbl_port, 0, 1)
        xg.addWidget(self.in_server, 1, 0)
        xg.addWidget(self.in_port, 1, 1)

        self.lbl_hint_http = QLabel(i18n.t("iptv_hint_https"))
        self.lbl_hint_http.setWordWrap(True)
        self.lbl_hint_http.setStyleSheet("font-size: 11px; color: #9aa3b2;")
        xg.addWidget(self.lbl_hint_http, 2, 0, 1, 2)

        self.lbl_user = QLabel(i18n.t("iptv_username"))
        self.lbl_user.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_user = QLineEdit()
        self.in_user.setObjectName("BridgeInput")

        self.lbl_pass = QLabel(i18n.t("iptv_password"))
        self.lbl_pass.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_pass = QLineEdit()
        self.in_pass.setObjectName("BridgeInput")
        self.in_pass.setEchoMode(QLineEdit.EchoMode.Password)

        xg.addWidget(self.lbl_user, 3, 0)
        xg.addWidget(self.lbl_pass, 3, 1)
        xg.addWidget(self.in_user, 4, 0)
        xg.addWidget(self.in_pass, 4, 1)

        self.lbl_fmt = QLabel(i18n.t("iptv_format"))
        self.lbl_fmt.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        xg.addWidget(self.lbl_fmt, 5, 0, 1, 2)

        self.combo_fmt = QComboBox()
        self.combo_fmt.setObjectName("MorphCombo")
        self.combo_fmt.addItem("Auto", "auto")
        self.combo_fmt.addItem("MPEG-TS (.ts)", "ts")
        self.combo_fmt.addItem("HLS (.m3u8)", "m3u8")
        xg.addWidget(self.combo_fmt, 6, 0, 1, 2)
        lay.addWidget(self.xtream_box)

        # M3U URL box
        self.m3u_url_box = QWidget()
        mul = QVBoxLayout(self.m3u_url_box)
        mul.setContentsMargins(0, 0, 0, 0)
        self.lbl_m3u_url = QLabel(i18n.t("iptv_m3u_link"))
        self.lbl_m3u_url.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_m3u_url = QLineEdit()
        self.in_m3u_url.setObjectName("BridgeInput")
        self.in_m3u_url.setPlaceholderText("http://server:port/get.php?username=...&type=m3u_plus")
        mul.addWidget(self.lbl_m3u_url)
        mul.addWidget(self.in_m3u_url)
        lay.addWidget(self.m3u_url_box)

        # M3U File box
        self.m3u_file_box = QWidget()
        mfl = QVBoxLayout(self.m3u_file_box)
        mfl.setContentsMargins(0, 0, 0, 0)
        self.lbl_m3u_file = QLabel(i18n.t("iptv_file_path"))
        self.lbl_m3u_file.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        mfl.addWidget(self.lbl_m3u_file)
        f_row = QHBoxLayout()
        self.in_file = QLineEdit()
        self.in_file.setObjectName("BridgeInput")
        self.btn_browse_file = QPushButton(i18n.t("iptv_browse_file"))
        self.btn_browse_file.setObjectName("BackBtn")
        self.btn_browse_file.clicked.connect(self._browse_m3u_file)
        f_row.addWidget(self.in_file, 1)
        f_row.addWidget(self.btn_browse_file)
        mfl.addLayout(f_row)
        lay.addWidget(self.m3u_file_box)

        # Stalker MAC box
        self.stalker_box = QWidget()
        skl = QVBoxLayout(self.stalker_box)
        skl.setContentsMargins(0, 0, 0, 0)
        self.lbl_sk_srv = QLabel(i18n.t("iptv_server"))
        self.lbl_sk_srv.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_sk_url = QLineEdit()
        self.in_sk_url.setObjectName("BridgeInput")
        self.in_sk_url.setPlaceholderText("http://portal.example/c/")
        self.lbl_sk_mac = QLabel(i18n.t("iptv_mac"))
        self.lbl_sk_mac.setStyleSheet("font-size: 12px; font-weight: 700; color: #cbd5e1;")
        self.in_sk_mac = QLineEdit()
        self.in_sk_mac.setObjectName("BridgeInput")
        self.in_sk_mac.setPlaceholderText("00:1A:79:XX:XX:XX")
        skl.addWidget(self.lbl_sk_srv)
        skl.addWidget(self.in_sk_url)
        skl.addWidget(self.lbl_sk_mac)
        skl.addWidget(self.in_sk_mac)
        lay.addWidget(self.stalker_box)

        self.lbl_iptv_status = QLabel("")
        self.lbl_iptv_status.setWordWrap(True)
        self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #6ee7b7; padding: 4px 2px;")
        self.lbl_iptv_status.hide()
        lay.addWidget(self.lbl_iptv_status)

        # Bottom CTA Buttons: Cancel | Test Connection | Save & Connect
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_cancel_sub = QPushButton(i18n.t("cancel"))
        self.btn_cancel_sub.setObjectName("BackBtn")
        self.btn_cancel_sub.setFixedHeight(42)
        self.btn_cancel_sub.clicked.connect(self._clear_add_form)

        self.btn_test_sub = QPushButton(i18n.t("iptv_test_btn"))
        self.btn_test_sub.setObjectName("BackBtn")
        self.btn_test_sub.setFixedHeight(42)
        self.btn_test_sub.clicked.connect(self._test_sub_form)

        self.btn_save_sub = QPushButton(i18n.t("iptv_save_btn"))
        self.btn_save_sub.setObjectName("ConnectBtn")
        self.btn_save_sub.setFixedHeight(42)
        self.btn_save_sub.clicked.connect(self._save_sub_form)

        btn_row.addWidget(self.btn_cancel_sub, 1)
        btn_row.addWidget(self.btn_test_sub, 1)
        btn_row.addWidget(self.btn_save_sub, 1)
        lay.addLayout(btn_row)
        lay.addStretch(1)

        self._set_add_mode("xtream")
        scroll.setWidget(w)
        return scroll

    def _set_add_mode(self, mode: str):
        self._add_mode = mode
        for m, b in self._mode_btns.items():
            if m == mode:
                b.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.12); border: 1.5px solid #eef2f6;"
                    "border-radius: 11px; color: #ffffff; font-size: 13px; font-weight: 800; }"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background: #252a33; border: 1px solid rgba(255,255,255,0.09);"
                    "border-radius: 11px; color: #cbd5e1; font-size: 12.5px; font-weight: 700; }"
                    "QPushButton:hover { background: #2f3541; color: #ffffff; }"
                )
        self.xtream_box.setVisible(mode == "xtream")
        self.m3u_url_box.setVisible(mode == "m3u_url")
        self.m3u_file_box.setVisible(mode == "m3u_file")
        self.stalker_box.setVisible(mode == "stalker")
        self.lbl_iptv_status.hide()

    def _browse_m3u_file(self):
        fp, _ = QFileDialog.getOpenFileName(self, i18n.t("iptv_browse_file"), "", "Playlists (*.m3u *.m3u8);;All (*.*)")
        if fp:
            self.in_file.setText(fp)

    def _collect_sub_form(self) -> dict:
        return {
            "kind": self._add_mode,
            "name": self.in_name.text().strip() or "My TV",
            "server": self.in_sk_url.text().strip() if self._add_mode == "stalker" else self.in_server.text().strip(),
            "port": self.in_port.text().strip(),
            "username": self.in_user.text().strip(),
            "password": self.in_pass.text().strip(),
            "stream_format": self.combo_fmt.currentData() or "auto",
            "url": self.in_m3u_url.text().strip(),
            "file_path": self.in_file.text().strip(),
            "mac": self.in_sk_mac.text().strip(),
        }

    def _clear_add_form(self):
        self.in_server.clear()
        self.in_port.clear()
        self.in_user.clear()
        self.in_pass.clear()
        self.in_m3u_url.clear()
        self.in_file.clear()
        self.in_sk_url.clear()
        self.in_sk_mac.clear()
        self.lbl_iptv_status.hide()

    def _test_sub_form(self):
        data = self._collect_sub_form()
        self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #cbd5e1;")
        self.lbl_iptv_status.setText(i18n.t("iptv_testing"))
        self.lbl_iptv_status.show()
        self.btn_test_sub.setEnabled(False)

        def on_ok(res: dict):
            self.btn_test_sub.setEnabled(True)
            self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 800; color: #6ee7b7;")
            self.lbl_iptv_status.setText(i18n.t("iptv_test_ok", note=res.get("note", "OK")))

        def on_err(err: str):
            self.btn_test_sub.setEnabled(True)
            self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 800; color: #fca5a5;")
            self.lbl_iptv_status.setText(i18n.t("iptv_test_fail", error=err))

        self._sig_t = run_async(lambda: iptv_manager.test_subscription(data), on_ok, on_err)

    def _save_sub_form(self):
        data = self._collect_sub_form()
        self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 700; color: #cbd5e1;")
        self.lbl_iptv_status.setText(i18n.t("iptv_testing"))
        self.lbl_iptv_status.show()
        self.btn_save_sub.setEnabled(False)

        def task():
            note = ""
            try:
                res = iptv_manager.test_subscription(data)
                note = res.get("note", "")
                if res.get("recommended_format") and data.get("stream_format", "auto") == "auto":
                    data["stream_format"] = res["recommended_format"]
            except Exception as exc:
                # Allow saving M3U/Xtream if server is temporarily offline, while surfacing error note if strict
                if data["kind"] in ("xtream", "m3u_url", "stalker", "m3u_file"):
                    raise exc
            data["status_note"] = note
            return iptv_manager.add_or_update_subscription(data, make_active=True)

        def on_ok(saved: dict):
            self.btn_save_sub.setEnabled(True)
            self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 800; color: #6ee7b7;")
            self.lbl_iptv_status.setText(i18n.t("iptv_saved_ok", name=saved["name"]))
            self._refresh_subs_views()
            self.subscriptions_changed.emit()

        def on_err(err: str):
            self.btn_save_sub.setEnabled(True)
            self.lbl_iptv_status.setStyleSheet("font-size: 12.5px; font-weight: 800; color: #fca5a5;")
            self.lbl_iptv_status.setText(i18n.t("iptv_test_fail", error=err))

        self._sig_s = run_async(task, on_ok, on_err)

    # ── Page 3: Language & Refresh ────────────────────────────────────────
    def _build_playback_page(self) -> QWidget:
        w = QWidget()
        grid = QGridLayout(w)
        grid.setSpacing(12)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.card_lang = SettingsCard("language", i18n.t("set_lang_title"), i18n.t("set_lang_sub"))
        self.card_lang.clicked.connect(self.language_toggled.emit)
        grid.addWidget(self.card_lang, 0, 0)

        self.card_refresh = SettingsCard("refresh", i18n.t("set_refresh_title"), i18n.t("set_refresh_sub"))
        self.card_refresh.clicked.connect(self.refresh_requested.emit)
        grid.addWidget(self.card_refresh, 0, 1)
        return w

    # ── Page 4: Channels & Library Display + Backup + Extensions ─────────
    def _build_library_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 2, 4, 16)
        lay.setSpacing(12)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.lbl_lib_hdr = QLabel(i18n.t("lib_title"))
        self.lbl_lib_hdr.setStyleSheet("font-size: 16px; font-weight: 800; color: #ffffff;")
        lay.addWidget(self.lbl_lib_hdr)

        self.lbl_lib_sub = QLabel(i18n.t("lib_sub"))
        self.lbl_lib_sub.setStyleSheet("font-size: 12px; color: #9aa3b2;")
        lay.addWidget(self.lbl_lib_sub)

        sep1 = QFrame()
        sep1.setFixedHeight(1)
        sep1.setStyleSheet("background: rgba(255,255,255,0.08);")
        lay.addWidget(sep1)

        form = QGridLayout()
        form.setSpacing(10)

        self.lbl_iptv_font = QLabel(i18n.t("lib_iptv_font"))
        self.lbl_iptv_font.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0;")
        self.combo_iptv_font = QComboBox()
        self.combo_iptv_font.setObjectName("MorphCombo")
        self.combo_iptv_font.addItem(i18n.t("size_compact"), "compact")
        self.combo_iptv_font.addItem(i18n.t("size_normal"), "normal")
        self.combo_iptv_font.addItem(i18n.t("size_large"), "large")
        idx_f = self.combo_iptv_font.findData(preferences.get("iptv_font_size", "normal"))
        if idx_f >= 0:
            self.combo_iptv_font.setCurrentIndex(idx_f)
        self.combo_iptv_font.currentIndexChanged.connect(self._on_library_pref_changed)

        self.lbl_iptv_font_hint = QLabel(i18n.t("lib_iptv_font_hint"))
        self.lbl_iptv_font_hint.setStyleSheet("font-size: 11px; color: #9aa3b2;")

        self.lbl_poster_size = QLabel(i18n.t("lib_poster_size"))
        self.lbl_poster_size.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0;")
        self.combo_poster_size = QComboBox()
        self.combo_poster_size.setObjectName("MorphCombo")
        self.combo_poster_size.addItem(i18n.t("size_compact"), "compact")
        self.combo_poster_size.addItem(i18n.t("size_comfortable"), "comfortable")
        self.combo_poster_size.addItem(i18n.t("size_large"), "large")
        idx_p = self.combo_poster_size.findData(preferences.get("poster_size", "comfortable"))
        if idx_p >= 0:
            self.combo_poster_size.setCurrentIndex(idx_p)
        self.combo_poster_size.currentIndexChanged.connect(self._on_library_pref_changed)

        self.lbl_sort_order = QLabel(i18n.t("lib_sort_order"))
        self.lbl_sort_order.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0;")
        self.combo_sort_order = QComboBox()
        self.combo_sort_order.setObjectName("MorphCombo")
        self.combo_sort_order.addItem(i18n.t("sort_default"), "default")
        self.combo_sort_order.addItem(i18n.t("sort_title_az"), "az")
        self.combo_sort_order.addItem(i18n.t("sort_title_za"), "za")
        idx_s = self.combo_sort_order.findData(preferences.get("title_sort", "default"))
        if idx_s >= 0:
            self.combo_sort_order.setCurrentIndex(idx_s)
        self.combo_sort_order.currentIndexChanged.connect(self._on_library_pref_changed)

        self.lbl_sidebar_width = QLabel(i18n.t("lib_sidebar_width"))
        self.lbl_sidebar_width.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0;")
        self.combo_sidebar_width = QComboBox()
        self.combo_sidebar_width.setObjectName("MorphCombo")
        self.combo_sidebar_width.addItem(i18n.t("width_auto"), "auto")
        self.combo_sidebar_width.addItem(i18n.t("width_220"), "220")
        self.combo_sidebar_width.addItem(i18n.t("width_270"), "270")
        self.combo_sidebar_width.addItem(i18n.t("width_330"), "330")
        self.combo_sidebar_width.addItem(i18n.t("width_390"), "390")
        idx_w = self.combo_sidebar_width.findData(str(preferences.get("sidebar_width_mode", "auto")))
        if idx_w >= 0:
            self.combo_sidebar_width.setCurrentIndex(idx_w)
        self.combo_sidebar_width.currentIndexChanged.connect(self._on_library_pref_changed)

        self.lbl_cinematic_bg = QLabel(i18n.t("lib_cinematic_bg"))
        self.lbl_cinematic_bg.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0;")
        self.combo_cinematic_bg = QComboBox()
        self.combo_cinematic_bg.setObjectName("MorphCombo")
        self.combo_cinematic_bg.addItem(i18n.t("cinematic_landscape"), "landscape")
        self.combo_cinematic_bg.addItem(i18n.t("cinematic_all"), "all")
        self.combo_cinematic_bg.addItem(i18n.t("cinematic_off"), "off")
        idx_cbg = self.combo_cinematic_bg.findData(str(preferences.get("cinematic_backgrounds", "landscape")))
        if idx_cbg >= 0:
            self.combo_cinematic_bg.setCurrentIndex(idx_cbg)
        self.combo_cinematic_bg.currentIndexChanged.connect(self._on_library_pref_changed)

        self.chk_reduce_motion = QCheckBox(i18n.t("lib_reduce_motion"))
        self.chk_reduce_motion.setChecked(bool(preferences.get("reduce_motion", False)))
        self.chk_reduce_motion.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0; spacing: 8px;")
        self.chk_reduce_motion.toggled.connect(lambda v: preferences.set("reduce_motion", bool(v)))

        self.chk_ui_sounds = QCheckBox(i18n.t("lib_ui_sounds"))
        self.chk_ui_sounds.setChecked(bool(preferences.get("ui_sounds", True)))
        self.chk_ui_sounds.setStyleSheet("font-size: 13px; font-weight: 700; color: #e2e8f0; spacing: 8px;")
        self.chk_ui_sounds.toggled.connect(lambda v: preferences.set("ui_sounds", bool(v)))

        form.addWidget(self.lbl_iptv_font, 0, 0)
        form.addWidget(self.combo_iptv_font, 0, 1)
        form.addWidget(self.lbl_iptv_font_hint, 1, 0, 1, 2)
        form.addWidget(self.lbl_poster_size, 2, 0)
        form.addWidget(self.combo_poster_size, 2, 1)
        form.addWidget(self.lbl_sort_order, 3, 0)
        form.addWidget(self.combo_sort_order, 3, 1)
        form.addWidget(self.lbl_sidebar_width, 4, 0)
        form.addWidget(self.combo_sidebar_width, 4, 1)
        form.addWidget(self.lbl_cinematic_bg, 5, 0)
        form.addWidget(self.combo_cinematic_bg, 5, 1)
        form.addWidget(self.chk_reduce_motion, 6, 0, 1, 2)
        form.addWidget(self.chk_ui_sounds, 7, 0, 1, 2)
        lay.addLayout(form)

        sep2 = QFrame()
        sep2.setFixedHeight(1)
        sep2.setStyleSheet("background: rgba(255,255,255,0.08); margin-top: 6px;")
        lay.addWidget(sep2)

        self.lbl_backup_hdr = QLabel(i18n.t("lib_backup_title"))
        self.lbl_backup_hdr.setStyleSheet("font-size: 14.5px; font-weight: 800; color: #ffffff; margin-top: 4px;")
        lay.addWidget(self.lbl_backup_hdr)

        self.lbl_backup_hint = QLabel(i18n.t("lib_backup_hint"))
        self.lbl_backup_hint.setWordWrap(True)
        self.lbl_backup_hint.setStyleSheet("font-size: 12px; color: #9aa3b2;")
        lay.addWidget(self.lbl_backup_hint)

        self.btn_export_data = QPushButton(i18n.t("lib_export_btn"))
        self.btn_export_data.setObjectName("BackBtn")
        self.btn_export_data.setFixedHeight(42)
        self.btn_export_data.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export_data.clicked.connect(self._export_backup)
        lay.addWidget(self.btn_export_data)

        self.btn_import_data = QPushButton(i18n.t("lib_import_btn"))
        self.btn_import_data.setObjectName("BackBtn")
        self.btn_import_data.setFixedHeight(42)
        self.btn_import_data.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import_data.clicked.connect(self._import_backup)
        lay.addWidget(self.btn_import_data)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_ext_open = SettingsCard("extensions", i18n.t("extensions"), i18n.t("ext_repo_add"))
        self.card_ext_open.clicked.connect(self.open_extensions_requested.emit)
        grid.addWidget(self.card_ext_open, 0, 0, 1, 2)

        self.card_folder = SettingsCard("folder", i18n.t("set_dl_folder_title"), str(get_downloads_dir()))
        self.card_folder.clicked.connect(self._open_dl_folder)
        grid.addWidget(self.card_folder, 1, 0)

        self.card_downloads = SettingsCard("download", i18n.t("downloads"), i18n.t("set_dl_mgr_sub"))
        self.card_downloads.clicked.connect(self.open_downloads_requested.emit)
        grid.addWidget(self.card_downloads, 1, 1)
        lay.addLayout(grid)

        scroll.setWidget(w)
        return scroll

    def _on_library_pref_changed(self):
        f = self.combo_iptv_font.currentData() or "normal"
        p = self.combo_poster_size.currentData() or "comfortable"
        s = self.combo_sort_order.currentData() or "default"
        w = self.combo_sidebar_width.currentData() or "auto"
        cbg = self.combo_cinematic_bg.currentData() or "landscape"
        preferences.set("iptv_font_size", f)
        preferences.set("poster_size", p)
        preferences.set("title_sort", s)
        preferences.set("sidebar_width_mode", w)
        preferences.set("cinematic_backgrounds", cbg)
        PosterCard.apply_size_mode(p)
        self.library_display_changed.emit()

    def _export_backup(self):
        fp, _ = QFileDialog.getSaveFileName(
            self, i18n.t("lib_export_btn"), str(Path.home() / "moozatv_backup.json"), "JSON Backup (*.json)"
        )
        if not fp:
            return
        data_dir = get_app_data_dir()
        bundle = {}
        for fname in ("preferences.json", "favorites.json", "history.json", "iptv_subscriptions.json", "custom_sources.json"):
            p = data_dir / fname
            if p.is_file():
                try:
                    bundle[fname] = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    pass
        Path(fp).write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
        QMessageBox.information(self, i18n.t("lib_title"), i18n.t("lib_export_done", path=fp))

    def _import_backup(self):
        fp, _ = QFileDialog.getOpenFileName(
            self, i18n.t("lib_import_btn"), str(Path.home()), "JSON Backup (*.json)"
        )
        if not fp:
            return
        try:
            bundle = json.loads(Path(fp).read_text(encoding="utf-8"))
            if not isinstance(bundle, dict):
                raise ValueError("Invalid backup format")
            data_dir = get_app_data_dir()
            for fname in ("preferences.json", "favorites.json", "history.json", "iptv_subscriptions.json", "custom_sources.json"):
                if fname in bundle:
                    (data_dir / fname).write_text(json.dumps(bundle[fname], ensure_ascii=False, indent=2), encoding="utf-8")
            iptv_manager._load()
            iptv_manager.clear_runtime_cache()
            self._refresh_subs_views()
            self.subscriptions_changed.emit()
            self.library_display_changed.emit()
            QMessageBox.information(self, i18n.t("lib_title"), i18n.t("lib_import_done"))
        except Exception as e:
            QMessageBox.warning(self, i18n.t("lib_title"), str(e))

    # ── Page 5: App Updates ──────────────────────────────────────────────
    def _build_updates_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.setSpacing(12)

        self.lbl_app_ver_badge = QLabel(f"MOOZATV  •  v{APP_VERSION}")
        self.lbl_app_ver_badge.setStyleSheet(
            "background: rgba(16,185,129,0.14); border: 1.5px solid rgba(52,211,153,0.65);"
            "border-radius: 12px; padding: 10px 16px; color: #6ee7b7; font-size: 14px; font-weight: 900;"
        )
        lay.addWidget(self.lbl_app_ver_badge)

        self.card_check_update = SettingsCard(
            "refresh",
            i18n.t("set_check_update_title"),
            i18n.t("set_check_update_sub", version=APP_VERSION),
        )
        self.card_check_update.clicked.connect(self.check_updates_requested.emit)
        lay.addWidget(self.card_check_update)
        return w

    # ── Page 6: Performance, Cache & Support ─────────────────────────────
    def _build_perf_page(self) -> QWidget:
        w = QWidget()
        grid = QGridLayout(w)
        grid.setSpacing(12)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.card_history = SettingsCard("history", i18n.t("set_clear_hist_title"), i18n.t("set_clear_hist_sub"))
        self.card_history.clicked.connect(self._clear_history)
        grid.addWidget(self.card_history, 0, 0)

        self.card_cache = SettingsCard("refresh", i18n.t("clear_cache_title"), i18n.t("clear_cache_sub"))
        self.card_cache.clicked.connect(self._clear_cache)
        grid.addWidget(self.card_cache, 0, 1)

        self.card_instapay = SettingsCard("info", i18n.t("instapay_title"), i18n.t("instapay_sub"), highlight=True)
        self.card_instapay.clicked.connect(self._copy_instapay)
        grid.addWidget(self.card_instapay, 1, 0, 1, 2)
        return w

    # ── Helpers & Compatibility API ──────────────────────────────────────
    def _clear_history(self):
        for r in list(watch_history.get_recent(200)):
            watch_history.remove(str(r.get("id") or ""))
        QMessageBox.information(self, i18n.t("settings"), i18n.t("set_hist_cleared"))

    def _clear_cache(self):
        media_cache.clear_all()
        QMessageBox.information(self, i18n.t("settings"), i18n.t("clear_cache_done"))

    def _open_dl_folder(self):
        try:
            os.startfile(str(get_downloads_dir()))
        except Exception:
            pass

    def _copy_instapay(self):
        cb = QApplication.clipboard()
        if cb:
            cb.setText("01122026363")
        QMessageBox.information(self, i18n.t("instapay_title"), i18n.t("instapay_copied"))

    def set_update_subtitle(self, text: str):
        self.card_check_update.sub_lbl.setText(text)

    def retranslate(self):
        self.header.setText(i18n.t("iptv_settings_title"))
        self.sub_header.setText(self._current_source_text())
        self.lbl_sec_daily.setText(i18n.t("iptv_sec_daily"))
        self.lbl_sec_apps.setText(i18n.t("iptv_sec_apps"))
        self.lbl_sec_diag.setText(i18n.t("iptv_sec_diag"))
        tmap = {
            "subs": "iptv_subs_tab",
            "switch": "iptv_switch_tab",
            "add_sub": "iptv_add_tab",
            "playback": "iptv_playback_tab",
            "library": "iptv_library_tab",
            "updates": "iptv_updates_tab",
            "perf": "iptv_perf_tab",
        }
        for k, tkey in tmap.items():
            if k in self._nav_btns:
                self._nav_btns[k].setText("  " + i18n.t(tkey))
        for m, tkey in [("xtream", "iptv_xtream"), ("m3u_url", "iptv_m3u_url"), ("stalker", "iptv_stalker"), ("m3u_file", "iptv_m3u_file")]:
            self._mode_btns[m].setText(i18n.t(tkey))
        self.lbl_add_title.setText(i18n.t("iptv_add_xtream_title"))
        self.lbl_add_sub.setText(i18n.t("iptv_add_xtream_sub"))
        self.lbl_lib_name.setText(i18n.t("iptv_lib_name"))
        self.lbl_srv.setText(i18n.t("iptv_server"))
        self.lbl_port.setText(i18n.t("iptv_port"))
        self.lbl_hint_http.setText(i18n.t("iptv_hint_https"))
        self.lbl_user.setText(i18n.t("iptv_username"))
        self.lbl_pass.setText(i18n.t("iptv_password"))
        self.lbl_fmt.setText(i18n.t("iptv_format"))
        self.lbl_m3u_url.setText(i18n.t("iptv_m3u_link"))
        self.lbl_m3u_file.setText(i18n.t("iptv_file_path"))
        self.btn_browse_file.setText(i18n.t("iptv_browse_file"))
        self.lbl_sk_srv.setText(i18n.t("iptv_server"))
        self.lbl_sk_mac.setText(i18n.t("iptv_mac"))
        self.btn_cancel_sub.setText(i18n.t("cancel"))
        self.btn_test_sub.setText(i18n.t("iptv_test_btn"))
        self.btn_save_sub.setText(i18n.t("iptv_save_btn"))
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
        self.card_ext_open.title_lbl.setText(i18n.t("extensions"))
        self.card_ext_open.sub_lbl.setText(i18n.t("ext_repo_add"))
        self.lbl_lib_hdr.setText(i18n.t("lib_title"))
        self.lbl_lib_sub.setText(i18n.t("lib_sub"))
        self.lbl_iptv_font.setText(i18n.t("lib_iptv_font"))
        self.lbl_iptv_font_hint.setText(i18n.t("lib_iptv_font_hint"))
        self.lbl_poster_size.setText(i18n.t("lib_poster_size"))
        self.lbl_sort_order.setText(i18n.t("lib_sort_order"))
        self.lbl_sidebar_width.setText(i18n.t("lib_sidebar_width"))
        self.lbl_cinematic_bg.setText(i18n.t("lib_cinematic_bg"))
        self.combo_cinematic_bg.setItemText(0, i18n.t("cinematic_landscape"))
        self.combo_cinematic_bg.setItemText(1, i18n.t("cinematic_all"))
        self.combo_cinematic_bg.setItemText(2, i18n.t("cinematic_off"))
        self.chk_reduce_motion.setText(i18n.t("lib_reduce_motion"))
        self.chk_ui_sounds.setText(i18n.t("lib_ui_sounds"))
        self.lbl_backup_hdr.setText(i18n.t("lib_backup_title"))
        self.lbl_backup_hint.setText(i18n.t("lib_backup_hint"))
        self.btn_export_data.setText(i18n.t("lib_export_btn"))
        self.btn_import_data.setText(i18n.t("lib_import_btn"))
        self.btn_subs_fav_only.setText(i18n.t("fav_providers_only"))
        self._refresh_subs_views()
