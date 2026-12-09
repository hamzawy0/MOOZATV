"""
MOOZATV — AeroGlass + Apple TV / Android TV Dynamic Theme Engine.

Supports 3 live-switchable button themes ('aero', 'capsule', 'neon')
and 3 AeroGlass window translucency levels ('acrylic', 'mica', 'solid').
"""
from __future__ import annotations

# ── Palette ─────────────────────────────────────────────────────────────────
ACCENT         = "#9b59f0"
ACCENT_HOVER   = "#b57cff"
ACCENT_GLOW    = "rgba(155, 89, 240, 0.42)"
SURFACE        = "rgba(255, 255, 255, 0.065)"
SURFACE_HI     = "rgba(255, 255, 255, 0.12)"
BORDER         = "rgba(255, 255, 255, 0.13)"
BORDER_HI      = "rgba(255, 255, 255, 0.28)"
TEXT_PRIMARY   = "#f5f7ff"
TEXT_SECONDARY = "#9aa1bc"
BG_SOLID       = "#090b16"
BG_DARKEST     = "#060710"
DANGER         = "#ef4444"

FONT_FAMILY = '"Cairo", "Segoe UI Variable Display", "Segoe UI", Tahoma, Arial, sans-serif'


def get_button_tokens(button_style: str = "aero") -> dict[str, str]:
    """Return CSS geometry & surface tokens for the chosen button style."""
    if button_style == "capsule":
        # Apple TV silky full-capsule pills
        return {
            "radius": "18px",
            "watch_radius": "24px",
            "primary_bg": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #b47cff, stop:1 #7c3aed)",
            "primary_hover": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #c99eff, stop:1 #9353f5)",
            "primary_border": "1px solid rgba(255, 255, 255, 0.34)",
            "sec_bg": "rgba(255, 255, 255, 0.10)",
            "sec_hover": "rgba(255, 255, 255, 0.20)",
            "sec_border": "1px solid rgba(255, 255, 255, 0.22)",
            "sec_hover_border": "1px solid rgba(255, 255, 255, 0.45)",
            "accent_hex": "#a855f7",
        }
    if button_style == "neon":
        # Android TV / Shield cyber-neon tiles
        return {
            "radius": "10px",
            "watch_radius": "12px",
            "primary_bg": "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #06b6d4, stop:1 #8b5cf6)",
            "primary_hover": "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22d3ee, stop:1 #a78bfa)",
            "primary_border": "1.5px solid rgba(56, 189, 248, 0.72)",
            "sec_bg": "rgba(15, 23, 42, 0.68)",
            "sec_hover": "rgba(6, 182, 212, 0.24)",
            "sec_border": "1.5px solid rgba(56, 189, 248, 0.36)",
            "sec_hover_border": "1.5px solid #38bdf8",
            "accent_hex": "#06b6d4",
        }
    # Default: 'aero' — Windows Aero Crystal Glass specular buttons
    return {
        "radius": "13px",
        "watch_radius": "16px",
        "primary_bg": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(216, 180, 254, 0.52), stop:0.48 rgba(147, 51, 234, 0.65), stop:1 rgba(109, 40, 217, 0.82))"
        ),
        "primary_hover": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(233, 213, 255, 0.72), stop:0.5 rgba(168, 85, 247, 0.82), stop:1 rgba(126, 34, 206, 0.95))"
        ),
        "primary_border": "1px solid rgba(255, 255, 255, 0.42)",
        "sec_bg": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 0.15), stop:0.5 rgba(255, 255, 255, 0.07), stop:1 rgba(255, 255, 255, 0.04))"
        ),
        "sec_hover": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(216, 180, 254, 0.30), stop:1 rgba(155, 89, 240, 0.24))"
        ),
        "sec_border": "1px solid rgba(255, 255, 255, 0.22)",
        "sec_hover_border": "1px solid rgba(216, 180, 254, 0.65)",
        "accent_hex": "#9b59f0",
    }


def build_stylesheet(button_style: str = "aero", glass_mode: str = "acrylic") -> str:
    """Build the complete application QSS for the active AeroGlass + button theme."""
    tok = get_button_tokens(button_style)
    r = tok["radius"]
    wr = tok["watch_radius"]

    if glass_mode == "solid":
        central_bg = BG_SOLID
        bar_bg = "rgba(14, 17, 32, 0.96)"
        dock_bg = "rgba(12, 15, 28, 0.96)"
    elif glass_mode == "mica":
        central_bg = "rgba(10, 13, 26, 0.76)"
        bar_bg = "rgba(18, 22, 42, 0.56)"
        dock_bg = "rgba(16, 20, 38, 0.48)"
    else:
        # True AeroGlass Acrylic translucent frost
        central_bg = "rgba(9, 12, 24, 0.58)"
        bar_bg = (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 0.10), stop:1 rgba(15, 19, 38, 0.42))"
        )
        dock_bg = "rgba(18, 22, 42, 0.38)"

    return f"""
/* ─── Base ─────────────────────────────────────────── */
QMainWindow {{
    background: transparent;
}}
QWidget {{
    color: {TEXT_PRIMARY};
    font-family: {FONT_FAMILY};
    font-size: 13px;
    background: transparent;
}}
QWidget#CentralContainer {{
    background: {central_bg};
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 14px;
}}

/* ─── AeroGlass Title & Top TV Dock ────────────────── */
QWidget#TitleBar {{
    background: {bar_bg};
    border-bottom: 1px solid {BORDER};
    min-height: 50px;
    max-height: 50px;
}}
QLabel#TitleBarLogo {{
    font-size: 17px;
    font-weight: 800;
    color: {ACCENT};
    padding-left: 14px;
    background: transparent;
}}
QPushButton#TopNavPill {{
    background: rgba(255, 255, 255, 0.055);
    border: 1px solid rgba(255, 255, 255, 0.11);
    border-radius: {r};
    padding: 5px 14px;
    color: #cfd5eb;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#TopNavPill:hover {{
    background: {tok["sec_hover"]};
    border: {tok["sec_hover_border"]};
    color: #ffffff;
}}
QPushButton#TopNavPillActive {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 5px 15px;
    color: #ffffff;
    font-size: 12px;
    font-weight: 800;
}}
QPushButton#TitleBtn {{
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 9px;
    min-width: 36px;
    max-width: 78px;
    min-height: 30px;
    max-height: 30px;
    font-size: 13px;
    font-weight: 700;
    color: {TEXT_PRIMARY};
}}
QPushButton#TitleBtn:hover {{
    background: {tok["sec_hover"]};
    border: {tok["sec_hover_border"]};
    color: #ffffff;
}}
QPushButton#TitleBtnClose {{
    background: rgba(239, 68, 68, 0.10);
    border: 1px solid rgba(239, 68, 68, 0.22);
    border-radius: 9px;
    min-width: 36px;
    max-width: 36px;
    min-height: 30px;
    max-height: 30px;
    font-size: 13px;
    font-weight: 700;
    color: #fecaca;
}}
QPushButton#TitleBtnClose:hover {{
    background: {DANGER};
    border-color: #f87171;
    color: white;
}}

/* ─── Side Glass Dock & Channels Drawer ────────────── */
QWidget#GlassRail {{
    background: {dock_bg};
    border-right: 1px solid {BORDER};
}}
QWidget#Sidebar, QWidget#ChannelsDrawer {{
    background: {dock_bg};
    border-right: 1px solid {BORDER};
}}
QLabel#SidebarHeader {{
    font-size: 11px;
    font-weight: 700;
    color: {TEXT_SECONDARY};
    text-transform: uppercase;
    letter-spacing: 1px;
    padding: 14px 16px 6px 16px;
    background: transparent;
}}
QLineEdit#BridgeInput {{
    background: rgba(255, 255, 255, 0.065);
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 8px 12px;
    color: {TEXT_PRIMARY};
    font-size: 12px;
    margin: 2px 4px;
}}
QLineEdit#BridgeInput:focus {{
    border: 1px solid {tok["accent_hex"]};
    background: rgba(255, 255, 255, 0.11);
}}
QPushButton#ConnectBtn {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 8px 16px;
    color: white;
    font-weight: 700;
    font-size: 12px;
    margin: 2px 4px;
}}
QPushButton#ConnectBtn:hover {{
    background: {tok["primary_hover"]};
}}
QListWidget#CatalogList {{
    background: transparent;
    border: none;
    outline: none;
    padding: 4px 6px;
}}
QListWidget#CatalogList::item {{
    padding: 10px 14px;
    border-radius: 10px;
    margin: 2px 0;
    color: {TEXT_PRIMARY};
    font-size: 13px;
}}
QListWidget#CatalogList::item:selected {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    color: white;
    font-weight: 700;
}}
QListWidget#CatalogList::item:hover:!selected {{
    background: {SURFACE_HI};
}}

/* ─── Search Bar ───────────────────────────────────── */
QLineEdit#SearchInput {{
    background: rgba(255, 255, 255, 0.075);
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: {r};
    padding: 10px 16px;
    color: {TEXT_PRIMARY};
    font-size: 13px;
}}
QLineEdit#SearchInput:focus {{
    border: 1.5px solid {tok["accent_hex"]};
    background: rgba(255, 255, 255, 0.12);
}}
QPushButton#SearchBtn {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 10px 20px;
    color: white;
    font-weight: 700;
    font-size: 13px;
}}
QPushButton#SearchBtn:hover {{
    background: {tok["primary_hover"]};
}}

/* ─── Section Header ───────────────────────────────── */
QLabel#SectionHeader {{
    font-size: 19px;
    font-weight: 800;
    padding: 8px 4px 6px 4px;
    color: {TEXT_PRIMARY};
    background: transparent;
}}

/* ─── Poster Card (Clean WATCH IT / Apple TV Tile) ─── */
QFrame#PosterCard {{
    background: transparent;
    border: 2px solid transparent;
    border-radius: 16px;
}}
QFrame#PosterCard:hover {{
    border: 2px solid rgba(255, 255, 255, 0.85);
    background: rgba(255, 255, 255, 0.06);
}}
QLabel#PosterImage {{
    background: rgba(16, 19, 34, 0.72);
    border-radius: 14px;
    color: {TEXT_SECONDARY};
    font-size: 12px;
}}
QLabel#PosterTitle {{
    font-weight: 700;
    font-size: 12.5px;
    color: {TEXT_PRIMARY};
    background: transparent;
}}
QLabel#PosterYear {{
    font-size: 10px;
    color: {TEXT_SECONDARY};
    background: transparent;
}}

/* ─── Smart TV App Tile (App Drawer & Launcher) ────── */
QFrame#AppTileCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(255,255,255,0.10), stop:1 rgba(255,255,255,0.035));
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 20px;
}}
QFrame#AppTileCard:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(168,85,247,0.28), stop:1 rgba(59,130,246,0.16));
    border: 1.5px solid rgba(216, 180, 254, 0.85);
}}

/* ─── Details Page ─────────────────────────────────── */
QLabel#DetTitle {{
    font-size: 25px;
    font-weight: 800;
    color: {TEXT_PRIMARY};
    background: transparent;
}}
QLabel#DetDesc {{
    color: {TEXT_SECONDARY};
    font-size: 13px;
    line-height: 1.6;
    padding-bottom: 10px;
    background: transparent;
}}
QPushButton#WatchBtn {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {wr};
    padding: 12px 28px;
    color: white;
    font-weight: 800;
    font-size: 15px;
}}
QPushButton#WatchBtn:hover {{
    background: {tok["primary_hover"]};
}}
QPushButton#BackBtn {{
    background: {tok["sec_bg"]};
    border: {tok["sec_border"]};
    border-radius: {r};
    padding: 7px 16px;
    color: {TEXT_PRIMARY};
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#BackBtn:hover {{
    background: {tok["sec_hover"]};
    border: {tok["sec_hover_border"]};
    color: #ffffff;
}}
QListWidget#EpisodesList {{
    background: rgba(255, 255, 255, 0.045);
    border: 1px solid {BORDER};
    border-radius: 14px;
    outline: none;
    padding: 8px;
}}
QListWidget#EpisodesList::item {{
    padding: 11px 14px;
    border-radius: 10px;
    margin: 2px 0;
    font-size: 13px;
}}
QListWidget#EpisodesList::item:selected {{
    background: {tok["primary_bg"]};
    color: white;
    font-weight: 700;
}}
QListWidget#EpisodesList::item:hover:!selected {{
    background: {SURFACE_HI};
}}

/* ─── Player Controls ──────────────────────────────── */
QWidget#PlayerTopBar {{
    background: rgba(6, 8, 18, 0.65);
}}
QWidget#PlayerControlsBar {{
    background: rgba(6, 8, 18, 0.72);
    border-top: 1px solid rgba(255, 255, 255, 0.10);
}}
QLabel#PlayerTitle {{
    font-size: 15px;
    font-weight: 700;
    color: white;
    background: transparent;
}}
QPushButton#PlayerBtn {{
    background: {tok["sec_bg"]};
    border: {tok["sec_border"]};
    border-radius: {r};
    padding: 7px 14px;
    color: white;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#PlayerBtn:hover {{
    background: {tok["sec_hover"]};
    border: {tok["sec_hover_border"]};
}}
QPushButton#PlayerPrimaryBtn {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 8px 16px;
    color: white;
    font-weight: 700;
    font-size: 12px;
}}
QPushButton#PlayerPrimaryBtn:hover {{
    background: {tok["primary_hover"]};
}}
QComboBox#PlayerCombo {{
    background: rgba(255, 255, 255, 0.09);
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: {r};
    padding: 6px 12px;
    color: white;
    font-size: 12px;
    font-weight: 600;
    min-width: 90px;
}}
QComboBox#PlayerCombo:hover {{
    border: {tok["sec_hover_border"]};
    background: rgba(255, 255, 255, 0.14);
}}
QComboBox#PlayerCombo::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox#PlayerCombo QAbstractItemView {{
    background: #14172b;
    border: 1px solid {BORDER_HI};
    border-radius: 10px;
    color: white;
    selection-background-color: {ACCENT};
    padding: 4px;
    outline: none;
}}

/* ─── Sliders ──────────────────────────────────────── */
QSlider#SeekSlider::groove:horizontal {{
    height: 6px;
    background: rgba(255, 255, 255, 0.16);
    border-radius: 3px;
}}
QSlider#SeekSlider::handle:horizontal {{
    background: {tok["accent_hex"]};
    width: 15px;
    height: 15px;
    margin: -5px 0;
    border-radius: 7px;
}}
QSlider#SeekSlider::sub-page:horizontal {{
    background: {tok["accent_hex"]};
    border-radius: 3px;
}}

/* ─── Scroll Area (Clean Translucent — Zero Checkerboard) ── */
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    border: none;
    width: 7px;
    margin: 3px 2px 3px 2px;
}}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 0.20);
    border: none;
    border-radius: 3px;
    min-height: 36px;
}}
QScrollBar::handle:vertical:hover {{
    background: rgba(168, 85, 247, 0.78);
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
    background: transparent;
    border: none;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    border: none;
}}
QScrollBar:horizontal {{
    background: transparent;
    border: none;
    height: 7px;
    margin: 2px 6px 2px 6px;
}}
QScrollBar::handle:horizontal {{
    background: rgba(168, 85, 247, 0.42);
    border: none;
    border-radius: 3px;
    min-width: 54px;
}}
QScrollBar::handle:horizontal:hover {{
    background: rgba(186, 140, 255, 0.90);
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
    background: transparent;
    border: none;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    border: none;
}}

/* ─── Message Box ──────────────────────────────────── */
QMessageBox {{
    background: #121528;
}}
QMessageBox QLabel {{
    color: {TEXT_PRIMARY};
}}
QMessageBox QPushButton {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 7px 20px;
    color: white;
    font-weight: 700;
    min-width: 76px;
}}

/* ─── Cards & Downloads ────────────────────────────── */
QFrame#DownloadCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(255,255,255,0.08), stop:1 rgba(255,255,255,0.03));
    border: 1px solid {BORDER};
    border-radius: 14px;
    padding: 12px;
}}
QFrame#DownloadCard:hover {{
    border: 1px solid {BORDER_HI};
}}
QProgressBar#DlProgress {{
    background: rgba(255, 255, 255, 0.09);
    border: none;
    border-radius: 5px;
    height: 9px;
    text-align: center;
}}
QProgressBar#DlProgress::chunk {{
    background: {tok["primary_bg"]};
    border-radius: 5px;
}}
QPushButton#DangerBtn {{
    background: rgba(239, 68, 68, 0.18);
    border: 1px solid rgba(239, 68, 68, 0.42);
    border-radius: {r};
    padding: 7px 15px;
    color: #fecaca;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#DangerBtn:hover {{
    background: {DANGER};
    border-color: #fca5a5;
    color: white;
}}
"""


# Default module-level constant kept for full compatibility
GLASS_STYLESHEET = build_stylesheet("aero", "acrylic")

FALLBACK_BG = f"""
QMainWindow {{
    background: {BG_SOLID};
}}
QWidget#CentralContainer {{
    background: {BG_SOLID};
}}
"""
