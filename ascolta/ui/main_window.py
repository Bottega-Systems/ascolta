"""Ascolta main window: the instrument front panel."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.backends import DeviceInfo
from ..core.devices import DeviceRegistry
from ..core.engine import CaptureEngine, EventType, RecordingSpec
from ..core.formats import AudioFormat
from ..dsp.analyzer import AnalysisEngine
from ..dsp.scope import fold_ring, normalise_ring, ring_position
from ..logging_setup import get_logger
from ..utils import naming
from ..utils.library import RecordingLibrary, format_size
from ..utils.settings import SettingsManager
from . import theme
from .theme import ACCENTS, brushed_metal, palette_for, stylesheet, ui_font
from .widgets import lcd, vfd
from .widgets.chassis import Panel, StatusLamp, draw_brushed, draw_engraved_text
from .widgets.encoder import Encoder
from .widgets.meters import LadderMeter, SpectrumMeter
from .widgets.scope import ScopePage
from .widgets.segment import SegmentDisplay, SegmentWindow
from .widgets.transport import TransportButton

log = get_logger("ui.main")

BIT_DEPTHS = {"16 bit": 16, "24 bit": 24, "32 bit float": 32}

#: The note readout is a table, not a sentence. Every name gets the same number of
#: LED cells whether it is "C4" or "A#3", so a sharp appearing in the second slot no
#: longer shoves everything to its right along by one cell. Three cells holds the
#: longest name we can produce (the detector floor is E1, so the octave is one digit)
#: and the fourth is the column gutter.
NOTE_FIELD = 4
NOTE_SLOTS = 6


#: Presets for the band meter's frequency span. These change what is *drawn*, never
#: what is measured: the same 31 bands spread over a quarter of the range resolve four
#: times the detail, which is the whole point. FULL is the honest overview; MUSIC drops
#: the sub-bass rumble and the cymbal air either side of where notes actually live.
SPECTRUM_RANGES: tuple[tuple[str, float, float], ...] = (
    ("FULL", 25.0, 20000.0),
    ("MUSIC", 40.0, 5000.0),
    ("BASS", 25.0, 500.0),
    ("MID", 250.0, 5000.0),
    ("HIGH", 2000.0, 20000.0),
)


def hz_label(freq: float) -> str:
    """Short frequency legend: 160, 1k2, 5k, 20k."""
    if freq >= 9950:
        return f"{freq / 1000:.0f}k"
    if freq >= 995:
        return f"{freq / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return f"{freq:.0f}"


def tabulate_notes(notes) -> str:
    """Lay note names out in fixed-width columns for the LED display."""
    cells = []
    for slot in range(NOTE_SLOTS):
        name = notes[slot].name if slot < len(notes) else ""
        cells.append(name[:NOTE_FIELD - 1].ljust(NOTE_FIELD))
    return "".join(cells).rstrip()


class Chassis(QWidget):
    """Root widget: the painted metal case everything else sits on."""

    def __init__(self, palette, parent=None) -> None:
        super().__init__(parent)
        self._palette = palette

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        rect = self.rect()
        painter.fillRect(rect, self._palette.panel_deep)
        painter.end()


class BrandPlate(QWidget):
    """Top strip: engraved product name, model number and status lamps."""

    def __init__(self, palette, parent=None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._background = None
        self.setFixedHeight(58)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 0, 16, 0)
        layout.setSpacing(14)

        # The name on its own little display glass: drawn straight onto brushed
        # metal, the unlit segments read as scratches.
        self.title = SegmentDisplay(
            cells=7,
            pixel_size=24,
            text="ASCOLTA",
            align=Qt.AlignHCenter,
            palette=palette,
            glow=1.0,
        )
        title_glass = SegmentWindow(self.title, "", palette)
        title_glass.layout().setContentsMargins(8, 4, 8, 4)
        layout.addWidget(title_glass, 0, Qt.AlignVCenter)

        version = QLabel(f"OFFICINA  ·  v{__version__}")
        version.setFont(ui_font(9, bold=True, letter_spacing=22))
        version.setStyleSheet(f"color: {palette.engraved.name()};")
        layout.addWidget(version, 0, Qt.AlignVCenter)
        layout.addStretch(1)

        self.lamp_signal = StatusLamp("SIGNAL", palette.ok, palette)
        self.lamp_clip = StatusLamp("CLIP", palette.danger, palette)
        self.lamp_rec = StatusLamp("REC", palette.danger, palette)
        self.lamp_beat = StatusLamp("BEAT", palette.accent.lit, palette)
        # No spacing between lamps: each one already carries the margin its halo needs,
        # and adding the strip's own gap on top of that spreads them across the plate.
        lamps = QHBoxLayout()
        lamps.setContentsMargins(0, 0, 0, 0)
        lamps.setSpacing(0)
        for lamp in (self.lamp_signal, self.lamp_clip, self.lamp_rec, self.lamp_beat):
            lamps.addWidget(lamp, 0, Qt.AlignVCenter)
        layout.addLayout(lamps)

        self.tour_button = QPushButton("?")
        self.tour_button.setToolTip("Quick tour (F1)")
        self.tour_button.setFont(ui_font(11, bold=True))
        self.tour_button.setFixedSize(30, 26)
        layout.addWidget(self.tour_button, 0, Qt.AlignVCenter)
        self.settings_button = QPushButton("SETTINGS")
        self.settings_button.setFont(ui_font(9, bold=True, letter_spacing=14))
        self.settings_button.setFixedHeight(26)
        layout.addWidget(self.settings_button, 0, Qt.AlignVCenter)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._background = None
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPixmap

        if self._background is None:
            ratio = self.devicePixelRatioF()
            self._background = QPixmap(
                max(1, int(self.width() * ratio)), max(1, int(self.height() * ratio))
            )
            self._background.setDevicePixelRatio(ratio)
            self._background.fill(Qt.transparent)
            scratch = QPainter(self._background)
            scratch.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(0, 0, self.width(), self.height())
            draw_brushed(scratch, rect, self._palette, seed=1, bright=True)
            scratch.setPen(QColor(0, 0, 0, 140))
            scratch.drawLine(rect.bottomLeft(), rect.bottomRight())
            scratch.end()

        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._background)
        painter.end()


#: Column widths, normal and compact (the compact arrangement, for a small screen).
LIBRARY_WIDTH, LIBRARY_COMPACT = 316, 256
LEFT_WIDTH, LEFT_COMPACT = 304, 264


class MainWindow(QMainWindow):
    message = Signal(str, str)

    def __init__(self, settings: SettingsManager) -> None:
        super().__init__()
        self.settings = settings
        self._apply_appearance_settings()
        self.palette_ = palette_for()
        self.catch_seconds = float(settings.audio.catch_seconds)
        self._shortcuts: list[QShortcut] = []
        self.tour = None

        self.registry = DeviceRegistry()
        self.engine = CaptureEngine(self.registry)
        self.engine.catch_seconds = float(settings.audio.catch_seconds)
        self.engine.preamp.preamp_db = float(settings.audio.preamp_db)
        self.engine.guard_default_loopback = settings.audio.clip_guard_loopback
        self.engine.guard_default_inputs = settings.audio.clip_guard_inputs
        self.engine.guard_reset = settings.audio.guard_reset
        self.library = RecordingLibrary()
        self.analysis = AnalysisEngine(
            self.engine.analysis_ring,
            bands=settings.analysis.bands,
            fft_size=settings.analysis.fft_size,
            reference=settings.analysis.tuning_reference,
            chord_sensitivity=settings.analysis.chord_sensitivity,
            tempo_range=(settings.analysis.tempo_min, settings.analysis.tempo_max),
            floor_db=settings.analysis.spectrum_floor_db,
            spectrum_range=(
                settings.analysis.spectrum_low,
                settings.analysis.spectrum_high,
            ),
        )
        self.analysis.ears_enabled = bool(settings.analysis.share_ears)
        self.analysis.ears_share_mic_wave = bool(settings.analysis.share_mic_wave)

        self._devices: list[DeviceInfo] = []
        self._suspend_monitoring = False
        self._closing = False
        self._last_frame = time.monotonic()
        self._status_text = ""
        self._status_until = 0.0
        self._blink = 0.0
        self._pending_finish: list = []
        self._scope_identity: tuple | None = None
        self._scope_stamp = 0.0
        self._spectrum_identity: tuple | None = None

        self.setWindowTitle("Ascolta")
        self.setStyleSheet(stylesheet(self.palette_))

        self._build_ui()
        # Pick the view before measuring the minimum: until then both analyser pages
        # count, the minimum reads too tall, and a window restored on a small screen
        # would be forced taller than it was saved. (_first_run sets it again.)
        self._set_view(self.settings.ui.analyser_view)
        self._restore_geometry()
        self._bind_shortcuts()

        self.analysis.start()
        QTimer.singleShot(0, self._first_run)

        self._fast_timer = QTimer(self)
        self._fast_timer.timeout.connect(self._on_fast_tick)
        self._fast_timer.start(max(8, int(1000 / max(20, settings.ui.frame_rate))))

        self._slow_timer = QTimer(self)
        self._slow_timer.timeout.connect(self._on_slow_tick)
        self._slow_timer.start(140)

        self._pre_save_timer = QTimer(self)
        self._pre_save_timer.setSingleShot(True)
        self._pre_save_timer.setInterval(600)
        self._pre_save_timer.timeout.connect(self.settings.save)

    # ------------------------------------------------------------------- build

    def _build_ui(self) -> None:
        if self.palette_.style != "officina":
            from .fresh import build_fresh_ui

            build_fresh_ui(self)
            return
        chassis = Chassis(self.palette_)
        self.setCentralWidget(chassis)

        outer = QVBoxLayout(chassis)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.brand = BrandPlate(self.palette_)
        self.brand.settings_button.clicked.connect(self._open_settings)
        self.brand.tour_button.clicked.connect(self._start_tour)
        outer.addWidget(self.brand)

        body = QWidget()
        outer.addWidget(body, 1)
        columns = QHBoxLayout(body)
        columns.setContentsMargins(10, 10, 10, 10)
        columns.setSpacing(10)
        self._compact_spacing = [(columns, 10, 10, 6, 8)]

        columns.addWidget(self._build_left_column(), 0)
        columns.addWidget(self._build_centre_column(), 1)
        columns.addWidget(self._build_library_column(), 0)

        self.status_bar = QLabel("")
        self.status_bar.setFont(ui_font(10))
        self.status_bar.setFixedHeight(24)
        self.status_bar.setStyleSheet(
            f"color: {self.palette_.label_dim.name()};"
            f"background: {self.palette_.panel_deep.name()};"
            "padding-left: 14px;"
        )
        outer.addWidget(self.status_bar)

    # -- left ---------------------------------------------------------------

    def _build_left_column(self) -> QWidget:
        column = QWidget()
        column.setMaximumWidth(304)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        source = Panel("Source", self.palette_)
        self.device_filter = QLineEdit()
        self.device_filter.setPlaceholderText("Filter devices…")
        self.device_filter.textChanged.connect(self._populate_devices)
        source.body.addWidget(self.device_filter)

        self.device_combo = QComboBox()
        self.device_combo.setMinimumHeight(30)
        # A long device name elides instead of widening the whole window.
        self.device_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.device_combo.setMinimumContentsLength(22)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        source.body.addWidget(self.device_combo)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.show_all_apis = QCheckBox("All host APIs")
        self.show_all_apis.setToolTip(
            "Show every host API separately (MME, DirectSound, WDM-KS…).\n"
            "Off by default: the same microphone otherwise appears four times."
        )
        self.show_all_apis.toggled.connect(self._on_show_all_toggled)
        row.addWidget(self.show_all_apis, 1)
        refresh = QPushButton("Rescan")
        refresh.clicked.connect(lambda: self._refresh_devices(force=True))
        row.addWidget(refresh, 0)
        source.body.addLayout(row)

        self.device_info = QLabel("No device selected")
        self.device_info.setWordWrap(True)
        self.device_info.setFont(ui_font(10))
        self.device_info.setStyleSheet(
            f"color: {self.palette_.label_dim.name()};"
            f"background: {self.palette_.field_bg.name()};"
            f" border: 1px solid {self.palette_.field_border.name()}; padding: 7px;"
        )
        self.device_info.setMinimumHeight(74)
        self.device_info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        source.body.addWidget(self.device_info)
        layout.addWidget(source)

        fmt = Panel("Format", self.palette_)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)

        self.rate_combo = QComboBox()
        self.format_combo = QComboBox()
        self.depth_combo = QComboBox()
        self.channels_combo = QComboBox()

        for name in ("WAV", "FLAC", "OGG (Vorbis)"):
            self.format_combo.addItem(name)
        for name in BIT_DEPTHS:
            self.depth_combo.addItem(name)
        self.channels_combo.addItems(["Mono", "Stereo"])

        for index, (label, widget) in enumerate(
            (
                ("Sample rate", self.rate_combo),
                ("Format", self.format_combo),
                ("Bit depth", self.depth_combo),
                ("Channels", self.channels_combo),
            )
        ):
            caption = QLabel(label)
            caption.setFont(ui_font(10))
            caption.setStyleSheet(f"color: {self.palette_.label_dim.name()};")
            grid.addWidget(caption, index, 0)
            widget.setMinimumHeight(28)
            grid.addWidget(widget, index, 1)
        grid.setColumnStretch(1, 1)
        fmt.body.addLayout(grid)

        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        self.rate_combo.currentIndexChanged.connect(self._on_stream_setting_changed)
        self.channels_combo.currentIndexChanged.connect(self._on_stream_setting_changed)
        self.depth_combo.currentIndexChanged.connect(self._save_format_settings)
        layout.addWidget(fmt)

        output = Panel("Output", self.palette_)
        self.name_edit = QLineEdit(self.settings.settings.recent_files and "" or "")
        self.name_edit.setPlaceholderText("Recording name")
        self.name_edit.setText("recording")
        output.body.addWidget(self.name_edit)

        folder_row = QHBoxLayout()
        folder_row.setSpacing(6)
        self.folder_label = QLabel()
        self.folder_label.setFont(ui_font(9))
        self.folder_label.setStyleSheet(f"color: {self.palette_.label_dim.name()};")
        self.folder_label.setWordWrap(True)
        folder_row.addWidget(self.folder_label, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(30)
        browse.clicked.connect(self._choose_folder)
        folder_row.addWidget(browse, 0)
        output.body.addLayout(folder_row)

        self.path_preview = QLabel()
        self.path_preview.setFont(ui_font(9))
        self.path_preview.setStyleSheet(f"color: {self.palette_.hairline.name()};")
        self.path_preview.setWordWrap(True)
        output.body.addWidget(self.path_preview)
        self.name_edit.textChanged.connect(self._update_path_preview)
        layout.addWidget(output)

        health = Panel("Stream health", self.palette_)
        self.health_grid = QGridLayout()
        self.health_grid.setHorizontalSpacing(10)
        self.health_grid.setVerticalSpacing(5)
        self._health_values: dict[str, QLabel] = {}
        for row, name in enumerate(
            ("Buffer glitches", "Frames dropped", "Clips", "Analysis load", "Disk free",
             "Time left")
        ):
            caption = QLabel(name)
            caption.setFont(ui_font(10))
            caption.setStyleSheet(f"color: {self.palette_.label_dim.name()};")
            value = QLabel("—")
            value.setFont(ui_font(10, bold=True))
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.health_grid.addWidget(caption, row, 0)
            self.health_grid.addWidget(value, row, 1)
            self._health_values[name] = value
        self.health_grid.setColumnStretch(0, 1)
        health.body.addLayout(self.health_grid)
        layout.addWidget(health)

        layout.addStretch(1)
        # Source, format, output and health stack taller than a 720-line laptop, so the
        # column scrolls when it must (and looks exactly the same when it needn't).
        area = QScrollArea()
        area.setWidget(column)
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFixedWidth(LEFT_WIDTH)
        self._left_area = area
        area.setStyleSheet("QScrollArea { background: transparent; }")
        area.viewport().setAutoFillBackground(False)
        column.setAutoFillBackground(False)
        return area

    # -- centre -------------------------------------------------------------

    def _build_centre_column(self) -> QWidget:
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self._build_transport_panel())
        layout.addWidget(self._build_analyser_panel(), 1)
        return column

    def _build_pre_encoder(self) -> QWidget:
        """PRE: the gain stage ahead of everything else, beside the level meters.

        Recreated by every `_build_ui()` call (Notte, Giorno and Officina all call
        this), so it survives a live look rebuild the same way the meter and the
        transport buttons do -- reading current state fresh each time rather than
        being preserved across the rebuild."""
        p = self.palette_
        encoder = Encoder(
            "PRE", -24.0, 12.0, self.settings.audio.preamp_db, step=0.5, fine_step=0.1,
            default=0.0, formatter=lambda v: f"{v:+.1f}", unit="dB", palette=p,
        )
        encoder.setToolTip(
            "PRE -- gain ahead of everything else, in dB.\n"
            "The auto clip guard can pull this down further to stop an over; it never "
            "raises it back up mid-take.\nDouble-click resets PRE and the guard."
        )
        # The guard reset rides along with the encoder's own reset-to-default so
        # double-clicking PRE clears both in one gesture. Encoder has no separate
        # "this was a reset" signal, so the double-click handler is extended in place.
        original_double_click = encoder.mouseDoubleClickEvent

        def _double_click(event, _orig=original_double_click) -> None:
            _orig(event)
            self.engine.preamp.reset_requested = True

        encoder.mouseDoubleClickEvent = _double_click

        def _on_changed(value: float) -> None:
            self.settings.audio.preamp_db = float(value)
            self.engine.preamp.preamp_db = float(value)
            self._pre_save_timer.start()  # a drag is dozens of detents; save once it settles

        encoder.valueChanged.connect(_on_changed)
        self.pre_encoder = encoder

        self.guard_label = QLabel("")
        self.guard_label.setAlignment(Qt.AlignHCenter)
        # The app stylesheet pins labels to 12 px, so the size goes in the sheet.
        self.guard_label.setStyleSheet(
            f"color: {p.warn.name()}; font-size: 10px; font-weight: bold;"
        )

        column = QVBoxLayout()
        column.setSpacing(2)
        column.addWidget(encoder, 0, Qt.AlignHCenter)
        column.addWidget(self.guard_label)
        wrapper = QWidget()
        wrapper.setLayout(column)
        # _set_compact moves these on a short window.
        self._pre_block, self._pre_column = wrapper, column
        return wrapper

    def _build_transport_panel(self) -> QWidget:
        transport_panel = Panel("Transport", self.palette_, content_margins=(14, 24, 14, 10))
        top = QHBoxLayout()
        top.setSpacing(14)

        self.timer_display = SegmentDisplay(
            cells=10, pixel_size=46, text="00:00:00.0", align=Qt.AlignHCenter,
            palette=self.palette_,
        )
        self.timer_window = SegmentWindow(
            self.timer_display, "elapsed", self.palette_
        )
        top.addWidget(self.timer_window, 1)

        meta = QVBoxLayout()
        meta.setSpacing(3)
        self.size_label = QLabel("—")
        self.size_label.setFont(ui_font(13, bold=True))
        self.state_label = QLabel("READY")
        self.state_label.setFont(ui_font(10, bold=True, letter_spacing=18))
        self.stream_label = QLabel("")
        self.stream_label.setFont(ui_font(9))
        self.stream_label.setStyleSheet(f"color: {self.palette_.label_dim.name()};")
        meta.addStretch(1)
        meta.addWidget(self.state_label)
        meta.addWidget(self.size_label)
        meta.addWidget(self.stream_label)
        meta.addStretch(1)
        top.addLayout(meta, 0)
        transport_panel.body.addLayout(top)

        meter_row = QHBoxLayout()
        meter_row.setSpacing(10)
        self.meter = LadderMeter(channels=2, palette=self.palette_)
        meter_row.addWidget(self.meter, 1)
        meter_row.addWidget(self._build_pre_encoder(), 0)
        transport_panel.body.addLayout(meter_row)

        buttons = QHBoxLayout()
        # On a short window PRE joins the buttons (see _set_compact).
        self._meta_column, self._meter_row, self._compact_row = meta, meter_row, buttons
        self._compact_hide = []
        # Same reasoning as the lamp strip: the halo margin is the spacing now.
        buttons.setSpacing(0)
        buttons.addStretch(1)
        self.catch_button = TransportButton(
            "catch", self._catch_label(), self.palette_.accent.lit, 52, self.palette_
        )
        self.catch_button.setToolTip(self._catch_tooltip())
        self.catch_button.clicked.connect(self._start_catch)
        buttons.addWidget(self.catch_button)
        self.record_button = TransportButton(
            "record", "RECORD", self.palette_.danger, 66, self.palette_
        )
        self.pause_button = TransportButton(
            "pause", "PAUSE", self.palette_.warn, 52, self.palette_
        )
        self.stop_button = TransportButton(
            "stop", "STOP", self.palette_.label, 52, self.palette_
        )
        self.record_button.clicked.connect(self._toggle_record)
        self.pause_button.clicked.connect(self._toggle_pause)
        self.stop_button.clicked.connect(self._stop_record)
        self.pause_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        for button in (self.record_button, self.pause_button, self.stop_button):
            buttons.addWidget(button)
        buttons.addStretch(1)

        hint = QLabel(self._hotkey_hint(" · "))
        self.hotkey_hint = hint
        hint.setFont(ui_font(9))
        hint.setStyleSheet(f"color: {self.palette_.engraved.name()};")
        buttons.addWidget(hint, 0, Qt.AlignBottom)
        transport_panel.body.addLayout(buttons)
        return transport_panel

    def _build_analyser_panel(self) -> QWidget:
        analyser = Panel("Analyser", self.palette_, content_margins=(12, 26, 12, 12))

        switch = QHBoxLayout()
        switch.setSpacing(4)
        self.view_buttons: dict[str, QPushButton] = {}
        for key, label in (("bars", "BARS"), ("scope", "SCOPE")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setFixedHeight(24)
            button.setMinimumWidth(66)
            button.setFont(ui_font(9, bold=True, letter_spacing=16))
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _checked, name=key: self._set_view(name))
            self.view_buttons[key] = button
            switch.addWidget(button)

        # Range presets belong to the band meter, so they appear only while it is the
        # visible view. In SCOPE the equivalent control is OCTAVE, which lives on the
        # scope itself -- two range controls on screen at once, only one of them doing
        # anything, would be worse than either.
        self.range_bar = QWidget()
        range_row = QHBoxLayout(self.range_bar)
        range_row.setContentsMargins(10, 0, 0, 0)
        range_row.setSpacing(3)
        self.range_buttons: dict[str, QPushButton] = {}
        for name, low, high in SPECTRUM_RANGES:
            button = QPushButton(name)
            button.setCheckable(True)
            button.setFixedHeight(24)
            button.setMinimumWidth(52)
            button.setFont(ui_font(9, bold=True, letter_spacing=10))
            button.setFocusPolicy(Qt.NoFocus)
            button.setToolTip(
                f"Spread the bands across {hz_label(low)}-{hz_label(high)} Hz. "
                "Changes the display only; every detector still sees the whole "
                "spectrum."
            )
            button.clicked.connect(
                lambda _checked, lo=low, hi=high: self._set_spectrum_range(lo, hi)
            )
            self.range_buttons[name] = button
            range_row.addWidget(button)
        switch.addWidget(self.range_bar)
        switch.addStretch(1)

        self.analyser_hint = QLabel("")
        self.analyser_hint.setFont(ui_font(9))
        self.analyser_hint.setStyleSheet(f"color: {self.palette_.label_dim.name()};")
        switch.addWidget(self.analyser_hint)
        analyser.body.addLayout(switch)

        self.spectrum = SpectrumMeter(
            bands=self.settings.analysis.bands, palette=self.palette_
        )
        self.scope_page = ScopePage(palette=self.palette_)
        self.scope_page.octaveChanged.connect(self._on_scope_octave)
        self.scope_page.fineToggled.connect(self._on_scope_fine)

        self.analyser_stack = QStackedWidget()
        self.analyser_stack.addWidget(self.spectrum)
        self.analyser_stack.addWidget(self.scope_page)

        # The view and the four readouts share one grid that re-flows with the view:
        # BARS is wide, so the readouts sit under it; SCOPE is a circle, so the readouts
        # move beside it and the tube gets the whole height (see _arrange_analyser).
        self.analyser_stage = QWidget()
        self.analyser_grid = QGridLayout(self.analyser_stage)
        self.analyser_grid.setContentsMargins(0, 0, 0, 0)
        self.analyser_grid.setHorizontalSpacing(10)
        self.analyser_grid.setVerticalSpacing(8)
        self.scope_page.widthWanted.connect(self._fit_scope_width)
        # A narrower window must refit the tube too, not just a taller one.
        self.analyser_stage.installEventFilter(self)
        analyser.body.addWidget(self.analyser_stage, 1)

        self.key_display = SegmentDisplay(
            cells=4, pixel_size=34, text="", align=Qt.AlignHCenter,
            palette=self.palette_, colours=self._readout_colours("music"),
        )
        self.bpm_display = SegmentDisplay(
            cells=5, pixel_size=34, text="", align=Qt.AlignHCenter,
            palette=self.palette_, colours=self._readout_colours("music"),
        )
        self.chord_display = SegmentDisplay(
            cells=8, pixel_size=34, text="", align=Qt.AlignHCenter,
            palette=self.palette_, colours=self._readout_colours("harmony"),
        )
        self.key_window = SegmentWindow(self.key_display, "key", self.palette_)
        self.bpm_window = SegmentWindow(self.bpm_display, "tempo bpm", self.palette_)
        self.chord_window = SegmentWindow(self.chord_display, "chord", self.palette_)

        self.notes_display = SegmentDisplay(
            cells=NOTE_SLOTS * NOTE_FIELD,
            pixel_size=26,
            text="",
            align=Qt.AlignLeft,
            palette=self.palette_,
        )
        self.notes_window = SegmentWindow(self.notes_display, "detected notes", self.palette_)
        self._arrange_analyser(scope=False)
        return analyser

    #: In SCOPE the readouts stand beside the tube and fill its height, so their
    #: digits grow to match: up to this much over the BARS size, as far as the width
    #: beside the tube allows (see _fit_scope_width).
    SCOPE_READOUT_SCALE = 1.25

    def _arrange_analyser(self, scope: bool) -> None:
        grid = self.analyser_grid
        windows = (self.key_window, self.bpm_window, self.chord_window, self.notes_window)
        for widget in (self.analyser_stack, *windows):
            grid.removeWidget(widget)
        for index in range(4):
            grid.setRowStretch(index, 0)
            grid.setColumnStretch(index, 0)
        # The BARS sizes differ per look (fresh.py sets its own after the build), so
        # they're read from the displays the first time SCOPE needs them -- never at
        # build time, before the look has set them.
        if scope and not hasattr(self, "_bars_pixel_sizes"):
            self._bars_pixel_sizes = {w.display: w.display.pixelSize() for w in windows}
            self._notes_width_at_bars = self.notes_window.minimumSizeHint().width()
        for window in windows:
            if hasattr(self, "_bars_pixel_sizes"):
                window.display.setPixelSize(self._bars_pixel_sizes[window.display])
            window.setSizePolicy(
                QSizePolicy.Preferred, QSizePolicy.Expanding if scope else QSizePolicy.Fixed
            )
        if scope:
            grid.addWidget(self.analyser_stack, 0, 0, 4, 1)
            grid.addWidget(self.key_window, 0, 1)
            grid.addWidget(self.bpm_window, 0, 2)
            grid.addWidget(self.chord_window, 1, 1, 1, 2)
            grid.addWidget(self.notes_window, 2, 1, 1, 2)
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(2, 1)
            grid.setRowStretch(0, 3)
            grid.setRowStretch(1, 3)
            grid.setRowStretch(2, 2)
        else:
            self.analyser_stack.setMinimumWidth(0)
            self.analyser_stack.setMaximumWidth(16777215)  # QWIDGETSIZE_MAX
            grid.addWidget(self.analyser_stack, 0, 0, 1, 3)
            grid.addWidget(self.key_window, 1, 0)
            grid.addWidget(self.bpm_window, 1, 1)
            grid.addWidget(self.chord_window, 1, 2)
            grid.addWidget(self.notes_window, 2, 0, 1, 3)
            grid.setRowStretch(0, 1)
            grid.setColumnStretch(0, 2)
            grid.setColumnStretch(1, 2)
            grid.setColumnStretch(2, 3)
        self._fit_scope_width()

    def _fit_scope_width(self, _wanted: int | None = None) -> None:
        """In SCOPE, the view is exactly as wide as a square tube plus its column."""
        if self.analyser_stack.currentWidget() is not self.scope_page:
            return
        # The tube can ask for its width while the view is still switching (the stack
        # resizes it before _arrange_analyser has read the readouts' sizes); the
        # arrangement fits it a moment later.
        if not hasattr(self, "_notes_width_at_bars"):
            return
        # Always from the stage's own size, never from a width asked for earlier: a
        # stale request is what kept the tube from shrinking with the window.
        width = self.scope_page.preferredWidth(self.analyser_stage.height())
        # Where the analyser is narrow (Officina's centre column), the tube gives way:
        # never so wide that the readouts beside it drop below their smallest.
        spacing = self.analyser_grid.horizontalSpacing()
        width = min(width, self.analyser_stage.width() - spacing
                    - self.notes_window.minimumSizeHint().width())
        width = max(width, self.scope_page.minimumSizeHint().width())
        self.analyser_stack.setFixedWidth(width)
        # Grow the readouts' digits into the room beside the tube. The notes line is
        # the widest, so it sets the limit.
        room = self.analyser_stage.width() - width - spacing
        scale = min(self.SCOPE_READOUT_SCALE, room / max(1, self._notes_width_at_bars))
        scale = max(1.0, scale)
        for display, size in self._bars_pixel_sizes.items():
            display.setPixelSize(int(size * scale))

    def _readout_colours(self, role: str):
        """By default two VFD colours: warm amber for what the music *is* (key,
        tempo), aqua for what it's *doing*. The scheme is a setting (theme.READOUTS)."""
        return theme.readout_colours(role)

    # -- small shared pieces ------------------------------------------------------

    def _catch_label(self) -> str:
        return f"CATCH {self.catch_seconds:.0f}s"

    def _catch_tooltip(self) -> str:
        key = self.settings.hotkeys.catch
        return (
            f"Catch{f' ({key})' if key else ''}: start the take "
            f"{self.catch_seconds:.0f} seconds ago.\n"
            "Heard something good? This keeps it -- the recording begins with what\n"
            "already played, then carries on live. The length is in Settings."
        )

    def _hotkey_hint(self, sep: str = "  ·  ") -> str:
        keys = self.settings.hotkeys
        pairs = ((keys.catch, "catch"), (keys.record, "record"), (keys.pause, "pause"),
                 (keys.stop, "stop"))
        return sep.join(f"{key} {action}" for key, action in pairs if key)

    # -- right --------------------------------------------------------------

    def _build_library_column(self) -> QWidget:
        column = QWidget()
        column.setFixedWidth(LIBRARY_WIDTH)
        self._library_column = column
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        panel = Panel("Library", self.palette_)
        self.library_search = QLineEdit()
        self.library_search.setPlaceholderText("Search recordings…")
        self.library_search.textChanged.connect(self._populate_library)
        panel.body.addWidget(self.library_search)

        self.library_list = QListWidget()
        self.library_list.setAlternatingRowColors(False)
        self.library_list.setStyleSheet(
            f"QListWidget {{ background: {self.palette_.field_bg.name()};"
            f" border: 1px solid {self.palette_.field_border.name()}; }}"
            f"QListWidget::item {{ padding: 6px 8px;"
            f" border-bottom: 1px solid {self.palette_.field_border.name()}; }}"
            f"QListWidget::item:selected {{ background: {self.palette_.accent.lit.name()};"
            f" color: {self.palette_.on_accent.name()}; }}"
        )
        self.library_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.library_list.customContextMenuRequested.connect(self._library_menu)
        self.library_list.itemDoubleClicked.connect(
            lambda item: self._play_entry(item.data(Qt.UserRole))
        )
        panel.body.addWidget(self.library_list, 1)

        self.library_stats = QLabel("")
        self.library_stats.setFont(ui_font(9))
        self.library_stats.setStyleSheet(f"color: {self.palette_.label_dim.name()};")
        panel.body.addWidget(self.library_stats)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        open_folder = QPushButton("Open folder")
        open_folder.clicked.connect(self._open_output_folder)
        actions.addWidget(open_folder)
        rescan = QPushButton("Import")
        rescan.setToolTip("Index audio files already in the output folder")
        rescan.clicked.connect(self._import_folder)
        actions.addWidget(rescan)
        panel.body.addLayout(actions)

        layout.addWidget(panel, 1)
        return column

    # ------------------------------------------------------------------ setup

    # ---------------------------------------------------------- analyser view

    # -- fitting the screen -----------------------------------------------------

    def _set_compact(self, compact: bool) -> None:
        """The compact arrangement, for a window too short for the normal one: PRE
        joins the transport row instead of stacking under it, GUARD joins the status
        text, and the hotkey hint (also in the tooltips and the tour) steps aside."""
        if compact == getattr(self, "_compact", False) or not hasattr(self, "_compact_row"):
            return
        self._compact = compact
        pre, guard = self._pre_block, self.guard_label
        if compact:
            self._meter_row.removeWidget(pre)
            index = self._compact_row.indexOf(self.hotkey_hint)
            if index < 0:
                self._compact_row.addWidget(pre, 0, Qt.AlignVCenter)
            else:
                self._compact_row.insertWidget(index, pre, 0, Qt.AlignVCenter)
            self._pre_column.removeWidget(guard)
            last = self._meta_column.count() - 1
            if last >= 0 and self._meta_column.itemAt(last).spacerItem() is not None:
                self._meta_column.insertWidget(last, guard)
            else:
                self._meta_column.addWidget(guard)
            guard.setAlignment(Qt.AlignLeft)
            for widget in self._compact_hide:
                widget.hide()
            self._library_column.setFixedWidth(LIBRARY_COMPACT)
            if getattr(self, "_left_area", None) is not None:
                self._left_area.setFixedWidth(LEFT_COMPACT)
            self.spectrum.setMinimumHeight(72)
            self.scope_page.setCompact(True)
            for layout, _m, _s, margin, spacing in getattr(self, "_compact_spacing", []):
                layout.setContentsMargins(margin, margin, margin, margin)
                layout.setSpacing(spacing)
        else:
            self._compact_row.removeWidget(pre)
            self._meter_row.addWidget(pre, 0)
            self._meta_column.removeWidget(guard)
            self._pre_column.addWidget(guard)
            guard.setAlignment(Qt.AlignHCenter)
            for widget in self._compact_hide:
                widget.show()
            self._library_column.setFixedWidth(LIBRARY_WIDTH)
            if getattr(self, "_left_area", None) is not None:
                self._left_area.setFixedWidth(LEFT_WIDTH)
            self.spectrum.setMinimumHeight(100)
            self.scope_page.setCompact(False)
            for layout, margin, spacing, _m, _s in getattr(self, "_compact_spacing", []):
                layout.setContentsMargins(margin, margin, margin, margin)
                layout.setSpacing(spacing)

    def _fit_arrangement(self) -> None:
        """Measure both arrangements. The window may shrink to the compact one's size;
        whichever fits the current height is the one on screen."""
        central = self.centralWidget()
        if central is None or not hasattr(self, "_compact_row"):
            return
        scoped = self.analyser_stack.currentWidget() is self.scope_page
        if scoped:
            # Measure from the tube's true minimum, not the width it holds right now.
            self.analyser_stack.setFixedWidth(self.scope_page.minimumSizeHint().width())
        self._set_compact(False)
        normal = self._measured_minimum(central)
        self._set_compact(True)
        compact = self._measured_minimum(central)
        self._normal_minimum = normal
        # Never let the compact minimum exceed the normal one in either direction.
        self.setMinimumSize(min(compact.width(), normal.width()),
                            min(compact.height(), normal.height()))
        self._set_compact(self._needs_compact())
        if scoped:
            self._fit_scope_width()
        wanted = getattr(self, "_wanted_size", None)
        if wanted is not None and self.isVisible():
            self._wanted_size = None
            # Maximised or full-screen, the size is the screen's: an explicit resize
            # would pop the window out of that state.
            if not (self.isMaximized() or self.isFullScreen()):
                self.resize(wanted.expandedTo(self.minimumSize()))

    def _needs_compact(self) -> bool:
        normal = getattr(self, "_normal_minimum", None)
        return normal is not None and (self.height() < normal.height()
                                       or self.width() < normal.width())

    def _fit_soon(self) -> None:
        """Measure once the layouts have settled (a view switch posts its own layout
        requests, and measuring before they run reads stale sizes)."""
        QTimer.singleShot(0, self._fit_arrangement)

    @staticmethod
    def _measured_minimum(central: QWidget) -> QSize:
        """The central widget's true minimum right now. Qt caches layout sizes until
        the layouts re-run, so let every pending layout request run first."""
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        for layout in [central.layout(), *central.findChildren(QLayout)]:
            if layout is not None:
                layout.invalidate()
        return central.minimumSizeHint()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if getattr(self, "_normal_minimum", None) is not None:
            self._set_compact(self._needs_compact())

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is getattr(self, "analyser_stage", None) and event.type() == QEvent.Resize:
            self._fit_scope_width()
        return super().eventFilter(watched, event)

    def _set_view(self, name: str) -> None:
        name = name if name in ("bars", "scope") else "bars"
        self.settings.ui.analyser_view = name
        for key, button in self.view_buttons.items():
            button.setChecked(key == name)

        scope = name == "scope"
        self.analyser_stack.setCurrentWidget(self.scope_page if scope else self.spectrum)
        # A stack reserves room for every page; only the one on screen should count,
        # or the scope's column keeps BARS from fitting a short screen.
        for page, policy in ((self.spectrum, (QSizePolicy.Expanding, QSizePolicy.Expanding)),
                             (self.scope_page, (QSizePolicy.Preferred, QSizePolicy.Preferred))):
            shown = page is self.analyser_stack.currentWidget()
            page.setSizePolicy(*policy) if shown else page.setSizePolicy(QSizePolicy.Ignored,
                                                                         QSizePolicy.Ignored)
        self._arrange_analyser(scope)
        self._fit_arrangement()
        self._fit_soon()
        self.range_bar.setVisible(not scope)
        # The high-resolution transform only runs while the tube is on screen.
        self.analysis.scope_enabled = scope
        if scope:
            self.analyser_hint.setText(
                "peaks on a label are in tune  ·  between labels is not"
            )
        else:
            self.analyser_hint.setText("")
            self.scope_page.scope.reset()
        self._scope_identity = None

    def _set_spectrum_range(self, low: float, high: float) -> None:
        analysis = self.settings.analysis
        analysis.spectrum_low = float(low)
        analysis.spectrum_high = float(high)
        self.analysis.set_spectrum_range(low, high)
        self._spectrum_identity = None
        self._sync_range_buttons()
        self._flash(
            f"Spectrum {hz_label(low)}-{hz_label(high)} Hz  ·  display range only, "
            "detection is unchanged"
        )

    def _update_spectrum_labels(self, centres) -> None:
        """Relabel the frequency axis when the range or band count changes.

        The legend matters more than it did: with a fixed 25 Hz - 20 kHz span you could
        learn where things sat, but once the range is adjustable an unlabelled display
        gives no way to tell which one you are looking at.
        """
        if centres is None or len(centres) == 0:
            return
        identity = (len(centres), round(float(centres[0]), 2), round(float(centres[-1]), 2))
        if identity == self._spectrum_identity:
            return
        self._spectrum_identity = identity
        self.spectrum.setLabels([hz_label(float(f)) for f in centres])

    def _sync_range_buttons(self) -> None:
        """Light the preset that matches the current range, or none if it is custom."""
        analysis = self.settings.analysis
        for name, low, high in SPECTRUM_RANGES:
            matched = (
                abs(analysis.spectrum_low - low) < 0.5
                and abs(analysis.spectrum_high - high) < 0.5
            )
            self.range_buttons[name].setChecked(matched)

    def _on_scope_octave(self, octave: int) -> None:
        self.settings.ui.scope_octave = int(octave)
        if octave:
            self.settings.ui.scope_last_octave = int(octave)
        self.scope_page.scope.reset()
        self._scope_identity = None

    def _on_scope_fine(self, fine: bool) -> None:
        self.settings.ui.scope_fine = bool(fine)
        self.analysis.scope_fine = bool(fine)
        # The trace stays up while the new kernel builds; the analyser keeps handing
        # over the old frame and says it is building, which the status line shows.
        rate = self.analysis.latest().sample_rate
        seconds = self.analysis.scope_window_seconds(rate, bool(fine))
        self._flash(
            f"FINE: {seconds:.1f} s window. Sharper low notes, slower to follow down there."
            if fine
            else f"Standard window: {seconds:.1f} s, faster response"
        )

    def _update_scope(self, snapshot, dt: float) -> None:
        frame = snapshot.scope
        page = self.scope_page
        octave = page.octave()

        if not frame.valid:
            page.setStatus(0.0, 0.0, "building…" if frame.building else "—")
            return

        # The tube only has new data when the DSP thread produces a frame.
        identity = (id(frame), octave)
        if identity == self._scope_identity:
            if snapshot.scope_building:
                self._scope_status(snapshot, frame, octave)
            return
        elapsed = max(dt, snapshot.timestamp - self._scope_stamp)
        self._scope_identity = identity
        self._scope_stamp = snapshot.timestamp

        ring = fold_ring(frame, octave)
        values = normalise_ring(ring, silent=snapshot.silent)

        markers: list[tuple[float, float, str]] = []
        if not snapshot.silent:
            for note in snapshot.notes[:8]:
                if octave and note.octave != octave:
                    continue
                turns = ring_position(note.midi, note.cents)
                index = int(turns * values.size) % max(1, values.size)
                markers.append((turns, float(values[index]), note.name))

        page.scope.setTrace(
            values,
            markers=markers,
            tuning_cents=snapshot.tuning_cents,
            silent=snapshot.silent,
            dt=min(0.5, elapsed),
        )

        self._scope_status(snapshot, frame, octave)

    def _scope_status(self, snapshot, frame, octave: int) -> None:
        reference_midi = 60 if octave == 0 else (octave + 1) * 12
        self.scope_page.setStatus(
            frame.resolution_at(reference_midi),
            frame.window_seconds,
            "building…" if snapshot.scope_building else self._peak_note(snapshot, octave),
        )

    def _peak_note(self, snapshot, octave: int) -> str:
        """Strongest note worth quoting a cents figure for.

        Below C3 the window cannot resolve much better than a quarter tone, and a kick
        drum is usually the loudest thing down there, so those notes are only used when
        nothing better is on offer.
        """
        if snapshot.silent or not snapshot.notes:
            return ""
        candidates = [
            note
            for note in snapshot.notes
            if not octave or note.octave == octave
        ]
        if not candidates:
            return ""
        reliable = [note for note in candidates if note.midi >= 48] or candidates
        strongest = max(reliable, key=lambda note: note.strength)
        return f"{strongest.name} {strongest.cents:+.0f}"

    def _first_run(self) -> None:
        # Format first: the device list triggers monitoring, and opening the stream
        # twice (once per default, once per saved setting) is both slow and, on WASAPI
        # loopback, a good way to upset the driver.
        self._suspend_monitoring = True
        try:
            self._load_format_settings()
            self._refresh_devices(force=False)
        finally:
            self._suspend_monitoring = False

        self.scope_page.setLastOctave(self.settings.ui.scope_last_octave)
        self.scope_page.setOctave(self.settings.ui.scope_octave)
        self.scope_page.setFine(self.settings.ui.scope_fine)
        self.analysis.scope_fine = self.settings.ui.scope_fine
        self._set_view(self.settings.ui.analyser_view)
        self._sync_range_buttons()

        self._update_folder_label()
        self._update_path_preview()
        self._populate_library()
        if self.settings.audio.monitor_on_launch:
            self._start_monitoring()
        else:
            self._set_status("Monitoring is off — press record to open the input.")
        # Offer the tour once. ASCOLTA_NO_TOUR keeps it out of tests and render tools.
        if not self.settings.ui.tour_offered and not os.environ.get("ASCOLTA_NO_TOUR"):
            QTimer.singleShot(900, self._offer_tour)

    def _bind_shortcuts(self) -> None:
        for old in self._shortcuts:
            old.setEnabled(False)
            old.deleteLater()
        self._shortcuts = []
        for key, slot in (
            (self.settings.hotkeys.record, self._toggle_record),
            (self.settings.hotkeys.pause, self._toggle_pause),
            (self.settings.hotkeys.stop, self._stop_record),
            (self.settings.hotkeys.catch, self._start_catch),
            ("F1", self._start_tour),
        ):
            if not key:
                continue  # a cleared hotkey: that action has no key
            try:
                shortcut = QShortcut(QKeySequence(key), self)
                shortcut.activated.connect(slot)
                # Settings refuses a key bound twice; if one gets through anyway, Qt
                # fires neither, and this is the only trace a log would show.
                shortcut.activatedAmbiguously.connect(
                    lambda key=key: log.warning("Hotkey %s is bound twice; nothing fired", key)
                )
                self._shortcuts.append(shortcut)
            except Exception:
                log.warning("Could not bind shortcut %s", key)

    def _restore_geometry(self) -> None:
        ui = self.settings.ui
        width, height = ui.window_width, ui.window_height
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            # Never open bigger than the screen: the default is sized for a desktop
            # monitor, and a 720-line laptop would lose the bottom of the window.
            room = screen.availableGeometry()
            width = min(width, room.width())
            height = min(height, room.height() - 32)  # the title bar
        # The true compact minimum is only known once the window is on screen (see
        # _fit_arrangement), so remember the size to come back to then.
        self._wanted_size = QSize(width, height)
        self.resize(width, height)
        if ui.maximised:
            self.setWindowState(self.windowState() | Qt.WindowMaximized)
        if ui.window_x is None or ui.window_y is None:
            return
        # Only restore the position if it still lands on a connected screen.
        point = QSize(ui.window_x, ui.window_y)
        for screen in QGuiApplication.screens():
            geometry = screen.availableGeometry()
            if geometry.contains(point.width() + 40, point.height() + 40):
                self.move(point.width(), point.height())
                return
        log.info("Saved window position is off-screen; centring instead")

    # ---------------------------------------------------------------- devices

    def _refresh_devices(self, force: bool = False) -> None:
        self.registry.show_all_apis = self.show_all_apis.isChecked()
        self.registry.refresh(rescan=force)
        self._populate_devices()
        if force:
            self._flash(f"{len(self.registry.devices)} capture sources found")

    def _populate_devices(self) -> None:
        needle = self.device_filter.text().strip()
        self._devices = self.registry.filter(needle)
        previous = self.settings.audio.device_uid

        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for device in self._devices:
            self.device_combo.addItem(device.display_name, device.uid)
        self.device_combo.blockSignals(False)

        if not self._devices:
            self.device_info.setText(
                "No capture sources match the filter." if needle else
                "No capture sources found. Check that a device is connected and enabled."
            )
            return

        index = self.device_combo.findData(previous)
        if index < 0:
            recommended = self.registry.recommended()
            index = self.device_combo.findData(recommended.uid) if recommended else 0
        self.device_combo.setCurrentIndex(max(0, index))
        self._on_device_changed()

    def _current_device(self) -> DeviceInfo | None:
        uid = self.device_combo.currentData()
        return self.registry.get(uid) if uid else None

    def _on_device_changed(self) -> None:
        device = self._current_device()
        if device is None:
            return
        self.settings.audio.device_uid = device.uid
        self.settings.audio.device_name = device.name
        self.device_info.setText(device.detail)
        self._populate_rates(device)
        self._update_path_preview()
        if not self.engine.is_recording:
            self._start_monitoring()

    def _populate_rates(self, device: DeviceInfo) -> None:
        rates = self.registry.supported_sample_rates(device)
        current = self.settings.audio.sample_rate
        self.rate_combo.blockSignals(True)
        self.rate_combo.clear()
        for rate in rates:
            self.rate_combo.addItem(f"{rate / 1000:g} kHz", rate)
        index = self.rate_combo.findData(current)
        if index < 0:
            index = self.rate_combo.findData(48000)
        if index < 0:
            index = 0
        self.rate_combo.setCurrentIndex(index)
        self.rate_combo.blockSignals(False)

    def _on_show_all_toggled(self, checked: bool) -> None:
        self.registry.show_all_apis = checked
        self._populate_devices()

    # ----------------------------------------------------------------- format

    def _load_format_settings(self) -> None:
        audio = self.settings.audio
        fmt = AudioFormat.from_string(audio.audio_format)
        self.format_combo.blockSignals(True)
        self.format_combo.setCurrentIndex(
            {"wav": 0, "flac": 1, "ogg": 2}.get(fmt.value, 0)
        )
        self.format_combo.blockSignals(False)
        self.channels_combo.blockSignals(True)
        self.channels_combo.setCurrentIndex(1 if audio.channels >= 2 else 0)
        self.channels_combo.blockSignals(False)
        self._on_format_changed(save=False)

    def _selected_format(self) -> AudioFormat:
        return (AudioFormat.WAV, AudioFormat.FLAC, AudioFormat.OGG)[
            max(0, self.format_combo.currentIndex())
        ]

    def _on_format_changed(self, *_args, save: bool = True) -> None:
        fmt = self._selected_format()
        depths = fmt.supported_bit_depths()
        self.depth_combo.blockSignals(True)
        self.depth_combo.clear()
        if depths:
            for label, value in BIT_DEPTHS.items():
                if value in depths:
                    self.depth_combo.addItem(label, value)
            index = self.depth_combo.findData(self.settings.audio.bit_depth)
            self.depth_combo.setCurrentIndex(max(0, index))
            self.depth_combo.setEnabled(True)
        else:
            self.depth_combo.addItem("Vorbis q5", 0)
            self.depth_combo.setEnabled(False)
        self.depth_combo.blockSignals(False)
        self._update_path_preview()
        if save:
            self._save_format_settings()

    def _save_format_settings(self) -> None:
        audio = self.settings.audio
        audio.audio_format = self._selected_format().value
        depth = self.depth_combo.currentData()
        if depth:
            audio.bit_depth = int(depth)
        audio.channels = 2 if self.channels_combo.currentIndex() == 1 else 1
        rate = self.rate_combo.currentData()
        if rate:
            audio.sample_rate = int(rate)

    def _on_stream_setting_changed(self) -> None:
        self._save_format_settings()
        self._update_path_preview()
        if not self.engine.is_recording:
            self._start_monitoring()

    # --------------------------------------------------------------- monitor

    def _start_monitoring(self) -> None:
        if self._suspend_monitoring:
            return
        device = self._current_device()
        if device is None:
            return
        rate = int(self.rate_combo.currentData() or 48000)
        channels = 2 if self.channels_combo.currentIndex() == 1 else 1
        channels = min(channels, max(1, device.channels))
        started = self.engine.start_monitoring(
            device,
            rate,
            channels,
            block_size=self.settings.audio.block_size,
            exclusive=self.settings.audio.exclusive_mode,
        )
        if started:
            self.analysis.reset()
            session = self.engine.session
            self.stream_label.setText(
                f"{session.sample_rate / 1000:g} kHz · "
                f"{'stereo' if session.channels > 1 else 'mono'} · "
                f"{session.latency * 1000:.0f} ms"
            )
        self._drain_events()

    # --------------------------------------------------------------- recording

    def _toggle_record(self) -> None:
        if self.engine.is_recording:
            self._stop_record()
        else:
            self._start_record()

    def _start_catch(self) -> None:
        """Catch: record, starting with what already played. The whole point is the
        moment you only noticed after it happened."""
        if self.engine.is_recording:
            return
        self._start_record(catch=True)

    def _start_record(self, catch: bool = False) -> None:
        device = self._current_device()
        if device is None:
            self._flash("Select a capture source first", warning=True)
            return
        if not self.engine.is_streaming:
            self._start_monitoring()
            if not self.engine.is_streaming:
                return

        path = self._next_path()
        fmt = self._selected_format()
        depth = int(self.depth_combo.currentData() or 24)
        wanted = float(getattr(self, "catch_seconds", 30.0)) if catch else 0.0
        caught = min(wanted, self.engine.catch_available())
        spec = RecordingSpec(
            path=path, audio_format=fmt, bit_depth=depth, catch_seconds=caught
        )
        self._take_keys = {}
        self._take_bpms = []

        if self.engine.start_recording(spec):
            self._set_recording_ui(True)
            if catch and caught > 0.5:
                self._flash(f"Caught {caught:.0f} s from before you pressed · {path.name}")
            elif catch:
                self._flash("Nothing to catch yet: the source only just opened. Recording from now.")
            else:
                self._flash(f"Recording to {path.name}")
        self._drain_events()

    def _stop_record(self) -> None:
        if not self.engine.is_recording:
            return
        self.engine.stop_recording(wait=True)
        self._set_recording_ui(False)
        self._drain_events()

    def _toggle_pause(self) -> None:
        if not self.engine.is_recording:
            return
        if self.engine.is_paused:
            self.engine.resume_recording()
        else:
            self.engine.pause_recording()
        self._drain_events()

    def _set_recording_ui(self, recording: bool) -> None:
        self.pause_button.setEnabled(recording)
        self.stop_button.setEnabled(recording)
        if getattr(self, "catch_button", None) is not None:
            self.catch_button.setEnabled(not recording)
        for widget in (
            self.device_combo,
            self.rate_combo,
            self.format_combo,
            self.depth_combo,
            self.channels_combo,
            self.name_edit,
        ):
            widget.setEnabled(not recording)

    def _next_path(self, create: bool = True) -> Path:
        device = self._current_device()
        rate = int(self.rate_combo.currentData() or 48000)
        fmt = self._selected_format()
        stem = naming.render_template(
            self.settings.library.filename_template,
            name=self.name_edit.text() or "recording",
            device=device.name if device else "",
            sample_rate=rate,
            audio_format=fmt.value,
        )
        directory = self.settings.output_directory()
        if self.settings.library.organize_by_date:
            directory = directory / time.strftime("%Y-%m-%d")
        return naming.unique_path(directory, stem, fmt.extension, create=create)

    def _update_path_preview(self) -> None:
        try:
            path = self._next_path(create=False)  # looking must not make today's folder
            self.path_preview.setText(f"→ {path.name}")
        except Exception:
            self.path_preview.setText("")

    # ------------------------------------------------------------------ ticks

    def _on_fast_tick(self) -> None:
        now = time.monotonic()
        dt = min(0.2, max(0.001, now - self._last_frame))
        self._last_frame = now

        levels = self.engine.levels
        self.meter.setLevels(levels.peak, dt)

        snapshot = self.analysis.latest()
        if snapshot.active and self.settings.ui.analyser_view == "bars":
            if snapshot.spectrum.size != self.spectrum._bands:
                self.spectrum.setBandCount(int(snapshot.spectrum.size))
            self._update_spectrum_labels(snapshot.band_centres)
            self.spectrum.setSpectrum(snapshot.spectrum, snapshot.spectrum_peaks)
        elif self.settings.ui.analyser_view == "scope":
            self._update_scope(snapshot, dt)

        if self.engine.is_recording:
            self.timer_display.setText(_format_clock(self.engine.recorded_duration))

        # Lamps
        self.brand.lamp_signal.setLevel(min(1.0, levels.peak_max * 3.0))
        # CLIP: red for an actual (post-gain) clip, amber while the guard is holding
        # gain down, red with a warning tooltip when the source clipped in hardware
        # before any of this ever ran -- that one Ascolta can only report, not fix.
        if levels.input_clipped:
            self.brand.lamp_clip.setColour(self.palette_.danger)
            self.brand.lamp_clip.setLevel(1.0)
            self.brand.lamp_clip.setToolTip(
                "The input clipped before Ascolta saw it -- turn the source down."
            )
        elif self.meter.clipping:
            self.brand.lamp_clip.setColour(self.palette_.danger)
            self.brand.lamp_clip.setLevel(1.0)
            self.brand.lamp_clip.setToolTip("Clipping.")
        elif levels.guarded:
            self.brand.lamp_clip.setColour(self.palette_.warn)
            self.brand.lamp_clip.setLevel(1.0)
            self.brand.lamp_clip.setToolTip("The clip guard is holding the gain down.")
        else:
            self.brand.lamp_clip.setColour(self.palette_.danger)
            self.brand.lamp_clip.setLevel(0.0)
            self.brand.lamp_clip.setToolTip("")

        guard_label = getattr(self, "guard_label", None)
        if guard_label is not None:
            preamp = self.engine.preamp
            guard_label.setText(f"GUARD {preamp.guard_db:.1f} dB" if preamp.guarded else "")

        if self.engine.is_recording and not self.engine.is_paused:
            self._blink = (self._blink + dt) % 1.0
            self.brand.lamp_rec.setLevel(1.0 if self._blink < 0.55 else 0.25)
            self.record_button.setLit(1.0 if self._blink < 0.55 else 0.4)
        elif self.engine.is_paused:
            self.brand.lamp_rec.setLevel(0.5)
            self.record_button.setLit(0.5)
        else:
            self.brand.lamp_rec.setLevel(0.0)
            self.record_button.setLit(0.0)

        self.pause_button.setLit(1.0 if self.engine.is_paused else 0.0)
        self.brand.lamp_beat.setLevel(self._beat_level(snapshot, now))

    def _beat_level(self, snapshot, now: float) -> float:
        tempo = snapshot.tempo
        if not tempo.locked or tempo.beat_period <= 0:
            return 0.0
        elapsed = now - snapshot.timestamp
        phase = (tempo.beat_phase + elapsed / tempo.beat_period) % 1.0
        # Sharp flash on the beat, quick decay after it.
        return float(max(0.0, 1.0 - phase * 7.0))

    def _on_slow_tick(self) -> None:
        self._drain_events()
        snapshot = self.analysis.latest()

        if self.engine.is_recording and not self.engine.is_paused and snapshot.active \
                and not snapshot.silent:
            if snapshot.key.valid and snapshot.key.confidence > 0.3:
                votes = getattr(self, "_take_keys", {})
                votes[snapshot.key.name] = votes.get(snapshot.key.name, 0) + 1
                self._take_keys = votes
            if snapshot.tempo.locked and snapshot.tempo.bpm > 0:
                getattr(self, "_take_bpms", []).append(float(snapshot.tempo.bpm))

        if snapshot.active and not snapshot.silent:
            key = snapshot.key
            self.key_display.setText(key.name if key.valid else "")
            self.key_display.setDim(1.0 if key.confidence > 0.3 else 0.55)

            tempo = snapshot.tempo
            if tempo.bpm > 0:
                self.bpm_display.setText(f"{tempo.bpm:5.1f}".strip())
                self.bpm_display.setDim(1.0 if tempo.locked else 0.5)
            else:
                self.bpm_display.setText("")

            chord = snapshot.chord
            self.chord_display.setText(chord.name[:8] if chord.valid else "")
            self.chord_display.setDim(
                1.0 if chord.confidence > 0.45 else 0.6
            )

            self.notes_display.setText(tabulate_notes(snapshot.notes))
        elif snapshot.active:
            self.chord_display.setText("")
            self.notes_display.setText("")

        if not self.engine.is_recording:
            self.timer_display.setText("00:00:00.0")
            self.size_label.setText("—")
        else:
            frames = self.engine.recorded_frames
            session = self.engine.session
            fmt = self._selected_format()
            depth = int(self.depth_combo.currentData() or 24)
            estimate = frames * fmt.bytes_per_frame(session.channels, depth)
            self.size_label.setText(format_size(estimate))

        self._update_health(snapshot)

        state = self.engine.state.value.upper()
        colour = {
            "RECORDING": self.palette_.danger,
            "PAUSED": self.palette_.warn,
            "MONITORING": self.palette_.ok,
            "ERROR": self.palette_.danger,
        }.get(state, self.palette_.label_dim)
        self.state_label.setText("READY" if state == "MONITORING" else state)
        self.state_label.setStyleSheet(f"color: {colour.name()};")

        if self._status_until and time.monotonic() > self._status_until:
            self._status_until = 0.0
            self._set_status(self._idle_status())

    def _update_health(self, snapshot) -> None:
        import shutil

        xruns = self.engine.xrun_count
        dropped = self.engine.dropped_frames
        clips = self.engine.clip_count

        try:
            free = shutil.disk_usage(self.settings.output_directory()).free
            free_text = format_size(free)
        except OSError:
            free_text = "unknown"

        values = {
            "Buffer glitches": (str(xruns), xruns > 0),
            "Frames dropped": (str(dropped), dropped > 0),
            "Clips": (str(clips), clips > 0),
            "Analysis load": (f"{snapshot.cpu_ms:.1f} ms", snapshot.cpu_ms > 12),
            "Disk free": (free_text, free < 2 * 1024**3 if free_text != "unknown" else False),
        }
        hours = self._hours_left(free) if free_text != "unknown" else None
        values["Time left"] = (
            "—" if hours is None else f"{int(hours)} h {int(hours % 1 * 60):02d} m",
            hours is not None and hours < 0.5,
        )
        summary = getattr(self, "health_summary", None)
        if summary is not None:
            summary.setText(self._health_line(xruns, dropped, clips, free_text,
                                              free if free_text != "unknown" else None))
        for name, (text, bad) in values.items():
            label = self._health_values.get(name)
            if label is None:
                continue
            label.setText(text)
            label.setStyleSheet(
                f"color: {(self.palette_.warn if bad else self.palette_.label).name()};"
            )

    def _health_line(self, xruns, dropped, clips, free_text, free) -> str:
        """One line a person can read at a glance: is it fine, and how long can I go."""
        trouble = []
        if dropped:
            trouble.append(f"{dropped} frames dropped")
        if xruns:
            trouble.append(f"{xruns} glitches")
        if clips:
            trouble.append(f"{clips} clips")
        head = "● all good" if not trouble else "● " + ", ".join(trouble)
        left = ""
        hours = self._hours_left(free)
        if hours is not None:
            left = (f"  ·  {free_text} free ≈ {int(hours)} h {int(hours % 1 * 60):02d} m "
                    f"of recording")
        return head + left

    def _hours_left(self, free) -> float | None:
        """Hours of recording the free space holds, in the current format."""
        if free is None:
            return None
        session = self.engine.session
        rate = float(self.rate_combo.currentData() or session.sample_rate or 48000)
        channels = 2 if self.channels_combo.currentIndex() == 1 else 1
        depth = int(self.depth_combo.currentData() or 24)
        per_second = rate * self._selected_format().bytes_per_frame(channels, depth)
        return free / per_second / 3600.0 if per_second > 0 else None

    def _idle_status(self) -> str:
        parts = []
        session = self.engine.session
        if session.device:
            parts.append(session.device.name)
        if self.engine.xrun_count:
            parts.append(f"{self.engine.xrun_count} buffer glitches")
        if self.engine.dropped_frames:
            parts.append(f"{self.engine.dropped_frames} frames dropped")
        snapshot = self.analysis.latest()
        if snapshot.active and abs(snapshot.tuning_cents) > 8:
            parts.append(f"tuning {snapshot.tuning_cents:+.0f} cents")
        return "   ·   ".join(parts)

    def _drain_events(self) -> None:
        for event in self.engine.poll_events():
            if event.type is EventType.ERROR:
                log.error("Engine error: %s", event.message)
                self._flash(event.message, warning=True)
                QMessageBox.warning(self, "Ascolta", event.message)
                self._set_recording_ui(False)
            elif event.type is EventType.WARNING:
                self._flash(event.message, warning=True)
            elif event.type is EventType.DEVICE_LOST:
                # The engine rests in ERROR, so say what gets it going again.
                self._flash(f"Device lost: {event.message} -- plug it back in, or pick "
                            "another source under LISTENING TO.", warning=True)
                self._set_recording_ui(False)
            elif event.type is EventType.RECORDING_FINISHED:
                self._on_recording_finished(event.payload)

    def _on_recording_finished(self, result) -> None:
        if result is None or result.frames == 0:
            if result is not None and result.error:
                self._flash(result.error, warning=True)
            return
        session = self.engine.session
        snapshot = self.analysis.latest()
        key, bpm = self._take_key(snapshot), self._take_bpm(snapshot)
        parts = result.parts or [(result.path, result.frames)]
        for path, frames in parts:
            entry = self.library.add_recording(
                filepath=path,
                duration=frames / max(1, session.sample_rate),
                sample_rate=session.sample_rate,
                channels=session.channels,
                audio_format=path.suffix.lstrip("."),
                bit_depth=int(self.depth_combo.currentData() or 24),
                peak_level=self.engine.levels.peak_max,
                device=session.device.name if session.device else "",
                key=key,
                bpm=bpm,
                preamp_db=self.engine.preamp.effective_db,
            )
            self.settings.add_recent(str(path))
        self.settings.save()
        self._populate_library()
        if len(parts) > 1:
            self._flash(f"Saved in {len(parts)} parts (a WAV can't pass 4 GB) · "
                        f"{parts[0][0].stem} …")
        else:
            self._flash(
                f"Saved {entry.filename} · {entry.duration_formatted} · {entry.size_formatted}"
            )

    def _take_key(self, snapshot) -> str:
        """The key that held for most of the take. The old tag was whatever was on
        screen at the moment you pressed stop -- often the fade-out, or silence."""
        votes = getattr(self, "_take_keys", {})
        if votes:
            name, count = max(votes.items(), key=lambda item: item[1])
            if count >= 3:
                return name
        return snapshot.key.name if snapshot.key.valid else ""

    def _take_bpm(self, snapshot) -> float:
        bpms = getattr(self, "_take_bpms", [])
        if len(bpms) >= 3:
            return float(sorted(bpms)[len(bpms) // 2])   # median: ignores the odd flip
        return snapshot.tempo.bpm if snapshot.tempo.locked else 0.0

    # ---------------------------------------------------------------- library

    def _populate_library(self) -> None:
        query = self.library_search.text()
        entries = self.library.search(query) if query else self.library.all()

        self.library_list.setUpdatesEnabled(False)
        self.library_list.clear()
        for entry in entries[:400]:
            missing = "" if entry.exists else "  (missing)"
            item = QListWidgetItem(take_label(entry, missing))
            item.setData(Qt.UserRole, entry.id)
            if not entry.exists:
                item.setForeground(self.palette_.inactive)
            self.library_list.addItem(item)
        if not entries:
            placeholder = QListWidgetItem(
                "No recordings yet.\nPress RECORD, or use Import to index existing files."
                if not query
                else "Nothing matches that search."
            )
            placeholder.setFlags(Qt.NoItemFlags)
            placeholder.setForeground(self.palette_.label_dim)
            self.library_list.addItem(placeholder)
        self.library_list.setUpdatesEnabled(True)

        stats = self.library.stats()
        self.library_stats.setText(
            f"{stats['count']} recordings · {stats['duration_formatted']} · "
            f"{stats['size_formatted']}"
        )

    def _library_menu(self, position) -> None:
        item = self.library_list.itemAt(position)
        if item is None:
            return
        entry_id = item.data(Qt.UserRole)
        entry = self.library.get(entry_id)
        if entry is None:
            return

        menu = QMenu(self)
        play = QAction("Play", menu)
        play.triggered.connect(lambda: self._play_entry(entry_id))
        menu.addAction(play)

        reveal = QAction("Show in Explorer", menu)
        reveal.triggered.connect(lambda: self._reveal(entry.path))
        menu.addAction(reveal)

        menu.addSeparator()
        favourite = QAction("Unfavourite" if entry.favorite else "Favourite", menu)
        favourite.triggered.connect(lambda: self._toggle_favourite(entry_id))
        menu.addAction(favourite)

        remove = QAction("Remove from library", menu)
        remove.triggered.connect(lambda: self._remove_entry(entry_id, False))
        menu.addAction(remove)

        delete = QAction("Delete file…", menu)
        delete.triggered.connect(lambda: self._remove_entry(entry_id, True))
        menu.addAction(delete)

        menu.exec(self.library_list.mapToGlobal(position))
        menu.deleteLater()  # it is a child of the window: left alone, one per right-click stays

    def _play_entry(self, entry_id: str) -> None:
        entry = self.library.get(entry_id)
        if entry is None:
            return
        if not entry.exists:
            self._flash("That file no longer exists", warning=True)
            return
        try:
            os.startfile(str(entry.path))  # noqa: S606 - user-initiated
        except Exception as exc:
            self._flash(f"Could not open the file: {exc}", warning=True)

    def _reveal(self, path: Path) -> None:
        try:
            if path.exists():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                os.startfile(str(path.parent))
        except Exception as exc:
            log.warning("Could not reveal %s: %s", path, exc)

    def _toggle_favourite(self, entry_id: str) -> None:
        entry = self.library.get(entry_id)
        if entry is None:
            return
        entry.favorite = not entry.favorite
        self.library.update(entry)
        self._populate_library()

    def _remove_entry(self, entry_id: str, delete_file: bool) -> None:
        entry = self.library.get(entry_id)
        if entry is None:
            return
        if delete_file and self.settings.library.confirm_delete:
            answer = QMessageBox.question(
                self,
                "Delete recording",
                f"Permanently delete {entry.filename}?\n\nThis cannot be undone.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self.library.remove(entry_id, delete_file=delete_file)
        self._populate_library()

    def _import_folder(self) -> None:
        directory = self.settings.output_directory()
        added = self.library.import_folder(directory)
        self._populate_library()
        self._flash(
            f"Imported {added} file{'s' if added != 1 else ''} from {directory.name}"
            if added
            else "No new files found"
        )

    def _open_output_folder(self) -> None:
        try:
            os.startfile(str(self.settings.output_directory()))
        except Exception as exc:
            self._flash(f"Could not open the folder: {exc}", warning=True)

    def _choose_folder(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Choose output folder", str(self.settings.output_directory())
        )
        if not directory:
            return
        self.settings.library.output_directory = directory
        self.settings.save()
        self._update_folder_label()
        self._update_path_preview()

    def _update_folder_label(self) -> None:
        self.folder_label.setText(str(self.settings.output_directory()))

    # --------------------------------------------------------------- settings

    def _open_settings(self) -> None:
        from .settings_dialog import SettingsDialog

        before = self._appearance_key()
        stream_before = (self.settings.audio.block_size, self.settings.audio.exclusive_mode,
                         self.settings.audio.catch_seconds)
        dialog = SettingsDialog(self, self.settings, self.palette_)
        # Delete it once it closes: kept, every dialog ever opened stayed a hidden
        # child of the window, and every look change restyled them all until Qt's
        # style engine corrupted the heap: the crash on clicking Settings, 2026-09-27.
        dialog.finished.connect(dialog.deleteLater)
        if dialog.exec():
            if dialog.tour_requested:
                QTimer.singleShot(0, self._start_tour)
            self.settings.save()
            self.catch_seconds = float(self.settings.audio.catch_seconds)
            self.engine.catch_seconds = self.catch_seconds
            self.engine.guard_default_loopback = self.settings.audio.clip_guard_loopback
            self.engine.guard_default_inputs = self.settings.audio.clip_guard_inputs
            self.engine.guard_reset = self.settings.audio.guard_reset
            device = self._current_device()
            if device is not None:
                self.engine.preamp.guard_enabled = (
                    self.engine.guard_default_loopback if device.is_loopback
                    else self.engine.guard_default_inputs
                )
            self._bind_shortcuts()
            if self._appearance_key() != before:
                # A look picked here beats the render tools' ASCOLTA_LOOK override.
                os.environ.pop("ASCOLTA_LOOK", None)
                self._rebuild_ui()
            else:
                self._refresh_labels()
            self.analysis.configure(
                bands=self.settings.analysis.bands,
                fft_size=self.settings.analysis.fft_size,
                reference=self.settings.analysis.tuning_reference,
                chord_sensitivity=self.settings.analysis.chord_sensitivity,
                tempo_range=(
                    self.settings.analysis.tempo_min,
                    self.settings.analysis.tempo_max,
                ),
                floor_db=self.settings.analysis.spectrum_floor_db,
                spectrum_range=(
                    self.settings.analysis.spectrum_low,
                    self.settings.analysis.spectrum_high,
                ),
            )
            self.analysis.ears_enabled = bool(self.settings.analysis.share_ears)
            self.analysis.ears_share_mic_wave = bool(self.settings.analysis.share_mic_wave)
            self.spectrum.setBandCount(self.settings.analysis.bands)
            self._spectrum_identity = None
            self._sync_range_buttons()
            self._update_folder_label()
            self._update_path_preview()
            stream_after = (self.settings.audio.block_size,
                            self.settings.audio.exclusive_mode,
                            self.settings.audio.catch_seconds)
            if stream_after != stream_before and not self.engine.is_recording:
                # The buffer size and the Catch history are fixed when the input opens.
                self._start_monitoring()
            self._flash("Settings saved")

    def _appearance_key(self) -> tuple:
        ui = self.settings.ui
        return (ui.look, ui.readouts, ui.segments, ui.glow_strength, ui.ghost_segments,
                ui.display, ui.display_board, ui.more_displays)

    def _apply_appearance_settings(self) -> None:
        ui = self.settings.ui
        theme.configure(look=ui.look, readouts=ui.readouts)
        vfd.set_options(segments=ui.segments, glow=ui.glow_strength,
                        ghosts=ui.ghost_segments)
        lcd.set_style(theme.display_for(ui.display, ui.more_displays),
                      board=ui.display_board and ui.more_displays)
        application = QApplication.instance()
        if application is not None:
            application.setFont(ui_font(12))

    def _refresh_labels(self) -> None:
        """Text that quotes a setting (Catch length, hotkeys) without a rebuild."""
        self.catch_button.setCaption(self._catch_label())
        self.catch_button.setToolTip(self._catch_tooltip())
        hint = getattr(self, "hotkey_hint", None)
        if hint is not None:
            hint.setText(self._hotkey_hint())

    def _rebuild_ui(self) -> None:
        """Rebuild the whole face in the new look, live. The engine, the analyser and
        any take in progress carry on untouched: only widgets are replaced, and the
        stream is not reopened (monitoring stays suspended while the combos refill)."""
        if self.tour is not None:
            self.tour.finish()
        recording = self.engine.is_recording
        keep = self.size()
        name = self.name_edit.text()
        stream_text = self.stream_label.text()
        show_all = self.show_all_apis.isChecked()

        self._apply_appearance_settings()
        self.palette_ = palette_for()
        self.setStyleSheet(stylesheet(self.palette_))
        self._scope_identity = None
        self._spectrum_identity = None
        # Forget what only the old layout had. Notte and Giorno add footer widgets
        # and wrap three loaders on the instance (fresh.build_fresh_ui); left behind,
        # the wrappers stack up and the timers write into deleted labels.
        # (Not "name": that holds the take's name, restored below.)
        for attribute in ("health_summary", "format_chip", "folder_chip", "_refresh_chips",
                          "_load_format_settings", "_populate_rates", "_update_folder_label",
                          "_bars_pixel_sizes", "_notes_width_at_bars", "_compact"):
            self.__dict__.pop(attribute, None)
        self._build_ui()

        self._suspend_monitoring = True
        try:
            self.show_all_apis.blockSignals(True)
            self.show_all_apis.setChecked(show_all)
            self.show_all_apis.blockSignals(False)
            self._load_format_settings()
            self._populate_devices()
        finally:
            self._suspend_monitoring = False
        self.scope_page.setLastOctave(self.settings.ui.scope_last_octave)
        self.scope_page.setOctave(self.settings.ui.scope_octave)
        self.scope_page.setFine(self.settings.ui.scope_fine)
        self._set_view(self.settings.ui.analyser_view)
        # The new face is measured before its layouts have settled, and that first
        # measurement can push the window up to a minimum the settled face doesn't
        # need; nothing gave that growth back, and the grown size was saved on
        # close. Come back to the size the user had once the deferred fit (posted
        # by _set_view) knows the real minimum, exactly as launch does.
        self._wanted_size = keep
        self._sync_range_buttons()
        self._update_folder_label()
        self.name_edit.setText(name)
        self._update_path_preview()
        self._populate_library()
        self.stream_label.setText(stream_text)
        self._set_recording_ui(recording)
        from ..app import use_dark_titlebar

        use_dark_titlebar(self, self.palette_.style != "giorno")
        log.info("Rebuilt the face: %s / %s / %d segments", self.settings.ui.look,
                 self.settings.ui.readouts, self.settings.ui.segments)

    # ------------------------------------------------------------------- tour

    def _offer_tour(self) -> None:
        """The first-run tour, once the window is on screen: with the start-up screen
        up, the window is built (and this scheduled) before it's shown."""
        if not self.isVisible():
            QTimer.singleShot(300, self._offer_tour)
            return
        self._start_tour()

    def _start_tour(self) -> None:
        from .tour import Tour

        if self.tour is not None:
            return
        if not self.settings.ui.tour_offered:
            self.settings.ui.tour_offered = True
            self.settings.save()
        self.tour = Tour(self)
        self.tour.finished.connect(self._tour_closed)
        self.tour.start()

    def _tour_closed(self) -> None:
        self.tour = None

    # ----------------------------------------------------------------- status

    def _flash(self, text: str, warning: bool = False) -> None:
        self._status_until = time.monotonic() + 6.0
        self._set_status(text, warning)

    def _set_status(self, text: str, warning: bool = False) -> None:
        colour = self.palette_.warn if warning else self.palette_.label_dim
        self.status_bar.setStyleSheet(
            f"color: {colour.name()}; background: {self.palette_.panel_deep.name()};"
            "padding-left: 14px;"
        )
        self.status_bar.setText(text)

    # ------------------------------------------------------------------ close

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._closing:
            event.accept()
            return

        if self.engine.is_recording:
            answer = QMessageBox.question(
                self,
                "Recording in progress",
                "Stop the recording and quit?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return

        self._closing = True
        self._fast_timer.stop()
        self._slow_timer.stop()

        try:
            self.engine.close()  # joins the writer, flushes the file
            self._drain_events()
        except Exception:
            log.exception("Error shutting the engine down")

        self.analysis.stop()
        self.analysis.join(timeout=2.0)

        ui = self.settings.ui
        ui.maximised = self.isMaximized()
        if ui.maximised:
            # Remember the window it goes back to, not the screen-sized frame it is in.
            normal = self.normalGeometry()
            frame = self.frameGeometry()
            inner = self.geometry()
            ui.window_width, ui.window_height = normal.width(), normal.height()
            ui.window_x = normal.x() - (inner.x() - frame.x())
            ui.window_y = normal.y() - (inner.y() - frame.y())
        else:
            ui.window_width = self.width()
            ui.window_height = self.height()
            ui.window_x = self.x()
            ui.window_y = self.y()
        self._save_format_settings()
        self.settings.save()
        self.library.save_if_dirty()
        log.info("Shutdown complete")
        event.accept()


def pretty_key(name: str) -> str:
    """Lead-sheet accidentals for text: F#m -> F♯m, Bbm7b5 -> B♭m7♭5."""
    out = []
    for index, ch in enumerate(name):
        if ch == "#":
            out.append("♯")
        elif ch == "b" and index > 0 and (name[index - 1] in "ABCDEFG" or name[index - 1].isdigit()):
            out.append("♭")
        else:
            out.append(ch)
    return "".join(out)


def take_label(entry, missing: str = "") -> str:
    """Two lines per take: the name, then length and what the music was."""
    tags = [entry.duration_formatted]
    if entry.key:
        tags.append(pretty_key(entry.key))
    if entry.bpm:
        tags.append(f"{entry.bpm:.0f} BPM")
    tags.append(entry.audio_format.upper())
    return f"{entry.filename}{missing}\n" + "   ·   ".join(tags)


def _format_clock(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    tenths = int((seconds - int(seconds)) * 10)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{tenths}"
