"""LCD readouts: segment LCDs and character (dot-matrix) LCDs.

The VFD readouts glow; an LCD doesn't. It is ink on a panel: dark glyphs casting a
faint shadow on a reflective backing (a calculator, a meter module, a windowsill
weather station), or a backlit panel with dark or white characters (the green and
the blue character modules every hobbyist has wired up).

A style is data, not code: the panel's colours, the ink, how visible the unlit
segments or dots are, the shadow, and whether the glyphs are segments or a dot
matrix. The drawing is shared. That is what keeps a pack of them cheap: adding a
style adds a few colours, never another renderer.

The dot-matrix characters are drawn on a 5 x 8 grid (the eighth row carries the
descenders of g, j, p, q and y), from the table below. Sharps, flats, colons and
points stay narrow and raised, exactly as on the segment readouts, so every display
keeps its size whichever style is chosen.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QRadialGradient

from . import vfd


@dataclass(frozen=True)
class DisplayStyle:
    key: str
    title: str
    #: "segments" (the 14/16-segment glyphs, printed in ink) or "matrix" (5 x 8 dots).
    glyphs: str
    #: Panel colours, top and bottom of the glass.
    panel_top: str
    panel_bottom: str
    #: The glyph ink, and how strongly the unlit segments or dots show through.
    ink: str
    ghost: float
    #: The shadow a reflective LCD's glyphs cast on the backing behind the liquid
    #: crystal. 0 for backlit panels, where the light comes from behind.
    shadow: float
    backlit: bool = False
    #: Segment stroke weight relative to the VFD's, the gap between segments (as a
    #: fraction of the stroke), and the lean.
    weight: float = 1.0
    gap: float = 0.14
    slant: float = 0.10
    #: Lit glyphs glow a little (white on blue does; black ink never can).
    glow: float = 0.0
    #: The frame around the glass: a black plastic bezel, or a light glass edge.
    bezel: str = "#1c1d1b"
    #: "core" ships in plain sight (Giorno's own display); "lcd" is the LCD pack:
    #: bundled, but only offered once Settings' "More displays" is on.
    pack: str = "lcd"


STYLES: dict[str, DisplayStyle] = {
    style.key: style
    for style in (
        DisplayStyle(
            "calculator", "Calculator", "segments",
            panel_top="#9ea791", panel_bottom="#b6bda7", ink="#1a1d18",
            ghost=0.06, shadow=0.22, slant=0.10,
        ),
        DisplayStyle(
            "meter", "Meter glass", "segments",
            panel_top="#cdd3d3", panel_bottom="#e4e8e7", ink="#0b0c0d",
            ghost=0.035, shadow=0.15, weight=1.5, gap=0.10, slant=0.06, bezel="#8e9596",
        ),
        DisplayStyle(
            "amber_matrix", "Amber matrix", "matrix",
            panel_top="#b8932a", panel_bottom="#d6b247", ink="#2a220e",
            ghost=0.075, shadow=0.20, pack="core",
        ),
        DisplayStyle(
            "green_matrix", "Green matrix", "matrix",
            panel_top="#a9c427", panel_bottom="#c9e23e", ink="#1b2707",
            ghost=0.09, shadow=0.10, backlit=True,
        ),
        DisplayStyle(
            "blue_matrix", "Blue matrix", "matrix",
            panel_top="#1c45c6", panel_bottom="#2f64ea", ink="#f1f5ff",
            ghost=0.11, shadow=0.0, backlit=True, glow=0.45,
        ),
    )
}


#: "Whatever the app's display is": the default for a widget's style argument.
ACTIVE = object()


class Options:
    """Which LCD style the readouts use (None means the VFD), and whether the circuit
    board around each module shows. Set from settings by theme.configure_display."""

    style: DisplayStyle | None = None
    board: bool = False


options = Options()


def set_style(key: str | None, board: bool | None = None) -> None:
    options.style = STYLES.get(key or "")
    if board is not None:
        options.board = bool(board)


def active() -> DisplayStyle | None:
    return options.style


# ----------------------------------------------------------------- the dot matrix

#: 5 x 7 characters (8 rows for those with descenders). "#" is a lit dot.
_FONT_ROWS: dict[str, tuple[str, ...]] = {
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": ("#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": ("..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."),
    "A": (".###.", "#...#", "#...#", "#...#", "#####", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("###..", "#..#.", "#...#", "#...#", "#...#", "#..#.", "###.."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": (".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", "#...#", ".#.#.", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "a": (".....", ".....", ".###.", "....#", ".####", "#...#", ".####"),
    "b": ("#....", "#....", "#.##.", "##..#", "#...#", "#...#", "####."),
    "c": (".....", ".....", ".###.", "#....", "#....", "#...#", ".###."),
    "d": ("....#", "....#", ".##.#", "#..##", "#...#", "#...#", ".####"),
    "e": (".....", ".....", ".###.", "#...#", "#####", "#....", ".###."),
    "f": ("..##.", ".#..#", ".#...", "###..", ".#...", ".#...", ".#..."),
    "g": (".....", ".....", ".####", "#...#", "#...#", ".####", "....#", ".###."),
    "h": ("#....", "#....", "#.##.", "##..#", "#...#", "#...#", "#...#"),
    "i": ("..#..", ".....", ".##..", "..#..", "..#..", "..#..", ".###."),
    "j": ("...#.", ".....", "..##.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "k": ("#....", "#....", "#..#.", "#.#..", "##...", "#.#..", "#..#."),
    "l": (".##..", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "m": (".....", ".....", "##.#.", "#.#.#", "#.#.#", "#...#", "#...#"),
    "n": (".....", ".....", "#.##.", "##..#", "#...#", "#...#", "#...#"),
    "o": (".....", ".....", ".###.", "#...#", "#...#", "#...#", ".###."),
    "p": (".....", ".....", "####.", "#...#", "#...#", "####.", "#....", "#...."),
    "q": (".....", ".....", ".####", "#...#", "#...#", ".####", "....#", "....#"),
    "r": (".....", ".....", "#.##.", "##..#", "#....", "#....", "#...."),
    "s": (".....", ".....", ".###.", "#....", ".###.", "....#", "####."),
    "t": (".#...", ".#...", "###..", ".#...", ".#...", ".#..#", "..##."),
    "u": (".....", ".....", "#...#", "#...#", "#...#", "#..##", ".##.#"),
    "v": (".....", ".....", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "w": (".....", ".....", "#...#", "#...#", "#.#.#", "#.#.#", ".#.#."),
    "x": (".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#"),
    "y": (".....", ".....", "#...#", "#...#", "#...#", ".####", "....#", ".###."),
    "z": (".....", ".....", "#####", "...#.", "..#..", ".#...", "#####"),
    "-": (".....", ".....", ".....", "#####", ".....", ".....", "....."),
    ",": (".....", ".....", ".....", ".....", ".##..", "..#..", ".#..."),
    "+": (".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."),
    "/": (".....", "....#", "...#.", "..#..", ".#...", "#....", "....."),
    "(": ("...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."),
    ")": (".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."),
    "%": ("##...", "##..#", "...#.", "..#..", ".#...", "#..##", "...##"),
    "?": (".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."),
    "!": ("..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."),
    "'": ("..#..", "..#..", ".#...", ".....", ".....", ".....", "....."),
    "<": ("...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."),
    ">": (".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."),
    "=": (".....", ".....", "#####", ".....", "#####", ".....", "....."),
    "_": (".....", ".....", ".....", ".....", ".....", ".....", "#####"),
}

#: The narrow, raised characters: 3 dots wide (sharp, flat) or 1 (colon, point).
_NARROW_ROWS: dict[str, tuple[str, ...]] = {
    "#": ("#.#", "###", "#.#", "###", "#.#"),
    "flat": ("#..", "#..", "##.", "#.#", "##."),
    ":": (".", ".", "#", ".", ".", "#", ".", "."),
    ".": (".", ".", ".", ".", ".", ".", "#", "."),
}


def _dots(rows: tuple[str, ...]) -> tuple[tuple[int, int], ...]:
    return tuple((x, y) for y, row in enumerate(rows) for x, bit in enumerate(row) if bit == "#")


FONT = {ch: _dots(rows) for ch, rows in _FONT_ROWS.items()}
NARROW = {ch: _dots(rows) for ch, rows in _NARROW_ROWS.items()}
_ALL_DOTS = tuple((x, y) for y in range(8) for x in range(5))


def is_flat(text: str, index: int) -> bool:
    """A 'b' after a note letter ("Bb") or before a number ("m7b5") is a flat;
    anywhere else it's the letter."""
    if text[index] != "b":
        return False
    after_note = index > 0 and text[index - 1] in "ABCDEFG"
    before_number = index + 1 < len(text) and text[index + 1].isdigit()
    return after_note or before_number


def matrix_text(text: str) -> str:
    """Character LCDs have lowercase, so chord names keep theirs ("dim", "sus4")."""
    return str(text)


def draw_matrix_text(
    painter: QPainter,
    origin: QPointF,
    text: str,
    cell_width: float,
    cell_height: float,
    lit: QColor | None,
    ghost: QColor | None,
    shadow: QColor | None = None,
) -> None:
    """Draw `text` as 5 x 8 dot characters on the same cell grid the segments use."""
    pitch = min(cell_width / 6.0, cell_height / 8.4)
    dot = pitch * 0.84
    top = origin.y() + (cell_height - pitch * 8) / 2
    x = origin.x()
    painter.save()
    painter.setPen(Qt.NoPen)
    for index, ch in enumerate(text):
        flat = is_flat(text, index)
        key = "flat" if flat else ch
        width = vfd.advance("b" if flat else ch, cell_width) if (flat or ch in "#:.") \
            else cell_width
        if key in NARROW:
            dots = NARROW[key]
            columns = max(dx for dx, _ in dots) + 1
            left = x + (width - columns * pitch) / 2
            if lit is not None:
                _paint_dots(painter, dots, left, top, pitch, dot, lit, shadow)
            x += width
            continue
        left = x + (cell_width - pitch * 5) / 2
        if ghost is not None:
            _paint_dots(painter, _ALL_DOTS, left, top, pitch, dot, ghost, None)
        dots = FONT.get(ch, FONT.get(ch.upper(), ()))
        if lit is not None and dots:
            _paint_dots(painter, dots, left, top, pitch, dot, lit, shadow)
        x += width
    painter.restore()


def _paint_dots(painter, dots, left, top, pitch, dot, colour, shadow) -> None:
    if shadow is not None:
        offset = pitch * 0.16
        painter.setBrush(shadow)
        for dx, dy in dots:
            painter.drawRect(QRectF(left + dx * pitch + offset, top + dy * pitch + offset, dot, dot))
    painter.setBrush(colour)
    for dx, dy in dots:
        painter.drawRect(QRectF(left + dx * pitch, top + dy * pitch, dot, dot))


def matrix_width(text: str, cell_width: float) -> float:
    total = 0.0
    for index, ch in enumerate(text):
        if is_flat(text, index):
            total += vfd.advance("b", cell_width)
        elif ch in "#:.":
            total += vfd.advance(ch, cell_width)
        else:
            total += cell_width
    return total


# ------------------------------------------------------------------- the module

def ink(style: DisplayStyle) -> tuple[QColor, QColor, QColor | None]:
    """(lit, ghost, shadow) colours for a style."""
    lit = QColor(style.ink)
    ghost = QColor(style.ink)
    ghost.setAlphaF(style.ghost)
    shadow = None
    if style.shadow > 0:
        shadow = QColor(0, 0, 0)
        shadow.setAlphaF(style.shadow)
    return lit, ghost, shadow


def frame_margins(style: DisplayStyle, board: bool, captioned: bool) -> tuple[int, int, int, int]:
    """Room around the display for the bezel (and the board, when it shows)."""
    if board:
        return (17, 27 if captioned else 20, 17, 16)
    return (10, 17 if captioned else 10, 10, 9)


def paint_module(painter: QPainter, rect: QRectF, style: DisplayStyle, caption: str,
                 board: bool, caption_font) -> None:
    """Bezel, glass and (optionally) the circuit board around a readout."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    glass = QRectF(rect)
    if board:
        _paint_board(painter, rect, caption, caption_font)
        glass = rect.adjusted(9, 17 if caption else 11, -9, -8)

    panel = paint_panel(painter, glass, style)

    if caption and not board:
        # Printed on the glass, like the legends on a meter module ("LO BAT").
        colour = QColor(style.ink)
        colour.setAlphaF(0.62)
        painter.setPen(colour)
        painter.setFont(caption_font)
        painter.drawText(QRectF(panel.left() + 6, panel.top() + 1, panel.width() - 12, 13),
                         Qt.AlignLeft | Qt.AlignVCenter, caption.upper())
    painter.restore()


def paint_panel(painter: QPainter, rect: QRectF, style: DisplayStyle,
                bezel: float = 3.0) -> QRectF:
    """The bezel and the panel inside it; returns the panel's rect. Shared by the
    readout modules, the meters, the knobs' values and the Settings previews."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    # The bezel: the plastic (or glass edge) the panel sits behind.
    painter.setBrush(QColor(style.bezel))
    painter.drawRoundedRect(rect, 3, 3)
    panel = rect.adjusted(bezel, bezel, -bezel, -bezel)

    gradient = QLinearGradient(panel.topLeft(), panel.bottomLeft())
    gradient.setColorAt(0.0, QColor(style.panel_top))
    gradient.setColorAt(1.0, QColor(style.panel_bottom))
    painter.setBrush(gradient)
    painter.drawRect(panel)

    if style.backlit:
        # The backlight is brightest in the middle and falls off toward the bezel.
        glow = QRadialGradient(panel.center(), max(panel.width(), panel.height()) * 0.62)
        centre = QColor(255, 255, 255, 46 if QColor(style.ink).lightness() < 128 else 30)
        glow.setColorAt(0.0, centre)
        glow.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(glow)
        painter.drawRect(panel)

    # The bezel's lip shades the top of the panel; the glass catches a highlight.
    lip = QLinearGradient(panel.topLeft(), QPointF(panel.left(), panel.top() + 7))
    lip.setColorAt(0.0, QColor(0, 0, 0, 70))
    lip.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.setBrush(lip)
    painter.drawRect(panel)
    sheen = QLinearGradient(panel.topLeft(), panel.bottomRight())
    sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
    sheen.setColorAt(0.48, QColor(255, 255, 255, 0))
    sheen.setColorAt(0.50, QColor(255, 255, 255, 14))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(sheen)
    painter.drawRect(panel)
    painter.restore()
    return panel


# ------------------------------------------------------------- any readout, any style

def prepare(text: str, style: DisplayStyle | None) -> str:
    """The text as the display shows it: character LCDs keep lowercase; segments
    upper-case everything but the letters whose case means something (m, b)."""
    if style is not None and style.glyphs == "matrix":
        return matrix_text(text)
    return vfd.normalise(text)


def readout_width(text: str, cell_width: float, style: DisplayStyle | None) -> float:
    if style is not None and style.glyphs == "matrix":
        return matrix_width(text, cell_width)
    return vfd.text_width(text, cell_width)


def ink_colour(style: DisplayStyle, alpha: float = 1.0) -> QColor:
    colour = QColor(style.ink)
    colour.setAlphaF(max(0.0, min(1.0, alpha)))
    return colour


def draw_readout(painter: QPainter, origin: QPointF, text: str, cell_width: float,
                 cell_height: float, style: DisplayStyle | None, lit: QColor | None = None,
                 ghost: QColor | None = None, segments: int | None = None,
                 dim: float = 1.0) -> None:
    """Draw prepared `text` in any display: the VFD (with the given lit and ghost
    colours) or an LCD style (with its own ink; `lit`/`ghost` only say whether each
    layer is wanted). `dim` fades the lit layer."""
    if style is None:
        vfd.draw_text(painter, origin, text, cell_width, cell_height, lit, ghost,
                      segments=segments)
        return
    ink_lit, ink_ghost, shadow = ink(style)
    ink_lit.setAlphaF(ink_lit.alphaF() * dim)
    lit_c = ink_lit if lit is not None else None
    ghost_c = ink_ghost if ghost is not None else None
    shadow_c = shadow if lit_c is not None else None
    if style.glyphs == "matrix":
        draw_matrix_text(painter, origin, text, cell_width, cell_height, lit_c, ghost_c, shadow_c)
        return
    if shadow_c is not None:
        # The glyph's shadow on the reflector behind the liquid crystal.
        offset = max(0.6, cell_height * 0.032)
        vfd.draw_text(painter, origin + QPointF(offset, offset * 1.3), text, cell_width,
                      cell_height, shadow_c, None, slant=style.slant, weight=style.weight,
                      gap=style.gap, plain_digits=True, segments=segments)
    vfd.draw_text(painter, origin, text, cell_width, cell_height, lit_c, ghost_c,
                  slant=style.slant, weight=style.weight, gap=style.gap, plain_digits=True,
                  segments=segments)


def _paint_board(painter: QPainter, rect: QRectF, caption: str, caption_font) -> None:
    """A green board with its header pads, mounting holes and silkscreen."""
    painter.setBrush(QColor("#1f7a3c"))
    painter.drawRoundedRect(rect, 4, 4)
    # A faint copper pour and a trace or two, under the solder mask.
    painter.setBrush(QColor(255, 255, 255, 10))
    painter.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 3, 3)
    gold, hole = QColor("#d9b45a"), QColor("#0f2a17")
    for cx, cy in ((rect.left() + 6.5, rect.top() + 6.5), (rect.right() - 6.5, rect.top() + 6.5),
                   (rect.left() + 6.5, rect.bottom() - 6.5), (rect.right() - 6.5, rect.bottom() - 6.5)):
        painter.setBrush(gold)
        painter.drawEllipse(QPointF(cx, cy), 4.0, 4.0)
        painter.setBrush(hole)
        painter.drawEllipse(QPointF(cx, cy), 2.1, 2.1)
    left = rect.left() + 16
    if caption:
        painter.setPen(QColor(238, 242, 236, 225))
        painter.setFont(caption_font)
        painter.drawText(QRectF(left, rect.top() + 2, rect.width() - 32, 13),
                         Qt.AlignLeft | Qt.AlignVCenter, caption.upper())
        painter.setPen(Qt.NoPen)
        left += painter.fontMetrics().horizontalAdvance(caption.upper()) + 12
    pad = 5.0
    x = left
    painter.setBrush(gold)
    while x + pad < rect.right() - 16:
        painter.drawRoundedRect(QRectF(x, rect.top() + 4, pad, pad + 1), 1, 1)
        x += pad + 3.4
