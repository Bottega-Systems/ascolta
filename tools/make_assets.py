"""Generate the application icon (.ico) and the splash image.

The icon is the Ascolta mark (ui/fresh.py, draw_mark) on a Notte enamel tile: the
tuning scope reduced to its idea. A bone ring, and inside it one aqua trace with two
notes standing on it, a root and its fifth, seven semitones (210 degrees) apart, the
way a chord looks on the real scope. The trace glows the colour of the VFD readouts.
Small sizes are drawn, not shrunk: heavier strokes, broader peaks, no glow. The
reasoning is in the lab's icon thesis. Run after changing the palette:

    python tools/make_assets.py
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Rendered on the native platform: the offscreen plugin substitutes its own font for
# anything it cannot resolve, which turns the splash caption into LED blocks.

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "ascolta" / "resources"

from ascolta.ui import mark  # noqa: E402  (the one source of the mark's geometry)


def draw_icon(size: int) -> QImage:
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    small = size <= 24      # drawn for the taskbar and title bar, not shrunk
    large = size >= 48

    # The tile: Notte's enamel, lit from the top like the chassis.
    rect = QRectF(0, 0, size, size)
    radius = size * 0.23
    body = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    body.setColorAt(0.0, QColor(mark.ENAMEL_TOP))
    body.setColorAt(1.0, QColor(mark.ENAMEL_BOTTOM))
    painter.setPen(Qt.NoPen)
    painter.setBrush(body)
    painter.drawRoundedRect(rect, radius, radius)

    c = rect.center()
    r = size * (0.40 if small else 0.36)
    # At 16 px the trace sits further in, so a clean gap separates it from the ring.
    mark.paint_mark(painter, c, r, small=small, large=large,
                    base=0.30 if size <= 16 else 0.40)

    # Enamel sheen, and the brass hairline of the transport rings at the edge.
    sheen = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + size * 0.55))
    sheen.setColorAt(0.0, QColor(255, 255, 255, 26 if large else 16))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(sheen)
    painter.drawRoundedRect(rect, radius, radius)
    painter.setBrush(Qt.NoBrush)
    if large:
        painter.setPen(QPen(mark.BRASS, max(1.0, size * 0.008)))
        edge = size * 0.012
        painter.drawRoundedRect(rect.adjusted(edge, edge, -edge, -edge), radius - edge,
                                radius - edge)
    painter.setPen(QColor(0, 0, 0, 150))
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    painter.end()
    return image


def png_bytes(image: QImage) -> bytes:
    # The QByteArray must outlive the QBuffer that writes into it.
    storage = QByteArray()
    buffer = QBuffer(storage)
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(storage)


def write_ico(path: Path, sizes=(16, 24, 32, 48, 64, 128, 256)) -> None:
    """Pack PNG-compressed images into a Windows .ico (Vista+ format)."""
    payloads = [(size, png_bytes(draw_icon(size))) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(payloads))
    offset = 6 + 16 * len(payloads)

    entries = bytearray()
    body = bytearray()
    for size, data in payloads:
        entries += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0,
            0,
            1,
            32,
            len(data),
            offset,
        )
        body += data
        offset += len(data)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(entries) + bytes(body))
    print(f"wrote {path} ({path.stat().st_size / 1024:.1f} KB, {len(payloads)} sizes)")


def write_splash(path: Path) -> None:
    """The exe's bootloader splash is the start-up screen's frame zero: the tube, cold.
    The app's own splash window takes over at the same spot and warms it up."""
    from ascolta.ui.splash import render_frame

    image = render_frame(0.0, "")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path))
    print(f"wrote {path}")


def main() -> int:
    app = QApplication([])
    from ascolta.ui.theme import load_fonts, ui_font as _ui_font

    load_fonts()
    app.setFont(_ui_font(12))
    write_ico(RESOURCES / "ascolta.ico")
    write_splash(RESOURCES / "splash.png")
    draw_icon(256).save(str(RESOURCES / "ascolta.png"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
