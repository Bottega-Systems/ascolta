"""The quick tour: Tubo shows you round, one stop at a time.

An overlay across the whole window dims everything except a spotlight on the thing
being explained. Tubo stands beside a speech bubble and points at it. The spotlight
glides from stop to stop. Keys: Right/Enter next, Left back, Esc ends it.

It is optional and short: offered once on first launch ("Not now" is one click), and
always available from the ? button, F1, and Settings > About.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme import ui_font
from .widgets import lcd, tubo

TUBO_W, TUBO_H = 118, 168
BUBBLE_W = 390


def _stops(win) -> list[tuple[str, str, list]]:
    """(title, text, targets). Targets are widgets; the spotlight covers them all.
    Built when the tour starts, so it names the keys and lengths actually set."""
    keys = win.settings.hotkeys
    reach = f"{win.catch_seconds:.0f}"
    officina = win.palette_.style == "officina"
    # The readouts are VFD tubes unless an LCD is showing (Giorno's own, or one picked).
    tubes = lcd.active() is None

    def up(widget, levels=1):
        for _ in range(levels):
            widget = widget.parentWidget() or widget
        return widget

    # The footer line in Notte and Giorno; the Stream health panel on the rack.
    if officina:
        health = win._health_values["Time left"].parentWidget()
    else:
        health = getattr(win, "health_summary", None)
    stops = [
        ("Ciao! I'm Tubo.",
         "Ascolta listens to anything your computer plays or hears, tells you what "
         "it's hearing, and records it. Want the one-minute tour?", []),
        ("What to listen to",
         "Pick a source: your speakers (anything playing, straight from Windows), a "
         "microphone, or a line in.", [win.device_combo if not officina else up(win.device_combo)]),
        ("Catch",
         f"Heard something good? Catch starts the take {reach} seconds in the past. "
         f"I'm always holding the last {reach} seconds for you."
         + (f" Key: {keys.catch}." if keys.catch else ""),
         [win.catch_button]),
        ("Record, pause, stop",
         "Or just record from now." + (
             " " + ", ".join(f"{key} {verb}" for key, verb in (
                 (keys.record, "records"), (keys.pause, "pauses"), (keys.stop, "stops")) if key)
             + "." if any((keys.record, keys.pause, keys.stop)) else ""), [win.record_button, win.pause_button, win.stop_button]),
        ("Levels",
         "Keep the peaks out of the red. If it clips, the CLIP lamp will tell on you. "
         "PRE is your gain; the guard nudges it down by itself to stop an over, and "
         "turns the lamp amber while it's holding on.",
         [win.meter, win.pre_encoder]),
        ("The analyser",
         "BARS is the spectrum. SCOPE shows the notes as a tuning scope, octave by "
         "octave.", [win.analyser_stack]),
        ("Key, tempo, chord",
         ("Read live, in my cousins the VFD tubes. " if tubes else
          "Read live, on a printed LCD: my VFD cousins have the day off. ")
         + "A small m means minor: F♯m is F-sharp minor.",
         [win.key_display.parentWidget(), win.bpm_display.parentWidget(),
          win.chord_display.parentWidget(), win.notes_display.parentWidget()]),
        ("Your takes",
         "Every take lands here, tagged with its key and tempo. Double-click to "
         "play it; right-click for the rest.", [win.library_list]),
        ("Time left",
         "How long you can keep recording before the disk fills, and whether the "
         "stream is healthy.", [health] if health is not None else []),
        ("Make it yours",
         "Mix your own face in Settings: a look, a glowing VFD or a printed LCD, "
         "colours, segments, even the circuit board. Plus how far Catch reaches, "
         "and every knob. Arrivederci!",
         [win.brand.settings_button]),
    ]
    return stops


class Tour(QWidget):
    finished = Signal()

    def __init__(self, win) -> None:
        super().__init__(win)
        self._win = win
        self._palette = win.palette_
        self._stops = _stops(win)
        self._index = 0
        self._spot = QRectF()
        self._spot_from = QRectF()
        self._spot_to = QRectF()
        self._typed = 0
        self._started = time.monotonic()
        self._blink_at = self._started + 2.5
        self._pose = tubo.Pose()
        self._tubo_pos = QPointF()
        self._tubo_to = QPointF()

        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setGeometry(win.rect())
        win.installEventFilter(self)

        self._slide = QVariantAnimation(self)
        self._slide.setDuration(320)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.valueChanged.connect(self._on_slide)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

        self._build_bubble()

    # ---------------------------------------------------------------- bubble

    def _build_bubble(self) -> None:
        p = self._palette
        self.bubble = QWidget(self)
        self.bubble.setFixedWidth(BUBBLE_W)
        self.bubble.setAttribute(Qt.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self.bubble)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(8)
        self.step_label = QLabel("")
        self.step_label.setFont(ui_font(10, letter_spacing=20))
        self.step_label.setStyleSheet(
            f"color: {p.trim.name()}; background: transparent; font-size: 11px; letter-spacing: 2px;")
        self.title_label = QLabel("")
        self.title_label.setFont(ui_font(17))
        # Sizes in the style sheet: the app's sheet pins every QWidget to 12 px.
        self.title_label.setStyleSheet(
            f"color: {p.label.name()}; background: transparent; font-size: 20px;")
        self.text_label = QLabel("")
        self.text_label.setWordWrap(True)
        self.text_label.setFont(ui_font(13))
        self.text_label.setMinimumHeight(70)
        self.text_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.text_label.setStyleSheet(
            f"color: {p.label.name()}; background: transparent; font-size: 14px;")
        for widget in (self.step_label, self.title_label, self.text_label):
            layout.addWidget(widget)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.skip_button = QPushButton("Not now")
        self.skip_button.clicked.connect(self.finish)
        self.back_button = QPushButton("Back")
        self.back_button.clicked.connect(self.back)
        self.next_button = QPushButton("Show me")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.next)
        row.addWidget(self.skip_button)
        row.addStretch(1)
        row.addWidget(self.back_button)
        row.addWidget(self.next_button)
        for button in (self.skip_button, self.back_button, self.next_button):
            button.setMinimumWidth(80)
            button.setFocusPolicy(Qt.NoFocus)
        layout.addLayout(row)

    # ----------------------------------------------------------------- flow

    def start(self) -> None:
        self.show()
        self.raise_()
        self.setFocus()
        self._timer.start(33)
        self._show_stop(0, animate=False)

    def next(self) -> None:
        if self._typed < len(self._stops[self._index][1]):
            self._typed = len(self._stops[self._index][1])  # finish the sentence first
            self._update_text()
            return
        if self._index + 1 >= len(self._stops):
            self.finish()
        else:
            self._show_stop(self._index + 1)

    def back(self) -> None:
        if self._index > 0:
            self._show_stop(self._index - 1)

    def finish(self) -> None:
        self._timer.stop()
        self._win.removeEventFilter(self)
        self.hide()
        self.deleteLater()
        self.finished.emit()

    def _show_stop(self, index: int, animate: bool = True) -> None:
        self._index = index
        title, text, targets = self._stops[index]
        count = len(self._stops) - 1
        self.step_label.setText("QUICK TOUR" if index == 0 else f"{index} OF {count}")
        self.title_label.setText(title)
        self._typed = 0
        self._update_text()
        self.skip_button.setText("Not now" if index == 0 else "End tour")
        self.back_button.setVisible(index > 0)
        self.next_button.setText(
            "Show me" if index == 0 else ("Finish" if index == count else "Next")
        )
        self.bubble.adjustSize()

        target = self._target_rect(targets)
        self._spot_from = QRectF(self._spot) if animate and not self._spot.isNull() else target
        self._spot_to = target
        self._place(target)
        if animate:
            self._slide.stop()
            self._slide.start()
        else:
            self._spot = target
            self._tubo_pos = QPointF(self._tubo_to)
        self._pose.wave = 1.0 if index in (0, count) else 0.0
        self.update()

    def _target_rect(self, targets) -> QRectF:
        rect = QRect()
        for widget in targets:
            if widget is None or not widget.isVisible():
                continue
            top_left = widget.mapTo(self._win, QPoint(0, 0))
            rect = rect.united(QRect(top_left, widget.size()))
        return QRectF(rect.adjusted(-8, -8, 8, 8)) if not rect.isNull() else QRectF()

    def _place(self, target: QRectF) -> None:
        """Bubble and Tubo beside the spotlight, on whichever side has room."""
        w, h = self.width(), self.height()
        bw, bh = BUBBLE_W, max(170, self.bubble.sizeHint().height())
        group_w = bw + TUBO_W + 6
        if target.isNull():
            x = (w - group_w) / 2
            y = (h - bh) / 2
        else:
            room_right = w - target.right()
            room_left = target.left()
            if room_right >= group_w + 24:
                x = target.right() + 18
            elif room_left >= group_w + 24:
                x = target.left() - 18 - group_w
            else:
                x = min(max(16, target.center().x() - group_w / 2), w - group_w - 16)
            if room_right >= group_w + 24 or room_left >= group_w + 24:
                y = min(max(16, target.center().y() - bh / 2), h - bh - TUBO_H * 0.2 - 16)
            elif target.bottom() + bh + 30 < h:
                y = target.bottom() + 20
            else:
                y = max(16, target.top() - bh - 20)
        self.bubble.move(int(x + TUBO_W + 6), int(y))
        # His feet level with the bottom of the bubble, so he never stands on the
        # spotlight when the bubble sits above it.
        self._tubo_to = QPointF(x, y + bh - TUBO_H + 4)

    # ------------------------------------------------------------ animation

    def _on_slide(self, value) -> None:
        t = float(value)
        a, b = self._spot_from, self._spot_to
        if a.isNull() or b.isNull():
            self._spot = b
        else:
            self._spot = QRectF(
                a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t,
                a.width() + (b.width() - a.width()) * t,
                a.height() + (b.height() - a.height()) * t,
            )
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        pose = self._pose
        pose.t = now - self._started
        pose.glow = min(1.0, pose.t / 0.6)            # he warms up, like a real tube
        # Blink every few seconds.
        if now >= self._blink_at:
            phase = (now - self._blink_at) / 0.16
            pose.blink = math.sin(min(1.0, phase) * math.pi)
            if phase >= 1.0:
                pose.blink = 0.0
                self._blink_at = now + 2.5 + (hash(int(now)) % 30) / 10.0
        # Type the text out; talk while typing.
        text = self._stops[self._index][1]
        if self._typed < len(text):
            self._typed = min(len(text), self._typed + 3)
            self._update_text()
            pose.talk = 0.5 + 0.5 * abs(math.sin(pose.t * 14))
        else:
            pose.talk = max(0.0, pose.talk - 0.2)
        if pose.wave > 0 and self._index not in (0, len(self._stops) - 1):
            pose.wave = 0.0
        # Point at the spotlight.
        centre = self._spot_to.center() if not self._spot_to.isNull() else None
        tubo_centre = QPointF(self._tubo_pos.x() + TUBO_W / 2, self._tubo_pos.y() + TUBO_H * 0.6)
        if centre is not None and pose.wave == 0:
            pose.point = math.degrees(math.atan2(centre.y() - tubo_centre.y(),
                                                 centre.x() - tubo_centre.x()))
        else:
            pose.point = None
        # Glide to his spot.
        self._tubo_pos += (self._tubo_to - self._tubo_pos) * 0.25
        self.update()

    def _update_text(self) -> None:
        text = self._stops[self._index][1]
        self.text_label.setText(text[: self._typed])

    # ---------------------------------------------------------------- events

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if obj is self._win and event.type() == QEvent.Resize:
            self.setGeometry(self._win.rect())
            _t, _x, targets = self._stops[self._index]
            target = self._target_rect(targets)
            self._spot = self._spot_to = target
            self._place(target)
        return False

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.next()
        elif key == Qt.Key_Left:
            self.back()
        elif key == Qt.Key_Escape:
            self.finish()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        event.accept()  # the app underneath waits while the tour is up

    # ----------------------------------------------------------------- paint

    def paintEvent(self, event) -> None:  # noqa: N802
        p = self._palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # Dim everything but the spotlight.
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        if not self._spot.isNull():
            hole = QPainterPath()
            hole.addRoundedRect(self._spot, 12, 12)
            shade = shade.subtracted(hole)
        painter.fillPath(shade, QColor(6, 8, 8, 168 if p.style != "giorno" else 140))
        if not self._spot.isNull():
            for grow, alpha in ((6, 40), (3, 80)):
                painter.setPen(QPen(QColor(p.accent.lit.red(), p.accent.lit.green(),
                                           p.accent.lit.blue(), alpha), 3))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(self._spot.adjusted(-grow, -grow, grow, grow), 14, 14)
            painter.setPen(QPen(p.trim, 1.6))
            painter.drawRoundedRect(self._spot, 12, 12)

        # The speech bubble, with its tail towards Tubo.
        bubble = QRectF(self.bubble.geometry())
        path = QPainterPath()
        path.addRoundedRect(bubble, 14, 14)
        tail = QPainterPath()
        ty = min(bubble.bottom() - 30, bubble.top() + bubble.height() * 0.62)
        tail.moveTo(bubble.left() + 1, ty - 10)
        tail.lineTo(bubble.left() - 14, ty + 6)
        tail.lineTo(bubble.left() + 1, ty + 8)
        tail.closeSubpath()
        path = path.united(tail)
        painter.setPen(QPen(p.hairline, 1.2))
        painter.setBrush(p.panel)
        painter.drawPath(path)

        tubo.paint(painter, QRectF(self._tubo_pos.x(), self._tubo_pos.y(), TUBO_W, TUBO_H),
                   self._pose, glow=QColor(p.accent.lit))
        painter.end()
