"""Hardware-style transport buttons."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy

from ..theme import Palette, bloom, palette_for, ui_font


class TransportButton(QAbstractButton):
    """A physical-looking key that lights when armed and depresses when pressed."""

    def __init__(
        self,
        glyph: str,
        caption: str = "",
        colour: QColor | None = None,
        diameter: int = 62,
        palette: Palette | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._glyph = glyph
        self._caption = caption
        self._colour = QColor(colour) if colour else QColor(self._palette.label)
        self._diameter = diameter
        self._lit = 0.0
        #: Room around the key for its halo. The glow has to fade to nothing before it
        #: reaches the edge of the widget, because Qt clips a child's painting to its
        #: own rectangle -- a wide radial gradient in a tight widget is exactly how you
        #: get a square of light around a round button.
        self._halo = int(round(diameter * 0.30))
        self.setCheckable(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.NoFocus)
        # Painted, so a screen reader would otherwise see an unnamed button.
        self.setAccessibleName((caption or glyph).title())

    def sizeHint(self) -> QSize:
        caption = 16 if self._caption else 0
        return QSize(
            self._diameter + self._halo * 2,
            self._halo + self._diameter + max(self._halo, caption),
        )

    def setLit(self, level: float) -> None:
        level = max(0.0, min(1.0, float(level)))
        if abs(level - self._lit) < 0.02:
            return
        self._lit = level
        self.update()

    def setCaption(self, caption: str) -> None:
        self._caption = caption
        self.setAccessibleName(caption.title())
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        size = self._diameter
        x = (self.width() - size) / 2.0
        y = float(self._halo)
        face = QRectF(x, y, size, size)
        pressed = self.isDown()
        enabled = self.isEnabled()

        # Recessed well the key sits in
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 150))
        painter.drawEllipse(face.adjusted(-3, -2, 3, 5))

        if self._lit > 0.02 and enabled:
            centre = face.center()
            # The largest circle that still fits: the halo has to die out before the
            # widget edge or the falloff is truncated and reads as a hard rim.
            reach = min(
                centre.x(),
                self.width() - centre.x(),
                centre.y(),
                self.height() - centre.y(),
            )
            # The key cap is painted over the middle of this, so the falloff starts at
            # the rim of the cap: none of the profile is wasted underneath it.
            painter.setBrush(
                bloom(
                    centre,
                    reach,
                    self._colour,
                    self._lit,
                    peak=0.62,
                    inner_radius=size / 2.0,
                )
            )
            painter.drawEllipse(
                QRectF(centre.x() - reach, centre.y() - reach, reach * 2, reach * 2)
            )

        if self._palette.style != "officina":
            self._paint_enamel(painter, face, pressed, enabled, y, size)
            painter.end()
            return

        body = QLinearGradient(face.topLeft(), face.bottomLeft())
        if pressed:
            body.setColorAt(0.0, self._palette.metal_low)
            body.setColorAt(1.0, self._palette.metal_mid.darker(115))
        else:
            body.setColorAt(0.0, self._palette.metal_high.lighter(105))
            body.setColorAt(0.55, self._palette.metal_mid)
            body.setColorAt(1.0, self._palette.metal_low.darker(112))
        painter.setBrush(body)
        painter.setPen(QPen(QColor(0, 0, 0, 190), 1))
        painter.drawEllipse(face.translated(0, 1 if pressed else 0))

        inset = face.adjusted(5, 5, -5, -5).translated(0, 1 if pressed else 0)
        inner_fill = QLinearGradient(inset.topLeft(), inset.bottomLeft())
        inner_fill.setColorAt(0.0, QColor(38, 33, 31))
        inner_fill.setColorAt(1.0, QColor(22, 19, 18))
        painter.setBrush(inner_fill)
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.drawEllipse(inset)

        glyph_colour = QColor(self._colour)
        if not enabled:
            glyph_colour = QColor(self._palette.inactive)
        else:
            factor = 0.45 + 0.55 * self._lit
            glyph_colour.setAlphaF(factor)
        self._draw_glyph(painter, inset, glyph_colour)

        if self._caption:
            painter.setPen(
                self._palette.label_dim if enabled else self._palette.inactive
            )
            painter.setFont(ui_font(9, bold=True, letter_spacing=16))
            painter.drawText(
                QRectF(0, y + size + 1, self.width(), 14),
                Qt.AlignHCenter | Qt.AlignTop,
                self._caption,
            )
        painter.end()

    def _paint_enamel(self, painter, face, pressed, enabled, y, size) -> None:
        """The fresh-take key: a flat enamel disc with a coloured ring, like the
        push-keys on an Italian radio. The ring carries the colour; the cap stays calm."""
        palette = self._palette
        cap = face.translated(0, 1 if pressed else 0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 70 if palette.style == "notte" else 30))
        painter.drawEllipse(cap.adjusted(-1, 1, 1, 3))
        painter.setBrush(palette.button_bottom if pressed else palette.button_top)
        ring = QColor(self._colour if enabled else palette.inactive)
        ring.setAlphaF(0.55 + 0.45 * self._lit if enabled else 0.6)
        painter.setPen(QPen(ring, max(2.0, size * 0.045)))
        painter.drawEllipse(cap.adjusted(1.5, 1.5, -1.5, -1.5))

        glyph_colour = QColor(self._colour if enabled else palette.inactive)
        if enabled:
            glyph_colour.setAlphaF(0.75 + 0.25 * self._lit)
        self._draw_glyph(painter, cap.adjusted(5, 5, -5, -5), glyph_colour)

        if self._caption:
            painter.setPen(palette.label_dim if enabled else palette.inactive)
            painter.setFont(ui_font(10, letter_spacing=16))
            painter.drawText(
                QRectF(0, y + size + 3, self.width(), 16),
                Qt.AlignHCenter | Qt.AlignTop,
                self._caption,
            )

    def _draw_glyph(self, painter: QPainter, rect: QRectF, colour: QColor) -> None:
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        centre = rect.center()
        span = rect.width()

        if self._glyph == "catch":
            # A record dot inside an arrow that runs backwards: "record, from earlier".
            radius = span * 0.14
            painter.drawEllipse(QRectF(centre.x() - radius, centre.y() - radius,
                                       radius * 2, radius * 2))
            arc = QRectF(centre.x() - span * 0.30, centre.y() - span * 0.30,
                         span * 0.60, span * 0.60)
            pen = QPen(colour, max(1.8, span * 0.07))
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawArc(arc, 100 * 16, 290 * 16)
            # arrowhead at the arc's start (top, pointing anticlockwise)
            import math as _m
            a = _m.radians(100)
            tip = QPointF(centre.x() + span * 0.30 * _m.cos(a), centre.y() - span * 0.30 * _m.sin(a))
            painter.setPen(Qt.NoPen)
            painter.setBrush(colour)
            head = span * 0.13
            from PySide6.QtGui import QPolygonF
            painter.drawPolygon(QPolygonF([
                QPointF(tip.x() - head * 1.1, tip.y()),
                QPointF(tip.x() + head * 0.4, tip.y() - head * 0.9),
                QPointF(tip.x() + head * 0.4, tip.y() + head * 0.9),
            ]))
            return

        if self._glyph == "record":
            radius = span * 0.27
            painter.drawEllipse(
                QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2)
            )
        elif self._glyph == "pause":
            bar = span * 0.13
            height = span * 0.44
            painter.drawRect(
                QRectF(centre.x() - bar * 1.7, centre.y() - height / 2, bar, height)
            )
            painter.drawRect(
                QRectF(centre.x() + bar * 0.7, centre.y() - height / 2, bar, height)
            )
        elif self._glyph == "stop":
            side = span * 0.42
            painter.drawRect(
                QRectF(centre.x() - side / 2, centre.y() - side / 2, side, side)
            )
        elif self._glyph == "play":
            side = span * 0.44
            points = [
                QPointF(centre.x() - side * 0.42, centre.y() - side * 0.55),
                QPointF(centre.x() + side * 0.62, centre.y()),
                QPointF(centre.x() - side * 0.42, centre.y() + side * 0.55),
            ]
            painter.drawPolygon(points)
