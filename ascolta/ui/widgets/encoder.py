"""A rotary encoder you can hold: the settings knob.

Modelled on the endless, detented encoders with an LED ring that synths and control
surfaces use, rather than a pointer knob with end stops:

- the **cap** turns a fixed angle per detent and has no ends, like the real part;
- the **ring** of VFD dots around it shows where the value sits in its range;
- a small **readout** underneath shows the value itself, in the same drawn segments
  as the main displays.

Handling, the way audio software has trained everyone's hands:

- drag up or right to turn it up; the pointer hides while you turn and comes back
  where you picked the knob up, so a long turn never runs off the screen;
- the mouse wheel and the arrow keys move one detent; Page Up/Down move ten;
- hold Shift for fine steps;
- double-click returns to the default.

Every detent crossed gives the cap a short spring "tick" (a few degrees of overshoot
that settles in about 90 ms) and flashes its dot on the ring. On a screen that is the
closest thing to the click you feel through a real encoder.
"""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QCursor,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import lcd, vfd
from ..theme import Palette, palette_for, ui_font

#: The ring's sweep: from 7:30 round to 4:30, like every knob on every mixer.
SWEEP_START = 225.0
SWEEP = 270.0
#: Cap rotation per detent. 24 detents per turn, a common encoder.
DETENT_DEGREES = 15.0
#: Pointer travel per detent while dragging.
PIXELS_PER_DETENT = 7.0
#: Qt reports a wheel in eighths of a degree: 120 per notch of an ordinary wheel.
WHEEL_UNITS_PER_NOTCH = 120
RING_DOTS = 25


class Encoder(QWidget):
    valueChanged = Signal(float)

    def __init__(
        self,
        caption: str,
        minimum: float,
        maximum: float,
        value: float,
        step: float = 1.0,
        fine_step: float | None = None,
        default: float | None = None,
        formatter: Callable[[float], str] | None = None,
        unit: str = "",
        palette: Palette | None = None,
        diameter: int = 46,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._caption = caption
        self._min = float(minimum)
        self._max = float(maximum)
        self._step = float(step)
        self._fine = float(fine_step) if fine_step else self._step
        self._default = float(value if default is None else default)
        self._format = formatter or (lambda v: f"{v:g}")
        #: Drawn small beside the digits, in type: a segment "S" reads as a 5.
        self._unit = unit
        self._diameter = int(diameter)
        self._value = self._clamp(float(value))

        self._cap_angle = 0.0          # where the detents have turned the cap to
        self._tick_offset = 0.0        # the spring overshoot, added on top
        self._flash = 0.0              # brightness of the dot that just ticked
        self._hover = False
        self._drag_origin: QPoint | None = None
        self._drag_accum = 0.0
        self._wheel_accum = 0

        self._spring = QVariantAnimation(self)
        self._spring.setDuration(95)
        self._spring.setEasingCurve(QEasingCurve.OutBack)
        self._spring.valueChanged.connect(self._on_spring)
        self._spring.finished.connect(self._settle)

        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.OpenHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAccessibleName(caption)
        self._update_accessible()
        self.setToolTip(
            f"{caption}\nDrag up or down, scroll, or use the arrow keys.\n"
            "Shift for fine steps · double-click to reset"
        )

    # ------------------------------------------------------------------ value

    def value(self) -> float:
        return self._value

    def setValue(self, value: float, animate: bool = False) -> None:
        value = self._clamp(value)
        if value == self._value:
            return
        detents = round((value - self._value) / self._step) if self._step else 0
        self._value = value
        if animate and detents:
            self._tick(detents)
        self._update_accessible()
        self.update()
        self.valueChanged.emit(value)

    def setDefault(self, value: float) -> None:
        self._default = self._clamp(value)

    def _clamp(self, value: float) -> float:
        value = max(self._min, min(self._max, float(value)))
        # Snap to the fine grid so float drift never shows up in the readout.
        grid = self._fine or self._step
        if grid:
            value = self._min + round((value - self._min) / grid) * grid
        return round(max(self._min, min(self._max, value)), 6)

    def _nudge(self, detents: int, fine: bool = False) -> None:
        if not detents:
            return
        step = self._fine if fine else self._step
        before = self._value
        self.setValue(self._value + detents * step)
        if self._value != before:
            self._tick(1 if detents > 0 else -1)

    def _update_accessible(self) -> None:
        self.setAccessibleDescription(f"{self._format(self._value)} {self._unit}".strip())

    # ------------------------------------------------------------------ feel

    def _tick(self, direction: int) -> None:
        """One detent's worth of feel: the cap steps and springs, its dot flashes."""
        sign = 1 if direction > 0 else -1
        self._cap_angle = (self._cap_angle + DETENT_DEGREES * direction) % 360.0
        self._spring.stop()
        self._spring.setStartValue(-6.0 * sign)
        self._spring.setEndValue(0.0)
        self._spring.start()
        self._flash = 1.0

    def _on_spring(self, offset) -> None:
        self._tick_offset = float(offset)
        self._flash *= 0.80
        self.update()

    def _settle(self) -> None:
        self._tick_offset = 0.0
        self._flash = 0.0
        self.update()

    # ------------------------------------------------------------------ input

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_origin = event.globalPosition().toPoint()
            self._drag_accum = 0.0
            self.setCursor(Qt.BlankCursor)
            self.setFocus(Qt.MouseFocusReason)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is None:
            return
        here = event.globalPosition().toPoint()
        delta = (here.x() - self._drag_origin.x()) - (here.y() - self._drag_origin.y())
        if delta == 0:
            return
        self._drag_accum += delta
        # Put the pointer back where the knob was picked up: the turn is endless.
        QCursor.setPos(self._drag_origin)
        fine = bool(event.modifiers() & Qt.ShiftModifier)
        detents = int(self._drag_accum / PIXELS_PER_DETENT)
        if detents:
            self._drag_accum -= detents * PIXELS_PER_DETENT
            for _ in range(abs(detents)):
                self._nudge(1 if detents > 0 else -1, fine)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is not None:
            QCursor.setPos(self._drag_origin)
            self._drag_origin = None
            self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.setValue(self._default, animate=True)

    def wheelEvent(self, event) -> None:  # noqa: N802
        # A precision wheel or a touchpad splits one notch into many small events.
        # They add up here, so the knob turns one detent per whole notch and never
        # one per event, and a partial notch waits for the rest of it.
        delta = event.angleDelta().y()
        if delta:
            if self._wheel_accum and (delta > 0) != (self._wheel_accum > 0):
                self._wheel_accum = 0  # a reversal starts fresh
            self._wheel_accum += delta
            detents = int(self._wheel_accum / WHEEL_UNITS_PER_NOTCH)
            if detents:
                self._wheel_accum -= detents * WHEEL_UNITS_PER_NOTCH
                self._nudge(detents, bool(event.modifiers() & Qt.ShiftModifier))
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        fine = bool(event.modifiers() & Qt.ShiftModifier)
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Right, Qt.Key_Plus):
            self._nudge(1, fine)
        elif key in (Qt.Key_Down, Qt.Key_Left, Qt.Key_Minus):
            self._nudge(-1, fine)
        elif key == Qt.Key_PageUp:
            self._nudge(10, fine)
        elif key == Qt.Key_PageDown:
            self._nudge(-10, fine)
        elif key == Qt.Key_Home:
            self.setValue(self._min, animate=True)
        elif key == Qt.Key_End:
            self.setValue(self._max, animate=True)
        elif key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.setValue(self._default, animate=True)
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._wheel_accum = 0
        self.update()

    def focusInEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._wheel_accum = 0
        self.update()
        super().focusOutEvent(event)

    # ------------------------------------------------------------------ paint

    def sizeHint(self) -> QSize:
        d = self._diameter
        return QSize(max(92, int(d * 2.0)), int(d * 1.55) + 44)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _fraction(self) -> float:
        span = self._max - self._min
        return 0.0 if span <= 0 else (self._value - self._min) / span

    def paintEvent(self, event) -> None:  # noqa: N802
        p = self._palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = self.width()
        d = float(self._diameter)
        ring_r = d * 0.74
        centre = QPointF(w / 2.0, 16 + ring_r)

        # Caption, above.
        painter.setFont(ui_font(10, letter_spacing=10))
        painter.setPen(p.label if (self._hover or self.hasFocus()) else p.label_dim)
        painter.drawText(QRectF(0, 0, w, 14), Qt.AlignHCenter | Qt.AlignVCenter,
                         self._caption.upper())

        # The ring of dots: lit up to the value, like an LED-ring encoder.
        lit_colour = QColor(p.accent.lit)
        dark = p.style != "giorno"
        off_colour = QColor(p.accent.ghost) if dark else QColor(p.inactive)
        if not dark:
            off_colour = off_colour.darker(112)
        lit_upto = self._fraction() * (RING_DOTS - 1)
        current = int(round(lit_upto))
        dot_r = max(1.6, d * 0.045)
        painter.setPen(Qt.NoPen)
        for index in range(RING_DOTS):
            angle = math.radians(SWEEP_START - SWEEP * index / (RING_DOTS - 1))
            pos = QPointF(centre.x() + ring_r * math.cos(angle),
                          centre.y() - ring_r * math.sin(angle))
            if index <= lit_upto + 1e-6:
                colour = QColor(lit_colour)
                if index == current and self._flash > 0.05:
                    colour = colour.lighter(100 + int(60 * self._flash))
                    halo = QRadialGradient(pos, dot_r * 4)
                    glow = QColor(lit_colour)
                    glow.setAlpha(int(110 * self._flash))
                    halo.setColorAt(0.0, glow)
                    halo.setColorAt(1.0, QColor(0, 0, 0, 0))
                    painter.setBrush(halo)
                    painter.drawEllipse(pos, dot_r * 4, dot_r * 4)
                painter.setBrush(colour)
            else:
                painter.setBrush(off_colour)
            painter.drawEllipse(pos, dot_r, dot_r)

        self._paint_cap(painter, centre, d / 2.0)

        # Focus: a thin ring in the trim colour, outside the dots.
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(p.trim, 1.2, Qt.DotLine))
            painter.drawEllipse(centre, ring_r + dot_r * 3, ring_r + dot_r * 3)

        # The value, in the app's display: glowing segments, or a small LCD window.
        style = lcd.active()
        text = lcd.prepare(self._format(self._value), style)
        cell_w, cell_h = vfd.cell_metrics(17)
        span = lcd.readout_width(text, cell_w, style)
        unit_font = ui_font(10)
        unit_w = QFontMetricsF(unit_font).horizontalAdvance(self._unit) + 3 if self._unit else 0
        origin = QPointF((w - span - unit_w) / 2.0, centre.y() + ring_r + dot_r * 2 + 8)
        if style is not None:
            lcd.paint_panel(painter, QRectF(origin.x() - 6, origin.y() - 4,
                                            span + unit_w + 12, cell_h + 8), style, bezel=1.5)
        lcd.draw_readout(painter, origin, text, cell_w, cell_h, style, QColor(p.accent.lit))
        if self._unit:
            painter.setFont(unit_font)
            painter.setPen(lcd.ink_colour(style, 0.7) if style is not None else p.label_dim)
            painter.drawText(QRectF(origin.x() + span + 3, origin.y(), unit_w + 4, cell_h),
                             Qt.AlignLeft | Qt.AlignBottom, self._unit)
        painter.end()

    def _paint_cap(self, painter: QPainter, c: QPointF, r: float) -> None:
        p = self._palette
        metal = p.style == "officina"
        angle = self._cap_angle + self._tick_offset

        # Drop shadow: the cap stands proud of the panel.
        shadow = QRadialGradient(QPointF(c.x(), c.y() + r * 0.18), r * 1.25)
        shadow.setColorAt(0.70, QColor(0, 0, 0, 120 if p.style != "giorno" else 70))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(shadow)
        painter.drawEllipse(QPointF(c.x(), c.y() + r * 0.12), r * 1.25, r * 1.25)

        # The knurled skirt: fine ridges that turn with the cap.
        if metal:
            base, ridge_hi, ridge_lo = QColor("#8f8a86"), QColor("#c9c4bf"), QColor("#4c4744")
        else:
            base, ridge_hi, ridge_lo = QColor("#26262a"), QColor("#4a4a50"), QColor("#0d0d0f")
        painter.setBrush(base)
        painter.drawEllipse(c, r, r)
        ridges = 48
        painter.setPen(QPen(ridge_lo, max(1.0, r * 0.05)))
        for i in range(ridges):
            a = math.radians(angle + i * 360.0 / ridges)
            painter.drawLine(QPointF(c.x() + r * 0.84 * math.cos(a), c.y() + r * 0.84 * math.sin(a)),
                             QPointF(c.x() + r * 0.99 * math.cos(a), c.y() + r * 0.99 * math.sin(a)))
        painter.setPen(QPen(ridge_hi, max(0.6, r * 0.022)))
        for i in range(ridges):
            a = math.radians(angle + (i + 0.5) * 360.0 / ridges)
            painter.drawLine(QPointF(c.x() + r * 0.85 * math.cos(a), c.y() + r * 0.85 * math.sin(a)),
                             QPointF(c.x() + r * 0.98 * math.cos(a), c.y() + r * 0.98 * math.sin(a)))

        # The top face: a machined dish (spun metal on Officina, soft-touch elsewhere).
        face_r = r * 0.80
        if metal:
            spun = QConicalGradient(c, 45.0 + angle)
            for stop, shade in ((0.0, "#d9d5d0"), (0.12, "#a7a29d"), (0.25, "#e6e2de"),
                                (0.38, "#9d9893"), (0.5, "#d9d5d0"), (0.62, "#a7a29d"),
                                (0.75, "#e6e2de"), (0.88, "#9d9893"), (1.0, "#d9d5d0")):
                spun.setColorAt(stop, QColor(shade))
            painter.setBrush(spun)
        else:
            dish = QRadialGradient(QPointF(c.x() - face_r * 0.3, c.y() - face_r * 0.4), face_r * 1.5)
            dish.setColorAt(0.0, QColor("#3b3b40"))
            dish.setColorAt(0.6, QColor("#1c1c1f"))
            dish.setColorAt(1.0, QColor("#111113"))
            painter.setBrush(dish)
        painter.setPen(QPen(QColor(0, 0, 0, 150), 1.0))
        painter.drawEllipse(c, face_r, face_r)
        # A rim of light along the top edge of the face.
        rim = QPainterPath()
        rim.arcMoveTo(QRectF(c.x() - face_r, c.y() - face_r, face_r * 2, face_r * 2), 30)
        rim.arcTo(QRectF(c.x() - face_r, c.y() - face_r, face_r * 2, face_r * 2), 30, 120)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 60 if not metal else 110), 1.2))
        painter.drawPath(rim)

        # The indicator: a short line from near the centre to the edge of the face.
        a = math.radians(angle - 90.0)
        mark = QColor(p.trim) if not metal else QColor("#1b1a19")
        if self._hover or self._drag_origin is not None:
            mark = mark.lighter(125)
        painter.setPen(QPen(mark, max(2.0, r * 0.11), Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(c.x() + face_r * 0.30 * math.cos(a), c.y() + face_r * 0.30 * math.sin(a)),
                         QPointF(c.x() + face_r * 0.86 * math.cos(a), c.y() + face_r * 0.86 * math.sin(a)))
