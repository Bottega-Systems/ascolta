"""Procedural 14-segment glyphs: segment readouts drawn from geometry, not a font.

Why this exists. The LED look depended on a commercial font that is not in the
repository, so every source build showed plain text, and the font can't draw a
lowercase letter -- which made an F-sharp *minor* key read "F#M", which every musician
reads as F-sharp *major*. Drawing the segments from their own geometry fixes both:
source builds and release builds look identical, there is no licence question, and
the glyph table can hold the two lowercase letters music needs:

    m  -- minor ("F#m", "C#m7"), so it can never be confused with M (major)
    b  -- flat ("Bb", "m7b5")

Every other letter is shown in capitals, as a real 14-segment module would.

Segment names (standard 14-segment layout):

     ---A---
    |\  |  /|
    F H I J B
    |  \|/  |
     -G1 G2-
    |  /|\  |
    E K L M C
    |/  |  \|
     ---D---

16-segment mode (for display nerds, and the Officina look's natural partner) splits the
top and bottom bars in two, A1 A2 and D1 D2, the way a real 16-segment module does.
Glyphs are the 14-segment ones with the split bars, plus a few that use the halves.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPainterPathStroker, QPolygonF, QTransform

ALL = ("A", "B", "C", "D", "E", "F", "G1", "G2", "H", "I", "J", "K", "L", "M")
ALL16 = ("A1", "A2", "B", "C", "D1", "D2", "E", "F", "G1", "G2", "H", "I", "J", "K", "L", "M")


class Options:
    """Display-wide readout options, set from settings (theme.configure_readouts)."""

    segments = 14       # 14 or 16
    glow = 1.0          # bloom strength, 0 = none
    ghosts = True       # the dark unlit segments behind the lit ones


options = Options()


def set_options(segments: int | None = None, glow: float | None = None,
                ghosts: bool | None = None) -> None:
    if segments is not None:
        options.segments = 16 if int(segments) == 16 else 14
    if glow is not None:
        options.glow = max(0.0, min(2.0, float(glow)))
    if ghosts is not None:
        options.ghosts = bool(ghosts)

GLYPHS: dict[str, tuple[str, ...]] = {
    " ": (),
    "0": ("A", "B", "C", "D", "E", "F"),
    "1": ("B", "C", "J"),
    "2": ("A", "B", "G1", "G2", "E", "D"),
    "3": ("A", "B", "G2", "C", "D"),
    "4": ("F", "G1", "G2", "B", "C"),
    "5": ("A", "F", "G1", "G2", "C", "D"),
    "6": ("A", "F", "E", "D", "C", "G1", "G2"),
    "7": ("A", "B", "C"),
    "8": ("A", "B", "C", "D", "E", "F", "G1", "G2"),
    "9": ("A", "B", "C", "D", "F", "G1", "G2"),
    "A": ("A", "B", "C", "E", "F", "G1", "G2"),
    "B": ("A", "D", "E", "F", "G1", "J", "M"),   # pointed bowls: the textbook I/L form reads as D, and 8-minus-a-bar as 0, at readout sizes
    "C": ("A", "D", "E", "F"),
    "D": ("A", "B", "C", "D", "I", "L"),
    "E": ("A", "D", "E", "F", "G1", "G2"),
    "F": ("A", "E", "F", "G1"),
    "G": ("A", "C", "D", "E", "F", "G2"),
    "H": ("B", "C", "E", "F", "G1", "G2"),
    "I": ("A", "D", "I", "L"),
    "J": ("B", "C", "D", "E"),
    "K": ("E", "F", "G1", "J", "M"),
    "L": ("D", "E", "F"),
    "M": ("B", "C", "E", "F", "H", "J"),
    "N": ("B", "C", "E", "F", "H", "M"),
    "O": ("A", "B", "C", "D", "E", "F"),
    "P": ("A", "B", "E", "F", "G1", "G2"),
    "Q": ("A", "B", "C", "D", "E", "F", "M"),
    "R": ("A", "B", "E", "F", "G1", "G2", "M"),
    "S": ("A", "F", "G1", "G2", "C", "D"),
    "T": ("A", "I", "L"),
    "U": ("B", "C", "D", "E", "F"),
    "V": ("E", "F", "K", "J"),
    "W": ("B", "C", "E", "F", "K", "M"),
    "X": ("H", "J", "K", "M"),
    "Y": ("H", "J", "L"),
    "Z": ("A", "D", "J", "K"),
    "m": ("E", "G1", "G2", "L", "C"),
    "b": ("F", "E", "D", "L", "G1"),
    "#": ("I", "L", "G1", "G2", "B", "C"),
    "-": ("G1", "G2"),
    "+": ("G1", "G2", "I", "L"),
    "/": ("J", "K"),
    "_": ("D",),
    "*": ("G1", "G2", "H", "I", "J", "K", "L", "M"),
    "=": ("G1", "G2", "D"),
    "<": ("J", "M"),
    ">": ("H", "K"),
    "(": ("J", "M"),
    ")": ("H", "K"),
    "'": ("I",),
    "%": ("F", "C", "J", "K", "G1", "G2"),
    "?": ("A", "B", "G2", "L"),
    "!": ("I", "L"),
}

#: Glyphs that look better in 16 segments than the 14-segment form with its bars split.
GLYPHS16_OVERRIDES: dict[str, tuple[str, ...]] = {
    "1": ("A1", "I", "L", "D1", "D2"),                      # serifed, like a real module
    "7": ("A1", "A2", "J", "K"),
    "I": ("A1", "A2", "I", "L", "D1", "D2"),
    "J": ("A2", "B", "C", "D1", "D2", "E"),
    "T": ("A1", "A2", "I", "L"),
    "b": ("F", "E", "D1", "L", "G1"),                       # a tighter bowl for the flat
    "m": ("E", "G1", "G2", "L", "C"),
    "(": ("A2", "I", "L", "D2"),
    ")": ("A1", "I", "L", "D1"),
    "_": ("D1", "D2"),
}


def _split(segments: tuple[str, ...]) -> tuple[str, ...]:
    out: list[str] = []
    for name in segments:
        if name == "A":
            out += ["A1", "A2"]
        elif name == "D":
            out += ["D1", "D2"]
        else:
            out.append(name)
    return tuple(out)


GLYPHS16: dict[str, tuple[str, ...]] = {ch: _split(segs) for ch, segs in GLYPHS.items()}
GLYPHS16.update(GLYPHS16_OVERRIDES)


def glyph(ch: str, segments: int | None = None) -> tuple[str, ...]:
    table = GLYPHS16 if (segments or options.segments) == 16 else GLYPHS
    return table.get(ch, table.get(ch.upper(), ()))

#: How much of each cell the glyph fills; the rest is the gap between characters.
GLYPH_FILL = 0.80

#: The 7-segment shapes of 1 and 7, for LCD styles (see draw_text's plain_digits).
PLAIN_DIGITS = {"1": ("B", "C"), "7": ("A", "B", "C")}

#: Characters that sit between cells instead of taking one.
NARROW = {":": 0.42, ".": 0.36, "#": 0.62, "b": 0.56}

#: Lowercase letters that keep their case, because the case carries meaning in music.
KEEP_LOWER = {"m", "b"}


def normalise(text: str) -> str:
    """Upper-case everything except the letters whose case means something."""
    return "".join(ch if ch in KEEP_LOWER else ch.upper() for ch in str(text))


def advance(ch: str, cell_width: float) -> float:
    return cell_width * NARROW.get(ch, 1.0)


def text_width(text: str, cell_width: float) -> float:
    return sum(advance(ch, cell_width) for ch in text)


@lru_cache(maxsize=512)
def _segment_paths(width: float, height: float, slant: float,
                   weight: float = 1.0, gap: float = 0.30) -> dict[str, QPainterPath]:
    """One QPainterPath per segment for a cell of the given size."""
    t = width * 0.15 * weight          # stroke thickness
    g = t * gap                        # gap between neighbouring segments
    x0, x1, xc = t / 2, width - t / 2, width / 2
    y0, y1, ym = t / 2, height - t / 2, height / 2

    def horizontal(xa: float, xb: float, y: float) -> QPainterPath:
        h = t / 2
        poly = QPolygonF([
            QPointF(xa + g, y), QPointF(xa + g + h, y - h), QPointF(xb - g - h, y - h),
            QPointF(xb - g, y), QPointF(xb - g - h, y + h), QPointF(xa + g + h, y + h),
        ])
        path = QPainterPath()
        path.addPolygon(poly)
        path.closeSubpath()
        return path

    def vertical(x: float, ya: float, yb: float) -> QPainterPath:
        h = t / 2
        poly = QPolygonF([
            QPointF(x, ya + g), QPointF(x + h, ya + g + h), QPointF(x + h, yb - g - h),
            QPointF(x, yb - g), QPointF(x - h, yb - g - h), QPointF(x - h, ya + g + h),
        ])
        path = QPainterPath()
        path.addPolygon(poly)
        path.closeSubpath()
        return path

    def diagonal(ax: float, ay: float, bx: float, by: float) -> QPainterPath:
        # Pull both ends in from the corners so the diagonal clears its neighbours.
        dx, dy = bx - ax, by - ay
        inset_x, inset_y = t * 1.05, t * 1.05
        sx = 1 if dx > 0 else -1
        sy = 1 if dy > 0 else -1
        line = QPainterPath(QPointF(ax + sx * inset_x, ay + sy * inset_y))
        line.lineTo(QPointF(bx - sx * inset_x * 0.55, by - sy * inset_y * 0.55))
        stroker = _stroker(t * 0.78)
        return stroker.createStroke(line)

    paths = {
        "A": horizontal(x0, x1, y0),
        "D": horizontal(x0, x1, y1),
        "A1": horizontal(x0, xc, y0),
        "A2": horizontal(xc, x1, y0),
        "D1": horizontal(x0, xc, y1),
        "D2": horizontal(xc, x1, y1),
        "G1": horizontal(x0, xc, ym),
        "G2": horizontal(xc, x1, ym),
        "F": vertical(x0, y0, ym),
        "E": vertical(x0, ym, y1),
        "B": vertical(x1, y0, ym),
        "C": vertical(x1, ym, y1),
        "I": vertical(xc, y0, ym),
        "L": vertical(xc, ym, y1),
        "H": diagonal(x0, y0, xc, ym),
        "J": diagonal(x1, y0, xc, ym),
        "K": diagonal(x0, y1, xc, ym),
        "M": diagonal(x1, y1, xc, ym),
    }
    if slant:
        # Lean the cell forward about its own centre, like a real display module.
        shear = QTransform().translate(width / 2, height / 2).shear(-slant, 0)
        shear = shear.translate(-width / 2, -height / 2)
        paths = {name: shear.map(path) for name, path in paths.items()}
    return paths


def _stroker(width: float) -> QPainterPathStroker:
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setCapStyle(Qt.FlatCap)
    stroker.setJoinStyle(Qt.MiterJoin)
    return stroker


def draw_text(
    painter: QPainter,
    origin: QPointF,
    text: str,
    cell_width: float,
    cell_height: float,
    lit_brush,
    ghost_brush=None,
    slant: float = 0.10,
    segments: int | None = None,
    weight: float = 1.0,
    gap: float = 0.30,
    plain_digits: bool = False,
) -> None:
    """Draw `text` starting at `origin`. Ghost segments first, lit ones on top.
    `weight` thickens the strokes (an LCD's printed segments are heavier than a VFD's
    filaments)."""
    segments = segments or options.segments
    painter.save()
    painter.setPen(Qt.NoPen)
    glyph_width = cell_width * GLYPH_FILL
    paths = _segment_paths(round(glyph_width, 2), round(cell_height, 2), slant,
                           round(weight, 3), round(gap, 3))
    inset = (cell_width - glyph_width) / 2
    x = origin.x()
    t = glyph_width * 0.15 * weight
    for ch in text:
        width = advance(ch, cell_width)
        if ch in ("#", "b"):
            # Sharp and flat as real accidentals, raised like they are on a lead sheet.
            if lit_brush is not None:
                _draw_accidental(painter, ch, x, origin.y(), width, cell_height, t, slant, lit_brush)
            x += width
            continue
        if ch in NARROW:
            # Colon and point: round dots, leaning with the rest of the display.
            radius = t * 0.62
            lean = slant * cell_height
            centres = [(0.5, 0.30), (0.5, 0.70)] if ch == ":" else [(0.4, 0.93)]
            if lit_brush is not None:
                painter.setBrush(lit_brush)
                for fx, fy in centres:
                    cx = x + width * fx
                    cy = origin.y() + cell_height * fy
                    cx += lean * (0.5 - fy)
                    painter.drawEllipse(QPointF(cx, cy), radius, radius)
            x += width
            continue

        lit = glyph(ch, segments)
        if plain_digits and ch in PLAIN_DIGITS:
            # A calculator's 1 and 7 have no diagonal flag.
            lit = PLAIN_DIGITS[ch] if segments != 16 else _split(PLAIN_DIGITS[ch])
        painter.translate(x + inset, origin.y())
        if ghost_brush is not None:
            painter.setBrush(ghost_brush)
            for name in (ALL16 if segments == 16 else ALL):
                painter.drawPath(paths[name])
        if lit_brush is not None and lit:
            painter.setBrush(lit_brush)
            for name in lit:
                painter.drawPath(paths[name])
        painter.translate(-(x + inset), -origin.y())
        x += width
    painter.restore()


def _draw_accidental(painter, ch, x, y, width, height, t, slant, brush) -> None:
    """A sharp or flat in the upper part of its cell, from strokes."""
    stroke = t * 0.62
    top, bottom = y + height * 0.02, y + height * 0.58
    lean = slant * height
    path = QPainterPath()

    def at(px: float, py: float) -> QPointF:
        # Lean with the display: higher points move right.
        return QPointF(px + lean * (0.5 - (py - y) / height), py)

    if ch == "#":
        left, right = x + width * 0.30, x + width * 0.66
        for px in (left, right):
            path.moveTo(at(px, top))
            path.lineTo(at(px, bottom))
        for fy in (0.36, 0.66):
            py = top + (bottom - top) * fy
            path.moveTo(at(x + width * 0.12, py + height * 0.03))
            path.lineTo(at(x + width * 0.86, py - height * 0.03))
    else:
        stem = x + width * 0.30
        path.moveTo(at(stem, top - height * 0.02))
        path.lineTo(at(stem, bottom))
        path.moveTo(at(stem, bottom))
        path.cubicTo(
            at(x + width * 0.95, bottom - height * 0.06),
            at(x + width * 0.90, bottom - height * 0.30),
            at(stem, bottom - height * 0.20),
        )
    painter.setBrush(brush)
    painter.drawPath(_stroker(stroke).createStroke(path))


def cell_metrics(pixel_size: int) -> tuple[float, float]:
    """(width, height) of one cell for a display nominally `pixel_size` px tall."""
    height = pixel_size * 0.86
    return height * 0.64, height


def preview_rect(text: str, pixel_size: int) -> QRectF:
    width, height = cell_metrics(pixel_size)
    return QRectF(0, 0, text_width(text, width), height)
