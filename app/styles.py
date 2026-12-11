"""
MOOZATV — Morph IPTV Dark Graphite Glass Theme Engine.

Supports 3 live-switchable button themes ('aero' = Graphite Glass, 'capsule' = White Capsule, 'neon' = Cyber Teal)
and 3 AeroGlass window translucency levels ('acrylic', 'mica', 'solid').
"""
from __future__ import annotations

# ── Morph Graphite Palette ──────────────────────────────────────────────────
ACCENT         = "#eef2f6"   # Crisp off-white highlight (active pills / categories)
ACCENT_INK     = "#14171d"   # Dark ink on crisp off-white active pills
ACCENT_BLUE    = "#38bdf8"   # Subtle cyan accent for secondary highlights
ACCENT_GREEN   = "#10b981"   # Live / Online / Update status green
SURFACE        = "rgba(37, 42, 51, 0.86)"
SURFACE_HI     = "rgba(50, 56, 68, 0.94)"
BORDER         = "rgba(255, 255, 255, 0.09)"
BORDER_HI      = "rgba(255, 255, 255, 0.28)"
TEXT_PRIMARY   = "#f1f4f9"
TEXT_SECONDARY = "#9aa3b2"
BG_SOLID       = "#191c22"
BG_DARKEST     = "#12151a"
DANGER         = "#ef4444"

FONT_FAMILY = '"Cairo", "Segoe UI Variable Display", "Segoe UI", Tahoma, Arial, sans-serif'


def get_button_tokens(button_style: str = "aero") -> dict[str, str]:
    """Return CSS geometry & surface tokens for the chosen Morph button style."""
    if button_style == "capsule":
        return {
            "radius": "18px",
            "watch_radius": "22px",
            "primary_bg": "#eef2f6",
            "primary_hover": "#ffffff",
            "primary_fg": "#14171d",
            "primary_border": "1px solid #ffffff",
            "sec_bg": "rgba(40, 45, 55, 0.85)",
            "sec_hover": "rgba(58, 65, 79, 0.95)",
            "sec_border": "1px solid rgba(255, 255, 255, 0.14)",
            "sec_hover_border": "1px solid rgba(255, 255, 255, 0.45)",
            "accent_hex": "#eef2f6",
        }
    if button_style == "neon":
        return {
            "radius": "12px",
            "watch_radius": "14px",
            "primary_bg": "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0ea5e9, stop:1 #10b981)",
            "primary_hover": "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38bdf8, stop:1 #34d399)",
            "primary_fg": "#ffffff",
            "primary_border": "1.5px solid rgba(56, 189, 248, 0.72)",
            "sec_bg": "rgba(28, 33, 42, 0.86)",
            "sec_hover": "rgba(14, 165, 233, 0.22)",
            "sec_border": "1px solid rgba(56, 189, 248, 0.34)",
            "sec_hover_border": "1.5px solid #38bdf8",
            "accent_hex": "#38bdf8",
        }
    # Default: 'aero' — Liquid Glass Dark Slate (Apple/Morph specular frost + luminous white active pill)
    return {
        "radius": "16px",
        "watch_radius": "22px",
        "primary_bg": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #ffffff, stop:0.65 #eef2f6, stop:1 #dbe3ee)"
        ),
        "primary_hover": "#ffffff",
        "primary_fg": "#10141c",
        "primary_border": "1px solid rgba(255, 255, 255, 0.96)",
        "sec_bg": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 0.16), stop:0.22 rgba(54, 62, 76, 0.72), stop:1 rgba(28, 33, 43, 0.80))"
        ),
        "sec_hover": (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 0.28), stop:0.25 rgba(72, 82, 100, 0.82), stop:1 rgba(42, 49, 62, 0.88))"
        ),
        "sec_border": "1px solid rgba(255, 255, 255, 0.22)",
        "sec_hover_border": "1.5px solid rgba(255, 255, 255, 0.56)",
        "accent_hex": "#eef2f6",
    }


def build_stylesheet(button_style: str = "aero", glass_mode: str = "acrylic") -> str:
    """Build complete Morph Graphite Glass stylesheet."""
    tok = get_button_tokens(button_style)
    r = tok["radius"]
    wr = tok["watch_radius"]
    pfg = tok["primary_fg"]

    if glass_mode == "solid":
        central_bg = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232730, stop:0.25 #1c2027, stop:1 #16191f)"
        bar_bg = "rgba(28, 32, 39, 0.96)"
        dock_bg = "rgba(25, 29, 36, 0.96)"
    elif glass_mode == "mica":
        central_bg = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(36, 41, 50, 0.86), stop:1 rgba(22, 25, 31, 0.88))"
        bar_bg = "rgba(32, 37, 46, 0.68)"
        dock_bg = "rgba(28, 32, 40, 0.62)"
    else:
        # Liquid Glass Acrylic Frost (translucent smoky backdrop + specular rim glow)
        central_bg = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(34, 40, 50, 0.72), stop:0.35 rgba(24, 28, 36, 0.76), stop:1 rgba(15, 18, 24, 0.82))"
        bar_bg = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255, 255, 255, 0.10), stop:0.3 rgba(30, 35, 45, 0.62), stop:1 rgba(20, 24, 32, 0.72))"
        dock_bg = "rgba(26, 30, 39, 0.48)"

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
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-top: 1px solid rgba(255, 255, 255, 0.28);
    border-radius: 16px;
}}

/* ─── Morph Floating Liquid Glass Navigation Header ─ */
QWidget#TitleBar {{
    background: {bar_bg};
    border-bottom: 1px solid rgba(255, 255, 255, 0.14);
    min-height: 60px;
    max-height: 60px;
}}
QFrame#MorphNavCapsule {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.16),
        stop:0.18 rgba(44, 51, 64, 0.74),
        stop:1 rgba(24, 28, 36, 0.84));
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-top: 1px solid rgba(255, 255, 255, 0.38);
    border-radius: 23px;
}}
QPushButton#TopNavPill {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 15px;
    padding: 6px 14px;
    color: #b8c1cf;
    font-size: 12.5px;
    font-weight: 700;
}}
QPushButton#TopNavPill:hover {{
    background: rgba(255, 255, 255, 0.09);
    color: #ffffff;
}}
QPushButton#TopNavPillActive {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: 15px;
    padding: 6px 16px;
    color: {pfg};
    font-size: 12.5px;
    font-weight: 800;
}}
QPushButton#NavIconPill {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 14px;
    min-width: 34px;
    min-height: 30px;
    padding: 4px 8px;
    color: #cbd5e1;
}}
QPushButton#NavIconPill:hover {{
    background: rgba(255, 255, 255, 0.11);
    color: #ffffff;
}}
QPushButton#NavIconPillActive {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: 14px;
    min-width: 34px;
    min-height: 30px;
    padding: 4px 8px;
    color: {pfg};
}}
QPushButton#TitleBtn {{
    background: rgba(255, 255, 255, 0.055);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
    min-width: 34px;
    max-width: 82px;
    min-height: 30px;
    max-height: 30px;
    font-size: 12.5px;
    font-weight: 700;
    color: {TEXT_PRIMARY};
}}
QPushButton#TitleBtn:hover {{
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.30);
    color: #ffffff;
}}
QPushButton#TitleBtnClose {{
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.25);
    border-radius: 10px;
    min-width: 34px;
    max-width: 34px;
    min-height: 30px;
    max-height: 30px;
    font-size: 12.5px;
    font-weight: 700;
    color: #fecaca;
}}
QPushButton#TitleBtnClose:hover {{
    background: {DANGER};
    border-color: #f87171;
    color: white;
}}

/* ─── Channels / Category Sidebars ─────────────────── */
QWidget#Sidebar, QWidget#ChannelsDrawer, QFrame#MorphSidePanel {{
    background: {dock_bg};
    border-right: 1px solid {BORDER};
    border-left: 1px solid {BORDER};
}}
QLabel#SidebarHeader {{
    font-size: 11px;
    font-weight: 700;
    color: {TEXT_SECONDARY};
    text-transform: uppercase;
    letter-spacing: 0.8px;
    padding: 10px 12px 4px 12px;
    background: transparent;
}}
QLineEdit#BridgeInput, QComboBox#MorphCombo {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.11), stop:0.22 rgba(38,44,54,0.72), stop:1 rgba(28,33,42,0.80));
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-top: 1px solid rgba(255, 255, 255, 0.28);
    border-radius: 14px;
    padding: 9px 14px;
    color: {TEXT_PRIMARY};
    font-size: 13px;
}}
QLineEdit#BridgeInput:focus, QComboBox#MorphCombo:focus {{
    border: 1.5px solid rgba(255, 255, 255, 0.62);
    background: rgba(48, 56, 70, 0.82);
}}
QComboBox#MorphCombo QAbstractItemView {{
    background: rgba(28, 32, 41, 0.94);
    border: 1px solid rgba(255, 255, 255, 0.26);
    border-radius: 12px;
    color: #f1f4f9;
    selection-background-color: #eef2f6;
    selection-color: #14171d;
}}
QPushButton#ConnectBtn {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 8px 18px;
    color: {pfg};
    font-weight: 800;
    font-size: 12.5px;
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
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.09), stop:0.2 rgba(39,45,56,0.68), stop:1 rgba(28,32,40,0.78));
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-top: 1px solid rgba(255, 255, 255, 0.24);
    padding: 11px 14px;
    border-radius: 14px;
    margin: 3px 0;
    color: {TEXT_PRIMARY};
    font-size: 13px;
    font-weight: 700;
}}
QListWidget#CatalogList::item:selected {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    color: {pfg};
    font-weight: 800;
}}
QListWidget#CatalogList::item:hover:!selected {{
    background: rgba(255, 255, 255, 0.15);
    border: 1px solid rgba(255, 255, 255, 0.38);
}}

/* ─── Liquid Glass Search Bar ──────────────────────── */
QLineEdit#SearchInput {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.11), stop:0.25 rgba(38,44,55,0.68), stop:1 rgba(28,32,41,0.78));
    border: 1px solid rgba(255, 255, 255, 0.19);
    border-top: 1px solid rgba(255, 255, 255, 0.30);
    border-radius: 16px;
    padding: 9px 16px;
    color: {TEXT_PRIMARY};
    font-size: 13px;
}}
QLineEdit#SearchInput:focus {{
    border: 1.5px solid rgba(255, 255, 255, 0.65);
    background: rgba(50, 58, 72, 0.82);
}}
QPushButton#SearchBtn {{
    background: {tok["sec_bg"]};
    border: {tok["sec_border"]};
    border-radius: 14px;
    padding: 9px 18px;
    color: #ffffff;
    font-weight: 700;
    font-size: 13px;
}}
QPushButton#SearchBtn:hover {{
    background: {tok["sec_hover"]};
    border: {tok["sec_hover_border"]};
}}

/* ─── Section Header ───────────────────────────────── */
QLabel#SectionHeader {{
    font-size: 19px;
    font-weight: 800;
    padding: 6px 4px 4px 4px;
    color: {TEXT_PRIMARY};
    background: transparent;
}}

/* ─── Poster Card (Frameless at rest; glow wraps image on hover) */
QFrame#PosterCard {{
    background: transparent;
    border: none;
    border-radius: 14px;
}}
QFrame#PosterCard:hover {{
    background: transparent;
    border: none;
}}
QLabel#PosterImage {{
    background: #1b1f27;
    border-radius: 13px;
    color: {TEXT_SECONDARY};
    font-size: 12px;
}}
QLabel#PosterTitle {{
    font-weight: 700;
    font-size: 13px;
    color: #f1f5f9;
    background: transparent;
}}
QLabel#PosterYear {{
    font-size: 10.5px;
    color: #94a3b8;
    background: transparent;
}}

QFrame#BottomStatusBar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.09),
        stop:0.18 rgba(28, 32, 41, 0.78),
        stop:1 rgba(16, 19, 25, 0.90));
    border-top: 1px solid rgba(255, 255, 255, 0.20);
}}

/* ─── Liquid Glass Smart TV App Tile ──────────────── */
QFrame#AppTileCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.13), stop:0.22 rgba(42,48,60,0.72), stop:1 rgba(26,31,40,0.82));
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-top: 1px solid rgba(255, 255, 255, 0.30);
    border-radius: 20px;
}}
QFrame#AppTileCard:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.22), stop:0.25 rgba(62,70,86,0.84), stop:1 rgba(38,44,56,0.90));
    border: 1.5px solid rgba(255, 255, 255, 0.76);
}}

/* ─── Liquid Glass Row Cards ──────────────────────── */
QFrame#MorphCard, QPushButton#MorphRowBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.10), stop:0.20 rgba(38,44,54,0.70), stop:1 rgba(26,30,38,0.82));
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-top: 1px solid rgba(255, 255, 255, 0.24);
    border-radius: 14px;
    color: {TEXT_PRIMARY};
}}
QFrame#MorphCard:hover, QPushButton#MorphRowBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.18), stop:0.22 rgba(54,62,76,0.82), stop:1 rgba(36,41,52,0.88));
    border: 1px solid rgba(255, 255, 255, 0.44);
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
    color: {pfg};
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
    font-size: 12.5px;
    font-weight: 700;
}}
QPushButton#BackBtn:hover {{
    background: {tok["sec_hover"]};
    border: {tok["sec_hover_border"]};
    color: #ffffff;
}}
QListWidget#EpisodesList {{
    background: rgba(34, 38, 47, 0.75);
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
    color: {pfg};
    font-weight: 800;
}}
QListWidget#EpisodesList::item:hover:!selected {{
    background: {SURFACE_HI};
}}

/* ─── Player Controls ──────────────────────────────── */
QWidget#PlayerTopBar {{
    background: rgba(16, 19, 24, 0.78);
}}
QWidget#PlayerControlsBar {{
    background: rgba(16, 19, 24, 0.84);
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
    color: {pfg};
    font-weight: 800;
    font-size: 12px;
}}
QPushButton#PlayerPrimaryBtn:hover {{
    background: {tok["primary_hover"]};
}}
QComboBox#PlayerCombo {{
    background: #252a33;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: {r};
    padding: 6px 12px;
    color: #f1f4f9;
    font-size: 12px;
    font-weight: 600;
    min-width: 90px;
}}
QComboBox#PlayerCombo:hover {{
    border: {tok["sec_hover_border"]};
    background: #2f3541;
}}
QComboBox#PlayerCombo::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox#PlayerCombo QAbstractItemView {{
    background: #22262f;
    border: 1px solid {BORDER_HI};
    border-radius: 10px;
    color: #f1f4f9;
    selection-background-color: #eef2f6;
    selection-color: #14171d;
    padding: 4px;
    outline: none;
}}

/* ─── Sliders ──────────────────────────────────────── */
QSlider#SeekSlider::groove:horizontal {{
    height: 6px;
    background: rgba(255, 255, 255, 0.18);
    border-radius: 3px;
}}
QSlider#SeekSlider::handle:horizontal {{
    background: #ffffff;
    width: 15px;
    height: 15px;
    margin: -5px 0;
    border-radius: 7px;
}}
QSlider#SeekSlider::sub-page:horizontal {{
    background: #eef2f6;
    border-radius: 3px;
}}

/* ─── Scroll Area ──────────────────────────────────── */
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
    background: rgba(255, 255, 255, 0.22);
    border: none;
    border-radius: 3px;
    min-height: 36px;
}}
QScrollBar::handle:vertical:hover {{
    background: rgba(255, 255, 255, 0.55);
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
    background: rgba(255, 255, 255, 0.28);
    border: none;
    border-radius: 3px;
    min-width: 54px;
}}
QScrollBar::handle:horizontal:hover {{
    background: rgba(255, 255, 255, 0.65);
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
    background: #1f232b;
}}
QMessageBox QLabel {{
    color: {TEXT_PRIMARY};
}}
QMessageBox QPushButton {{
    background: {tok["primary_bg"]};
    border: {tok["primary_border"]};
    border-radius: {r};
    padding: 7px 20px;
    color: {pfg};
    font-weight: 800;
    min-width: 76px;
}}

/* ─── Cards & Downloads ────────────────────────────── */
QFrame#DownloadCard {{
    background: rgba(36, 40, 49, 0.85);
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
    background: #eef2f6;
    border-radius: 5px;
}}
QPushButton#DangerBtn {{
    background: rgba(239, 68, 68, 0.16);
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


GLASS_STYLESHEET = build_stylesheet("aero", "acrylic")

FALLBACK_BG = f"""
QMainWindow {{
    background: {BG_SOLID};
}}
QWidget#CentralContainer {{
    background: {BG_SOLID};
}}
"""
