"""Circular tuning scope: a polar spectrum wrapped onto one octave.

Angle is pitch *within* an octave, continuous in cents -- C at the top, then a full
turn through the twelve semitones. Radius is level. So a note played exactly in tune
peaks on its label; a track tuned to A=432 rotates every peak about 32 cents
anticlockwise; and energy that lands between the labels is either inharmonic (drums,
noise) or genuinely out of tune.

All of the data comes from the analysis snapshot that already exists -- a fine-grained
constant-Q magnitude array, the detected notes, and the measured tuning offset.
"""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QPixmap,
    QConicalGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..theme import LEDColours, Palette, palette_for, ui_font
from .chassis import draw_screw
from . import lcd
from .segment import render_segment_text

#: Semitone names, starting at C which sits at the top of the dial.
NOTE_LABELS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

#: Number of points drawn around the trace. The underlying data is coarser; this is
#: the smoothed curve resolution.
TRACE_POINTS = 144

#: How many past traces are kept as phosphor persistence.
PERSISTENCE = 5


#: The smallest the tube may get (a small laptop, or Officina's narrow centre).
TUBE_MIN = 150


class TuningScope(QWidget):
    """Round scope face showing one octave of the spectrum as a polar trace."""

    def __init__(
        self,
        palette: Palette | None = None,
        colours: LEDColours | None = None,
        floor_db: float = -72.0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._colours = colours or self._palette.accent
        self._floor_db = float(floor_db)

        self._ring = np.zeros(TRACE_POINTS, dtype=np.float32)
        self._hold = np.zeros(TRACE_POINTS, dtype=np.float32)
        self._hold_age = np.zeros(TRACE_POINTS, dtype=np.float32)
        self._history: list[tuple[int, np.ndarray]] = []
        self._path_cache: dict[tuple, QPainterPath] = {}
        self._static_cache: QPixmap | None = None
        self._unit_vectors: tuple | None = None
        self._serial = 0
        self._markers: list[tuple[float, float, str]] = []  # angle turns, level, label
        self._tuning_cents = 0.0
        self._octave_label = "ALL"
        self._resolution_cents = 0.0
        self._silent = True

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(TUBE_MIN, TUBE_MIN)

    # ------------------------------------------------------------------ data

    def sizeHint(self) -> QSize:
        return QSize(420, 420)

    def reset(self) -> None:
        self._ring[:] = 0.0
        self._hold[:] = 0.0
        self._hold_age[:] = 0.0
        self._history.clear()
        self._path_cache.clear()
        self._markers = []
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._static_cache = None
        self._path_cache.clear()
        self._unit_vectors = None
        super().resizeEvent(event)

    def setColours(self, colours: LEDColours) -> None:
        self._colours = colours
        self._static_cache = None
        self.update()

    def setOctaveLabel(self, text: str, resolution_cents: float = 0.0) -> None:
        self._octave_label = text
        self._resolution_cents = float(resolution_cents)
        self.update()

    def setTrace(
        self,
        ring: np.ndarray,
        markers: list[tuple[float, float, str]] | None = None,
        tuning_cents: float = 0.0,
        silent: bool = False,
        dt: float = 1.0 / 60.0,
    ) -> None:
        """Feed one frame.

        `ring` is normalised 0..1, one value per angular sample starting at C.
        `markers` are (turns, level, label) for detected notes, where `turns` is the
        fractional position around the dial.
        """
        if ring.size != TRACE_POINTS:
            ring = _resample_circular(ring, TRACE_POINTS)
        self._ring = np.clip(ring, 0.0, 1.0).astype(np.float32)
        self._markers = markers or []
        self._tuning_cents = float(tuning_cents)
        self._silent = silent

        self._serial += 1
        self._history.append((self._serial, self._ring.copy()))
        if len(self._history) > PERSISTENCE:
            dropped, _ = self._history.pop(0)
            self._path_cache.pop(("p", dropped), None)
        self._path_cache.pop(("t", self._serial - 1), None)
        self._path_cache.pop(("h", self._serial - 1), None)

        rising = self._ring >= self._hold
        self._hold = np.where(rising, self._ring, self._hold)
        self._hold_age = np.where(rising, 0.0, self._hold_age + dt)
        falling = self._hold_age > 1.6
        if falling.any():
            self._hold[falling] -= dt * 0.28
            np.maximum(self._hold, self._ring, out=self._hold)
        np.clip(self._hold, 0.0, 1.0, out=self._hold)
        self.update()

    # --------------------------------------------------------------- geometry

    def _face(self) -> tuple[QPointF, float]:
        side = min(self.width(), self.height())
        centre = QPointF(self.width() / 2.0, self.height() / 2.0)
        return centre, side / 2.0

    @staticmethod
    def _angle(turns: float) -> float:
        """Radians for a position around the dial; C is at the top, clockwise."""
        return turns * 2.0 * math.pi - math.pi / 2.0

    def _point(self, centre: QPointF, turns: float, radius: float) -> QPointF:
        angle = self._angle(turns)
        return QPointF(
            centre.x() + math.cos(angle) * radius,
            centre.y() + math.sin(angle) * radius,
        )

    # ---------------------------------------------------------------- drawing

    def _metrics(self) -> tuple[QPointF, float, float, float, float, float]:
        centre, outer = self._face()
        return centre, outer, outer * 0.99, outer * 0.80, outer * 0.80 * 0.26, (
            outer * 0.80 * 0.90
        )

    def _static_layer(self) -> QPixmap:
        """Bezel, graticule and legends: everything that only changes on resize."""
        if self._static_cache is not None:
            return self._static_cache

        centre, outer, bezel, glass, hub, rim = self._metrics()
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(
            max(1, int(self.width() * ratio)), max(1, int(self.height() * ratio))
        )
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        self._draw_bezel(painter, centre, bezel, glass)
        self._draw_graticule(painter, centre, hub, rim, glass)
        self._draw_labels(painter, centre, glass, outer)
        painter.end()

        self._static_cache = pixmap
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        centre, outer, bezel, glass, hub, rim = self._metrics()
        if outer < 40:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.drawPixmap(0, 0, self._static_layer())

        self._draw_tuning_grid(painter, centre, hub, rim)
        self._draw_persistence(painter, centre, hub, rim)
        self._draw_trace(painter, centre, hub, rim)
        self._draw_markers(painter, centre, hub, rim)
        self._draw_hub(painter, centre, hub)
        self._draw_glass(painter, centre, glass)
        painter.end()

    def _line(self, alpha: int) -> QColor:
        """A hairline colour: white at `alpha` on the tube's dark glass, or the LCD's
        ink, a little stronger, since ink on a pale panel reads lighter than light on
        dark."""
        style = lcd.active()
        if style is None:
            return QColor(255, 255, 255, alpha)
        return lcd.ink_colour(style, min(0.4, alpha / 255.0 * 2.2))

    def _draw_bezel(self, painter: QPainter, centre: QPointF, bezel: float,
                    glass: float) -> None:
        palette = self._palette

        # Machined ring, lit from the top-left like the rest of the chassis. Kept dark
        # so the silkscreened note labels stay readable against it.
        ring = QConicalGradient(centre, 118.0)
        if palette.style != "officina":
            # Enamel bezel in the faceplate's own colour, with a brass rim added below.
            for stop, colour in ((0.0, palette.metal_high), (0.3, palette.metal_mid),
                                 (0.6, palette.metal_low), (1.0, palette.metal_high)):
                ring.setColorAt(stop, colour)
        else:
            ring.setColorAt(0.00, QColor("#544b47"))
            ring.setColorAt(0.18, QColor("#3a3330"))
            ring.setColorAt(0.42, QColor("#2c2624"))
            ring.setColorAt(0.62, QColor("#4a4340"))
            ring.setColorAt(0.85, QColor("#332c2a"))
            ring.setColorAt(1.00, QColor("#544b47"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(ring)
        painter.drawEllipse(centre, bezel, bezel)
        if palette.style != "officina":
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(palette.trim, 1.4))
            painter.drawEllipse(centre, bezel - 1, bezel - 1)
            painter.setPen(Qt.NoPen)

        shade = QRadialGradient(centre, bezel)
        shade.setColorAt(0.0, QColor(0, 0, 0, 0))
        shade.setColorAt(glass / bezel, QColor(0, 0, 0, 60))
        shade.setColorAt(1.0, QColor(0, 0, 0, 110))
        painter.setBrush(shade)
        painter.drawEllipse(centre, bezel, bezel)

        # Machined highlight where the bezel turns over into the glass.
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 40), 1.4))
        painter.drawEllipse(centre, glass + 2.5, glass + 2.5)
        painter.setPen(QPen(QColor(0, 0, 0, 190), 2.0))
        painter.drawEllipse(centre, glass + 0.8, glass + 0.8)

        # Smoked glass well, or a round LCD face.
        well = QRadialGradient(centre, glass)
        style = lcd.active()
        if style is not None:
            well.setColorAt(0.0, QColor(style.panel_bottom))
            well.setColorAt(0.8, QColor(style.panel_top))
            well.setColorAt(1.0, QColor(style.panel_top).darker(118))
        else:
            tint = QColor(self._colours.glass)
            well.setColorAt(0.0, tint.lighter(118))
            well.setColorAt(0.72, tint)
            well.setColorAt(1.0, tint.darker(150))
        painter.setPen(Qt.NoPen)
        painter.setBrush(well)
        painter.drawEllipse(centre, glass, glass)

        for index in range(4):
            angle = math.radians(45 + index * 90)
            offset = (bezel + glass) / 2.0
            draw_screw(
                painter,
                QPointF(
                    centre.x() + math.cos(angle) * offset,
                    centre.y() + math.sin(angle) * offset,
                ),
                max(3.0, bezel * 0.028),
                palette,
                angle=35 + index * 20,
            )

    def _draw_graticule(self, painter: QPainter, centre: QPointF, hub: float,
                        rim: float, glass: float) -> None:
        palette = self._palette

        # Amplitude rings, labelled in dB down the C spoke.
        painter.setBrush(Qt.NoBrush)
        for fraction in (0.25, 0.5, 0.75, 1.0):
            radius = hub + (rim - hub) * fraction
            painter.setPen(QPen(self._line(16 if fraction < 1.0 else 30), 1))
            painter.drawEllipse(centre, radius, radius)

        # Semitone spokes, and the half-way lines that mark the "between notes" gaps.
        for semitone in range(12):
            turns = semitone / 12.0
            painter.setPen(QPen(self._line(42), 1.2))
            painter.drawLine(
                self._point(centre, turns, hub * 0.92),
                self._point(centre, turns, rim + (glass - rim) * 0.55),
            )
            painter.setPen(QPen(self._line(13), 1.0, Qt.DotLine))
            painter.drawLine(
                self._point(centre, turns + 1 / 24.0, hub),
                self._point(centre, turns + 1 / 24.0, rim),
            )

        # Cent ticks around the rim: one every 10 cents, taller every 50.
        for index in range(120):
            turns = index / 120.0
            cents = (index % 10) * 10
            length = (glass - rim) * (0.42 if cents == 0 else 0.22)
            painter.setPen(QPen(self._line(38 if cents == 0 else 18), 1.0))
            painter.drawLine(
                self._point(centre, turns, rim),
                self._point(centre, turns, rim + length),
            )

        del palette

    def _draw_tuning_grid(self, painter: QPainter, centre: QPointF, hub: float,
                          rim: float) -> None:
        """The track's own note positions, rotated by the measured tuning offset.

        At A=440 it hides exactly under the printed graticule; the further the track is
        from concert pitch, the further these spokes drift off the labels.
        """
        if abs(self._tuning_cents) <= 1.5 or self._silent:
            return
        offset = self._tuning_cents / 1200.0
        style = lcd.active()
        colour = lcd.ink_colour(style, 0.35) if style is not None else QColor(self._colours.lit)
        if style is None:
            colour.setAlpha(60)
        painter.setPen(QPen(colour, 1.0, Qt.DashLine))
        for semitone in range(12):
            turns = semitone / 12.0 + offset
            painter.drawLine(
                self._point(centre, turns, hub),
                self._point(centre, turns, rim),
            )

    def _radius(self, level: float, hub: float, rim: float) -> float:
        return hub + (rim - hub) * float(np.clip(level, 0.0, 1.0))

    def _trace_path(self, centre: QPointF, values: np.ndarray, hub: float,
                    rim: float, key=None) -> QPainterPath:
        if key is not None:
            cached = self._path_cache.get(key)
            if cached is not None:
                return cached

        # Pre-compute the polar-to-cartesian mapping once per geometry rather than
        # calling sin/cos per point per frame.
        if self._unit_vectors is None or self._unit_vectors[0] != values.size:
            angles = (np.arange(values.size) / values.size) * 2.0 * np.pi - np.pi / 2.0
            self._unit_vectors = (values.size, np.cos(angles), np.sin(angles))
        _, cos_a, sin_a = self._unit_vectors

        radii = hub + (rim - hub) * np.clip(values, 0.0, 1.0)
        xs = centre.x() + cos_a * radii
        ys = centre.y() + sin_a * radii
        path = _closed_spline([QPointF(float(x), float(y)) for x, y in zip(xs, ys)])

        if key is not None:
            self._path_cache[key] = path
            if len(self._path_cache) > PERSISTENCE + 4:
                self._path_cache.pop(next(iter(self._path_cache)))
        return path

    def _draw_persistence(self, painter: QPainter, centre: QPointF, hub: float,
                          rim: float) -> None:
        if len(self._history) < 2:
            return
        painter.setBrush(Qt.NoBrush)
        total = len(self._history)
        for index, (serial, frame) in enumerate(self._history[:-1]):
            age = (total - index) / float(total)
            style = lcd.active()
            colour = QColor(style.ink) if style is not None else QColor(self._colours.lit)
            colour.setAlphaF(max(0.0, (0.30 if style is not None else 0.20) * (1.0 - age) ** 1.6))
            painter.setPen(QPen(colour, 1.0))
            painter.drawPath(
                self._trace_path(centre, frame, hub, rim, key=("p", serial))
            )

    def _draw_trace(self, painter: QPainter, centre: QPointF, hub: float,
                    rim: float) -> None:
        path = self._trace_path(centre, self._ring, hub, rim, key=("t", self._serial))
        style = lcd.active()
        if style is not None:
            self._draw_trace_lcd(painter, centre, hub, rim, path, style)
            return

        # Filled body, brighter where the trace reaches further out.
        fill = QRadialGradient(centre, rim)
        inner = QColor(self._colours.lit)
        inner.setAlpha(70)
        outer_colour = QColor(self._colours.lit)
        outer_colour.setAlpha(16)
        fill.setColorAt(0.0, inner)
        fill.setColorAt(1.0, outer_colour)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawPath(path)

        # Beam: a wide soft pass under a tight bright one.
        painter.setBrush(Qt.NoBrush)
        halo = QColor(self._colours.lit)
        halo.setAlpha(70)
        painter.setPen(QPen(halo, 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)

        painter.setPen(QPen(self._colours.core, 1.5, Qt.SolidLine, Qt.RoundCap,
                            Qt.RoundJoin))
        painter.drawPath(path)

        # Max-hold outline
        hold = QColor(self._colours.lit).lighter(130)
        hold.setAlpha(110)
        painter.setPen(QPen(hold, 1.0, Qt.DotLine))
        painter.drawPath(
            self._trace_path(centre, self._hold, hub, rim, key=("h", self._serial))
        )

    def _draw_trace_lcd(self, painter: QPainter, centre: QPointF, hub: float, rim: float,
                        path: QPainterPath, style: "lcd.DisplayStyle") -> None:
        """The trace printed in ink: a light tint inside, a crisp line with its shadow
        on the reflector, and a glow only where the style has one (white on blue)."""
        fill = QRadialGradient(centre, rim)
        fill.setColorAt(0.0, lcd.ink_colour(style, 0.18))
        fill.setColorAt(1.0, lcd.ink_colour(style, 0.05))
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawPath(path)
        painter.setBrush(Qt.NoBrush)
        if style.shadow > 0:
            painter.save()
            painter.translate(1.2, 1.5)
            painter.setPen(QPen(QColor(0, 0, 0, int(255 * style.shadow)), 1.8, Qt.SolidLine,
                                Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
            painter.restore()
        if style.glow > 0:
            painter.setPen(QPen(lcd.ink_colour(style, 0.25), 4.0, Qt.SolidLine, Qt.RoundCap,
                                Qt.RoundJoin))
            painter.drawPath(path)
        painter.setPen(QPen(lcd.ink_colour(style), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)
        painter.setPen(QPen(lcd.ink_colour(style, 0.4), 1.0, Qt.DotLine))
        painter.drawPath(
            self._trace_path(centre, self._hold, hub, rim, key=("h", self._serial))
        )

    def _draw_markers(self, painter: QPainter, centre: QPointF, hub: float,
                      rim: float) -> None:
        if not self._markers:
            return
        painter.setPen(Qt.NoPen)
        style = lcd.active()
        if style is not None:
            # Printed dots, no bloom.
            for turns, level, _label in self._markers:
                point = self._point(centre, turns, self._radius(level, hub, rim))
                if style.shadow > 0:
                    painter.setBrush(QColor(0, 0, 0, int(255 * style.shadow)))
                    painter.drawEllipse(point + QPointF(1.0, 1.2), 3.2, 3.2)
                painter.setBrush(lcd.ink_colour(style))
                painter.drawEllipse(point, 3.2, 3.2)
            return
        for turns, level, label in self._markers:
            radius = self._radius(level, hub, rim)
            point = self._point(centre, turns, radius)

            glow = QRadialGradient(point, 11)
            bright = QColor(self._colours.core)
            bright.setAlpha(150)
            faded = QColor(self._colours.core)
            faded.setAlpha(0)
            glow.setColorAt(0.0, bright)
            glow.setColorAt(1.0, faded)
            painter.setBrush(glow)
            painter.drawEllipse(point, 11, 11)

            painter.setBrush(QColor(255, 245, 235))
            painter.drawEllipse(point, 2.4, 2.4)
            del label

    def _draw_labels(self, painter: QPainter, centre: QPointF, glass: float,
                     outer: float) -> None:
        """Note names silkscreened on the bezel.

        Deliberately *not* the segment font: real gear prints its legends on the panel
        and saves the LED face for readouts, and twelve tiny segment words around a
        ring would be unreadable anyway.
        """
        radius = (glass + outer) / 2.0
        size = max(9, int(outer * 0.062))
        naturals = ui_font(size, bold=True, letter_spacing=8)
        accidentals = ui_font(max(8, size - 1), bold=False, letter_spacing=8)

        for semitone, name in enumerate(NOTE_LABELS):
            point = self._point(centre, semitone / 12.0, radius)
            box = QRectF(point.x() - 22, point.y() - 12, 44, 24)
            sharp = "#" in name

            painter.setFont(accidentals if sharp else naturals)
            if self._palette.style == "officina":
                painter.setPen(QColor(255, 255, 255, 26))
                painter.drawText(box.translated(0, 1), Qt.AlignCenter, name)
                painter.setPen(
                    QColor("#7d716a") if sharp else QColor("#cfc3ba")
                )
            else:
                painter.setPen(self._palette.label_dim if sharp else self._palette.label)
            painter.drawText(box, Qt.AlignCenter, name)

    def _draw_hub(self, painter: QPainter, centre: QPointF, hub: float) -> None:
        painter.setPen(Qt.NoPen)
        style = lcd.active()
        well = QRadialGradient(centre, hub)
        if style is not None:
            # A clear window in the print, so the digits sit on bare panel.
            well.setColorAt(0.0, QColor(style.panel_bottom))
            well.setColorAt(1.0, QColor(style.panel_top))
        else:
            well.setColorAt(0.0, QColor(0, 0, 0, 210))
            well.setColorAt(1.0, QColor(0, 0, 0, 90))
        painter.setBrush(well)
        painter.drawEllipse(centre, hub, hub)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(self._line(26) if style is None else lcd.ink_colour(style, 0.45), 1))
        painter.drawEllipse(centre, hub, hub)

        # Octave above, tuning offset below, both as real LED text.
        ratio = self.devicePixelRatioF()
        octave = render_segment_text(
            self._octave_label[:4],
            max(9, int(hub * 0.62)),
            self._colours.lit,
            ghost=self._colours.ghost,
            device_pixel_ratio=ratio,
        )
        painter.drawPixmap(
            QPointF(
                centre.x() - octave.width() / ratio / 2,
                centre.y() - hub * 0.62,
            ),
            octave,
        )

        cents = "---" if self._silent else f"{self._tuning_cents:+.0f}".rjust(3)
        offset = render_segment_text(
            cents,
            max(8, int(hub * 0.44)),
            self._colours.lit,
            ghost=self._colours.ghost,
            device_pixel_ratio=ratio,
        )
        painter.drawPixmap(
            QPointF(
                centre.x() - offset.width() / ratio / 2,
                centre.y() + hub * 0.06,
            ),
            offset,
        )

        painter.setFont(ui_font(max(7, int(hub * 0.20)), letter_spacing=30))
        style = lcd.active()
        painter.setPen(lcd.ink_colour(style, 0.6) if style is not None
                       else QColor(self._palette.label_dim))
        painter.drawText(
            QRectF(centre.x() - hub, centre.y() + hub * 0.56, hub * 2, hub * 0.4),
            Qt.AlignCenter,
            "CENTS",
        )

    def _draw_glass(self, painter: QPainter, centre: QPointF, glass: float) -> None:
        """Reflection across the tube face, and a vignette at its edge."""
        sheen = QConicalGradient(centre, 128.0)
        sheen.setColorAt(0.00, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.10, QColor(255, 255, 255, 11))
        sheen.setColorAt(0.20, QColor(255, 255, 255, 0))
        sheen.setColorAt(1.00, QColor(255, 255, 255, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(sheen)
        painter.drawEllipse(centre, glass, glass)

        vignette = QRadialGradient(centre, glass)
        vignette.setColorAt(0.70, QColor(0, 0, 0, 0))
        vignette.setColorAt(1.00, QColor(0, 0, 0, 45 if lcd.active() is not None else 120))
        painter.setBrush(vignette)
        painter.drawEllipse(centre, glass, glass)


#: Width of the scope's one side column: its controls on top, its readouts below.
SIDE_COLUMN = 118



class ScopePage(QWidget):
    """The tube, with one compact column beside it: controls on top, readouts below.

    The tube is kept square at the page's full height (see resizeEvent), so the page is
    exactly as wide as it needs to be and the analyser can put the key, tempo and chord
    readouts in the width that's left instead of leaving it empty."""

    octaveChanged = Signal(int)
    fineToggled = Signal(bool)
    #: The width this page wants at its current height; the analyser sizes it to that.
    widthWanted = Signal(int)

    def __init__(
        self,
        palette: Palette | None = None,
        colours: LEDColours | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._octave = 0  # 0 = every octave folded together
        self._last_octave = 4  # stepper value to show (dimmed) while ALL is on

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.scope = TuningScope(palette=self._palette, colours=colours)
        layout.addWidget(self.scope, 0)
        layout.addWidget(self._build_column(), 0)
        self._refresh_octave_labels()

    def preferredWidth(self, height: int) -> int:
        """How wide the page wants to be at a given height: a square tube plus its column."""
        return max(TUBE_MIN, height) + self.layout().spacing() + SIDE_COLUMN

    def minimumSizeHint(self) -> QSize:
        # The tube is pinned to its current size while laid out (resizeEvent), which
        # would otherwise report today's size as the minimum and never let it shrink.
        column = self.layout().itemAt(1).widget()
        return QSize(TUBE_MIN + self.layout().spacing() + SIDE_COLUMN,
                     max(TUBE_MIN, column.minimumSizeHint().height()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        side = max(TUBE_MIN,
                   min(self.height(), self.width() - self.layout().spacing() - SIDE_COLUMN))
        self.scope.setFixedWidth(side)
        super().resizeEvent(event)
        wanted = self.preferredWidth(self.height())
        if wanted != self.width():
            self.widthWanted.emit(wanted)

    # ------------------------------------------------------------------ build

    def _caption(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setFont(ui_font(8, bold=True, letter_spacing=26))
        label.setStyleSheet(f"color: {self._palette.engraved.name()};")
        return label

    def _value(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setFont(ui_font(12, bold=True))
        label.setStyleSheet(f"color: {self._palette.label.name()};")
        return label

    def _fixed_line(self, label: QLabel) -> QLabel:
        """One line, never wrapping: a value changing length must not move anything."""
        label.setWordWrap(False)
        label.setFixedHeight(label.fontMetrics().height() + 2)
        return label

    def _build_column(self) -> QWidget:
        column = QWidget()
        column.setFixedWidth(SIDE_COLUMN)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(4)

        layout.addWidget(self._caption("octave"))
        stepper = QHBoxLayout()
        stepper.setSpacing(4)
        self.down_button = QPushButton("◀")
        self.up_button = QPushButton("▶")
        for button in (self.down_button, self.up_button):
            button.setFixedSize(26, 26)
            button.setFocusPolicy(Qt.NoFocus)
        self.octave_label = QLabel(f"C{self._last_octave}")
        self.octave_label.setAlignment(Qt.AlignCenter)
        self.octave_label.setFont(ui_font(13, bold=True))
        self.octave_label.setFixedHeight(26)
        self.down_button.clicked.connect(lambda: self.stepOctave(-1))
        self.up_button.clicked.connect(lambda: self.stepOctave(1))
        stepper.addWidget(self.down_button)
        stepper.addWidget(self.octave_label, 1)
        stepper.addWidget(self.up_button)
        layout.addLayout(stepper)

        toggles = QHBoxLayout()
        toggles.setSpacing(4)
        self.all_button = QPushButton("ALL")
        self.all_button.setCheckable(True)
        self.all_button.setFixedHeight(26)
        self.all_button.setFocusPolicy(Qt.NoFocus)
        self.all_button.setToolTip("Fold every octave together.")
        self.all_button.toggled.connect(self._on_all_toggled)
        toggles.addWidget(self.all_button, 1)
        self.fine_button = QPushButton("FINE")
        self.fine_button.setCheckable(True)
        self.fine_button.setFixedHeight(26)
        self.fine_button.setFocusPolicy(Qt.NoFocus)
        self.fine_button.setToolTip(
            "Double the analysis window. This sharpens only the low notes (below about "
            "200 Hz at 48 kHz); higher notes are just as sharp as before. The low end "
            "of the trace takes up to about a second and a half to follow a change."
        )
        self.fine_button.toggled.connect(self.fineToggled.emit)
        toggles.addWidget(self.fine_button, 1)
        layout.addLayout(toggles)

        # The small readouts fold away on a short screen (setCompact); the tube and
        # its octave controls always stay.
        self.readouts_block = QWidget()
        block = QVBoxLayout(self.readouts_block)
        block.setContentsMargins(0, 10, 0, 0)
        block.setSpacing(4)
        block.addWidget(self._caption("resolution"))
        self.resolution_label = self._fixed_line(self._value("—"))
        block.addWidget(self.resolution_label)
        block.addSpacing(6)
        block.addWidget(self._caption("window"))
        self.window_label = self._fixed_line(self._value("—"))
        block.addWidget(self.window_label)
        block.addSpacing(6)
        block.addWidget(self._caption("peak note"))
        self.peak_label = self._fixed_line(self._value("—"))
        block.addWidget(self.peak_label)
        layout.addWidget(self.readouts_block)
        layout.addStretch(1)
        return column

    def setCompact(self, compact: bool) -> None:
        self.readouts_block.setVisible(not compact)
        self.updateGeometry()

    # ----------------------------------------------------------------- state

    def octave(self) -> int:
        return self._octave

    def lastOctave(self) -> int:
        return self._last_octave

    def setLastOctave(self, octave: int) -> None:
        """Remember which octave the stepper should show (dimmed) while ALL is on."""
        octave = max(1, min(8, int(octave)))
        if octave == self._last_octave:
            return
        self._last_octave = octave
        if self._octave == 0:
            self._refresh_octave_labels()

    def setOctave(self, octave: int) -> None:
        octave = max(0, min(8, int(octave)))
        if octave:
            self._last_octave = octave
        if octave == self._octave:
            self._refresh_octave_labels()
            return
        self._octave = octave
        self._refresh_octave_labels()
        self.octaveChanged.emit(octave)

    def stepOctave(self, delta: int) -> None:
        # Stepping always turns ALL off and moves from the octave currently shown
        # (the last pick, while ALL was on), clamped to the 1..8 stepper range.
        shown = self._last_octave if self._octave == 0 else self._octave
        self.setOctave(max(1, min(8, shown + delta)))

    def setFine(self, fine: bool) -> None:
        if self.fine_button.isChecked() != fine:
            self.fine_button.setChecked(fine)

    def _on_all_toggled(self, checked: bool) -> None:
        self.setOctave(0 if checked else self._last_octave)

    def _sync_all_button(self) -> None:
        checked = self._octave == 0
        if self.all_button.isChecked() != checked:
            self.all_button.blockSignals(True)
            self.all_button.setChecked(checked)
            self.all_button.blockSignals(False)

    def _refresh_octave_labels(self) -> None:
        shown = self._last_octave if self._octave == 0 else self._octave
        self.octave_label.setText(f"C{shown}")
        self.octave_label.setStyleSheet(
            f"color: {(self._palette.label_dim if self._octave == 0 else self._palette.label).name()};"
            f"background: {self._palette.field_bg.name()};"
            f" border: 1px solid {self._palette.field_border.name()}; border-radius: 3px;"
        )
        self.scope.setOctaveLabel("ALL" if self._octave == 0 else f"C{self._octave}")
        if self._octave == 0:
            # Both buttons still act (they turn ALL off), even at a shown edge.
            self.down_button.setEnabled(True)
            self.up_button.setEnabled(True)
        else:
            self.down_button.setEnabled(self._octave > 1)
            self.up_button.setEnabled(self._octave < 8)
        # What the stepper means lives in its tooltip: a hint line under it changed
        # length with the octave, wrapped, and shoved the column around.
        self.octave_label.setToolTip(
            "All octaves folded together -- pick one to look at just that octave."
            if self._octave == 0
            else f"C{self._octave} to B{self._octave} only."
        )
        self._sync_all_button()

    def setStatus(
        self, resolution_cents: float, window_seconds: float, peak: str
    ) -> None:
        if resolution_cents > 0:
            where = "C4" if self._octave == 0 else f"C{self._octave}"
            self.resolution_label.setText(f"{resolution_cents:.0f} ¢ at {where}")
        else:
            self.resolution_label.setText("—")
        self.window_label.setText(
            f"{window_seconds:.2f} s" if window_seconds > 0 else "—"
        )
        self.peak_label.setText(peak or "—")


def _resample_circular(values: np.ndarray, count: int) -> np.ndarray:
    """Resample a periodic array to `count` points."""
    if values.size == 0:
        return np.zeros(count, dtype=np.float32)
    source = np.arange(values.size + 1, dtype=np.float64) / values.size
    wrapped = np.concatenate([values, values[:1]])
    target = np.arange(count, dtype=np.float64) / count
    return np.interp(target, source, wrapped).astype(np.float32)


def _closed_spline(points: list[QPointF], tension: float = 0.32) -> QPainterPath:
    """Catmull-Rom through every point, emitted as a closed cubic path."""
    path = QPainterPath()
    count = len(points)
    if count < 3:
        return path

    path.moveTo(points[0])
    for index in range(count):
        p0 = points[(index - 1) % count]
        p1 = points[index]
        p2 = points[(index + 1) % count]
        p3 = points[(index + 2) % count]
        control1 = QPointF(
            p1.x() + (p2.x() - p0.x()) * tension / 3.0,
            p1.y() + (p2.y() - p0.y()) * tension / 3.0,
        )
        control2 = QPointF(
            p2.x() - (p3.x() - p1.x()) * tension / 3.0,
            p2.y() - (p3.y() - p1.y()) * tension / 3.0,
        )
        path.cubicTo(control1, control2, p2)
    path.closeSubpath()
    return path
