"""
Generate a sleek letter-based MOOZATV icon (assets/moozatv.png & assets/moozatv.ico).
Uses PySide6 QPainter (no Pillow required).
"""
import os
import struct
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QBuffer, QIODevice, QRectF
from PySide6.QtGui import (
    QGuiApplication, QImage, QPainter, QLinearGradient, QColor,
    QPainterPath, QFont, QPen,
)


def render_icon(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    pad = size * 0.04
    rect = QRectF(pad, pad, size - 2 * pad, size - 2 * pad)
    radius = size * 0.23

    # Background squircle gradient (Deep Violet -> MOOZA Purple -> Magenta)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#3b0764"))
    grad.setColorAt(0.5, QColor("#7c3aed"))
    grad.setColorAt(1.0, QColor("#db2777"))

    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.fillPath(path, grad)

    # Subtle glass highlight on top half
    hi = QLinearGradient(0, 0, 0, size * 0.55)
    hi.setColorAt(0.0, QColor(255, 255, 255, 65))
    hi.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillPath(path, hi)

    # Crisp border
    p.setPen(QPen(QColor(255, 255, 255, 55), max(1.0, size * 0.02)))
    p.drawPath(path)

    # Bold "M" monogram
    font = QFont("Segoe UI Variable Display", int(size * 0.52), QFont.Weight.Black)
    p.setFont(font)
    # Subtle drop shadow
    p.setPen(QColor(0, 0, 0, 90))
    p.drawText(QRectF(0, size * 0.03, size, size * 0.88), Qt.AlignmentFlag.AlignCenter, "M")
    # Main white letter
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(0, 0, size, size * 0.88), Qt.AlignmentFlag.AlignCenter, "M")

    # Small "TV" pill badge at bottom-right (visible on >= 32px)
    if size >= 32:
        bw, bh = size * 0.34, size * 0.19
        bx, by = size * 0.59, size * 0.72
        badge = QPainterPath()
        badge.addRoundedRect(QRectF(bx, by, bw, bh), bh * 0.45, bh * 0.45)
        p.fillPath(badge, QColor(12, 10, 26, 225))
        p.setPen(QPen(QColor("#e879f9"), max(1.0, size * 0.015)))
        p.drawPath(badge)

        tv_font = QFont("Segoe UI", max(6, int(size * 0.11)), QFont.Weight.Bold)
        p.setFont(tv_font)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(bx, by, bw, bh), Qt.AlignmentFlag.AlignCenter, "TV")

    p.end()
    return img


def save_ico(images: list[QImage], out_path: Path):
    """Write a multi-resolution PNG-encoded Windows .ico file."""
    png_blobs: list[tuple[int, bytes]] = []
    for im in images:
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        im.save(buf, "PNG")
        png_blobs.append((im.width(), bytes(buf.data())))

    count = len(png_blobs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = bytearray()
    payload = bytearray()

    for w, data in png_blobs:
        dim = 0 if w >= 256 else w
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)

    out_path.write_bytes(header + entries + payload)


def main():
    app = QGuiApplication(sys.argv)
    assets = Path(__file__).resolve().parent.parent / "assets"
    assets.mkdir(parents=True, exist_ok=True)

    sizes = [16, 32, 48, 64, 128, 256]
    imgs = [render_icon(s) for s in sizes]
    imgs[-1].save(str(assets / "moozatv.png"), "PNG")
    save_ico(imgs, assets / "moozatv.ico")
    print(f"Generated {assets / 'moozatv.ico'} and {assets / 'moozatv.png'}")


if __name__ == "__main__":
    main()
