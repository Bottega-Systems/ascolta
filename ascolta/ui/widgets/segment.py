"""14-segment LED display widget.

Readouts are drawn from geometry (vfd.py); no font file is bundled. The text-path code
below is the old knockout drawing for a *negative* face (every glyph paints the whole
character cell and punches the **unlit** segments out as stippled holes). It is dead
now and left for a later change. With such a face the glyph for a space is exactly the
inter-segment frame, and so:

    all_segments = cell - glyph(" ")
    lit(c)       = glyph(c) - glyph(" ")

Both are obtained with two composition passes on a scratch pixmap, which is what gives
us genuinely dark ghost segments behind the lit ones instead of a flat font render.

Everything is cached: the ghost layer only changes on resize, and the lit layer only
when the displayed text changes.
"""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from . import lcd, vfd
from ..theme import (
    LEDColours,
    Palette,
    glass_wash,
    palette_for,
    segment_font,
    segment_font_available,
    ui_font,
)


def procedural() -> bool:
    """Draw segments from geometry (vfd.py). Always True, in every look.

    The font path below is dead code: the Owner dropped the font from the build on
    2026-12-08, so nothing loads one. It is left for a later change.
    """
    return True


class SegmentDisplay(QWidget):
    """A row of 14-segment LED cells."""

    def __init__(
        self,
        cells: int = 8,
        pixel_size: int = 40,
        text: str = "",
        align: Qt.AlignmentFlag = Qt.AlignRight,
        palette: Palette | None = None,
        colours: LEDColours | None = None,
        glow: float = 1.0,
        show_ghosts: bool = True,
        parent: QWidget | None = None,
        style: "lcd.DisplayStyle | None | object" = lcd.ACTIVE,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._colours = colours or self._palette.accent
        #: lcd.ACTIVE follows the app's display; a style (or None, the VFD) pins one.
        self._style_choice = style
        self._cells = max(1, int(cells))
        self._pixel_size = int(pixel_size)
        self._align = align
        self._glow = float(glow)
        self._show_ghosts = show_ghosts
        self._text = ""
        self._dim = 1.0

        self._font = segment_font(self._pixel_size)
        self._metrics = QFontMetricsF(self._font)
        self._ghost_cache: QPixmap | None = None
        self._block_cache: QRectF | None = None
        self._lit_cache: QPixmap | None = None
        self._glow_cache: QPixmap | None = None
        self._cache_key: tuple | None = None

        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        # Shrinks under pressure (see effective_pixel_size), never grows past its design.
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.setText(text)

    # ------------------------------------------------------------------ config

    def display_style(self) -> "lcd.DisplayStyle | None":
        return lcd.active() if self._style_choice is lcd.ACTIVE else self._style_choice

    #: How far a readout may shrink its digits when the window is short or narrow.
    SMALLEST = 0.5

    def _cell_for(self, pixel_size: int) -> QSize:
        if procedural():
            width, height = vfd.cell_metrics(pixel_size)
            return QSize(int(round(width)), int(round(height)))
        advance = self._metrics.horizontalAdvance("8")
        return QSize(int(advance), int(self._metrics.ascent()))

    def effective_pixel_size(self) -> int:
        """The designed size whenever there's room; smaller (down to SMALLEST) when
        the layout squeezes the display, so a small screen still shows everything."""
        nominal = self._pixel_size
        if not procedural():
            return nominal
        smallest = max(10, int(round(nominal * self.SMALLEST)))
        # cell_metrics: height = 0.86 px, width = 0.64 of that; 8 px of margin.
        by_height = (self.height() - 8) / 0.86
        by_width = (self.width() - 8) / (self._cells * 0.64 * 0.86)
        return int(max(smallest, min(nominal, by_height, by_width)))

    def cell_size(self) -> QSize:
        return self._cell_for(self.effective_pixel_size())

    def sizeHint(self) -> QSize:
        cell = self._cell_for(self._pixel_size)
        return QSize(cell.width() * self._cells + 8, cell.height() + 8)

    def minimumSizeHint(self) -> QSize:
        if not procedural():
            return self.sizeHint()
        cell = self._cell_for(max(10, int(round(self._pixel_size * self.SMALLEST))))
        return QSize(cell.width() * self._cells + 8, cell.height() + 8)

    def pixelSize(self) -> int:
        return self._pixel_size

    def setPixelSize(self, pixel_size: int) -> None:
        if pixel_size == self._pixel_size:
            return
        self._pixel_size = int(pixel_size)
        self._font = segment_font(self._pixel_size)
        self._metrics = QFontMetricsF(self._font)
        self._invalidate()
        self.updateGeometry()

    def setCells(self, cells: int) -> None:
        cells = max(1, int(cells))
        if cells == self._cells:
            return
        self._cells = cells
        self._invalidate()
        self.updateGeometry()

    def setColours(self, colours: LEDColours) -> None:
        self._colours = colours
        self._invalidate()
        self.update()

    def setGlow(self, strength: float) -> None:
        self._glow = max(0.0, float(strength))
        self._invalidate()
        self.update()

    def setDim(self, factor: float) -> None:
        """Fade the lit segments (used to grey out an inactive module)."""
        factor = max(0.0, min(1.0, float(factor)))
        if abs(factor - self._dim) < 0.01:
            return
        self._dim = factor
        # Only the lit layer depends on this; the ghosts are unchanged.
        self._lit_cache = None
        self._glow_cache = None
        self.update()

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:
        text = "" if text is None else str(text)
        text = lcd.prepare(text, self.display_style()) if procedural() else text.upper()
        if text == self._text:
            return
        self._text = text
        # The readout is painted; give assistive tech the words ("F♯ minor" reads
        # better than "F#m", but the raw text is at least honest).
        self.setAccessibleDescription(text.strip())
        self._lit_cache = None
        if procedural():
            self._ghost_cache = None
        self._glow_cache = None
        self.update()

    # ------------------------------------------------------------------ layout

    def _padded(self) -> str:
        text = self._text[: self._cells]
        pad = self._cells - len(text)
        if pad <= 0:
            return text
        if self._align & Qt.AlignRight:
            return " " * pad + text
        if self._align & Qt.AlignHCenter:
            left = pad // 2
            return " " * left + text + " " * (pad - left)
        return text + " " * pad

    def _content_rect(self) -> QRectF:
        cell = self.cell_size()
        width = cell.width() * self._cells
        height = cell.height()
        x = (self.width() - width) / 2.0
        y = (self.height() - height) / 2.0
        return QRectF(x, y, width, height)

    def _invalidate(self) -> None:
        self._ghost_cache = None
        self._block_cache = None
        self._lit_cache = None
        self._glow_cache = None
        self._cache_key = None

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._invalidate()
        super().resizeEvent(event)

    # ----------------------------------------------------------------- drawing

    def _new_pixmap(self) -> tuple[QPixmap, QRectF]:
        ratio = self.devicePixelRatioF()
        rect = self._content_rect()
        pixmap = QPixmap(
            max(1, int(rect.width() * ratio)), max(1, int(rect.height() * ratio))
        )
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        return pixmap, QRectF(0, 0, rect.width(), rect.height())

    def _draw_glyphs(self, painter: QPainter, target: QRectF, text: str) -> None:
        painter.setFont(self._font)
        painter.drawText(target, Qt.AlignLeft | Qt.AlignTop, text)

    def _render_raw(self, text: str, colour: QColor) -> QPixmap:
        """The glyph exactly as the font draws it (block with segments knocked out)."""
        pixmap, target = self._new_pixmap()
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setPen(colour)
        self._draw_glyphs(painter, target, text)
        painter.end()
        return pixmap

    def _render_lit(self, text: str, colour: QColor) -> QPixmap:
        """Only the *lit* segments: glyph(space) minus glyph(text).

        The font paints the display block and punches the segments out of it, so the
        difference between an all-off cell and the character is precisely the segments
        that character lights.
        """
        pixmap, target = self._new_pixmap()
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        if procedural():
            painter.end()
            return self._render_procedural(text, colour, None)

        painter.setPen(colour)
        if not segment_font_available():
            # Ordinary fallback font: the knockout would subtract to nothing, so
            # draw the text as text. Not an LED, but readable.
            self._draw_glyphs(painter, target, text)
            painter.end()
            return pixmap
        self._draw_glyphs(painter, target, " " * self._cells)

        painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
        painter.setPen(QColor(0, 0, 0))
        self._draw_glyphs(painter, target, text)
        painter.end()
        return pixmap

    def _render_procedural(self, text: str, lit: QColor | None, ghost: QColor | None) -> QPixmap:
        """Segments drawn from geometry, ghosts and lit segments in one pass.

        `text` arrives padded to the cell count, so ghosts and lit segments share one
        grid. Narrow characters (colon, point, accidentals) shorten the row slightly;
        the whole row is centred in the window.
        """
        pixmap, target = self._new_pixmap()
        width, height = vfd.cell_metrics(self.effective_pixel_size())
        style = self.display_style()
        span = lcd.readout_width(text, width, style)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        origin = QPointF((target.width() - span) / 2, (target.height() - height) / 2)
        # An LCD brings its own ink; the dim level carries over from the lit colour.
        lcd.draw_readout(painter, origin, text, width, height, style, lit, ghost,
                         dim=lit.alphaF() if lit is not None else 1.0)
        painter.end()
        return pixmap

    def _block_rect(self) -> QRectF:
        """Bounding box of the physical display block within the text area.

        Taken from the space glyph: because it paints the inter-segment frame and
        nothing else, its ink extent is exactly the outline of the character cells.
        """
        if self._block_cache is None:
            ink = self._metrics.tightBoundingRect(" " * self._cells)
            if ink.isEmpty():
                rect = self._content_rect()
                self._block_cache = QRectF(0, 0, rect.width(), rect.height())
            else:
                # drawText(AlignTop) puts the baseline one ascent below the origin.
                self._block_cache = QRectF(
                    ink.x(),
                    self._metrics.ascent() + ink.y(),
                    ink.width(),
                    ink.height(),
                )
        return self._block_cache

    def _ghost_pixmap(self) -> QPixmap:
        """Every segment, lit or not: the display block minus the frame."""
        if self._ghost_cache is None:
            ratio = self.devicePixelRatioF()
            rect = self._content_rect()
            pixmap = QPixmap(
                max(1, int(rect.width() * ratio)), max(1, int(rect.height() * ratio))
            )
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.transparent)

            if procedural():
                # Same padded text as the lit layer, so both share one grid. Narrow
                # characters (colon, point) have no ghost; only real cells do.
                self._ghost_cache = self._render_procedural(
                    self._padded(), None, self._colours.ghost
                )
                return self._ghost_cache
            if not segment_font_available():
                # No ghost segments without the real font: an ordinary face has no
                # segments to ghost, and a filled block would hide the readout.
                self._ghost_cache = pixmap
                return self._ghost_cache
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            painter.fillRect(self._block_rect(), self._colours.ghost)
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
            painter.setPen(QColor(0, 0, 0))
            self._draw_glyphs(
                painter, QRectF(0, 0, rect.width(), rect.height()), " " * self._cells
            )
            painter.end()
            self._ghost_cache = pixmap
        return self._ghost_cache

    def _lit_pixmap(self) -> QPixmap:
        if self._lit_cache is None:
            colour = QColor(self._colours.lit)
            if self._dim < 1.0:
                colour.setAlphaF(max(0.05, self._dim))
            self._lit_cache = self._render_lit(self._padded(), colour)
        return self._lit_cache

    def _glow_pixmap(self) -> QPixmap:
        """Cheap bloom: downsample the lit layer and smooth-scale it back up."""
        if self._glow_cache is None:
            source = self._lit_pixmap()
            factor = 4 if procedural() else 7
            small = source.scaled(
                max(1, source.width() // factor),
                max(1, source.height() // factor),
                Qt.IgnoreAspectRatio,
                Qt.SmoothTransformation,
            )
            self._glow_cache = small.scaled(
                source.width(),
                source.height(),
                Qt.IgnoreAspectRatio,
                Qt.SmoothTransformation,
            )
            self._glow_cache.setDevicePixelRatio(source.devicePixelRatio())
        return self._glow_cache

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = self._content_rect()
        origin = rect.topLeft()

        if self._show_ghosts and vfd.options.ghosts:
            painter.drawPixmap(origin, self._ghost_pixmap())

        # Per-display glow, scaled by the global "glow" setting. An LCD barely glows:
        # only a backlit one with light characters, and only a little.
        amount = self._glow * vfd.options.glow
        style = self.display_style()
        if style is not None:
            amount *= style.glow
        if amount > 0.01 and self._dim > 0.05:
            # A VFD glows softly and close; the LED bloom is wider and brighter.
            strength = 0.28 if procedural() else 0.55
            painter.setOpacity(min(0.85, strength * amount * self._dim))
            painter.setCompositionMode(QPainter.CompositionMode_Plus)
            glow = self._glow_pixmap()
            spread = 2.0 + 2.0 * amount
            painter.drawPixmap(
                QRectF(
                    origin.x() - spread,
                    origin.y() - spread,
                    rect.width() + spread * 2,
                    rect.height() + spread * 2,
                ),
                glow,
                QRectF(glow.rect()),
            )
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setOpacity(1.0)

        painter.drawPixmap(origin, self._lit_pixmap())
        painter.end()


_TEXT_CACHE: "OrderedDict[tuple, QPixmap]" = OrderedDict()
_TEXT_CACHE_LIMIT = 64


def render_segment_text(
    text: str,
    pixel_size: int,
    colour: QColor,
    ghost: QColor | None = None,
    device_pixel_ratio: float = 1.0,
) -> QPixmap:
    """(An LCD display draws in its own ink; `colour` and `ghost` then only say which
    layers are wanted.)"""
    """Lit segments (and optionally ghosts) for `text`, as a standalone pixmap.

    The same `glyph(space) - glyph(text)` trick :class:`SegmentDisplay` uses, exposed
    for widgets that need a bit of LED text without hosting a whole display -- drawing
    the font directly would paint the negative glyph, which reads as solid blocks.
    """
    style = lcd.active()
    key = (
        text,
        style.key if style is not None else "vfd",
        vfd.options.segments,
        int(pixel_size),
        colour.rgba(),
        ghost.rgba() if ghost is not None else None,
        round(device_pixel_ratio, 3),
    )
    cached = _TEXT_CACHE.get(key)
    if cached is not None:
        _TEXT_CACHE.move_to_end(key)
        return cached

    if procedural():
        text = lcd.prepare(text, style)
        cell_w, cell_h = vfd.cell_metrics(pixel_size)
        width = max(1.0, lcd.readout_width(text, cell_w, style))
        pixmap = QPixmap(
            max(1, int(width * device_pixel_ratio)), max(1, int(cell_h * device_pixel_ratio))
        )
        pixmap.setDevicePixelRatio(device_pixel_ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        lcd.draw_readout(painter, QPointF(0, 0), text, cell_w, cell_h, style, colour, ghost)
        painter.end()
        _TEXT_CACHE[key] = pixmap
        if len(_TEXT_CACHE) > _TEXT_CACHE_LIMIT:
            _TEXT_CACHE.popitem(last=False)
        return pixmap

    font = segment_font(pixel_size)
    metrics = QFontMetricsF(font)
    width = max(1.0, metrics.horizontalAdvance("8") * max(1, len(text)))
    height = max(1.0, metrics.ascent())
    blank = " " * len(text)

    pixmap = QPixmap(
        max(1, int(width * device_pixel_ratio)), max(1, int(height * device_pixel_ratio))
    )
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    pixmap.fill(Qt.transparent)
    target = QRectF(0, 0, width, height)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    painter.setFont(font)

    if not segment_font_available():
        # Ordinary fallback font -- see theme.segment_font_available. Plain text.
        painter.setPen(colour)
        painter.drawText(target, Qt.AlignLeft | Qt.AlignTop, text)
        painter.end()
        _TEXT_CACHE[key] = pixmap
        if len(_TEXT_CACHE) > _TEXT_CACHE_LIMIT:
            _TEXT_CACHE.popitem(last=False)
        return pixmap

    if ghost is not None:
        ink = metrics.tightBoundingRect(blank)
        block = QRectF(
            ink.x(), metrics.ascent() + ink.y(), ink.width(), ink.height()
        )
        painter.fillRect(block, ghost)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
        painter.setPen(QColor(0, 0, 0))
        painter.drawText(target, Qt.AlignLeft | Qt.AlignTop, blank)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)

    lit = QPixmap(pixmap.size())
    lit.setDevicePixelRatio(device_pixel_ratio)
    lit.fill(Qt.transparent)
    scratch = QPainter(lit)
    scratch.setRenderHint(QPainter.Antialiasing, True)
    scratch.setRenderHint(QPainter.TextAntialiasing, True)
    scratch.setFont(font)
    scratch.setPen(colour)
    scratch.drawText(target, Qt.AlignLeft | Qt.AlignTop, blank)
    scratch.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    scratch.setPen(QColor(0, 0, 0))
    scratch.drawText(target, Qt.AlignLeft | Qt.AlignTop, text)
    scratch.end()

    painter.drawPixmap(0, 0, lit)
    painter.end()

    _TEXT_CACHE[key] = pixmap
    if len(_TEXT_CACHE) > _TEXT_CACHE_LIMIT:
        _TEXT_CACHE.popitem(last=False)
    return pixmap


class SegmentWindow(QWidget):
    """A recessed smoked-glass window that holds a SegmentDisplay plus a caption."""

    def __init__(
        self,
        display: SegmentDisplay,
        caption: str = "",
        palette: Palette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._caption = caption
        self.display = display
        if caption:
            display.setAccessibleName(caption.title())

        layout = QVBoxLayout(self)
        style = display.display_style()
        if style is not None:
            layout.setContentsMargins(*lcd.frame_margins(style, lcd.options.board, bool(caption)))
        else:
            layout.setContentsMargins(9, 15 if caption else 8, 9, 8)
        layout.setSpacing(0)
        layout.addWidget(display)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    def setCaption(self, caption: str) -> None:
        self._caption = caption
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        style = self.display.display_style()
        if style is not None:
            lcd.paint_module(painter, rect, style, self._caption, lcd.options.board,
                             ui_font(9, bold=True, letter_spacing=18))
            painter.end()
            return

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._palette.accent.glass)
        painter.drawRoundedRect(rect, 4, 4)

        painter.setBrush(glass_wash(rect, self._palette))
        painter.drawRoundedRect(rect, 4, 4)

        # Recessed edge: dark at the top-left, light at the bottom-right.
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QColor(0, 0, 0, 190))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor(255, 255, 255, 22))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 3.5, 3.5)

        if self._caption:
            painter.setPen(self._palette.label_dim)
            # Build a fresh font: mutating the one QPainter.font() hands back reaches
            # into the painter's own state.
            painter.setFont(ui_font(9, bold=True, letter_spacing=18))
            painter.drawText(
                QRectF(9, 1, rect.width() - 18, 14),
                Qt.AlignLeft | Qt.AlignVCenter,
                self._caption.upper(),
            )
        painter.end()
