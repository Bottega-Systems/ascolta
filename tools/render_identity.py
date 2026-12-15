"""Render the Ascolta identity pieces to PNG: the mark as an app icon on both enamels,
and the wordmark. For the fresh-take pitch; nothing here is used by the app.

Usage: python tools/render_identity.py OUT_DIR
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    from ascolta.ui import theme
    from ascolta.ui.fresh import draw_mark

    sheet = QPixmap(900, 300)
    sheet.fill(QColor("#0d0c0b"))
    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.Antialiasing, True)
    for index, look in enumerate(("notte", "giorno")):
        os.environ["ASCOLTA_LOOK"] = look
        theme._ui_family = None
        palette = theme.palette_for()
        x = 30 + index * 440
        tile = QRectF(x, 30, 240, 240)
        painter.setPen(Qt.NoPen)
        painter.setBrush(palette.panel)
        painter.drawRoundedRect(tile, 52, 52)
        draw_mark(painter, tile.adjusted(40, 40, -40, -40), palette)
        for size, dx in ((64, 270), (32, 350), (16, 395)):
            small = QRectF(x + dx, 30 + 240 - size, size, size)
            painter.setBrush(palette.panel)
            painter.drawRoundedRect(small, size * 0.22, size * 0.22)
            draw_mark(painter, small.adjusted(size * 0.14, size * 0.14, -size * 0.14, -size * 0.14), palette)
    painter.end()
    sheet.save(str(out / "identity_icons.png"))
    print("wrote", out / "identity_icons.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
