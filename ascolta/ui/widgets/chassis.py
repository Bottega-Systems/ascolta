"""Chassis furniture: brushed panels, engraved labels, screws, status lamps."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from ..theme import Palette, bloom, brushed_metal, palette_for, ui_font


def draw_brushed(
    painter: QPainter,
    rect: QRectF,
    palette: Palette,
    seed: int = 0,
    bright: bool = False,
) -> None:
    """Anodised panel with fine horizontal grain."""
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.setBrush(brushed_metal(rect, palette, bright=bright))
    painter.drawRect(rect)

    painter.setClipRect(rect)
    pen = QPen(QColor(255, 255, 255, 9))
    pen.setWidthF(1.0)
    painter.setPen(pen)
    step = 3
    offset = seed % step
    y = rect.top() + offset
    while y < rect.bottom():
        painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        y += step
    pen.setColor(QColor(0, 0, 0, 12))
    painter.setPen(pen)
    y = rect.top() + offset + 1.5
    while y < rect.bottom():
        painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        y += step
    painter.restore()


def draw_bevel(painter: QPainter, rect: QRectF, radius: float = 4.0, depth: int = 1) -> None:
    """Light from the top-left, shadow at the bottom-right."""
    painter.save()
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
    painter.drawLine(rect.topLeft(), rect.topRight())
    painter.drawLine(rect.topLeft(), rect.bottomLeft())
    painter.setPen(QPen(QColor(0, 0, 0, 120), 1))
    painter.drawLine(rect.bottomLeft(), rect.bottomRight())
    painter.drawLine(rect.topRight(), rect.bottomRight())
    painter.restore()


def draw_screw(painter: QPainter, centre: QPointF, radius: float, palette: Palette,
               angle: float = 35.0) -> None:
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    rect = QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2)

    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(0, 0, 0, 90))
    painter.drawEllipse(rect.translated(0.5, 1.0))

    painter.setBrush(palette.metal_mid.darker(140))
    painter.drawEllipse(rect)
    painter.setBrush(palette.metal_mid.lighter(105))
    painter.drawEllipse(rect.adjusted(1, 1, -1.6, -1.6))

    painter.setPen(QPen(QColor(0, 0, 0, 170), max(1.0, radius * 0.32)))
    radians = math.radians(angle)
    dx = math.cos(radians) * radius * 0.62
    dy = math.sin(radians) * radius * 0.62
    painter.drawLine(
        QPointF(centre.x() - dx, centre.y() - dy),
        QPointF(centre.x() + dx, centre.y() + dy),
    )
    painter.restore()


def draw_engraved_text(
    painter: QPainter,
    rect: QRectF,
    text: str,
    palette: Palette,
    font: QFont | None = None,
    alignment: Qt.AlignmentFlag = Qt.AlignLeft | Qt.AlignVCenter,
) -> None:
    """Etched legend: a dark cut with a light edge underneath."""
    painter.save()
    painter.setFont(font or ui_font(10, bold=True, letter_spacing=18))
    if palette.style != "officina":
        # Printed, not engraved: enamel faceplates carry screen-printed legends.
        painter.setPen(palette.label_dim)
        painter.drawText(rect, alignment, text)
        painter.restore()
        return
    painter.setPen(QColor(255, 255, 255, 30))
    painter.drawText(rect.translated(0, 1), alignment, text)
    painter.setPen(QColor("#8a7d75"))
    painter.drawText(rect, alignment, text)
    painter.restore()


class Panel(QWidget):
    """A brushed-metal sub-panel with an engraved title and optional screws."""

    def __init__(
        self,
        title: str = "",
        palette: Palette | None = None,
        screws: bool = True,
        parent: QWidget | None = None,
        content_margins: tuple[int, int, int, int] = (12, 31, 12, 12),
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._title = title
        self._screws = screws
        self._background: QPixmap | None = None
        self.setAttribute(Qt.WA_StyledBackground, False)

        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*content_margins)
        self.body.setSpacing(8)

    def setTitle(self, title: str) -> None:
        self._title = title
        self._background = None
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._background = None
        super().resizeEvent(event)

    def _render_background(self) -> QPixmap:
        """Paint the panel once into a pixmap.

        The metal grain is hundreds of hairlines and the panel is repainted whenever any
        transparent child above it repaints -- which, with a 60 Hz meter on top, meant
        this ran 60 times a second and cost more than everything else in the window put
        together. Nothing in it changes except on resize.
        """
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(
            max(1, int(self.width() * ratio)), max(1, int(self.height() * ratio))
        )
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height()).adjusted(0.5, 0.5, -0.5, -0.5)

        if self._palette.style != "officina":
            self._render_enamel(painter, rect)
            painter.end()
            return pixmap

        draw_brushed(painter, rect, self._palette, seed=id(self) % 3)
        draw_bevel(painter, rect)

        if self._title:
            draw_engraved_text(
                painter,
                QRectF(14, 7, rect.width() - 28, 14),
                self._title.upper(),
                self._palette,
            )
            painter.setPen(QPen(QColor(0, 0, 0, 70), 1))
            painter.drawLine(QPointF(12, 22), QPointF(rect.width() - 12, 22))
            painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
            painter.drawLine(QPointF(12, 23), QPointF(rect.width() - 12, 23))

        if self._screws:
            inset = 8.0
            for x, y in (
                (inset, inset),
                (rect.width() - inset, inset),
                (inset, rect.height() - inset),
                (rect.width() - inset, rect.height() - inset),
            ):
                draw_screw(painter, QPointF(x, y), 3.6, self._palette)
        painter.end()
        return pixmap

    def _render_enamel(self, painter: QPainter, rect: QRectF) -> None:
        """The fresh-take panel: an enamel tile with a hairline edge and a printed
        legend led by a small brass tick. No screws, no grain."""
        palette = self._palette
        painter.setPen(QPen(palette.hairline, 1))
        painter.setBrush(brushed_metal(rect, palette))
        painter.drawRoundedRect(rect, 10, 10)
        if self._title:
            painter.setPen(Qt.NoPen)
            painter.setBrush(palette.trim)
            painter.drawRoundedRect(QRectF(14, 11, 10, 3), 1.5, 1.5)
            draw_engraved_text(
                painter,
                QRectF(30, 5, rect.width() - 44, 16),
                self._title.upper(),
                palette,
                font=ui_font(10, bold=False, letter_spacing=24),
            )

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._background is None:
            self._background = self._render_background()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._background)
        painter.end()


class StatusLamp(QWidget):
    """A small indicator lamp with a lens, bloom, and engraved caption."""

    def __init__(
        self,
        caption: str,
        colour: QColor,
        palette: Palette | None = None,
        diameter: int = 11,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._caption = caption
        self._colour = QColor(colour)
        self._diameter = diameter
        self._level = 0.0
        #: The lamp reserves enough space around its lens to hold the whole halo.
        #: Without it Qt clips the glow to the widget rectangle, which turns a soft
        #: bloom into a lit square sitting behind a round lens.
        self._halo = diameter * 1.7
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        # Painted, so name it for screen readers ("Signal lamp").
        self.setAccessibleName(f"{caption.title()} lamp")

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        text = metrics.horizontalAdvance(self._caption)
        width = self._halo + self._diameter / 2.0 + 6 + text + 8
        return QSize(int(width), int(max(self._halo * 2, metrics.height())))

    def setLevel(self, level: float) -> None:
        level = max(0.0, min(1.0, float(level)))
        if abs(level - self._level) < 0.02:
            return
        self._level = level
        self.update()

    def setLit(self, lit: bool) -> None:
        self.setLevel(1.0 if lit else 0.0)

    def setColour(self, colour: QColor) -> None:
        self._colour = QColor(colour)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        radius = self._diameter / 2.0
        centre = QPointF(self._halo, self.height() / 2.0)
        lens = QRectF(centre.x() - radius, centre.y() - radius, self._diameter, self._diameter)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 200))
        painter.drawEllipse(lens.adjusted(-1.5, -1.5, 1.5, 1.5))

        colour = QColor(self._colour)
        if self._level > 0.02:
            # Clamped to whatever room the widget actually has, so the halo always
            # fades out inside its own bounds however the layout squeezes it.
            reach = min(
                self._halo, centre.x(), self.width() - centre.x(), self.height() / 2.0
            )
            painter.setBrush(
                bloom(centre, reach, colour, self._level, inner_radius=radius)
            )
            painter.drawEllipse(
                QRectF(centre.x() - reach, centre.y() - reach, reach * 2, reach * 2)
            )

        base = QColor(colour)
        base.setAlphaF(0.12 + 0.88 * self._level)
        painter.setBrush(base)
        painter.drawEllipse(lens)

        highlight = QColor(255, 255, 255, int(30 + 90 * self._level))
        painter.setBrush(highlight)
        painter.drawEllipse(
            QRectF(lens.left() + radius * 0.4, lens.top() + radius * 0.28, radius * 0.7, radius * 0.5)
        )

        painter.setPen(self._palette.label_dim if self._level < 0.5 else self._palette.label)
        painter.setFont(ui_font(9, bold=True, letter_spacing=12))
        text_x = centre.x() + radius + 6
        painter.drawText(
            QRectF(text_x, 0, self.width() - text_x, self.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._caption,
        )
        painter.end()
