#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════╗
║                     M O O Z A T V                       ║
║          Premium Arabic Streaming Experience             ║
║                                                          ║
║  Embedded Bridge Engine • libmpv • PySide6               ║
╚══════════════════════════════════════════════════════════╝
"""
import os
import sys
from pathlib import Path

# Handle embedded headless Bridge server mode (`MOOZATV.exe --bridge`)
if "--bridge" in sys.argv:
    from app.bridge_launcher import run_headless_bridge_forever
    run_headless_bridge_forever()
    sys.exit(0)

# Ensure app/exe directories are on PATH so python-mpv can find libmpv-2.dll
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    MEIPASS_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
    os.environ["PATH"] = MEIPASS_DIR + os.pathsep + BASE_DIR + os.pathsep + os.environ.get("PATH", "")
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    MEIPASS_DIR = BASE_DIR
    os.environ["PATH"] = BASE_DIR + os.pathsep + os.environ.get("PATH", "")

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from app.preferences import preferences
from app.styles import build_stylesheet
from app.window import MainWindow


def _find_icon() -> str | None:
    for root in (BASE_DIR, MEIPASS_DIR):
        for name in ("assets/moozatv.ico", "assets/moozatv.png"):
            p = Path(root) / name
            if p.is_file():
                return str(p)
    return None


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("MOOZATV")
    app.setOrganizationName("MOOZATV")

    ico_path = _find_icon()
    if ico_path:
        app.setWindowIcon(QIcon(ico_path))

    app.setStyleSheet(build_stylesheet(preferences.button_style, preferences.glass_mode))

    font = QFont("Segoe UI Variable Display", 10)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)

    win = MainWindow()
    if ico_path:
        win.setWindowIcon(QIcon(ico_path))
    win.showMaximized()
    win.apply_glass()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
