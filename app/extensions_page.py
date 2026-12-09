"""
MOOZATV — Extensions & Repositories Manager Page.
Manages CloudStream/CNCVerse repositories (~/.cncverse/repos.txt) and
installed .cs3 plugins (~/.cncverse_bridge/installed_plugins.json + plugins/)
directly inside MOOZATV with 1-click engine reload.
"""
from __future__ import annotations

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QFrame, QMessageBox,
)

from app.bridge_launcher import restart_embedded_bridge
from app.client import run_async
from app.custom_sources import custom_sources
from app.i18n import i18n
from app.icons import svg_icon
from app.plugin_diagnostics import fix_single_cs3_manifest, repair_desktop_plugins, get_desktop_diagnostics

_CNC_DIR = Path.home() / ".cncverse"
_BRIDGE_DIR = Path.home() / ".cncverse_bridge"
_REPOS_FILE = _CNC_DIR / "repos.txt"
_SEEDED_FILE = _CNC_DIR / "moozatv_seeded_repos.json"
_INSTALLED_FILE = _BRIDGE_DIR / "installed_plugins.json"
_PLUGINS_DIR = _BRIDGE_DIR / "plugins"

DEFAULT_REPOS = [
    "https://raw.githubusercontent.com/Abodabodd/re-3arabi/refs/heads/main/repo.json",
    "https://raw.githubusercontent.com/mehdigm4life/mehdigm-stream/main/Mehdi.json",
]


def _normalize_repo_url(url: str) -> str:
    url = url.strip()
    if url.startswith("cloudstreamrepo://"):
        url = "https://" + url[len("cloudstreamrepo://"):]
    return url


def _short_repo_label(url: str) -> str:
    clean = _normalize_repo_url(url)
    parsed = urlparse(clean)
    parts = [p for p in parsed.path.split("/") if p]
    if "raw.githubusercontent.com" in parsed.netloc and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parsed.netloc or clean[:28]


def _sanitize_fname(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", name.lower()) or "plugin"


class ExtensionsPage(QWidget):
    """In-app CloudStream/CNCVerse Extensions, Repos & Direct/M3U Links Manager."""

    engine_reloaded = Signal()
    sources_changed = Signal()
    open_catalog_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self._repos: list[str] = []
        self._disabled_repos: set[str] = set()
        self._installed: dict[str, dict] = {}
        self._available: list[dict] = []
        self._repo_names: dict[str, str] = {}
        self._diag: dict[str, dict[str, str]] = {}
        self._reloading_engine: bool = False
        self._tab = "all"  # "all" | "installed" | "issues"
        self._build_ui()
        self._load_local_state()
        self.refresh_repos()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(12)

        # Header + Fix Desktop Plugins + Reload Engine button
        hdr = QHBoxLayout()
        self.title_lbl = QLabel(i18n.t("extensions"))
        self.title_lbl.setStyleSheet("font-size: 22px; font-weight: 700; color: #f0f0f8; background: transparent;")
        hdr.addWidget(self.title_lbl, 1)

        self.btn_fix_plugins = QPushButton(i18n.t("ext_fix_desktop"))
        self.btn_fix_plugins.setObjectName("BackBtn")
        self.btn_fix_plugins.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fix_plugins.clicked.connect(self._run_repair_plugins)
        hdr.addWidget(self.btn_fix_plugins)

        self.btn_reload = QPushButton(i18n.t("ext_reload_engine"))
        self.btn_reload.setObjectName("ConnectBtn")
        self.btn_reload.clicked.connect(lambda: self._reload_engine(silent=False))
        hdr.addWidget(self.btn_reload)
        root.addLayout(hdr)

        # Quick Auto-Add Custom Link Bar (M3U / Addon / Direct Stream / beIN)
        link_row = QHBoxLayout()
        self.link_input = QLineEdit()
        self.link_input.setObjectName("SearchInput")
        self.link_input.setPlaceholderText(i18n.t("link_add_placeholder"))
        self.link_input.returnPressed.connect(self._add_custom_link)
        link_row.addWidget(self.link_input, 1)

        self.btn_add_link = QPushButton(i18n.t("link_add_btn"))
        self.btn_add_link.setObjectName("PlayerPrimaryBtn")
        self.btn_add_link.clicked.connect(self._add_custom_link)
        link_row.addWidget(self.btn_add_link)
        root.addLayout(link_row)

        # Custom Links + beIN chip strip (horizontally scrollable so added links never clip)
        custom_scroll = QScrollArea()
        custom_scroll.setWidgetResizable(True)
        custom_scroll.setFrameShape(QFrame.Shape.NoFrame)
        custom_scroll.setFixedHeight(52)
        custom_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        custom_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        custom_wrap = QWidget()
        self.custom_strip = QHBoxLayout(custom_wrap)
        self.custom_strip.setContentsMargins(0, 2, 0, 6)
        self.custom_strip.setSpacing(6)
        custom_scroll.setWidget(custom_wrap)
        root.addWidget(custom_scroll)

        # Repo Add Bar
        repo_row = QHBoxLayout()
        self.repo_input = QLineEdit()
        self.repo_input.setObjectName("SearchInput")
        self.repo_input.setPlaceholderText(i18n.t("ext_repo_placeholder"))
        self.repo_input.returnPressed.connect(self._add_repo)
        repo_row.addWidget(self.repo_input, 1)

        self.btn_add_repo = QPushButton(i18n.t("ext_add_repo"))
        self.btn_add_repo.setObjectName("SearchBtn")
        self.btn_add_repo.clicked.connect(self._add_repo)
        repo_row.addWidget(self.btn_add_repo)
        root.addLayout(repo_row)

        # Active Repos strip (horizontally scrollable)
        repos_scroll = QScrollArea()
        repos_scroll.setWidgetResizable(True)
        repos_scroll.setFrameShape(QFrame.Shape.NoFrame)
        repos_scroll.setFixedHeight(44)
        repos_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        repos_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        repos_wrap = QWidget()
        self.repos_strip = QHBoxLayout(repos_wrap)
        self.repos_strip.setContentsMargins(0, 2, 0, 4)
        self.repos_strip.setSpacing(6)
        repos_scroll.setWidget(repos_wrap)
        root.addWidget(repos_scroll)

        # Search + Tabs row
        bar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText(i18n.t("ext_search"))
        self.search_input.textChanged.connect(self._render_list)
        bar.addWidget(self.search_input, 1)

        self.btn_tab_all = QPushButton(i18n.t("ext_available_tab"))
        self.btn_tab_inst = QPushButton(i18n.t("ext_installed_tab"))
        self.btn_tab_issues = QPushButton(i18n.t("ext_issues_tab"))
        for b, mode in (
            (self.btn_tab_all, "all"),
            (self.btn_tab_inst, "installed"),
            (self.btn_tab_issues, "issues"),
        ):
            b.clicked.connect(lambda _, m=mode: self._set_tab(m))
            bar.addWidget(b)
        root.addLayout(bar)
        self._style_tabs()

        # Extensions list
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.container = QWidget()
        self.list_layout = QVBoxLayout(self.container)
        self.list_layout.setSpacing(8)
        self.list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def _style_tabs(self):
        for b, mode in (
            (self.btn_tab_all, "all"),
            (self.btn_tab_inst, "installed"),
            (self.btn_tab_issues, "issues"),
        ):
            if self._tab == mode:
                bg = "#ef4444" if mode == "issues" else "#9b59f0"
                b.setStyleSheet(f"background: {bg}; border: none; border-radius: 16px; padding: 7px 16px; color: white; font-weight: 700;")
            else:
                col = "#fca5a5" if mode == "issues" else "#c0c4d8"
                b.setStyleSheet(f"background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.1); border-radius: 16px; padding: 7px 16px; color: {col};")

    def _set_tab(self, mode: str):
        self._tab = mode
        self._style_tabs()
        self._render_list()

    # ── Local state ───────────────────────────────────────────────────────
    def _load_local_state(self):
        _CNC_DIR.mkdir(parents=True, exist_ok=True)
        _PLUGINS_DIR.mkdir(parents=True, exist_ok=True)

        self._repos = []
        self._disabled_repos = set()
        if _REPOS_FILE.exists():
            for raw_ln in _REPOS_FILE.read_text(encoding="utf-8").splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                if ln.startswith("#DISABLED:"):
                    d_url = ln[len("#DISABLED:"):].strip()
                    if d_url:
                        self._repos.append(d_url)
                        self._disabled_repos.add(d_url)
                elif not ln.startswith("#"):
                    self._repos.append(ln)

        # Seed each built-in default repo once (even for users upgrading from an older repos.txt)
        seeded: list[str] = []
        if _SEEDED_FILE.exists():
            try:
                raw_s = json.loads(_SEEDED_FILE.read_text(encoding="utf-8"))
                if isinstance(raw_s, list):
                    seeded = [str(x) for x in raw_s]
            except Exception:
                seeded = []

        repos_changed = False
        seeded_changed = False
        for durl in DEFAULT_REPOS:
            if durl not in seeded:
                seeded.append(durl)
                seeded_changed = True
                if durl not in self._repos:
                    self._repos.append(durl)
                    repos_changed = True

        if not self._repos:
            self._repos = list(DEFAULT_REPOS)
            repos_changed = True

        if repos_changed or not _REPOS_FILE.exists():
            self._write_repos_file()
        if seeded_changed:
            try:
                _SEEDED_FILE.write_text(json.dumps(seeded, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

        self._installed.clear()
        if _INSTALLED_FILE.exists():
            try:
                raw = json.loads(_INSTALLED_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    for item in raw:
                        key = item.get("internalName")
                        if key:
                            self._installed[key] = item
            except Exception:
                pass
        self._render_repos_strip()
        self._render_custom_strip()

    def _write_repos_file(self):
        _CNC_DIR.mkdir(parents=True, exist_ok=True)
        out_lines = [
            f"#DISABLED:{u}" if u in self._disabled_repos else u
            for u in self._repos
        ]
        _REPOS_FILE.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8")

    def _save_repos(self):
        self._write_repos_file()
        self._render_repos_strip()
        self._render_custom_strip()

    def _save_installed(self):
        _BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
        _INSTALLED_FILE.write_text(
            json.dumps(list(self._installed.values()), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def _clear_strip(strip: QHBoxLayout):
        while strip.count():
            ch = strip.takeAt(0)
            w = ch.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _confirm_delete_or_disable(self, label: str, on_disable, on_delete):
        """Ask user before deleting any repo or source link, offering temporary disable first."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(i18n.t("confirm_del_title"))
        box.setText(i18n.t("confirm_del_msg", name=label))
        btn_dis = box.addButton(i18n.t("disable_instead"), QMessageBox.ButtonRole.ActionRole)
        btn_del = box.addButton(i18n.t("delete_perm"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(i18n.t("cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_dis:
            on_disable()
        elif clicked == btn_del:
            on_delete()

    def _toggle_repo_enabled(self, url: str):
        if url in self._disabled_repos:
            self._disabled_repos.discard(url)
        else:
            self._disabled_repos.add(url)
        self._save_repos()
        self.refresh_repos()

    def _render_repos_strip(self):
        self._clear_strip(self.repos_strip)

        for url in self._repos:
            short = self._repo_names.get(url) or _short_repo_label(url)
            enabled = url not in self._disabled_repos

            chip_box = QWidget()
            row = QHBoxLayout(chip_box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(2)

            state_ico = "✓" if enabled else "⏸"
            toggle_btn = QPushButton(f"{state_ico}  📦 {short}")
            toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle_btn.setToolTip(f"{url}\n({i18n.t('source_enabled_tip' if enabled else 'source_disabled_tip')})")
            if enabled:
                toggle_btn.setStyleSheet(
                    "QPushButton { background: rgba(155,89,240,0.20); border: 1px solid rgba(196,181,253,0.45);"
                    "border-radius: 12px; padding: 4px 11px; color: #f3e8ff; font-size: 11px; font-weight: 700; }"
                    "QPushButton:hover { background: rgba(155,89,240,0.36); color: #ffffff; }"
                )
            else:
                toggle_btn.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.04); border: 1px dashed rgba(255,255,255,0.18);"
                    "border-radius: 12px; padding: 4px 11px; color: #7c829d; font-size: 11px; font-weight: 600; }"
                    "QPushButton:hover { background: rgba(255,255,255,0.10); color: #cbd5e1; }"
                )
            toggle_btn.clicked.connect(lambda _, u=url: self._toggle_repo_enabled(u))
            row.addWidget(toggle_btn)

            del_btn = QPushButton("✕")
            del_btn.setFixedSize(22, 22)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip(i18n.t("delete_perm"))
            del_btn.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12);"
                "border-radius: 11px; color: #fca5a5; font-size: 10px; font-weight: 700; }"
                "QPushButton:hover { background: rgba(239,68,68,0.45); border-color: #ef4444; color: #ffffff; }"
            )
            del_btn.clicked.connect(
                lambda _, u=url, s=short: self._confirm_delete_or_disable(
                    s,
                    on_disable=lambda: (self._disabled_repos.add(u), self._save_repos(), self.refresh_repos()),
                    on_delete=lambda: self._remove_repo(u),
                )
            )
            row.addWidget(del_btn)
            self.repos_strip.addWidget(chip_box)
        self.repos_strip.addStretch()

    def _render_custom_strip(self):
        self._clear_strip(self.custom_strip)

        bein_on = custom_sources.bein_enabled
        btn_bein = QPushButton(i18n.t("bein_toggle") + (" ✓" if bein_on else ""))
        btn_bein.setStyleSheet(
            "QPushButton { background: " + ("rgba(34,197,94,0.22)" if bein_on else "rgba(255,255,255,0.06)") + ";"
            "border: 1px solid " + ("#22c55e" if bein_on else "rgba(255,255,255,0.12)") + ";"
            "border-radius: 12px; padding: 4px 12px; color: #f0f0f8; font-size: 11px; font-weight: 700; }"
        )
        btn_bein.clicked.connect(self._toggle_bein)
        self.custom_strip.addWidget(btn_bein)

        yalla_on = custom_sources.yalla_enabled
        btn_yalla = QPushButton(i18n.t("yalla_toggle") + (" ✓" if yalla_on else ""))
        btn_yalla.setStyleSheet(
            "QPushButton { background: " + ("rgba(34,197,94,0.22)" if yalla_on else "rgba(255,255,255,0.06)") + ";"
            "border: 1px solid " + ("#22c55e" if yalla_on else "rgba(255,255,255,0.12)") + ";"
            "border-radius: 12px; padding: 4px 12px; color: #f0f0f8; font-size: 11px; font-weight: 700; }"
        )
        btn_yalla.clicked.connect(self._toggle_yalla)
        self.custom_strip.addWidget(btn_yalla)

        iptv_on = custom_sources.iptvorg_enabled
        btn_iptv = QPushButton(i18n.t("iptvorg_toggle") + (" ✓" if iptv_on else ""))
        btn_iptv.setStyleSheet(
            "QPushButton { background: " + ("rgba(34,197,94,0.22)" if iptv_on else "rgba(255,255,255,0.06)") + ";"
            "border: 1px solid " + ("#22c55e" if iptv_on else "rgba(255,255,255,0.12)") + ";"
            "border-radius: 12px; padding: 4px 12px; color: #f0f0f8; font-size: 11px; font-weight: 700; }"
        )
        btn_iptv.clicked.connect(self._toggle_iptvorg)
        self.custom_strip.addWidget(btn_iptv)

        entries = custom_sources.get_all_custom_entries()
        for group_key in ("m3u_lists", "addons", "direct_links"):
            for item in entries.get(group_key, []):
                sid = item["id"]
                if group_key == "direct_links":
                    cat_target = "moozatv_direct"
                    is_new = custom_sources.is_unread_item(sid)
                else:
                    cat_target = sid
                    is_new = custom_sources.is_unread_catalog(sid)

                enabled = custom_sources.is_source_enabled(sid)
                chip_box = QWidget()
                wrap = QHBoxLayout(chip_box)
                wrap.setContentsMargins(0, 0, 0, 0)
                wrap.setSpacing(2)

                tgl_btn = QPushButton("✓" if enabled else "⏸")
                tgl_btn.setFixedSize(24, 24)
                tgl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                tgl_btn.setToolTip(i18n.t("source_enabled_tip" if enabled else "source_disabled_tip"))
                tgl_btn.setStyleSheet(
                    "QPushButton { background: "
                    + ("rgba(34,197,94,0.25); border: 1px solid #22c55e; color: #86efac;" if enabled else "rgba(255,255,255,0.05); border: 1px dashed rgba(255,255,255,0.2); color: #94a3b8;")
                    + " border-radius: 12px; font-size: 11px; font-weight: 800; }"
                )
                tgl_btn.clicked.connect(lambda _, s_id=sid: self._toggle_custom_source(s_id))
                wrap.addWidget(tgl_btn)

                prefix = "🆕 " if is_new else "📂 "
                item_name = item.get("name", "")
                open_btn = QPushButton(f"{prefix}{item_name}")
                open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                open_btn.setEnabled(enabled)
                open_btn.setToolTip((item.get("url") or item.get("base_url") or "") + " — " + i18n.t("open_channels_tip"))
                if not enabled:
                    open_btn.setStyleSheet(
                        "QPushButton { background: rgba(255,255,255,0.04); border: 1px dashed rgba(255,255,255,0.16);"
                        "border-radius: 12px; padding: 4px 10px; color: #64748b; font-size: 11px; font-weight: 600; }"
                    )
                elif is_new:
                    open_btn.setStyleSheet(
                        "QPushButton { background: rgba(16,185,129,0.24); border: 1px solid #10b981;"
                        "border-radius: 12px; padding: 4px 10px; color: #6ee7b7; font-size: 11px; font-weight: 700; }"
                        "QPushButton:hover { background: rgba(16,185,129,0.38); color: #ffffff; }"
                    )
                else:
                    open_btn.setStyleSheet(
                        "QPushButton { background: rgba(59,130,246,0.16); border: 1px solid rgba(59,130,246,0.4);"
                        "border-radius: 12px; padding: 4px 10px; color: #dbeafe; font-size: 11px; font-weight: 600; }"
                        "QPushButton:hover { background: rgba(59,130,246,0.32); color: #ffffff; }"
                    )
                open_btn.clicked.connect(lambda _, cid=cat_target: self.open_catalog_requested.emit(cid))
                wrap.addWidget(open_btn)

                del_btn = QPushButton("✕")
                del_btn.setFixedSize(22, 22)
                del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                del_btn.setToolTip(i18n.t("delete_perm"))
                del_btn.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12);"
                    "border-radius: 11px; color: #fca5a5; font-size: 10px; font-weight: 700; }"
                    "QPushButton:hover { background: rgba(239,68,68,0.4); border-color: #ef4444; color: #ffffff; }"
                )
                del_btn.clicked.connect(
                    lambda _, del_id=sid, nm=item_name: self._confirm_delete_or_disable(
                        nm,
                        on_disable=lambda: (custom_sources.set_source_enabled(del_id, False), self._render_custom_strip(), self.sources_changed.emit()),
                        on_delete=lambda: self._remove_custom_source(del_id),
                    )
                )
                wrap.addWidget(del_btn)
                self.custom_strip.addWidget(chip_box)
        self.custom_strip.addStretch()

    def _toggle_bein(self):
        custom_sources.set_bein_enabled(not custom_sources.bein_enabled)
        self._render_custom_strip()
        self.sources_changed.emit()

    def _toggle_yalla(self):
        custom_sources.set_yalla_enabled(not custom_sources.yalla_enabled)
        self._render_custom_strip()
        self.sources_changed.emit()

    def _toggle_iptvorg(self):
        custom_sources.set_iptvorg_enabled(not custom_sources.iptvorg_enabled)
        self._render_custom_strip()
        self.sources_changed.emit()

    def _add_custom_link(self):
        url = self.link_input.text().strip()
        if not url:
            return
        self.btn_add_link.setEnabled(False)

        def do_add():
            return custom_sources.add_link(url)

        def on_ok(res):
            self.btn_add_link.setEnabled(True)
            self.link_input.clear()
            kind, name = res
            if kind == "repo":
                if name not in self._repos:
                    self._repos.append(name)
                    self._save_repos()
                self.refresh_repos()
                QMessageBox.information(
                    self, i18n.t("extensions"),
                    f"تمت إضافة المستودع بنجاح!\nيمكنك الآن تثبيت الإضافات منه من القائمة بالأسفل.\n\n{name}"
                    if i18n.is_rtl else f"Repository added! Install plugins from the list below.\n\n{name}",
                )
                return
            self._render_custom_strip()
            self.sources_changed.emit()
            target_cid = custom_sources.last_added_cat_id
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Information)
            box.setWindowTitle(i18n.t("extensions"))
            box.setText(f"{i18n.t('link_added_msg', name=name)}\n\n{i18n.t('where_is_github_hint')}")
            btn_open = box.addButton(i18n.t("open_added_now"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(i18n.t("close"), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == btn_open and target_cid:
                self.open_catalog_requested.emit(target_cid)

        def on_err(err):
            self.btn_add_link.setEnabled(True)
            QMessageBox.warning(self, "Error", str(err))

        self._sig_link = run_async(do_add, on_ok, on_err)

    def _toggle_custom_source(self, sid: str):
        custom_sources.toggle_source_enabled(sid)
        self._render_custom_strip()
        self.sources_changed.emit()

    def _remove_custom_source(self, sid: str):
        custom_sources.remove_source(sid)
        self._render_custom_strip()
        self.sources_changed.emit()

    def _add_repo(self):
        url = _normalize_repo_url(self.repo_input.text())
        if not url or url in self._repos:
            return
        self._repos.append(url)
        self.repo_input.clear()
        self._save_repos()
        self.refresh_repos()

    def _remove_repo(self, url: str):
        if url in self._repos:
            self._repos.remove(url)
            self._disabled_repos.discard(url)
            self._save_repos()
            self.refresh_repos()

    # ── Fetch available plugins from repos (parallel) ─────────────────────
    def refresh_repos(self):
        repos = [u for u in self._repos if u not in self._disabled_repos]

        def fetch_one_repo(r_url: str) -> tuple[str, str, list[dict]]:
            norm_url = _normalize_repo_url(r_url)
            resp = requests.get(norm_url, timeout=10)
            resp.raise_for_status()
            rdata = resp.json()
            rname = ""
            plist_entries: list[dict] = []
            if isinstance(rdata, list):
                plist_entries = rdata
            elif isinstance(rdata, dict):
                rname = str(rdata.get("name") or "").strip()
                for plist_url in (rdata.get("pluginLists") or []):
                    full_pl = urljoin(norm_url, _normalize_repo_url(str(plist_url)))
                    try:
                        pr = requests.get(full_pl, timeout=10)
                        pr.raise_for_status()
                        items = pr.json()
                        if isinstance(items, list):
                            plist_entries.extend(items)
                    except Exception:
                        continue
            return (r_url, rname, plist_entries)

        def fetch():
            by_key: dict[str, dict] = {}
            repo_names: dict[str, str] = {}
            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = {pool.submit(fetch_one_repo, ru): idx for idx, ru in enumerate(repos)}
                ordered: list[tuple[int, str, str, list[dict]]] = []
                for fut in as_completed(futs):
                    idx = futs[fut]
                    try:
                        ru, rname, entries = fut.result()
                        ordered.append((idx, ru, rname, entries))
                    except Exception:
                        continue
            ordered.sort(key=lambda t: t[0])
            for _, r_url, rname, entries in ordered:
                if rname:
                    repo_names[r_url] = rname
                for p in entries:
                    if not isinstance(p, dict):
                        continue
                    iname = p.get("internalName") or p.get("name")
                    if not iname:
                        continue
                    key = _sanitize_fname(str(iname))
                    p_copy = dict(p)
                    p_copy["_repoUrl"] = r_url
                    p_copy["_repoName"] = rname or _short_repo_label(r_url)
                    existing = by_key.get(key)
                    if existing is None or int(p_copy.get("version") or 0) > int(existing.get("version") or 0):
                        by_key[key] = p_copy
            return (list(by_key.values()), repo_names)

        def on_ok(result: tuple[list[dict], dict[str, str]]):
            self._available, names = result
            self._repo_names.update(names)
            self._render_repos_strip()
            self._render_list()

        self._sig = run_async(fetch, on_ok, lambda _: self._render_list())

    def _diag_for(self, p: dict) -> dict[str, str] | None:
        iname = re.sub(r"[^a-z0-9]", "", str(p.get("internalName") or "").lower())
        dname = re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", str(p.get("displayName") or p.get("name") or "")).lower())
        return self._diag.get(iname) or (self._diag.get(dname) if dname else None)

    def _run_repair_plugins(self):
        res = repair_desktop_plugins()
        repaired = list(res.get("repaired") or [])
        pruned = int(res.get("pruned") or 0)
        self._load_local_state()
        self._render_list()
        if repaired or pruned:
            names = ", ".join(repaired[:6]) if repaired else f"{pruned} stale entries"
            QMessageBox.information(
                self, i18n.t("extensions"),
                i18n.t("ext_fixed_msg", count=len(repaired) + pruned, names=names),
            )
            self._reload_engine(silent=True)
        else:
            QMessageBox.information(self, i18n.t("extensions"), i18n.t("ext_none_to_fix"))

    def _render_list(self):
        while self.list_layout.count():
            ch = self.list_layout.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        self._diag = get_desktop_diagnostics(self._installed)
        issues_count = sum(1 for p in self._installed.values() if self._diag_for(p))
        self.btn_tab_issues.setText(f"{i18n.t('ext_issues_tab')} ({issues_count})" if issues_count else i18n.t("ext_issues_tab"))

        q = self.search_input.text().strip().lower()
        if self._tab == "issues":
            source = [p for p in self._installed.values() if self._diag_for(p)]
        elif self._tab == "installed":
            source = list(self._installed.values())
        else:
            source = self._available or list(self._installed.values())

        for p in source:
            iname = p.get("internalName", "")
            dname = p.get("displayName") or p.get("name") or iname
            if q and q not in dname.lower() and q not in iname.lower():
                continue
            self.list_layout.addWidget(self._make_card(p))

    def _installed_key_for(self, iname: str) -> str | None:
        if iname in self._installed:
            return iname
        target = _sanitize_fname(iname)
        for k in self._installed:
            if _sanitize_fname(k) == target:
                return k
        return None

    def _make_card(self, p: dict) -> QFrame:
        iname = p.get("internalName", "")
        dname = p.get("displayName") or p.get("name") or iname
        inst_key = self._installed_key_for(iname)
        is_inst = inst_key is not None

        card = QFrame()
        card.setObjectName("DownloadCard")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(12)

        info = QVBoxLayout()
        info.setSpacing(2)
        title = QLabel(dname)
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #f0f0f8; background: transparent;")
        info.addWidget(title)

        tv_types = ", ".join(p.get("tvTypes") or [])
        lang = (p.get("language") or "").upper()
        ver = f"v{p['version']}" if p.get("version") else ""
        src = p.get("_repoName") or ", ".join(p.get("authors") or [])
        sub = QLabel("  •  ".join(x for x in (tv_types, lang, ver, src) if x))
        sub.setStyleSheet("font-size: 11px; color: #8b8fa8; background: transparent;")
        info.addWidget(sub)

        diag_info = self._diag_for(p)
        if diag_info:
            sev = diag_info.get("severity", "error")
            col = "#f59e0b" if sev == "fixable" else "#f87171"
            err_lbl = QLabel(diag_info.get("message", ""))
            err_lbl.setWordWrap(True)
            err_lbl.setStyleSheet(f"font-size: 11.5px; font-weight: 700; color: {col}; background: transparent;")
            info.addWidget(err_lbl)

        lay.addLayout(info, 1)

        if is_inst:
            badge = QLabel(i18n.t("ext_installed_badge"))
            badge.setStyleSheet("color: #22c55e; font-weight: 700; font-size: 12px; background: transparent;")
            lay.addWidget(badge)

            btn_rm = QPushButton(i18n.t("ext_uninstall"))
            btn_rm.setObjectName("DangerBtn")
            btn_rm.clicked.connect(lambda _, key=inst_key: self._uninstall(key))
            lay.addWidget(btn_rm)
        else:
            btn_in = QPushButton(i18n.t("ext_install"))
            btn_in.setObjectName("PlayerPrimaryBtn")
            btn_in.clicked.connect(lambda _, pl=p: self._install(pl))
            lay.addWidget(btn_in)

        return card

    def _install(self, p: dict):
        url = p.get("url")
        iname = p.get("internalName") or p.get("name")
        if not url or not iname:
            return

        def do_dl():
            r = requests.get(url, timeout=25)
            r.raise_for_status()
            data = r.content
            _PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
            out_file = _PLUGINS_DIR / f"{_sanitize_fname(iname)}.cs3"
            out_file.write_bytes(data)
            fix_single_cs3_manifest(out_file)
            sha = "sha256-" + hashlib.sha256(out_file.read_bytes()).hexdigest()
            return {
                "internalName": iname,
                "displayName": p.get("name") or iname,
                "version": p.get("version", 1),
                "fileHash": sha,
                "repoUrl": p.get("_repoUrl", ""),
                "localPath": str(out_file),
                "iconUrl": p.get("iconUrl", ""),
                "tvTypes": p.get("tvTypes") or [],
                "language": p.get("language", "ar"),
                "authors": p.get("authors") or [],
                "description": p.get("description", ""),
            }

        def on_ok(entry: dict):
            old_key = self._installed_key_for(entry["internalName"])
            if old_key and old_key != entry["internalName"]:
                self._installed.pop(old_key, None)
            self._installed[entry["internalName"]] = entry
            self._save_installed()
            self._render_list()
            self._reload_engine(silent=True)

        self._sig_dl = run_async(do_dl, on_ok, lambda e: QMessageBox.warning(self, "Error", str(e)))

    def _uninstall(self, key: str):
        entry = self._installed.pop(key, None)
        if entry:
            p = Path(entry.get("localPath", ""))
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass
        self._save_installed()
        self._render_list()
        self._reload_engine(silent=True)

    def _reload_engine(self, silent: bool = False):
        if self._reloading_engine:
            return
        self._reloading_engine = True
        self.btn_reload.setEnabled(False)
        self.btn_reload.setText(i18n.t("ext_auto_reloading" if silent else "ext_reloading"))

        def do_reload():
            return restart_embedded_bridge()

        def done(ok: bool):
            self._reloading_engine = False
            self.btn_reload.setEnabled(True)
            self.btn_reload.setText(i18n.t("ext_reload_engine"))
            if ok:
                self._render_list()
                self.engine_reloaded.emit()
                if not silent:
                    QMessageBox.information(self, i18n.t("extensions"), i18n.t("ext_reloaded"))

        self._sig_rel = run_async(do_reload, done, lambda _: done(False))

    def retranslate(self):
        self.title_lbl.setText(i18n.t("extensions"))
        self.btn_fix_plugins.setText(i18n.t("ext_fix_desktop"))
        self.btn_reload.setText(i18n.t("ext_reload_engine"))
        self.link_input.setPlaceholderText(i18n.t("link_add_placeholder"))
        self.btn_add_link.setText(i18n.t("link_add_btn"))
        self.repo_input.setPlaceholderText(i18n.t("ext_repo_placeholder"))
        self.btn_add_repo.setText(i18n.t("ext_add_repo"))
        self.search_input.setPlaceholderText(i18n.t("ext_search"))
        self.btn_tab_all.setText(i18n.t("ext_available_tab"))
        self.btn_tab_inst.setText(i18n.t("ext_installed_tab"))
        self.btn_tab_issues.setText(i18n.t("ext_issues_tab"))
        self._render_custom_strip()
        self._render_list()
