"""
MOOZATV — Offline Downloads Page.
Displays active, paused, and completed downloads with resume, play, and delete controls.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QProgressBar,
)

from app.downloader import download_manager, get_downloads_dir
from app.i18n import i18n


def _fmt_bytes(b: int) -> str:
    if b <= 0:
        return "0 MB"
    mb = b / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


class DownloadsPage(QWidget):
    """Page listing all offline video downloads with live progress."""

    play_offline = Signal(str, str, str)  # title, file_path, item_id

    def __init__(self):
        super().__init__()
        self._build_ui()
        download_manager.updated.connect(self.refresh)
        self.refresh()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        # Header row
        hdr = QHBoxLayout()
        self.title_lbl = QLabel(i18n.t("downloads"))
        self.title_lbl.setObjectName("SectionHeader")
        hdr.addWidget(self.title_lbl, 1)

        self.btn_folder = QPushButton("📂  " + i18n.t("dl_open_folder"))
        self.btn_folder.setObjectName("BackBtn")
        self.btn_folder.clicked.connect(self._open_folder)
        hdr.addWidget(self.btn_folder)
        root.addLayout(hdr)

        # Scroll area
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.container = QWidget()
        self.list_layout = QVBoxLayout(self.container)
        self.list_layout.setSpacing(10)
        self.list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def _open_folder(self):
        dl_dir = str(get_downloads_dir())
        try:
            os.startfile(dl_dir)
        except Exception:
            pass

    def retranslate(self):
        self.title_lbl.setText(i18n.t("downloads"))
        self.btn_folder.setText("📂  " + i18n.t("dl_open_folder"))
        self.refresh()

    def refresh(self):
        while self.list_layout.count():
            ch = self.list_layout.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        tasks = download_manager.get_all()
        if not tasks:
            empty = QLabel(i18n.t("dl_empty"))
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #8b8fa8; font-size: 14px; padding: 60px;")
            self.list_layout.addWidget(empty)
            return

        for t in tasks:
            self.list_layout.addWidget(self._make_card(t))

    def _make_card(self, t: dict) -> QFrame:
        card = QFrame()
        card.setObjectName("DownloadCard")
        lay = QVBoxLayout(card)
        lay.setSpacing(8)

        # Top row: title + status
        top = QHBoxLayout()
        title = QLabel(t.get("title", "Video"))
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #f0f0f8; background: transparent;")
        top.addWidget(title, 1)

        status = t.get("status", "queued")
        status_map = {
            download_manager.STATUS_DOWNLOADING: (i18n.t("dl_downloading"), "#9b59f0"),
            download_manager.STATUS_PAUSED: (i18n.t("dl_paused"), "#f59e0b"),
            download_manager.STATUS_COMPLETED: (i18n.t("dl_completed"), "#22c55e"),
            download_manager.STATUS_QUEUED: (i18n.t("dl_queued"), "#8b8fa8"),
            download_manager.STATUS_ERROR: (i18n.t("dl_error"), "#ef4444"),
        }
        st_text, st_color = status_map.get(status, (status, "#8b8fa8"))
        st_lbl = QLabel(st_text)
        st_lbl.setStyleSheet(f"color: {st_color}; font-weight: 700; font-size: 12px; background: transparent;")
        top.addWidget(st_lbl)
        lay.addLayout(top)

        # Progress bar
        bar = QProgressBar()
        bar.setObjectName("DlProgress")
        bar.setTextVisible(False)

        if t.get("is_hls") and t.get("hls_total", 0) > 0:
            pct = int((t.get("hls_done", 0) / t["hls_total"]) * 100)
        elif t.get("total", 0) > 0:
            pct = int((t.get("downloaded", 0) / t["total"]) * 100)
        elif status == download_manager.STATUS_COMPLETED:
            pct = 100
        else:
            pct = 0
        bar.setValue(max(0, min(100, pct)))
        lay.addWidget(bar)

        # Bottom row: stats + action buttons
        bot = QHBoxLayout()
        dl_b = _fmt_bytes(t.get("downloaded", 0))
        tot_b = _fmt_bytes(t.get("total", 0)) if t.get("total", 0) > 0 else "?"
        spd = t.get("speed", 0)
        spd_str = f"  •  {_fmt_bytes(spd)}/s" if spd > 0 else ""
        err = f"  •  {t['error']}" if t.get("error") else ""

        if t.get("is_hls") and t.get("hls_total", 0) > 0:
            info_txt = f"{pct}%  ({t.get('hls_done', 0)}/{t['hls_total']} segs • {dl_b}){spd_str}{err}"
        else:
            info_txt = f"{pct}%  ({dl_b} / {tot_b}){spd_str}{err}"

        info_lbl = QLabel(info_txt)
        info_lbl.setStyleSheet("color: #8b8fa8; font-size: 11px; background: transparent;")
        bot.addWidget(info_lbl, 1)

        tid = t["id"]
        if status == download_manager.STATUS_COMPLETED:
            btn_play = QPushButton(i18n.t("dl_play"))
            btn_play.setObjectName("PlayerPrimaryBtn")
            btn_play.clicked.connect(
                lambda _, f=t.get("file_path", ""), ttl=t.get("title", ""), iid=t.get("item_id", ""):
                self.play_offline.emit(ttl, f, iid or f)
            )
            bot.addWidget(btn_play)
        elif status in (download_manager.STATUS_DOWNLOADING, download_manager.STATUS_QUEUED):
            btn_pause = QPushButton(i18n.t("dl_pause"))
            btn_pause.setObjectName("BackBtn")
            btn_pause.clicked.connect(lambda _, x=tid: download_manager.pause_download(x))
            bot.addWidget(btn_pause)
        else:
            btn_res = QPushButton(i18n.t("dl_resume"))
            btn_res.setObjectName("PlayerPrimaryBtn")
            btn_res.clicked.connect(lambda _, x=tid: download_manager.resume_download(x))
            bot.addWidget(btn_res)

        btn_del = QPushButton(i18n.t("dl_delete"))
        btn_del.setObjectName("DangerBtn")
        btn_del.clicked.connect(lambda _, x=tid: download_manager.delete_download(x))
        bot.addWidget(btn_del)

        lay.addLayout(bot)
        return card
