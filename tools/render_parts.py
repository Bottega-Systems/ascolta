"""Render the new parts for review: Tubo's poses, the encoder in each look, and the
14- vs 16-segment glyph sets. Usage: python tools/render_parts.py out.png"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from ascolta.ui import theme
from ascolta.ui.widgets import tubo, vfd
from ascolta.ui.widgets.encoder import Encoder


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "parts.png")
    app = QApplication(sys.argv)
    image = QImage(1400, 900, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("#121110"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)

    # Tubo: four poses on dark, one on light.
    poses = []
    for blink, talk, point, wave in ((0, 0, None, 0), (0, 0.8, -20, 0), (1, 0, None, 1), (0, 0.4, 200, 0)):
        pose = tubo.Pose()
        pose.t, pose.blink, pose.talk, pose.point, pose.wave = 0.4, blink, talk, point, wave
        poses.append(pose)
    for i, pose in enumerate(poses):
        tubo.paint(painter, QRectF(20 + i * 190, 20, 170, 240), pose)
    painter.fillRect(QRectF(780, 10, 220, 260), QColor("#ece6da"))
    tubo.paint(painter, QRectF(800, 20, 170, 240), poses[1])

    # Encoders, one per look.
    x = 20
    for look in theme.LOOKS:
        pal = theme.palette_for(look=look)
        bg = QRectF(x, 290, 420, 200)
        painter.fillRect(bg, pal.panel)
        for j, (caption, lo, hi, val, fmt, unit) in enumerate((
            ("Reach back", 5, 120, 30, lambda v: f"{v:.0f}", "sec"),
            ("A4 tuning", 410, 470, 440, lambda v: f"{v:.1f}", "Hz"),
            ("Glow", 0, 200, 150, lambda v: f"{v:.0f}", "%"),
        )):
            enc = Encoder(caption, lo, hi, val, formatter=fmt[0] if isinstance(fmt, tuple) else fmt, unit=unit, palette=pal)
            enc.resize(enc.sizeHint())
            if j == 1:
                enc._flash = 0.9
            pix = enc.grab()
            painter.drawPixmap(int(x + 14 + j * 132), 310, pix)
        x += 450

    # Glyphs, 14 vs 16.
    text = "ASCOLTA 0123456789 F#m Bbm7 C#m7/G# 00:04:17.3"
    y = 520
    for segments in (14, 16):
        colours = theme.ACCENTS["vfd"]
        w, h = vfd.cell_metrics(44)
        vfd.draw_text(painter, QPointF(20, y), text, w, h, QColor(colours.lit),
                      QColor(colours.ghost), segments=segments)
        y += 70
    painter.setPen(QColor("#9a948a"))
    painter.drawText(20, y + 20, "top: 14-segment    bottom: 16-segment")
    painter.end()
    image.save(str(out))
    print("saved", out)


if __name__ == "__main__":
    main()
