"""The start-up screen: the mark warms up, turns to its inversion, and breathes.

Three claims from the mark's thesis ("The Ascolta Field"), animated:

- 505 nanometres: the tube warms up. The filament glows orange, then the phosphor
  catches, with a flicker, and the glow blooms in behind the line.
- Rotated 150 degrees, the mark becomes its own inversion: a ghost of the trace turns
  150 degrees until its fifth lands exactly on the root (the same two notes, read as
  a fourth). A brass arc on the ring shows how far it has turned, and the two notes
  bloom where they meet.
- The mark breathes: one slow breath once it settles, then a gentle one while the
  window gets ready.

Underneath, a VFD dot-matrix readout types out a tip or, now and then, a quip.

The screen stays up at least four seconds, so the tip can be read on a fast
computer, and the main window is built behind it at about two seconds (a moment the
animation is calm, since building blocks the event loop). A click or a key skips the
rest once the window is ready. Settings -> Display turns it off.

Frame zero is also the exe's bootloader splash (tools/make_assets.py), so the
hand-over from the bootloader to this window is seamless.
"""

from __future__ import annotations

import math
import random

from PySide6.QtCore import QElapsedTimer, QEventLoop, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import mark
from .widgets import lcd

WIDTH, HEIGHT = 520, 360
#: The animation proper; after it, a calm idle until MINIMUM.
ANIMATION = 1.9
#: When the main window is built (the event loop freezes while it is).
BUILD_AT = 1.95
#: The screen stays up at least this long, so the tip can be read.
MINIMUM = 4.0
#: The readout: two lines of this many characters.
COLUMNS, LINES = 40, 2

#: Tips: short, true, and useful. "{catch}" etc. are the user's own hotkeys.
TIPS = (
    "{catch} is Catch: the take starts {reach} s ago, so you never miss the moment.",
    "Heard something great? Press {catch}. It has the last {reach} s.",
    "{record} records, {pause} pauses, {stop} stops. Every key is yours to change.",
    "Double-click PRE to reset the gain and the clip guard.",
    "An amber CLIP lamp means the guard caught an over before it was saved.",
    "Red CLIP on a mic? It clipped in the sound card: turn the source down.",
    "In SCOPE, a peak on a note's label is in tune. Between labels, it is not.",
    "ALL folds every octave onto one circle. Pick an octave to see just that one.",
    "FINE sharpens the scope's low notes, at a slower trace down there.",
    "F1 or the ? button replays Tubo's tour any time.",
    "Settings > Basics: mix your own face from looks, displays and colours.",
    "Tick More displays in Settings for the whole LCD pack. Boards included.",
    "Shift while turning a knob gives fine steps. Double-click resets it.",
    "A small m means minor: F#m is F-sharp minor, never F-sharp major.",
    "Time left shows how long you can record before the disk is full.",
    "Import adds takes you already have to the library, keys and tempos too.",
    "Change the look mid-take: the recording never notices.",
    "Takes past 4 GB carry on in part 2, part 3... nothing is lost.",
    "Crashed mid-take? The file still plays: its header updates every second.",
    "Catch can reach back 5 to 120 seconds. Set it in Settings > Basics.",
    "MUSIC, BASS, MID and HIGH zoom the bars. Detection always hears it all.",
    "Search the library by key or tempo: try Am or 128.",
    "System audio records whatever your PC plays. Pick a mic to record yourself.",
    "The clip guard only ever turns down, and resets after each take.",
    "Officina is the 3.0 rack, brushed metal and all. For the nerds.",
    "16 segments split the top and bottom bars, for display nerds. Settings.",
    "On a small screen the window tightens up, and PRE moves beside STOP.",
    "Listening already. Ascolta starts monitoring the moment it opens.",
)

#: Now and then, a quip instead.
QUIPS = (
    "Ascolta is Italian for listen. So... listen.",
    "Warming the filament. Tubes like a moment.",
    "Tuned to A4 = 440 Hz and a good mood.",
    "Rotated 150 degrees, still in key.",
    "Catch you later. Literally: {catch}.",
    "Don't fret. Unless you play guitar.",
    "Every note has a fifth. Some have a sixth sense.",
    "Bass-ically ready.",
    "Tubo says ciao!",
    "No DAWs were harmed in the making of this start-up.",
)


def pick_tip(hotkeys=None, reach: float = 30.0, rng: random.Random | None = None) -> str:
    """One line for the readout: usually a tip, about one time in five a quip."""
    rng = rng or random.Random()
    keys = {name: getattr(hotkeys, name, default) if hotkeys is not None else default
            for name, default in (("catch", "F8"), ("record", "F9"), ("pause", "F10"),
                                  ("stop", "F11"))}
    for _ in range(24):
        pool = QUIPS if rng.random() < 0.2 else TIPS
        template = rng.choice(pool)
        # A cleared hotkey has no key to quote: skip the tips that would quote it.
        if any(f"{{{name}}}" in template and not key for name, key in keys.items()):
            continue
        text = template.format(reach=f"{reach:.0f}", **keys)
        # A long rebound key can push a tip past the readout: pick another rather
        # than cut words off.
        if " ".join(wrap(text)) == " ".join(text.split()):
            return text
    return "Tubo says ciao!"


def wrap(text: str, columns: int = COLUMNS, lines: int = LINES) -> list[str]:
    """Word-wrap for the readout. Never breaks a word; anything past the last line
    is dropped (tips are written to fit, and test_splash checks that they do)."""
    out, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if len(candidate) <= columns:
            line = candidate
        else:
            if line:  # a first word wider than the line has nothing before it
                out.append(line)
            line = word
    out.append(line)
    return out[:lines]


# ------------------------------------------------------------------- the timeline

def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _bell(t: float, centre: float, half_width: float) -> float:
    return max(0.0, 1.0 - abs(t - centre) / half_width)


def frame_state(t: float) -> dict:
    """Every dial of the mark at time t (seconds). Pure: the same t, the same frame."""
    # 505 nm: the filament, then the phosphor catching with a flicker.
    filament = _smooth((t - 0.04) / 0.16) * (1.0 - _smooth((t - 0.34) / 0.14))
    lit = _smooth((t - 0.22) / 0.33)
    flicker = 1.0 - 0.45 * _bell(t, 0.31, 0.03) - 0.30 * _bell(t, 0.39, 0.025)
    lit *= flicker
    glow = lit ** 1.6
    # The inversion: a ghost turns 150 degrees, and blooms where its fifth meets the root.
    turn = mark.INVERSION * _smooth((t - 0.60) / 0.75)
    ghost = _smooth((t - 0.55) / 0.15) * (1.0 - _smooth((t - 1.42) / 0.26))
    flash = _bell(t, 1.38, 0.14)
    # The breath: one full one, then a gentle idle one while the window gets ready.
    if 1.35 <= t < 1.85:
        swell = 1.0 + 0.13 * math.sin(math.pi * (t - 1.35) / 0.5)
    elif t >= 1.85:
        swell = 1.0 + 0.035 * math.sin(2 * math.pi * (t - 1.85) / 2.2)
    else:
        swell = 1.0
    return {"filament": filament, "lit": lit, "glow": glow, "ghost": ghost,
            "ghost_turn": turn, "flash": flash, "swell": swell,
            "unlit": 1.0 - lit, "typed": _smooth((t - 0.75) / 0.9)}


def paint_frame(painter: QPainter, t: float, tip: str) -> None:
    painter.setRenderHint(QPainter.Antialiasing, True)
    rect = QRectF(0, 0, WIDTH, HEIGHT)
    state = frame_state(t)

    # The card: Notte's enamel, lit from above, with the brass of the transport rings.
    body = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    body.setColorAt(0.0, QColor(mark.ENAMEL_TOP))
    body.setColorAt(1.0, QColor(mark.ENAMEL_BOTTOM))
    painter.fillRect(rect, body)
    sheen = QLinearGradient(rect.topLeft(), QPointF(0, HEIGHT * 0.45))
    sheen.setColorAt(0.0, QColor(255, 255, 255, 18))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(rect, sheen)
    painter.setPen(QPen(mark.BRASS, 1.0))
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(rect.adjusted(6.5, 6.5, -6.5, -6.5), 9, 9)

    mark.paint_mark(painter, QPointF(WIDTH / 2, 132), 96.0, lit=state["lit"],
                    glow=state["glow"], filament=state["filament"], swell=state["swell"],
                    ghost=state["ghost"], ghost_turn=state["ghost_turn"],
                    flash=state["flash"], unlit=state["unlit"])

    # The wordmark.
    from .theme import ui_font
    painter.setPen(QColor(mark.BONE))
    painter.setFont(ui_font(30, letter_spacing=6))
    painter.drawText(QRectF(0, 234, WIDTH, 40), Qt.AlignCenter, "ascolta")
    painter.setPen(QColor(169, 159, 144))
    painter.setFont(ui_font(9, letter_spacing=34))
    painter.drawText(QRectF(0, 270, WIDTH, 16), Qt.AlignCenter, "ANALOG COYOTE")

    _paint_readout(painter, QRectF(40, 296, WIDTH - 80, 48), tip, state["typed"], t)


def _paint_readout(painter: QPainter, rect: QRectF, tip: str, typed: float, t: float) -> None:
    """A two-line VFD character module: aqua dots on dark glass, the unlit cells
    faintly visible, text typing on, and a blinking block cursor at its end."""
    painter.setPen(QPen(QColor(0, 0, 0, 170), 1))
    painter.setBrush(QColor("#0a0d0c"))
    painter.drawRoundedRect(rect, 4, 4)
    cell_w = (rect.width() - 16) / COLUMNS
    cell_h = cell_w / 0.64
    lit = QColor(mark.AQUA)
    ghost = QColor(95, 242, 210, 14)
    lines = wrap(tip)
    shown = int(round(typed * sum(len(line) for line in lines)))
    top = rect.top() + (rect.height() - cell_h * LINES - 2) / 2
    cursor_at = None
    for row in range(LINES):
        text = lines[row] if row < len(lines) else ""
        visible = text[:max(0, shown)]
        shown -= len(text)
        origin = QPointF(rect.left() + 8, top + row * (cell_h + 2))
        lcd.draw_matrix_text(painter, origin, " " * COLUMNS, cell_w, cell_h, None, ghost)
        if visible:
            lcd.draw_matrix_text(painter, origin, visible, cell_w, cell_h, lit, None)
        if cursor_at is None and (len(visible) < len(text) or row == len(lines) - 1):
            cursor_at = (origin.x() + lcd.matrix_width(visible, cell_w), origin.y())
    blink = typed < 1.0 or (t * 2.0) % 1.0 < 0.55
    if cursor_at is not None and blink and typed > 0:
        pitch = min(cell_w / 6.0, cell_h / 8.4)
        x, y = cursor_at
        painter.setPen(Qt.NoPen)
        painter.setBrush(lit)
        painter.drawRect(QRectF(x + (cell_w - pitch * 5) / 2, y + (cell_h - pitch * 8) / 2
                                + pitch * 7, pitch * 5 * 0.95, pitch * 0.84))


def render_frame(t: float, tip: str = "") -> QImage:
    image = QImage(WIDTH, HEIGHT, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    paint_frame(painter, t, tip)
    painter.end()
    return image


# ------------------------------------------------------------------- the window

class Splash(QWidget):
    """The start-up screen. See the module docstring for the timeline."""

    skipped = Signal()

    def __init__(self, tip: str) -> None:
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.tip = tip
        self.setFixedSize(WIDTH, HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to skip")
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)
        self._skip = False
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            centre = screen.availableGeometry().center()
            self.move(centre.x() - WIDTH // 2, centre.y() - HEIGHT // 2)

    def elapsed(self) -> float:
        return self._clock.elapsed() / 1000.0 if self._clock.isValid() else 0.0

    def start(self) -> None:
        self._clock.start()
        self._timer.start()
        self.show()
        self.raise_()

    def wait_until(self, seconds: float) -> None:
        """Run the event loop (the animation plays) until `seconds` into the splash,
        or until the user skips."""
        if self._skip or self.elapsed() >= seconds:
            return
        loop = QEventLoop()
        check = QTimer()
        check.setInterval(15)
        check.timeout.connect(lambda: (self._skip or self.elapsed() >= seconds) and loop.quit())
        check.start()
        loop.exec()
        check.stop()

    def finish(self) -> None:
        self._timer.stop()
        self.close()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._skip = True
        self.skipped.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        self._skip = True
        self.skipped.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        paint_frame(painter, self.elapsed(), self.tip)
        painter.end()
