"""
MOOZATV — GitHub Releases Auto-Updater & Update Notification UI.
- Checks GitHub Releases API asynchronously at startup & on manual check.
- Displays a sleek AeroGlass Update Notification Banner + Title Pill badge.
- Streams the release .zip with live progress bar, safely stages extraction,
  and applies an atomic Windows self-update restart without touching user settings.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import webbrowser
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests
from PySide6.QtCore import Qt, Signal, QObject, QSize
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QProgressBar, QTextEdit, QFrame, QMessageBox, QWidget,
)

from app.history import get_app_data_dir
from app.i18n import i18n
from app.icons import svg_icon
from app.preferences import preferences
from app.version import (
    APP_VERSION,
    GITHUB_RELEASES_API,
    GITHUB_RELEASES_LIST_API,
    GITHUB_RELEASES_PAGE,
)


@dataclass
class UpdateInfo:
    """Metadata describing an available GitHub release update."""

    version: str
    tag_name: str
    title: str
    notes: str
    html_url: str
    asset_url: str
    asset_name: str
    asset_size: int = 0
    published_at: str = ""


def parse_version(ver_str: str) -> tuple[int, ...]:
    """Parse version strings like 'v2.3', '2.3.1', 'MOOZATV v2.2' into integer tuples."""
    nums = [int(x) for x in re.findall(r"\d+", str(ver_str or ""))]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:4])


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Return True if *latest* is strictly greater than *current*."""
    return parse_version(latest) > parse_version(current)


def check_for_update(current_version: str = APP_VERSION, ignore_skipped: bool = False) -> UpdateInfo | None:
    """Query GitHub Releases and return UpdateInfo if a newer version exists."""
    hdrs = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"MOOZATV/{current_version}",
    }
    data = None
    try:
        r = requests.get(GITHUB_RELEASES_API, headers=hdrs, timeout=10)
        if r.status_code == 200:
            cand = r.json()
            if isinstance(cand, dict) and (cand.get("assets") or []):
                data = cand
        if data is None:
            r2 = requests.get(GITHUB_RELEASES_LIST_API, headers=hdrs, timeout=10)
            r2.raise_for_status()
            arr = r2.json()
            if isinstance(arr, list):
                for item in arr:
                    if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
                        continue
                    if any(str(a.get("name", "")).lower().endswith(".zip") for a in (item.get("assets") or [])):
                        data = item
                        break
                if data is None and arr:
                    data = arr[0]
    except Exception:
        return None

    if not isinstance(data, dict):
        return None
    if data.get("draft") or data.get("prerelease"):
        return None

    tag = str(data.get("tag_name") or "").strip()
    clean_ver = tag.lstrip("vV").strip() or tag
    if not clean_ver or not is_newer_version(clean_ver, current_version):
        return None

    skipped = str(preferences.get("skipped_update_version", "") or "").strip().lstrip("vV")
    if not ignore_skipped and skipped and parse_version(skipped) == parse_version(clean_ver):
        return None

    assets = data.get("assets") or []
    zip_asset = next(
        (a for a in assets if str(a.get("name", "")).lower().endswith(".zip")),
        assets[0] if assets else None,
    )

    return UpdateInfo(
        version=clean_ver,
        tag_name=tag or f"v{clean_ver}",
        title=str(data.get("name") or tag or f"MOOZATV v{clean_ver}"),
        notes=str(data.get("body") or "").strip(),
        html_url=str(data.get("html_url") or GITHUB_RELEASES_PAGE),
        asset_url=str(zip_asset.get("browser_download_url") or "") if zip_asset else "",
        asset_name=str(zip_asset.get("name") or f"MOOZATV-{tag}.zip") if zip_asset else "",
        asset_size=int(zip_asset.get("size") or 0) if zip_asset else 0,
        published_at=str(data.get("published_at") or "")[:10],
    )


def _updates_dir() -> Path:
    d = get_app_data_dir() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_extracted_root(staged_dir: Path) -> Path:
    """If the zip extracts to a single inner MOOZATV/ folder, return that folder."""
    entries = [p for p in staged_dir.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return staged_dir


def download_and_stage_update(info: UpdateInfo, progress_cb=None, cancel_event: threading.Event | None = None) -> Path:
    """Download *info.asset_url* and extract it into %LOCALAPPDATA%/MOOZATV/updates/staged."""
    if not info.asset_url:
        raise RuntimeError(i18n.t("upd_no_asset"))

    up_dir = _updates_dir()
    zip_path = up_dir / (info.asset_name or f"MOOZATV-v{info.version}.zip")
    part_path = up_dir / f"{zip_path.name}.part"
    staged_dir = up_dir / "staged"

    if staged_dir.exists():
        shutil.rmtree(staged_dir, ignore_errors=True)
    staged_dir.mkdir(parents=True, exist_ok=True)

    with requests.get(
        info.asset_url,
        headers={"User-Agent": f"MOOZATV/{APP_VERSION}"},
        stream=True,
        timeout=30,
    ) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or info.asset_size or 0)
        done = 0
        with open(part_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=131072):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled")
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        progress_cb(done, total)

    part_path.replace(zip_path)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(staged_dir)

    return _resolve_extracted_root(staged_dir)


def create_windows_apply_script(staged_root: Path, target_dir: Path, exe_name: str = "MOOZATV.exe", pid: int | None = None) -> Path:
    """Generate a standalone Windows batch script that swaps files after MOOZATV exits and relaunches it."""
    up_dir = _updates_dir()
    bat_path = up_dir / "apply_update.bat"
    wait_pid = int(pid or os.getpid())
    staged_q = str(staged_root)
    target_q = str(target_dir)
    exe_q = str(target_dir / exe_name)

    script = (
        "@echo off\r\n"
        "setlocal enableextensions\r\n"
        f"set WAIT_PID={wait_pid}\r\n"
        "for /l %%i in (1,1,20) do (\r\n"
        "  tasklist /FI \"PID eq %WAIT_PID%\" 2>nul | find \"%WAIT_PID%\" >nul\r\n"
        "  if errorlevel 1 goto apply_now\r\n"
        "  timeout /t 1 /nobreak >nul\r\n"
        ")\r\n"
        ":apply_now\r\n"
        f"robocopy \"{staged_q}\" \"{target_q}\" /E /R:4 /W:1 /NFL /NDL /NJH /NJS >nul\r\n"
        f"if exist \"{exe_q}\" start \"\" \"{exe_q}\"\r\n"
        f"rmdir /s /q \"{up_dir / 'staged'}\" 2>nul\r\n"
        "exit /b 0\r\n"
    )
    bat_path.write_text(script, encoding="utf-8")
    return bat_path


def launch_windows_updater(staged_root: Path) -> bool:
    """Apply update via detached helper script when frozen, or report staged path when running from source."""
    if not getattr(sys, "frozen", False):
        return False
    target_dir = Path(sys.executable).resolve().parent
    exe_name = Path(sys.executable).name
    bat = create_windows_apply_script(staged_root, target_dir, exe_name=exe_name, pid=os.getpid())
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    subprocess.Popen(["cmd.exe", "/c", str(bat)], creationflags=flags, close_fds=True)
    return True


# ═══════════════════════════════════════════════════════════════════════════
#  Update Notification Banner (In-App Toast Bar)
# ═══════════════════════════════════════════════════════════════════════════
class UpdateBanner(QFrame):
    """Non-intrusive AeroGlass notification banner shown when a newer GitHub release is found."""

    install_clicked = Signal()
    details_clicked = Signal()
    dismiss_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("UpdateBanner")
        self.setFixedHeight(44)
        self.setStyleSheet(
            "QFrame#UpdateBanner {"
            "  background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
            "    stop:0 rgba(16, 185, 129, 0.24), stop:0.5 rgba(99, 102, 241, 0.24), stop:1 rgba(168, 85, 247, 0.26));"
            "  border-bottom: 1px solid rgba(110, 231, 183, 0.45);"
            "}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 4, 14, 4)
        lay.setSpacing(10)

        ico = QLabel()
        ico.setPixmap(svg_icon("sparkles", "#6ee7b7", 18).pixmap(18, 18))
        ico.setStyleSheet("background: transparent;")
        lay.addWidget(ico)

        self.lbl_msg = QLabel()
        self.lbl_msg.setStyleSheet("color: #ecfdf5; font-size: 13px; font-weight: 800; background: transparent;")
        lay.addWidget(self.lbl_msg, 1)

        self.btn_install = QPushButton(i18n.t("upd_now_btn"))
        self.btn_install.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_install.setStyleSheet(
            "QPushButton { background: #10b981; border: none; border-radius: 10px;"
            "padding: 5px 14px; color: #052e16; font-size: 12px; font-weight: 900; }"
            "QPushButton:hover { background: #34d399; }"
        )
        self.btn_install.clicked.connect(self.install_clicked.emit)
        lay.addWidget(self.btn_install)

        self.btn_notes = QPushButton(i18n.t("upd_details_btn"))
        self.btn_notes.setObjectName("BackBtn")
        self.btn_notes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_notes.clicked.connect(self.details_clicked.emit)
        lay.addWidget(self.btn_notes)

        self.btn_close = QPushButton("✕")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.08); border: none; border-radius: 13px; color: #e2e8f0; font-weight: 700; }"
            "QPushButton:hover { background: rgba(239,68,68,0.45); color: #ffffff; }"
        )
        self.btn_close.clicked.connect(self.dismiss_clicked.emit)
        lay.addWidget(self.btn_close)

        self._info: UpdateInfo | None = None
        self.hide()

    def show_update(self, info: UpdateInfo):
        self._info = info
        self.retranslate()
        self.show()

    def retranslate(self):
        if self._info:
            self.lbl_msg.setText(i18n.t("upd_banner_msg", version=self._info.version))
        self.btn_install.setText(i18n.t("upd_now_btn"))
        self.btn_notes.setText(i18n.t("upd_details_btn"))


# ═══════════════════════════════════════════════════════════════════════════
#  Update Progress & Changelog Modal Dialog
# ═══════════════════════════════════════════════════════════════════════════
class _DownloadSignals(QObject):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)


class UpdateDialog(QDialog):
    """Sleek modal dialog showing changelog, live download progress, and 1-click install/restart."""

    restart_requested = Signal()

    def __init__(self, info: UpdateInfo, parent: QWidget | None = None):
        super().__init__(parent)
        self.info = info
        self._cancel = threading.Event()
        self._downloading = False

        self.setWindowTitle(i18n.t("upd_dialog_title"))
        self.setMinimumWidth(520)
        self.setStyleSheet(
            "QDialog { background: #111427; border: 1px solid rgba(168,85,247,0.45); border-radius: 16px; }"
            "QLabel { color: #f8fafc; background: transparent; }"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(12)

        hdr = QLabel(f"🚀  {info.title}")
        hdr.setStyleSheet("font-size: 18px; font-weight: 900; color: #6ee7b7;")
        lay.addWidget(hdr)

        sub = QLabel(i18n.t("upd_versions_line", current=APP_VERSION, latest=info.version))
        sub.setStyleSheet("font-size: 13px; font-weight: 700; color: #c4b5fd;")
        lay.addWidget(sub)

        notes_box = QTextEdit()
        notes_box.setReadOnly(True)
        notes_box.setMinimumHeight(160)
        notes_box.setPlainText(info.notes or info.title)
        notes_box.setStyleSheet(
            "QTextEdit { background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.12);"
            "border-radius: 12px; padding: 10px; color: #e2e8f0; font-size: 12.5px; }"
        )
        lay.addWidget(notes_box)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(12)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,0.10); border-radius: 6px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #10b981, stop:1 #a855f7); border-radius: 6px; }"
        )
        self.progress_bar.hide()
        lay.addWidget(self.progress_bar)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("font-size: 12px; font-weight: 700; color: #94a3b8;")
        self.lbl_status.hide()
        lay.addWidget(self.lbl_status)

        btns = QHBoxLayout()
        btns.setSpacing(8)

        self.btn_skip = QPushButton(i18n.t("upd_skip_btn"))
        self.btn_skip.setObjectName("BackBtn")
        self.btn_skip.clicked.connect(self._skip_version)
        btns.addWidget(self.btn_skip)

        self.btn_web = QPushButton("GitHub")
        self.btn_web.setObjectName("BackBtn")
        self.btn_web.clicked.connect(lambda: webbrowser.open(self.info.html_url))
        btns.addWidget(self.btn_web)

        btns.addStretch(1)

        self.btn_close = QPushButton(i18n.t("close"))
        self.btn_close.setObjectName("BackBtn")
        self.btn_close.clicked.connect(self.reject)
        btns.addWidget(self.btn_close)

        self.btn_download = QPushButton(i18n.t("upd_install_btn"))
        self.btn_download.setStyleSheet(
            "QPushButton { background: #10b981; border: none; border-radius: 10px;"
            "padding: 8px 18px; color: #052e16; font-size: 13px; font-weight: 900; }"
            "QPushButton:hover { background: #34d399; }"
        )
        self.btn_download.clicked.connect(self.start_download)
        btns.addWidget(self.btn_download)

        lay.addLayout(btns)

    def _skip_version(self):
        preferences.set("skipped_update_version", self.info.version)
        self.reject()

    def start_download(self):
        if self._downloading:
            return
        if not self.info.asset_url:
            webbrowser.open(self.info.html_url)
            self.accept()
            return

        self._downloading = True
        self._cancel.clear()
        self.btn_download.setEnabled(False)
        self.btn_skip.setEnabled(False)
        self.progress_bar.show()
        self.lbl_status.show()
        self.lbl_status.setText(i18n.t("upd_downloading"))

        sig = _DownloadSignals(self)
        self._dl_sig = sig
        sig.progress.connect(self._on_progress)
        sig.done.connect(self._on_staged)
        sig.failed.connect(self._on_failed)

        def worker():
            try:
                staged = download_and_stage_update(
                    self.info,
                    progress_cb=lambda d, t: sig.progress.emit(d, t),
                    cancel_event=self._cancel,
                )
                sig.done.emit(staged)
            except Exception as e:
                sig.failed.emit(str(e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, done: int, total: int):
        if total > 0:
            pct = min(100, int((done / total) * 100))
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)
            self.lbl_status.setText(
                f"{i18n.t('upd_downloading')}  {done / (1024*1024):.1f} / {total / (1024*1024):.1f} MB ({pct}%)"
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.lbl_status.setText(f"{i18n.t('upd_downloading')}  {done / (1024*1024):.1f} MB")

    def _on_staged(self, staged_root: Path):
        self._downloading = False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        try:
            if launch_windows_updater(staged_root):
                self.lbl_status.setText(i18n.t("upd_restarting"))
                self.restart_requested.emit()
                self.accept()
            else:
                self.lbl_status.setText(i18n.t("upd_staged_source", path=str(staged_root)))
                QMessageBox.information(
                    self,
                    i18n.t("upd_dialog_title"),
                    i18n.t("upd_staged_source", path=str(staged_root)),
                )
                self.btn_download.setEnabled(True)
        except Exception as e:
            self._on_failed(str(e))

    def _on_failed(self, err: str):
        self._downloading = False
        self.btn_download.setEnabled(True)
        self.btn_skip.setEnabled(True)
        self.lbl_status.setText(f"⚠ {err}")

    def reject(self):
        self._cancel.set()
        super().reject()
