"""LED ladder meters: stereo VU and the spectrum analyzer."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import lcd
from ..theme import Palette, glass_wash, palette_for, ui_font


class _LcdInk:
    """A meter's colours on an LCD: one ink, as on a real LCD bar graph."""

    def __init__(self, style: "lcd.DisplayStyle") -> None:
        self.on = lcd.ink_colour(style)
        self.off = lcd.ink_colour(style, max(0.07, style.ghost * 1.5))
        self.peak = lcd.ink_colour(style, 0.55)
        self.label = lcd.ink_colour(style, 0.72)
        self.tick = lcd.ink_colour(style, 0.35)
        self.shadow = QColor(0, 0, 0, int(255 * style.shadow)) if style.shadow > 0 else None


def _ladder_colour(position: float, palette: Palette) -> QColor:
    """Colour of a segment at 0..1 up the ladder."""
    if position >= 0.94:
        return palette.meter_clip
    if position >= 0.82:
        return palette.meter_high
    if position >= 0.62:
        return palette.meter_mid
    return palette.meter_low


def _cells(
    start: float, span: float, count: int, gap: float, ratio: float
) -> list[tuple[float, float]]:
    """Positions and sizes for `count` LEDs across `span`, on whole device pixels.

    Dividing a span into fractional cells and letting the rasteriser round each one
    independently is what makes a few LEDs in a ladder look fused together: two
    neighbours whose edges happen to round the same way leave a gap of zero, while the
    pair next to them get two pixels. At a 6.37-pixel cell width roughly one boundary
    in three lands badly, which is exactly often enough to notice and rare enough to
    look like a rendering bug rather than a layout one.

    Rounding the *cumulative* edge rather than each width makes every gap identical by
    construction, because each cell ends where the next one begins minus the gap. Cell
    widths then vary by a single device pixel, which nobody can see -- and that is the
    right trade: a 5% difference in the width of one LED is invisible, a missing gap
    merges two of them into one.

    Everything is computed in device pixels and converted back, so this stays exact on
    a 125% or 150% display where whole logical pixels are not whole physical ones.
    """
    unit = 1.0 / max(ratio, 0.01)
    origin = round(start * ratio)
    total = round(span * ratio)
    gap_px = max(1, int(round(gap * ratio)))
    if count <= 0 or total <= 0:
        return []
    # Not enough room for the gaps: drop them rather than emit negative widths.
    if total < count * (gap_px + 1):
        gap_px = 0

    pitch = (total + gap_px) / count
    out: list[tuple[float, float]] = []
    for index in range(count):
        edge = origin + int(round(index * pitch))
        following = origin + int(round((index + 1) * pitch)) - gap_px
        out.append((edge * unit, max(1, following - edge) * unit))
    return out


def _dim(colour: QColor, factor: float = 0.16) -> QColor:
    faded = QColor(colour)
    faded.setRed(int(colour.red() * factor))
    faded.setGreen(int(colour.green() * factor))
    faded.setBlue(int(colour.blue() * factor))
    return faded


class LadderMeter(QWidget):
    """Horizontal stereo level meter drawn as discrete LED segments."""

    SCALE_MARKS = (-60, -40, -30, -20, -12, -6, -3, 0)

    def __init__(
        self,
        channels: int = 2,
        segments: int = 44,
        floor_db: float = -60.0,
        palette: Palette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._channels = max(1, channels)
        self._segments = max(8, segments)
        self._floor = float(floor_db)

        self._levels = np.zeros(self._channels, dtype=np.float32)
        self._peaks = np.zeros(self._channels, dtype=np.float32)
        self._peak_age = np.zeros(self._channels, dtype=np.float32)
        self._clip_age = 0.0

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(220)

    def sizeHint(self) -> QSize:
        return QSize(360, 16 * self._channels + 16)

    def reset(self) -> None:
        self._levels[:] = 0.0
        self._peaks[:] = 0.0
        self._peak_age[:] = 0.0
        self._clip_age = 0.0
        self.update()

    def setLevels(self, peaks: tuple[float, ...], dt: float = 0.033) -> None:
        """Feed linear 0..1 peak values, one per channel."""
        for index in range(self._channels):
            value = peaks[index] if index < len(peaks) else 0.0
            normalised = self._to_scale(value)
            current = float(self._levels[index])
            # Instant attack, ballistic release, as on a hardware meter.
            if normalised >= current:
                current = normalised
            else:
                current = max(normalised, current - dt * 1.55)
            self._levels[index] = current

            if current >= self._peaks[index]:
                self._peaks[index] = current
                self._peak_age[index] = 0.0
            else:
                self._peak_age[index] += dt
                if self._peak_age[index] > 1.4:
                    self._peaks[index] = max(current, self._peaks[index] - dt * 0.75)

            if value >= 0.999:
                self._clip_age = 1.6
        if self._clip_age > 0:
            self._clip_age = max(0.0, self._clip_age - dt)
        self.update()

    def _to_scale(self, linear: float) -> float:
        if not linear > 1e-6:  # silence, and NaN, which must not read as full scale
            return 0.0
        db = 20.0 * math.log10(min(1.0, linear))
        return max(0.0, min(1.0, (db - self._floor) / (0.0 - self._floor)))

    @property
    def clipping(self) -> bool:
        return self._clip_age > 0

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        rect = QRectF(self.rect())

        style = lcd.active()
        ink = _LcdInk(style) if style is not None else None
        if ink is not None:
            # An LCD bar graph: the whole meter is one printed panel.
            lcd.paint_panel(painter, rect, style, bezel=2.0)
        else:
            painter.fillRect(rect, self._palette.recess)
            painter.setPen(QPen(QColor(0, 0, 0, 180), 1))
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        ratio = self.devicePixelRatioF()
        scale_height = 11.0
        usable = rect.height() - scale_height - 4
        left = 22.0
        right = rect.width() - 6.0
        width = right - left

        columns = _cells(left, width, self._segments, 1.0, ratio)
        bars = _cells(3.0, max(1.0, usable - 3.0), self._channels, 3.0, ratio)
        if not columns or not bars:
            painter.end()
            return

        painter.setFont(ui_font(8, bold=True))
        for index in range(self._channels):
            top, bar_height = bars[index]
            painter.setPen(ink.label if ink is not None else self._palette.label_dim)
            painter.drawText(
                QRectF(2, top, 16, bar_height),
                Qt.AlignLeft | Qt.AlignVCenter,
                "LR"[index] if index < 2 else str(index + 1),
            )

            level = float(self._levels[index])
            peak = float(self._peaks[index])
            lit_count = int(round(level * self._segments))
            peak_index = int(round(peak * self._segments)) - 1

            on_rects: dict[int, list[QRectF]] = {}
            off_rects: list[QRectF] = []
            for segment in range(self._segments):
                position = (segment + 1) / self._segments
                x, segment_width = columns[segment]
                cell = QRectF(x, top, segment_width, bar_height)
                if segment < lit_count or segment == peak_index:
                    colour = ink.on if ink is not None else _ladder_colour(position, self._palette)
                    on_rects.setdefault(colour.rgba(), []).append(cell)
                else:
                    off_rects.append(cell)

            painter.setPen(Qt.NoPen)
            if off_rects:
                painter.setBrush(ink.off if ink is not None else self._palette.meter_off)
                painter.drawRects(off_rects)
            if ink is not None and ink.shadow is not None:
                painter.setBrush(ink.shadow)
                for cells in on_rects.values():
                    painter.drawRects([cell.translated(1, 1) for cell in cells])
            for rgba, cells in on_rects.items():
                painter.setBrush(QColor.fromRgba(rgba))
                painter.drawRects(cells)

        # dB legend
        label = ink.label if ink is not None else self._palette.label_dim
        painter.setPen(label)
        painter.setFont(ui_font(8))
        base = rect.height() - scale_height
        for mark in self.SCALE_MARKS:
            fraction = (mark - self._floor) / (0.0 - self._floor)
            if fraction < 0:
                continue
            x = left + fraction * width
            painter.setPen(ink.tick if ink is not None else QColor(255, 255, 255, 30))
            painter.drawLine(QPointF(x, base), QPointF(x, base + 3))
            painter.setPen(label)
            painter.drawText(
                QRectF(x - 14, base + 2, 28, scale_height),
                Qt.AlignHCenter | Qt.AlignTop,
                str(mark),
            )
        painter.end()


class SpectrumMeter(QWidget):
    """Log-spaced spectrum analyzer drawn as a wall of LED segments."""

    def __init__(
        self,
        bands: int = 31,
        segments: int = 26,
        palette: Palette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or palette_for()
        self._bands = max(4, bands)
        self._segments = max(6, segments)
        self._values = np.zeros(self._bands, dtype=np.float32)
        self._peaks = np.zeros(self._bands, dtype=np.float32)
        self._labels: list[str] = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # Low enough for a 720-line laptop; the bars fill whatever height they're given.
        self.setMinimumHeight(100)

    def sizeHint(self) -> QSize:
        return QSize(620, 220)

    def setBandCount(self, bands: int, labels: list[str] | None = None) -> None:
        bands = max(4, int(bands))
        if bands != self._bands:
            self._bands = bands
            self._values = np.zeros(bands, dtype=np.float32)
            self._peaks = np.zeros(bands, dtype=np.float32)
        if labels is not None:
            self._labels = labels

    def setLabels(self, labels: list[str]) -> None:
        self._labels = labels
        self.update()

    def reset(self) -> None:
        self._values[:] = 0.0
        self._peaks[:] = 0.0
        self.update()

    def setSpectrum(self, values: np.ndarray, peaks: np.ndarray | None = None) -> None:
        if values.size != self._bands:
            self.setBandCount(int(values.size))
        # A NaN band would reach int(round(...)) in paintEvent and abort the process.
        values = np.nan_to_num(np.asarray(values, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
        self._values = np.clip(values, 0.0, 1.0).astype(np.float32)
        if peaks is not None and peaks.size == self._bands:
            peaks = np.nan_to_num(np.asarray(peaks, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
            self._peaks = np.clip(peaks, 0.0, 1.0).astype(np.float32)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        rect = QRectF(self.rect())

        style = lcd.active()
        ink = _LcdInk(style) if style is not None else None
        if ink is not None:
            lcd.paint_panel(painter, rect, style, bezel=3.0)
        else:
            painter.fillRect(rect, self._palette.accent.glass)
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        ratio = self.devicePixelRatioF()
        label_height = 13.0 if self._labels else 2.0
        top = 6.0
        bottom = rect.height() - label_height - 4
        left = 6.0
        right = rect.width() - 6.0

        # Both axes need snapping here: fractional column widths fuse neighbouring
        # bands side to side, fractional row heights fuse segments within a band
        # vertically, and the second one is easier to miss because it only shows up
        # where a bar happens to be tall enough to reach that row.
        columns = _cells(left, right - left, self._bands, 2.0, ratio)
        rows = _cells(top, bottom - top, self._segments, 1.0, ratio)
        if not columns or not rows:
            painter.end()
            return

        on_rects: dict[int, list[QRectF]] = {}
        off_rects: list[QRectF] = []
        peak_rects: list[QRectF] = []

        for band in range(self._bands):
            x, column_width = columns[band]
            value = float(self._values[band])
            peak = float(self._peaks[band])
            lit = int(round(value * self._segments))
            peak_index = int(round(peak * self._segments)) - 1

            for segment in range(self._segments):
                position = (segment + 1) / self._segments
                # Segment 0 is the bottom of the bar, rows are laid out downwards.
                y, segment_height = rows[self._segments - 1 - segment]
                cell = QRectF(x, y, column_width, segment_height)
                if segment < lit:
                    colour = ink.on if ink is not None else _ladder_colour(position, self._palette)
                    on_rects.setdefault(colour.rgba(), []).append(cell)
                elif segment == peak_index:
                    peak_rects.append(cell)
                else:
                    off_rects.append(cell)

        painter.setPen(Qt.NoPen)
        if off_rects:
            painter.setBrush(ink.off if ink is not None else self._palette.meter_off)
            painter.drawRects(off_rects)
        if ink is not None and ink.shadow is not None:
            painter.setBrush(ink.shadow)
            for cells in on_rects.values():
                painter.drawRects([cell.translated(1, 1) for cell in cells])
        for rgba, cells in on_rects.items():
            painter.setBrush(QColor.fromRgba(rgba))
            painter.drawRects(cells)
        if peak_rects:
            painter.setBrush(ink.peak if ink is not None else QColor(235, 228, 215, 190))
            painter.drawRects(peak_rects)

        if self._labels:
            painter.setPen(ink.label if ink is not None else self._palette.label_dim)
            painter.setFont(ui_font(8))
            step = max(1, self._bands // 12)
            for band in range(0, self._bands, step):
                if band >= len(self._labels):
                    break
                x, column_width = columns[band]
                painter.drawText(
                    QRectF(x - 12, bottom + 3, column_width + 24, label_height),
                    Qt.AlignHCenter | Qt.AlignTop,
                    self._labels[band],
                )

        if ink is None:
            # (An LCD panel already carries its own sheen.)
            painter.setPen(Qt.NoPen)
            painter.setBrush(glass_wash(rect, self._palette))
            painter.drawRect(rect)
        painter.end()
