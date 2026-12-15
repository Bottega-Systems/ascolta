"""The Ascolta mark: one ring, and one trace with a note and its fifth standing on it.

The tuning scope reduced to its idea. A bone ring (the scope's bezel, a tube seen
end-on); inside it one aqua trace with two notes on it, a root and its fifth, 210
degrees apart. That is what a single plucked string looks like on a scope that folds
the octaves away: its third harmonic sounds a fifth above it. The trace glows the
colour of the VFD readouts.

One source for the app icon (tools/make_assets.py) and the start-up animation
(splash.py). Everything the animation needs is a parameter of paint_mark, so the
icon is simply the animation's final, resting frame.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient

#: Notte's enamel, the bone of the printed legends, the VFD aqua, the brass of the
#: transport rings, and the orange of a filament before the phosphor lights.
ENAMEL_TOP, ENAMEL_BOTTOM = "#2b2724", "#131110"
BONE = "#ece4d6"
AQUA = "#5ff2d2"
BRASS = QColor(201, 168, 104, 150)
FILAMENT = "#ff9a4a"
#: The two notes: (angle in degrees, height, width). A root and its fifth, 210
#: degrees apart; neither on the vertical, so it never reads as a power button.
NOTES = ((-50.0, 0.30, 0.012), (160.0, 0.16, 0.016))
#: Turned this far, the mark's fifth lands exactly on its root: the same two notes
#: read the other way round, a fourth. (-50 + 150 = 100; 160 + 150 = 310 = -50.)
INVERSION = 150.0


def trace_path(centre: QPointF, radius: float, broaden: float = 1.0, base: float = 0.40,
               swell: float = 1.0, turn: float = 0.0) -> QPainterPath:
    """The trace. `swell` scales the notes' heights (a breath); `turn` rotates it."""
    def peak(angle: float, centre_deg: float, width: float) -> float:
        d = (angle - math.radians(centre_deg + turn) + math.pi) % (2 * math.pi) - math.pi
        return math.exp(-(d * d) / (width * broaden))

    path = QPainterPath()
    steps = 240
    for i in range(steps + 1):
        a = 2 * math.pi * i / steps
        rr = radius * (base + swell * sum(h * peak(a, deg, w) for deg, h, w in NOTES))
        point = QPointF(centre.x() + rr * math.cos(a), centre.y() + rr * math.sin(a))
        if i == 0:
            path.moveTo(point)
        else:
            path.lineTo(point)
    path.closeSubpath()
    return path


def note_tip(centre: QPointF, radius: float, index: int, base: float = 0.40,
             swell: float = 1.0, turn: float = 0.0) -> QPointF:
    """Where note `index` (0 = root, 1 = fifth) peaks, for a trace turned by `turn`."""
    deg, height, _width = NOTES[index]
    a = math.radians(deg + turn)
    rr = radius * (base + swell * height)
    return QPointF(centre.x() + rr * math.cos(a), centre.y() + rr * math.sin(a))


def _alpha(colour: str | QColor, amount: float) -> QColor:
    c = QColor(colour)
    c.setAlpha(max(0, min(255, int(round(c.alpha() * amount)))))
    return c


def paint_mark(painter: QPainter, c: QPointF, r: float, *, small: bool = False,
               large: bool = True, base: float = 0.40, ring: float = 1.0,
               lit: float = 1.0, glow: float = 1.0, filament: float = 0.0,
               swell: float = 1.0, ghost: float = 0.0, ghost_turn: float = 0.0,
               flash: float = 0.0, unlit: float = 0.0) -> None:
    """The mark at centre `c`, radius `r`. With the defaults it is the icon's mark;
    the other parameters are the start-up animation's dials (see splash.py)."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)

    # The tube's glass well inside the ring, with the faintest aqua warmth at its heart.
    if not small:
        well = QRadialGradient(c, r * 0.8)
        well.setColorAt(0.0, _alpha(QColor(95, 242, 210, 34), lit))
        well.setColorAt(0.7, QColor(0, 0, 0, 40))
        well.setColorAt(1.0, QColor(0, 0, 0, 90))
        painter.setBrush(well)
        painter.drawEllipse(c, r * 0.8, r * 0.8)

    # The ring: the scope's bezel, the "o" of listening, a tube seen end-on.
    if ring > 0:
        pen = QPen(_alpha(BONE, ring), max(1.2, r * (0.19 if small else 0.13)))
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(c, r * 0.80, r * 0.80)

    path = trace_path(c, r, 2.4 if small else 1.0, base, swell)
    width = max(1.3, r * (0.18 if small else 0.11))
    painter.setBrush(Qt.NoBrush)

    def stroke(colour: QColor, w: float, target: QPainterPath = path) -> None:
        pen = QPen(colour, w)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(target)

    # The phosphor before it lights: a dark line, just visible on the glass.
    if unlit > 0:
        stroke(_alpha(QColor(95, 242, 210, 40), unlit), width)
    # The filament warming up: thin and orange, before the phosphor catches.
    if filament > 0:
        stroke(_alpha(FILAMENT, 0.85 * filament), max(1.0, width * 0.35))

    # The ghost: the same two notes turning toward their inversion, fainter than the
    # bright line, with the brass arc of how far they've turned on the ring.
    if ghost > 0:
        ghost_path = trace_path(c, r, 1.0, base, 1.0, ghost_turn)
        stroke(_alpha(AQUA, 0.34 * ghost), width * 0.55, ghost_path)
        if ghost_turn > 0.5:
            arc_pen = QPen(_alpha(QColor(201, 168, 104, 220), ghost), max(1.0, r * 0.035))
            arc_pen.setCapStyle(Qt.RoundCap)
            painter.setPen(arc_pen)
            span = QRectF(c.x() - r * 0.93, c.y() - r * 0.93, r * 1.86, r * 1.86)
            # Qt's arcs run counter-clockwise from 3 o'clock; the notes clockwise.
            painter.drawArc(span, int(-NOTES[0][0] * 16), int(-ghost_turn * 16))

    # The trace, with the soft bloom of a VFD phosphor behind it.
    if lit > 0:
        if not small:
            for spread, alpha in ((3.2, 26), (2.0, 46), (1.45, 70)):
                stroke(_alpha(QColor(95, 242, 210, alpha), glow * lit), width * spread)
        stroke(_alpha(AQUA, lit), width)
        if large:
            # The filament-bright core of the line.
            stroke(_alpha(QColor(222, 255, 246, 200), lit), width * 0.35)

    # The moment the ghost's fifth lands on the root: a small bloom where they meet.
    if flash > 0:
        tip = note_tip(c, r, 0, base, swell)
        bloom = QRadialGradient(tip, r * 0.32)
        bloom.setColorAt(0.0, _alpha(QColor(230, 255, 248, 230), flash))
        bloom.setColorAt(0.35, _alpha(QColor(95, 242, 210, 120), flash))
        bloom.setColorAt(1.0, QColor(95, 242, 210, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(bloom)
        painter.drawEllipse(tip, r * 0.32, r * 0.32)
    painter.restore()
