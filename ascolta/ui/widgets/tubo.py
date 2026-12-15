"""Tubo, the tour guide: a little vacuum tube, drawn from code.

Why a tube: Ascolta's readouts are vacuum-fluorescent displays, and a VFD *is* a
vacuum tube -- a heated filament, a grid and a phosphor anode in an evacuated glass
envelope. So the guide glows the same aqua as the readouts he explains. His face is
his filament (two glowing eyes, a filament smile), his hair is the glass exhaust tip
every real tube has on top, and the silver on his crown is the getter flash.

Everything is vector painting, so he scales cleanly and costs no image files. His
design is a placeholder until a human art pass; the proportions and parts are all in
`paint()` below.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

#: His natural size; paint() scales to any rect with this aspect.
WIDTH, HEIGHT = 120.0, 170.0


class Pose:
    """What he's doing this frame. The tour animates these."""

    def __init__(self) -> None:
        self.t = 0.0            # seconds, drives bob and flicker
        self.blink = 0.0        # 0 open .. 1 shut
        self.talk = 0.0         # 0 closed .. 1 open (mouth)
        self.point = None       # angle in degrees for the pointing arm, or None
        self.wave = 0.0         # 0..1 hello wave on the left arm
        self.glow = 1.0         # overall glow, 0..1 (warm-up at the start)


def paint(painter: QPainter, rect: QRectF, pose: Pose, glow: QColor | None = None) -> None:
    """Draw Tubo into `rect` (any size; he keeps his proportions, feet on the bottom)."""
    glow = QColor(glow) if glow is not None else QColor("#5ff2d2")
    scale = min(rect.width() / WIDTH, rect.height() / HEIGHT)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.translate(rect.center().x() - WIDTH * scale / 2, rect.bottom() - HEIGHT * scale)
    painter.scale(scale, scale)

    bob = math.sin(pose.t * 2.2) * 2.2
    cx = WIDTH / 2
    flicker = 0.92 + 0.08 * math.sin(pose.t * 17.0) * math.sin(pose.t * 5.3)
    level = max(0.0, min(1.0, pose.glow)) * flicker

    # -- shadow on the floor -------------------------------------------------
    shadow = QRadialGradient(QPointF(cx, HEIGHT - 4), 40)
    shadow.setColorAt(0.0, QColor(0, 0, 0, 90))
    shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(shadow)
    painter.drawEllipse(QPointF(cx, HEIGHT - 4), 40 - bob, 7)

    painter.translate(0, bob * 0.6)

    # -- pins: his feet ------------------------------------------------------
    painter.setPen(QPen(QColor("#b8b2a6"), 2.6, Qt.SolidLine, Qt.RoundCap))
    for dx in (-13, -4.5, 4.5, 13):
        painter.drawLine(QPointF(cx + dx, 150), QPointF(cx + dx * 1.15, 160))

    # -- socket base: brown bakelite -----------------------------------------
    base = QRectF(cx - 30, 124, 60, 28)
    grad = QLinearGradient(base.topLeft(), base.bottomLeft())
    grad.setColorAt(0.0, QColor("#5a3a26"))
    grad.setColorAt(0.5, QColor("#3d2619"))
    grad.setColorAt(1.0, QColor("#24160e"))
    painter.setPen(QPen(QColor("#1a0f09"), 1.2))
    painter.setBrush(grad)
    painter.drawRoundedRect(base, 7, 7)
    painter.setPen(QPen(QColor(255, 220, 190, 50), 1.0))
    painter.drawLine(QPointF(base.left() + 7, base.top() + 3), QPointF(base.right() - 7, base.top() + 3))

    # -- arms: the tube's wire leads, with little round hands ------------------
    shoulder_l = QPointF(cx - 27, 104)
    shoulder_r = QPointF(cx + 27, 104)
    wire = QPen(QColor("#c9c3b8"), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

    def arm(shoulder: QPointF, angle_deg: float, length: float = 26.0) -> None:
        a = math.radians(angle_deg)
        elbow = QPointF(shoulder.x() + math.cos(a) * length * 0.55,
                        shoulder.y() + math.sin(a) * length * 0.55 + 3)
        hand = QPointF(shoulder.x() + math.cos(a) * length, shoulder.y() + math.sin(a) * length)
        path = QPainterPath(shoulder)
        path.quadTo(elbow, hand)
        painter.setPen(wire)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(QPen(QColor("#8d877c"), 1.0))
        painter.setBrush(QColor("#e7e1d6"))
        painter.drawEllipse(hand, 4.2, 4.2)

    # Angles are screen angles: 0 right, 90 down, 180 left, 270 up. At rest both arms
    # hang out and down; the left one waves hello; whichever side the target is on
    # does the pointing.
    left_angle, left_len = 128 + 3 * math.sin(pose.t * 1.5), 26.0
    right_angle, right_len = 52 + 4 * math.sin(pose.t * 1.7), 26.0
    if pose.wave > 0:
        left_angle = 128 + pose.wave * (95 + 18 * math.sin(pose.t * 12))
    if pose.point is not None:
        angle = pose.point % 360
        if 90 < angle < 270:
            left_angle, left_len = angle, 32.0
        else:
            right_angle, right_len = angle, 32.0
    arm(shoulder_l, left_angle, left_len)
    arm(shoulder_r, right_angle, right_len)

    # -- glass envelope ------------------------------------------------------
    body = QPainterPath()
    top, bottom, half = 22.0, 128.0, 30.0
    body.moveTo(cx - half, bottom)
    body.lineTo(cx - half, top + half)
    body.arcTo(QRectF(cx - half, top, half * 2, half * 2), 180, -180)
    body.lineTo(cx + half, bottom)
    body.closeSubpath()

    # Inner glow first, so the glass sits over it.
    inner = QRadialGradient(QPointF(cx, 74), 44)
    halo = QColor(glow)
    halo.setAlpha(int(70 * level))
    inner.setColorAt(0.0, halo)
    inner.setColorAt(1.0, QColor(glow.red(), glow.green(), glow.blue(), 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(inner)
    painter.drawPath(body)

    # The anode plate behind the face: dark grey, a little translucent.
    plate = QRectF(cx - 17, 56, 34, 50)
    painter.setBrush(QColor(60, 62, 66, 150))
    painter.setPen(QPen(QColor(30, 30, 34, 170), 1.0))
    painter.drawRoundedRect(plate, 3, 3)
    # Mica spacer across the top of the plate.
    painter.setBrush(QColor(220, 215, 200, 90))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(QRectF(cx - 24, 50, 48, 5), 2, 2)

    # Getter flash: the silvered crown.
    getter = QLinearGradient(QPointF(cx - half, top), QPointF(cx + half, top + 26))
    getter.setColorAt(0.0, QColor(210, 214, 222, 95))
    getter.setColorAt(0.5, QColor(140, 144, 154, 55))
    getter.setColorAt(1.0, QColor(210, 214, 222, 20))
    crown = QPainterPath()
    crown.addEllipse(QRectF(cx - half + 4, top + 3, half * 2 - 8, 20))
    painter.setBrush(getter)
    painter.drawPath(crown.intersected(body))

    # -- the face: filament eyes and a filament smile -----------------------
    lit = QColor(glow)
    core = QColor(255, 255, 255)
    eye_y = 74.0
    eye_h = max(0.6, 6.5 * (1.0 - pose.blink))
    for ex in (cx - 9, cx + 9):
        bloom = QRadialGradient(QPointF(ex, eye_y), 11)
        b = QColor(glow)
        b.setAlpha(int(150 * level))
        bloom.setColorAt(0.0, b)
        bloom.setColorAt(1.0, QColor(glow.red(), glow.green(), glow.blue(), 0))
        painter.setBrush(bloom)
        painter.drawEllipse(QPointF(ex, eye_y), 11, 11)
        painter.setBrush(lit)
        painter.drawEllipse(QPointF(ex, eye_y), 3.6, eye_h / 2 + 0.4)
        if pose.blink < 0.5:
            painter.setBrush(core)
            painter.drawEllipse(QPointF(ex + 0.8, eye_y - 1.2), 1.1, 1.1)

    mouth = QPainterPath(QPointF(cx - 9, 88))
    open_by = 3.0 + 5.0 * pose.talk
    mouth.cubicTo(QPointF(cx - 5, 88 + open_by), QPointF(cx + 5, 88 + open_by), QPointF(cx + 9, 88))
    if pose.talk > 0.05:
        mouth.cubicTo(QPointF(cx + 5, 88 + open_by * 0.35), QPointF(cx - 5, 88 + open_by * 0.35),
                      QPointF(cx - 9, 88))
    painter.setBrush(Qt.NoBrush)
    mouth_glow = QColor(glow)
    mouth_glow.setAlpha(int(90 * level))
    painter.setPen(QPen(mouth_glow, 5.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(mouth)
    painter.setPen(QPen(lit, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(mouth)

    # Filament supports running down to the base, glowing faintly warm.
    painter.setPen(QPen(QColor(255, 170, 90, int(110 * level)), 1.0))
    for dx in (-6, 6):
        painter.drawLine(QPointF(cx + dx, 106), QPointF(cx + dx, 124))

    # -- glass over everything -------------------------------------------------
    glass = QLinearGradient(QPointF(cx - half, 0), QPointF(cx + half, 0))
    glass.setColorAt(0.0, QColor(255, 255, 255, 40))
    glass.setColorAt(0.25, QColor(255, 255, 255, 12))
    glass.setColorAt(0.8, QColor(255, 255, 255, 6))
    glass.setColorAt(1.0, QColor(255, 255, 255, 30))
    painter.setBrush(glass)
    painter.setPen(QPen(QColor(215, 235, 235, 150), 1.4))
    painter.drawPath(body)
    # Highlight streak down the left.
    painter.setPen(QPen(QColor(255, 255, 255, 120), 3.0, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(QPointF(cx - half + 7, top + 26), QPointF(cx - half + 7, bottom - 16))
    painter.setPen(QPen(QColor(255, 255, 255, 170), 2.0, Qt.SolidLine, Qt.RoundCap))
    painter.drawArc(QRectF(cx - half + 5, top + 4, half * 2 - 10, half * 2 - 10), 110 * 16, 45 * 16)

    # The exhaust tip: his tuft of hair.
    tip = QPainterPath(QPointF(cx - 5, top + 1))
    tip.cubicTo(QPointF(cx - 4, top - 6), QPointF(cx - 1, top - 12), QPointF(cx + 3, top - 13))
    tip.cubicTo(QPointF(cx + 2, top - 8), QPointF(cx + 3, top - 3), QPointF(cx + 5, top + 1))
    painter.setBrush(QColor(230, 245, 245, 110))
    painter.setPen(QPen(QColor(215, 235, 235, 170), 1.2))
    painter.drawPath(tip)

    painter.restore()
