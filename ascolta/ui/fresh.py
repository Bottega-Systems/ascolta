"""The fresh-take layout: Ascolta.

Same engine, same analyser, same widgets underneath; a different front panel.

    ┌ top bar ────────────────────────────────────────────────────────────────┐
    │ (o) ascolta   [ Listening to: Speakers (FiiO Q) · system audio ▾ ]  lamps │
    ├──────────────────────────────────────────────────────┬──────────────────┤
    │ TAKE   00:04:17.3   RECORDING 48 MB   (catch)(REC)(||)([])│  TAKES           │
    │        ▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇ meter           │  one per take,   │
    ├──────────────────────────────────────────────────────┤  tagged with key │
    │ ANALYSER  bars / scope, key · tempo · chord · notes   │  and tempo       │
    ├──────────────────────────────────────────────────────┴──────────────────┤
    │ [WAV · 24-bit · 48 kHz · stereo]  [→ Music\\Ascolta]   ● all good · 3 h left │
    └──────────────────────────────────────────────────────────────────────────┘

The set-and-forget controls (format, output, the device filter, stream health in
detail) live in a SETUP drawer on the left, closed by default. The one thing people
change often, the source, is the widest control on the screen.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .theme import Palette, ui_font
from .widgets.chassis import Panel, StatusLamp
from .widgets.segment import SegmentDisplay, SegmentWindow
from .widgets.transport import TransportButton


def draw_mark(painter: QPainter, rect: QRectF, palette: Palette) -> None:
    """The mark: the tuning scope reduced to its idea. A ring, and a trace with two
    notes standing on it -- a root and its fifth, seven semitones (210 degrees) apart,
    the way a chord looks on the real scope. The peaks sit off the vertical so the
    mark never reads as a power button."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    c = rect.center()
    r = min(rect.width(), rect.height()) / 2 - 2
    painter.setPen(QPen(palette.label, max(1.6, r * 0.13)))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(c, r * 0.80, r * 0.80)

    def peak(angle: float, centre_deg: float, width: float) -> float:
        d = (angle - math.radians(centre_deg) + math.pi) % (2 * math.pi) - math.pi
        return math.exp(-(d * d) / width)

    path = QPainterPath()
    steps = 180
    for i in range(steps + 1):
        a = 2 * math.pi * i / steps
        rr = r * (0.40 + 0.30 * peak(a, -50, 0.012) + 0.16 * peak(a, 160, 0.016))
        point = QPointF(c.x() + rr * math.cos(a), c.y() + rr * math.sin(a))
        path.moveTo(point) if i == 0 else path.lineTo(point)
    trace = QPen(palette.ok, max(1.4, r * 0.11))
    trace.setJoinStyle(Qt.RoundJoin)
    painter.setPen(trace)
    painter.drawPath(path)
    painter.restore()


class Wordmark(QWidget):
    def __init__(self, palette: Palette, parent=None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setFixedSize(212, 44)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        draw_mark(painter, QRectF(0, 4, 36, 36), self._palette)
        painter.setPen(self._palette.label)
        painter.setFont(ui_font(27, letter_spacing=4))
        painter.drawText(QRectF(46, 0, 170, 32), Qt.AlignLeft | Qt.AlignVCenter, "ascolta")
        painter.setPen(self._palette.label_dim)
        painter.setFont(ui_font(9, letter_spacing=30))
        painter.drawText(QRectF(47, 29, 170, 14), Qt.AlignLeft | Qt.AlignVCenter,
                         "ANALOG COYOTE")
        painter.end()


class TopBar(QWidget):
    """Brand, the source (the widest control on screen), lamps, setup, settings."""

    def __init__(self, palette: Palette, parent=None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setFixedHeight(64)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 0, 16, 0)
        layout.setSpacing(14)

        layout.addWidget(Wordmark(palette), 0, Qt.AlignVCenter)
        layout.addSpacing(18)

        listening = QLabel("LISTENING TO")
        listening.setFont(ui_font(9, letter_spacing=24))
        listening.setStyleSheet(f"color: {palette.label_dim.name()};")
        layout.addWidget(listening, 0, Qt.AlignVCenter)
        self.source_slot = QHBoxLayout()
        self.source_slot.setSpacing(6)
        layout.addLayout(self.source_slot, 1)
        layout.addSpacing(10)

        self.lamp_signal = StatusLamp("SIGNAL", palette.ok, palette)
        self.lamp_clip = StatusLamp("CLIP", palette.danger, palette)
        self.lamp_rec = StatusLamp("REC", palette.danger, palette)
        self.lamp_beat = StatusLamp("BEAT", palette.accent.lit, palette)
        lamps = QHBoxLayout()
        lamps.setSpacing(0)
        for lamp in (self.lamp_signal, self.lamp_clip, self.lamp_rec, self.lamp_beat):
            lamps.addWidget(lamp, 0, Qt.AlignVCenter)
        layout.addLayout(lamps)

        self.setup_button = QPushButton("SETUP")
        self.setup_button.setCheckable(True)
        self.settings_button = QPushButton("SETTINGS")
        for button in (self.setup_button, self.settings_button):
            button.setFont(ui_font(10, letter_spacing=14))
            button.setFixedHeight(30)
            layout.addWidget(button, 0, Qt.AlignVCenter)
        self.tour_button = QPushButton("?")
        self.tour_button.setToolTip("Quick tour (F1)")
        self.tour_button.setAccessibleName("Quick tour")
        self.tour_button.setFont(ui_font(13))
        self.tour_button.setFixedSize(30, 30)
        layout.addWidget(self.tour_button, 0, Qt.AlignVCenter)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._palette.panel_deep)
        painter.setPen(QPen(self._palette.hairline, 1))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        painter.end()


class Footer(QWidget):
    def __init__(self, palette: Palette, parent=None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setFixedHeight(40)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(12, 2, 16, 0)
        self.row.setSpacing(10)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._palette.panel_deep)
        painter.setPen(QPen(self._palette.hairline, 1))
        painter.drawLine(0, 0, self.width(), 0)
        painter.end()


class Chassis(QWidget):
    def __init__(self, palette: Palette, parent=None) -> None:
        super().__init__(parent)
        self._palette = palette

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._palette.panel_deep)
        painter.end()


def chip(text: str, palette: Palette) -> QPushButton:
    button = QPushButton(text)
    button.setFont(ui_font(11))
    button.setFixedHeight(28)
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet(
        f"QPushButton {{ background: {palette.panel.name()}; border: 1px solid "
        f"{palette.hairline.name()}; border-radius: 14px; padding: 2px 14px; "
        f"color: {palette.label.name()}; }}"
        f"QPushButton:hover {{ border-color: {palette.trim.name()}; }}"
    )
    return button


def build_hero(win) -> QWidget:
    """The take: time, state, the four keys, the meter. Same attributes the rest of
    MainWindow already drives (timer_display, meter, record_button...)."""
    p = win.palette_
    hero = Panel("Take", p, content_margins=(16, 28, 16, 12))

    top = QHBoxLayout()
    top.setSpacing(16)
    win.timer_display = SegmentDisplay(
        cells=10, pixel_size=54, text="00:00:00.0", align=Qt.AlignHCenter, palette=p,
    )
    win.timer_window = SegmentWindow(win.timer_display, "elapsed", p)
    top.addWidget(win.timer_window, 1)

    meta = QVBoxLayout()
    meta.setSpacing(2)
    win.state_label = QLabel("READY")
    win.state_label.setFont(ui_font(12, letter_spacing=20))
    win.size_label = QLabel("—")
    win.size_label.setFont(ui_font(16))
    win.stream_label = QLabel("")
    win.stream_label.setFont(ui_font(10))
    win.stream_label.setStyleSheet(f"color: {p.label_dim.name()};")
    meta.addStretch(1)
    for widget in (win.state_label, win.size_label, win.stream_label):
        meta.addWidget(widget)
    meta.addStretch(1)
    top.addLayout(meta, 0)

    keys = QHBoxLayout()
    keys.setSpacing(0)
    win.catch_button = TransportButton("catch", win._catch_label(), p.trim, 52, p)
    win.catch_button.setToolTip(win._catch_tooltip())
    win.record_button = TransportButton("record", "RECORD", p.danger, 70, p)
    win.pause_button = TransportButton("pause", "PAUSE", p.warn, 52, p)
    win.stop_button = TransportButton("stop", "STOP", p.label, 52, p)
    win.catch_button.clicked.connect(win._start_catch)
    win.record_button.clicked.connect(win._toggle_record)
    win.pause_button.clicked.connect(win._toggle_pause)
    win.stop_button.clicked.connect(win._stop_record)
    win.pause_button.setEnabled(False)
    win.stop_button.setEnabled(False)
    for button in (win.catch_button, win.record_button, win.pause_button, win.stop_button):
        keys.addWidget(button, 0, Qt.AlignVCenter)
    top.addLayout(keys, 0)
    hero.body.addLayout(top)

    from .widgets.meters import LadderMeter

    meter_row = QHBoxLayout()
    meter_row.setSpacing(10)
    win.meter = LadderMeter(channels=2, palette=p)
    meter_row.addWidget(win.meter, 1)
    meter_row.addWidget(win._build_pre_encoder(), 0)
    hero.body.addLayout(meter_row)

    hint = QLabel(win._hotkey_hint())
    win.hotkey_hint = hint
    hint.setFont(ui_font(10))
    hint.setStyleSheet(f"color: {p.label_dim.name()};")
    hint.setAlignment(Qt.AlignRight)
    hero.body.addWidget(hint)
    # On a short window PRE joins the top row and the hint steps aside (_set_compact).
    win._meta_column, win._meter_row, win._compact_row = meta, meter_row, top
    win._compact_hide = [hint]
    return hero


def build_fresh_ui(win) -> None:
    p = win.palette_
    chassis = Chassis(p)
    win.setCentralWidget(chassis)
    outer = QVBoxLayout(chassis)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    win.brand = TopBar(p)
    win.brand.settings_button.clicked.connect(win._open_settings)
    win.brand.tour_button.clicked.connect(win._start_tour)
    outer.addWidget(win.brand)

    body = QWidget()
    outer.addWidget(body, 1)
    columns = QHBoxLayout(body)
    columns.setContentsMargins(12, 12, 12, 12)
    columns.setSpacing(12)

    # The old left column becomes the SETUP drawer. Built first: it creates the
    # device combo, which then moves up into the top bar.
    drawer = win._build_left_column()
    drawer.setVisible(False)
    win.brand.source_slot.addWidget(win.device_combo, 1)
    win.device_combo.setMinimumHeight(34)
    win.device_combo.setFont(ui_font(12))
    win.brand.setup_button.toggled.connect(drawer.setVisible)
    columns.addWidget(drawer, 0)

    centre = QWidget()
    centre_layout = QVBoxLayout(centre)
    centre_layout.setContentsMargins(0, 0, 0, 0)
    centre_layout.setSpacing(12)
    # (layout, normal margin, normal spacing, compact margin, compact spacing)
    win._compact_spacing = [(columns, 12, 12, 6, 8), (centre_layout, 0, 12, 0, 6)]
    centre_layout.addWidget(build_hero(win))
    centre_layout.addWidget(win._build_analyser_panel(), 1)
    columns.addWidget(centre, 1)
    # Bigger readouts: the VFD glyphs are drawn, so they scale cleanly.
    for display, size in ((win.key_display, 44), (win.bpm_display, 44),
                          (win.chord_display, 44), (win.notes_display, 30)):
        display.setPixelSize(size)

    library = win._build_library_column()
    for panel in library.findChildren(Panel):
        if panel._title == "Library":
            panel.setTitle("Takes")
    win.library_search.setPlaceholderText("Search takes, keys, tempos…")
    columns.addWidget(library, 0)

    footer = Footer(p)
    win.format_chip = chip("", p)
    win.format_chip.setToolTip("Recording format -- click to change (opens SETUP)")
    win.format_chip.clicked.connect(lambda: win.brand.setup_button.setChecked(True))
    win.folder_chip = chip("", p)
    win.folder_chip.setToolTip("Where takes are saved -- click to open the folder")
    win.folder_chip.clicked.connect(win._open_output_folder)
    footer.row.addWidget(win.format_chip, 0)
    footer.row.addWidget(win.folder_chip, 0)

    win.status_bar = QLabel("")
    win.status_bar.setFont(ui_font(11))
    footer.row.addWidget(win.status_bar, 1)

    win.health_summary = QLabel("● all good")
    win.health_summary.setFont(ui_font(11))
    win.health_summary.setStyleSheet(f"color: {p.label_dim.name()};")
    footer.row.addWidget(win.health_summary, 0)
    outer.addWidget(footer)

    def refresh_chips(*_args) -> None:
        rate = win.rate_combo.currentText() or "—"
        parts = [win.format_combo.currentText().split(" ")[0], win.depth_combo.currentText(),
                 rate, win.channels_combo.currentText().lower()]
        win.format_chip.setText("  ·  ".join(x for x in parts if x))
        folder = str(win.settings.output_directory())
        home = str(__import__("pathlib").Path.home())
        win.folder_chip.setText("→  " + (folder.replace(home, "~") if folder.startswith(home) else folder))

    for combo in (win.rate_combo, win.format_combo, win.depth_combo, win.channels_combo):
        combo.currentIndexChanged.connect(refresh_chips)
    win._refresh_chips = refresh_chips
    # The combos are filled with their signals blocked (_load_format_settings,
    # _populate_rates), so follow those two as well.
    for name in ("_load_format_settings", "_populate_rates", "_update_folder_label"):
        original = getattr(win, name)

        def follow(*args, _original=original, **kwargs):
            result = _original(*args, **kwargs)
            refresh_chips()
            return result

        setattr(win, name, follow)
    refresh_chips()
