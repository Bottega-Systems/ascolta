"""Settings. Simple by default; everything the engine can tune, one switch away.

Basics is what most people ever touch: the look, the readouts, how far back Catch
reaches, where takes go, the keys, and whether other programs may read the analysis.
"Show advanced" adds the analyser, the display and the audio driver: every setting the
software already had, with a knob.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, paths
from ..utils import naming
from ..utils.settings import SettingsManager, hotkey_conflicts
from . import theme
from .theme import ACCENTS, LOOK_TITLES, LOOKS, READOUT_TITLES, READOUTS, Palette, ui_font
from .widgets import lcd, vfd
from .widgets.encoder import Encoder


#: Short names for the colour cards (the full titles are their tooltips).
COLOUR_NAMES = {"aqua_amber": "Aqua + amber", "aqua": "Aqua", "amber": "Amber",
                "classic": "Classic LED"}

#: What the style descriptions on the display cards say.
DISPLAY_NOTES = {
    "auto": "VFD in Notte and Officina, the amber LCD in Giorno.",
    "vfd": "Glowing segments, like a hi-fi deck's display.",
    "calculator": "Printed segments on warm grey glass: a pocket calculator.",
    "meter": "Bold black segments on cool glass: a meter module.",
    "amber_matrix": "Dark dots on amber: an unlit character LCD.",
    "green_matrix": "A backlit yellow-green character LCD.",
    "blue_matrix": "White dots on a blue backlight.",
}


def paint_sample(painter: QPainter, rect: QRectF, style, scheme: str = "aqua_amber",
                 segments: int = 14, pal: Palette | None = None, board: bool = False,
                 texts: tuple[str, ...] = ("F#m", "128")) -> None:
    """A little readout exactly as a display would draw it: the VFD in a colour
    scheme, or an LCD style (on its circuit board, if asked)."""
    pixel = max(12, int(rect.height() * (0.46 if board else 0.62)))
    cell_w, cell_h = vfd.cell_metrics(pixel)
    if style is None:
        painter.setPen(QPen(QColor(0, 0, 0, 160), 1))
        painter.setBrush(pal.recess if pal is not None else QColor("#101312"))
        painter.drawRoundedRect(rect, 4, 4)
        inner = rect
    elif board:
        lcd.paint_module(painter, rect, style, "", True, ui_font(7, bold=True))
        inner = rect.adjusted(12, 14, -12, -11)
    else:
        inner = lcd.paint_panel(painter, rect, style)
    main, music, _harmony = READOUTS.get(scheme, READOUTS["aqua_amber"])
    accents = (ACCENTS[music], ACCENTS[main], ACCENTS[main])
    prepared = [lcd.prepare(text, style) for text in texts]
    widths = [lcd.readout_width(text, cell_w, style) for text in prepared]
    gap = cell_w * 0.55
    x = inner.center().x() - (sum(widths) + gap * (len(texts) - 1)) / 2
    y = inner.center().y() - cell_h / 2
    for text, width, colours in zip(prepared, widths, accents):
        lcd.draw_readout(painter, QPointF(x, y), text, cell_w, cell_h, style,
                         QColor(colours.lit), QColor(colours.ghost), segments=segments)
        x += width + gap


class ChoiceCard(QAbstractButton):
    """A radio card: a live preview of what the choice does, and its name under it.
    Choosing a look, a display, colours, segments or the board is picking a picture,
    not reading a list."""

    def __init__(self, key: str, title: str, preview, palette: Palette, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self._title = title
        self._preview = preview
        self._palette = palette
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedSize(138, 88)
        self.setAccessibleName(title)

    def paintEvent(self, event) -> None:  # noqa: N802
        pal = self._palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.35)
        outer = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)
        painter.setBrush(pal.panel)
        checked = self.isChecked()
        painter.setPen(QPen(pal.trim if checked else pal.hairline, 2.2 if checked else 1.0))
        painter.drawRoundedRect(outer, 8, 8)
        self._preview(painter, QRectF(9, 9, self.width() - 18, 48))
        painter.setPen(pal.label if checked else pal.label_dim)
        painter.setFont(ui_font(10, bold=checked))
        painter.drawText(QRectF(11, 61, self.width() - 32, 20), Qt.AlignLeft | Qt.AlignVCenter,
                         self._title)
        if checked:
            painter.setPen(Qt.NoPen)
            painter.setBrush(pal.trim)
            painter.drawEllipse(QPointF(self.width() - 15, 71), 4, 4)
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(pal.trim, 1.0, Qt.DotLine))
            painter.drawRoundedRect(outer.adjusted(3, 3, -3, -3), 6, 6)
        painter.end()


class LookCard(QAbstractButton):
    """A small painting of one look: its faceplate, its display, a readout, in
    whatever display, colours and segments are chosen below it."""

    def __init__(self, look: str, parent=None) -> None:
        super().__init__(parent)
        self.look = look
        self.scheme = "aqua_amber"
        self.segments = 14
        self.display = "vfd"
        self.board = False
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(186, 118)
        self.setAccessibleName(LOOK_TITLES[look])

    def setPreview(self, scheme: str, segments: int, display: str = "vfd",
                   board: bool = False) -> None:
        self.scheme, self.segments, self.display, self.board = scheme, segments, display, board
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        pal = theme.palette_for(look=self.look)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        outer = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)

        # Faceplate.
        if self.look == "officina":
            painter.setBrush(theme.brushed_metal(outer, pal, bright=True))
        else:
            painter.setBrush(pal.panel)
        edge = pal.trim if self.isChecked() else pal.hairline
        painter.setPen(QPen(edge, 2.4 if self.isChecked() else 1.0))
        painter.drawRoundedRect(outer, 9, 9)

        # The display this look would show, with a readout in it.
        paint_sample(painter, QRectF(12, 12, self.width() - 24, 50),
                     lcd.STYLES.get(self.display), self.scheme, self.segments, pal, self.board)

        # Title.
        painter.setPen(pal.label)
        painter.setFont(ui_font(12))
        title, _, note = LOOK_TITLES[self.look].partition("  ")
        painter.drawText(QRectF(14, 70, self.width() - 28, 20), Qt.AlignLeft | Qt.AlignVCenter, title)
        painter.setPen(pal.label_dim)
        painter.setFont(ui_font(10))
        painter.drawText(QRectF(14, 89, self.width() - 28, 18), Qt.AlignLeft | Qt.AlignVCenter,
                         note.strip("() "))
        if self.isChecked():
            painter.setBrush(pal.trim)
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(QPointF(self.width() - 18, 80), 5, 5)
        painter.end()


class Section(QWidget):
    """A titled group on a settings page."""

    def __init__(self, title: str, palette: Palette, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        heading = QLabel(title.upper())
        heading.setFont(ui_font(10, letter_spacing=22))
        heading.setStyleSheet(
            f"color: {palette.label_dim.name()}; font-size: 11px; letter-spacing: 2px;")
        layout.addWidget(heading)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        layout.addLayout(self.body)



def _select_or_add(combo: QComboBox, value: int, label: str) -> None:
    """Select `value`, adding it to the list when the file holds one the list lacks.
    Otherwise Save would quietly replace it with the first item."""
    index = combo.findData(value)
    if index < 0:
        combo.addItem(label.format(value), value)
        index = combo.count() - 1
    combo.setCurrentIndex(index)


class SettingsDialog(QDialog):
    lookPreview = Signal(str)

    def __init__(self, parent, settings: SettingsManager, palette: Palette) -> None:
        super().__init__(parent)
        self.settings = settings
        self.palette_ = palette
        self.tour_requested = False

        self.setWindowTitle("Ascolta settings")
        self.setMinimumWidth(720)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(12)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._scrolling(self._basics_tab()), "Basics")
        self._advanced_tabs = [
            self.tabs.addTab(self._scrolling(self._display_tab()), "Display"),
            self.tabs.addTab(self._scrolling(self._analysis_tab()), "Analysis"),
            self.tabs.addTab(self._scrolling(self._audio_tab()), "Audio"),
        ]
        self.tabs.addTab(self._about_tab(), "About")
        layout.addWidget(self.tabs, 1)

        bottom = QHBoxLayout()
        self.advanced = QCheckBox("Show advanced settings")
        self.advanced.setToolTip("Analyser, display and audio-driver settings")
        self.advanced.setChecked(self.settings.ui.show_advanced)
        self.advanced.toggled.connect(self._show_advanced)
        bottom.addWidget(self.advanced)
        bottom.addStretch(1)
        restore = QPushButton("Restore defaults")
        restore.clicked.connect(self._restore)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setDefault(True)
        save.clicked.connect(self._save)
        for button in (restore, cancel, save):
            button.setMinimumWidth(96)
            bottom.addWidget(button)
        layout.addLayout(bottom)
        self._show_advanced(self.advanced.isChecked())

        # Open tall enough to show every card without scrolling, but never taller
        # than the screen: the pages scroll on a small laptop.
        basics = self.tabs.widget(0).widget()
        wanted = basics.sizeHint().height() + self.tabs.tabBar().sizeHint().height() + 90
        screen = self.screen().availableGeometry() if self.screen() is not None else None
        tallest = int(screen.height() * 0.9) if screen is not None else wanted
        self.resize(max(self.minimumWidth(), basics.sizeHint().width() + 40),
                    max(420, min(wanted, tallest)))

    # ------------------------------------------------------------------ pages

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(18)
        return page, layout

    def _basics_tab(self) -> QWidget:
        page, layout = self._page()
        ui = self.settings.ui

        # -- look ------------------------------------------------------------
        look = Section("Look", self.palette_)
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.look_group = QButtonGroup(self)
        self.look_cards: dict[str, LookCard] = {}
        for name in LOOKS:
            card = LookCard(name)
            card.setChecked(name == ui.look)
            self.look_group.addButton(card)
            self.look_cards[name] = card
            cards.addWidget(card)
        cards.addStretch(1)
        look.body.addLayout(cards)

        # -- the theme builder: every choice is a card showing what it does -------
        look.body.addSpacing(4)
        look.body.addWidget(self._row_caption(
            "Display", "each look's own, or one display in every look"))
        self.display_group = QButtonGroup(self)
        self.display_cards: dict[str, ChoiceCard] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        choices = [("auto", "Each look's own"), ("vfd", "VFD")]
        choices += [(key, style.title) for key, style in lcd.STYLES.items()]
        for index, (key, title) in enumerate(choices):
            card = ChoiceCard(key, title, self._display_preview(key), self.palette_)
            card.setToolTip(DISPLAY_NOTES.get(key, ""))
            card.setChecked(key == ui.display)
            self.display_group.addButton(card)
            self.display_cards[key] = card
            grid.addWidget(card, index // 4, index % 4)
        grid.setColumnStretch(4, 1)
        look.body.addLayout(grid)
        # The LCD pack ships inside the app but stays folded away until it's wanted,
        # so the everyday choices stay short.
        self.more_displays = QCheckBox("More displays: the LCD pack")
        self.more_displays.setChecked(ui.more_displays)
        self.more_displays.setToolTip("Calculator, meter glass, green and blue matrix, and the\n"
                                      "circuit board. Bundled; shown only when you want them.")
        look.body.addWidget(self.more_displays)

        look.body.addSpacing(4)
        look.body.addWidget(self._row_caption("Colours", "for the glowing VFD"))
        self.colour_group = QButtonGroup(self)
        self.colour_cards: dict[str, ChoiceCard] = {}
        colours_row = QHBoxLayout()
        colours_row.setSpacing(10)
        for key in READOUTS:
            card = ChoiceCard(key, COLOUR_NAMES.get(key, key), self._colour_preview(key),
                              self.palette_)
            card.setToolTip(READOUT_TITLES[key])
            card.setChecked(key == ui.readouts)
            self.colour_group.addButton(card)
            self.colour_cards[key] = card
            colours_row.addWidget(card)
        colours_row.addStretch(1)
        look.body.addLayout(colours_row)

        look.body.addSpacing(4)
        shapes = QGridLayout()
        shapes.setHorizontalSpacing(10)
        shapes.setVerticalSpacing(8)
        shapes.addWidget(self._row_caption("Segments", "for segment displays"), 0, 0, 1, 2)
        self.board_caption = self._row_caption("Board", "for the LCDs")
        shapes.addWidget(self.board_caption, 0, 2, 1, 2)
        self.segment_group = QButtonGroup(self)
        self.segment_cards: dict[int, ChoiceCard] = {}
        for column, count in enumerate((14, 16)):
            card = ChoiceCard(str(count), f"{count} segments", self._segment_preview(count),
                              self.palette_)
            card.setToolTip("The classic alphanumeric module." if count == 14 else
                            "The top and bottom bars split in two, like the big\n"
                            "alphanumeric displays. For display nerds.")
            card.setChecked(ui.segments == count)
            self.segment_group.addButton(card, count)
            self.segment_cards[count] = card
            shapes.addWidget(card, 1, column)
        self.board_group = QButtonGroup(self)
        self.board_cards: dict[int, ChoiceCard] = {}
        for column, (on, title) in enumerate(((0, "Bare module"), (1, "On its board"))):
            card = ChoiceCard(str(on), title, self._board_preview(bool(on)), self.palette_)
            card.setToolTip("Each LCD sits on its circuit board, pins and all." if on else
                            "Just the glass, in its bezel.")
            card.setChecked(bool(on) == ui.display_board)
            self.board_group.addButton(card, on)
            self.board_cards[on] = card
            shapes.addWidget(card, 1, 2 + column)
        shapes.setColumnStretch(4, 1)
        look.body.addLayout(shapes)

        for group in (self.display_group, self.colour_group, self.segment_group,
                      self.board_group):
            group.buttonToggled.connect(self._preview)
        self.more_displays.toggled.connect(self._preview)
        self.look_group.buttonToggled.connect(self._preview)
        layout.addWidget(look)
        self._preview()

        # -- catch and keys, side by side ---------------------------------------
        middle = QHBoxLayout()
        middle.setSpacing(28)

        catch = Section("Catch", self.palette_)
        catch_row = QHBoxLayout()
        catch_row.setSpacing(14)
        self.catch = Encoder(
            "Reach back", 5, 120, self.settings.audio.catch_seconds, step=5, fine_step=1,
            default=30, formatter=lambda v: f"{v:.0f}", unit="sec", palette=self.palette_,
        )
        catch_row.addWidget(self.catch, 0, Qt.AlignTop)
        catch_help = self._help(
            "How far into the past a caught take starts. Ascolta keeps this much "
            "audio in memory while it listens, so a longer reach uses a little more "
            "RAM (about 23 MB a minute at 48 kHz stereo)."
        )
        catch_row.addWidget(catch_help, 1, Qt.AlignVCenter)
        catch.body.addLayout(catch_row)
        middle.addWidget(catch, 3)

        keys = Section("Keys", self.palette_)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        hotkeys = self.settings.hotkeys
        self.key_edits: dict[str, QKeySequenceEdit] = {}
        for row_index, (name, label) in enumerate(
            (("catch", "Catch"), ("record", "Record"), ("pause", "Pause"), ("stop", "Stop"))
        ):
            caption = QLabel(label)
            caption.setFont(ui_font(11))
            edit = QKeySequenceEdit(QKeySequence(getattr(hotkeys, name)))
            try:
                edit.setMaximumSequenceLength(1)
            except AttributeError:
                pass
            edit.setFixedWidth(120)
            grid.addWidget(caption, row_index, 0)
            grid.addWidget(edit, row_index, 1)
            self.key_edits[name] = edit
        keys.body.addLayout(grid)
        middle.addWidget(keys, 2)
        layout.addLayout(middle)

        # -- takes -----------------------------------------------------------
        takes = Section("Takes", self.palette_)
        folder_row = QHBoxLayout()
        folder_row.setSpacing(8)
        self.folder = QLineEdit(self.settings.library.output_directory)
        self.folder.setPlaceholderText(str(paths.default_recordings_dir()))
        folder_row.addWidget(self.folder, 1)
        browse = QPushButton("Choose…")
        browse.clicked.connect(self._choose_folder)
        folder_row.addWidget(browse)
        takes.body.addLayout(folder_row)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        caption = QLabel("File names")
        caption.setFont(ui_font(11))
        name_row.addWidget(caption)
        self.template = QLineEdit(self.settings.library.filename_template)
        self.template.setToolTip(
            "Fields: " + ", ".join("{" + field + "}" for field in naming.TEMPLATE_FIELDS)
        )
        name_row.addWidget(self.template, 1)
        self.organize = QCheckBox("Dated folders")
        self.organize.setChecked(self.settings.library.organize_by_date)
        name_row.addWidget(self.organize)
        takes.body.addLayout(name_row)
        self.template_error = QLabel("")
        self.template_error.setFont(ui_font(10))
        takes.body.addWidget(self.template_error)
        self.template.textChanged.connect(self._validate_template)
        self._validate_template()
        layout.addWidget(takes)

        sharing = Section("Other apps", self.palette_)
        self.share_ears = QCheckBox("Share analysis with other apps (Ears wire)")
        self.share_ears.setChecked(self.settings.analysis.share_ears)
        sharing.body.addWidget(self.share_ears)
        self.share_mic_wave = QCheckBox("Share sound detail from microphones and line inputs")
        self.share_mic_wave.setChecked(self.settings.analysis.share_mic_wave)
        sharing.body.addWidget(self.share_mic_wave)
        self.share_mic_wave.setEnabled(self.share_ears.isChecked())
        self.share_ears.toggled.connect(self.share_mic_wave.setEnabled)
        # This is the longest help text in the dialog. Left alone, its preferred width
        # would stretch the whole dialog (which sizes itself from this page), so the text
        # takes whatever width the page has and wraps to it.
        sharing_help = self._help(
            "Visualisers and other programs on this computer can read the spectrum, "
            "key, chord, tempo, notes and waveform of what your PC plays or a DAW "
            "channel sends, including a microphone you route through either. From a "
            "microphone or line input that Ascolta opens directly, with the box "
            "unticked, other programs get the key, chord, tempo, notes, a 12-note pitch "
            "summary and level a few times a second, and no spectrum or waveform. Ticked means full detail, "
            "which could be turned back into recognisable sound. Nothing is sent off "
            "this computer.")
        sharing_help.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sharing.body.addWidget(sharing_help)
        layout.addWidget(sharing)

        layout.addStretch(1)
        return page

    def _knob_row(self, *encoders: Encoder) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(18)
        for encoder in encoders:
            row.addWidget(encoder, 0, Qt.AlignTop)
        row.addStretch(1)
        return row

    def _display_tab(self) -> QWidget:
        page, layout = self._page()
        ui = self.settings.ui
        analysis = self.settings.analysis
        pal = self.palette_

        readouts = Section("Readouts", pal)
        self.glow = Encoder("Glow", 0, 200, round(ui.glow_strength * 100), step=10, fine_step=1,
                            default=100, formatter=lambda v: f"{v:.0f}", unit="%", palette=pal)
        self.frame_rate = Encoder("Refresh", 20, 120, ui.frame_rate, step=5, fine_step=1,
                                  default=60, formatter=lambda v: f"{v:.0f}", unit="fps", palette=pal)
        readouts.body.addLayout(self._knob_row(self.glow, self.frame_rate))
        self.ghosts = QCheckBox("Show unlit segments behind the lit ones, like real display glass")
        self.ghosts.setChecked(ui.ghost_segments)
        readouts.body.addWidget(self.ghosts)
        self.splash = QCheckBox("Show the start-up screen (the mark warms up, with a tip)")
        self.splash.setChecked(ui.splash)
        readouts.body.addWidget(self.splash)
        readouts.body.addWidget(self._help(
            "Refresh is how often the meters and readouts redraw, in frames per second. "
            "Lower it on a slow machine."))
        layout.addWidget(readouts)

        spectrum = Section("Spectrum", pal)
        self.bands = Encoder("Bands", 12, 96, analysis.bands, step=1, default=31,
                             formatter=lambda v: f"{v:.0f}", palette=pal)
        self.floor_db = Encoder("Floor", -120, -30, analysis.spectrum_floor_db, step=2,
                                fine_step=1, default=-78, formatter=lambda v: f"{v:.0f}", unit="dB", palette=pal)
        spectrum.body.addLayout(self._knob_row(self.bands, self.floor_db))
        spectrum.body.addWidget(self._help(
            "Floor is the quietest level the bars show, in dB: lower it to see quiet "
            "detail, raise it to calm a noisy source."))
        layout.addWidget(spectrum)
        layout.addStretch(1)
        return page

    def _analysis_tab(self) -> QWidget:
        page, layout = self._page()
        analysis = self.settings.analysis
        pal = self.palette_

        pitch = Section("Pitch and notes", pal)
        self.tuning = Encoder("A4 tuning", 410, 470, analysis.tuning_reference, step=1,
                              fine_step=0.1, default=440,
                              formatter=lambda v: f"{v:.1f}", unit="Hz", palette=pal)
        self.sensitivity = Encoder("Sensitivity", 0, 100,
                                   round(analysis.chord_sensitivity * 100), step=5,
                                   fine_step=1, default=50,
                                   formatter=lambda v: f"{v:.0f}", unit="%", palette=pal)
        pitch.body.addLayout(self._knob_row(self.tuning, self.sensitivity))
        pitch.body.addWidget(self._help(
            "A4 tuning is the reference pitch in Hz (440 is standard; some orchestras "
            "and old records sit at 432–446). Sensitivity picks up quieter notes, at the "
            "cost of reporting more of them."))
        layout.addWidget(pitch)

        tempo = Section("Tempo", pal)
        self.tempo_min = Encoder("Slowest", 40, 160, analysis.tempo_min, step=5, fine_step=1,
                                 default=60, formatter=lambda v: f"{v:.0f}", unit="BPM", palette=pal)
        self.tempo_max = Encoder("Fastest", 80, 260, analysis.tempo_max, step=5, fine_step=1,
                                 default=200, formatter=lambda v: f"{v:.0f}", unit="BPM", palette=pal)
        tempo.body.addLayout(self._knob_row(self.tempo_min, self.tempo_max))
        tempo.body.addWidget(self._help(
            "The BPM range the tempo detector will answer in. Narrow it to stop "
            "half-time and double-time misreads."))
        layout.addWidget(tempo)

        window = Section("Spectrum analysis", pal)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.fft_size = QComboBox()
        for size in (2048, 4096, 8192):
            self.fft_size.addItem(f"{size} samples", size)
        _select_or_add(self.fft_size, analysis.fft_size, "{} samples")
        self.spectrum_low = QSpinBox()
        self.spectrum_low.setRange(10, 8000)
        self.spectrum_low.setSuffix(" Hz")
        self.spectrum_low.setValue(int(analysis.spectrum_low))
        self.spectrum_high = QSpinBox()
        self.spectrum_high.setRange(100, 24000)
        self.spectrum_high.setSuffix(" Hz")
        self.spectrum_high.setSingleStep(100)
        self.spectrum_high.setValue(int(analysis.spectrum_high))
        for index, (label, widget) in enumerate(
            (("Window", self.fft_size), ("From", self.spectrum_low), ("To", self.spectrum_high))
        ):
            caption = QLabel(label)
            caption.setFont(ui_font(11))
            grid.addWidget(caption, 0, index * 2)
            grid.addWidget(widget, 0, index * 2 + 1)
        grid.setColumnStretch(6, 1)
        window.body.addLayout(grid)
        window.body.addWidget(self._help(
            "A bigger window resolves bass better but responds more slowly. From/To "
            "is the range the bars spread across (the FULL, MUSIC, BASS, MID and HIGH "
            "buttons set it too); the detectors always hear the whole spectrum."))
        layout.addWidget(window)

        layout.addStretch(1)
        return page

    def _audio_tab(self) -> QWidget:
        page, layout = self._page()
        audio = self.settings.audio
        pal = self.palette_

        driver = Section("Input", pal)
        row = QHBoxLayout()
        caption = QLabel("Buffer size")
        caption.setFont(ui_font(11))
        row.addWidget(caption)
        self.block_size = QComboBox()
        for size in (256, 512, 1024, 2048, 4096):
            self.block_size.addItem(f"{size} frames", size)
        _select_or_add(self.block_size, audio.block_size, "{} frames")
        row.addWidget(self.block_size)
        row.addStretch(1)
        driver.body.addLayout(row)
        driver.body.addWidget(self._help(
            "Smaller buffers respond faster; larger ones are safer on a busy machine."))
        self.exclusive = QCheckBox("Request WASAPI exclusive mode where available")
        self.exclusive.setChecked(audio.exclusive_mode)
        driver.body.addWidget(self.exclusive)
        driver.body.addWidget(self._help(
            "Bypasses the Windows mixer for a bit-exact capture. Other apps lose the "
            "device while recording, and some drivers refuse it entirely."))
        self.monitor_launch = QCheckBox("Start listening when Ascolta opens")
        self.monitor_launch.setChecked(audio.monitor_on_launch)
        driver.body.addWidget(self.monitor_launch)
        driver.body.addWidget(self._help(
            "Meters, analysis and Catch run before you press record. Catch needs this: "
            "it can only reach back to when listening began."))
        layout.addWidget(driver)

        guard = Section("Clip guard", pal)
        self.guard_loopback = QCheckBox("Guard system audio (loopback) automatically")
        self.guard_loopback.setChecked(audio.clip_guard_loopback)
        guard.body.addWidget(self.guard_loopback)
        self.guard_inputs = QCheckBox("Guard mic/line inputs automatically")
        self.guard_inputs.setChecked(audio.clip_guard_inputs)
        guard.body.addWidget(self.guard_inputs)
        guard.body.addWidget(self._help(
            "Windows mixes system audio in floating point, so a loopback capture can "
            "carry a peak above 0 dBFS intact until it's saved -- the guard catches "
            "that before it happens. A mic or line input clips in the sound card "
            "first, before Ascolta ever sees it, so the guard there can only hold the "
            "level down going forward; it can't undo a clip that already happened."))
        reset_row = QHBoxLayout()
        reset_caption = QLabel("Reset the guard")
        reset_caption.setFont(ui_font(11))
        reset_row.addWidget(reset_caption)
        self.guard_reset = QComboBox()
        self.guard_reset.addItem("After each take", "take")
        self.guard_reset.addItem("Keep", "keep")
        self.guard_reset.setCurrentIndex(max(0, self.guard_reset.findData(audio.guard_reset)))
        reset_row.addWidget(self.guard_reset)
        reset_row.addStretch(1)
        guard.body.addLayout(reset_row)
        layout.addWidget(guard)

        library = Section("Takes list", pal)
        self.confirm_delete = QCheckBox("Ask before deleting a file")
        self.confirm_delete.setChecked(self.settings.library.confirm_delete)
        library.body.addWidget(self.confirm_delete)
        layout.addWidget(library)
        layout.addStretch(1)
        return page

    def _about_tab(self) -> QWidget:
        page, layout = self._page()
        layout.setSpacing(8)
        title = QLabel(f"Ascolta {__version__}")
        title.setStyleSheet("font-size: 22px;")
        layout.addWidget(title)
        layout.addWidget(QLabel(
            "Listen to anything your computer plays or hears, catch it, and know its "
            "key, tempo and chords."))
        for label, value in (
            ("Data folder", str(paths.data_dir())),
            ("Log file", str(paths.log_dir() / "ascolta.log")),
        ):
            row = QLabel(f"{label}:  {value}")
            row.setFont(ui_font(10))
            row.setWordWrap(True)
            row.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(row)
        buttons = QHBoxLayout()
        tour = QPushButton("Take the quick tour")
        tour.clicked.connect(self._tour)
        buttons.addWidget(tour)
        open_data = QPushButton("Open data folder")
        open_data.clicked.connect(self._open_data_folder)
        buttons.addWidget(open_data)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addStretch(1)
        return page

    # ---------------------------------------------------------------- helpers

    def _help(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setFont(ui_font(10))
        label.setStyleSheet(f"color: {self.palette_.label_dim.name()}; font-size: 11px;")
        return label

    def _scrolling(self, page: QWidget) -> QScrollArea:
        """A page that scrolls when the screen is shorter than the page, so Settings
        fits a small laptop as well as a big monitor."""
        area = QScrollArea()
        area.setWidget(page)
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page.setAutoFillBackground(False)
        area.viewport().setAutoFillBackground(False)
        return area

    def _row_caption(self, title: str, note: str) -> QLabel:
        label = QLabel(f"{title}  <span style='color:{self.palette_.label_dim.name()}'>"
                       f"· {note}</span>")
        label.setStyleSheet(f"color: {self.palette_.label.name()}; font-size: 12px;")
        return label

    # The cards paint from the dialog's current choices, so every preview shows the mix.
    def _current(self) -> tuple[str, str, int, bool, bool]:
        display = self.display_group.checkedButton()
        colours = self.colour_group.checkedButton()
        more = self.more_displays.isChecked()
        return (display.key if display is not None else "auto",
                colours.key if colours is not None else "aqua_amber",
                16 if self.segment_group.checkedId() == 16 else 14,
                self.board_group.checkedId() == 1 and more, more)

    @staticmethod
    def _resolve(display: str, look: str, more: bool) -> str:
        style = lcd.STYLES.get(display)
        if display == "auto" or (style is not None and style.pack != "core" and not more):
            return theme.LOOK_DISPLAYS.get(look, "vfd")
        return display

    def _display_preview(self, key: str):
        def paint(painter: QPainter, rect: QRectF) -> None:
            _display, scheme, segments, board, _more = self._current()
            if key == "auto":
                # Half and half: what the dark looks show, and what Giorno shows.
                left = QRectF(rect.left(), rect.top(), rect.width() / 2 - 2, rect.height())
                right = QRectF(rect.center().x() + 2, rect.top(), rect.width() / 2 - 2,
                               rect.height())
                paint_sample(painter, left, None, scheme, segments, self.palette_,
                             texts=("F#m",))
                paint_sample(painter, right, lcd.STYLES[theme.LOOK_DISPLAYS["giorno"]], scheme,
                             segments, self.palette_, texts=("F#m",))
                return
            paint_sample(painter, rect, lcd.STYLES.get(key), scheme, segments, self.palette_,
                         board and key in lcd.STYLES)
        return paint

    def _colour_preview(self, scheme: str):
        def paint(painter: QPainter, rect: QRectF) -> None:
            segments = 16 if self.segment_group.checkedId() == 16 else 14
            paint_sample(painter, rect, None, scheme, segments, self.palette_)
        return paint

    def _segment_preview(self, count: int):
        def paint(painter: QPainter, rect: QRectF) -> None:
            display, scheme, _segments, _board, more = self._current()
            shown = [self._resolve(display, look, more) for look in LOOKS]
            segment_styles = [lcd.STYLES[d] for d in shown if d in lcd.STYLES
                              and lcd.STYLES[d].glyphs == "segments"]
            style = None if "vfd" in shown or not segment_styles else segment_styles[0]
            paint_sample(painter, rect, style, scheme, count, self.palette_, texts=("E7", "M"))
        return paint

    def _board_preview(self, on: bool):
        def paint(painter: QPainter, rect: QRectF) -> None:
            display, scheme, segments, _board, more = self._current()
            shown = [self._resolve(display, look, more) for look in LOOKS]
            styles = [lcd.STYLES[d] for d in shown if d in lcd.STYLES]
            style = styles[0] if styles else lcd.STYLES["amber_matrix"]
            paint_sample(painter, rect, style, scheme, segments, self.palette_, on,
                         texts=("128",) if on else ("F#m", "128"))
        return paint

    def _show_advanced(self, on: bool) -> None:
        for index in self._advanced_tabs:
            self.tabs.setTabVisible(index, on)

    def _preview(self, *_args) -> None:
        """Keep every card honest about the current mix: pack displays show only with
        More displays on, and choices that nothing on screen would use grey out."""
        if not hasattr(self, "board_group"):
            return  # still building
        more = self.more_displays.isChecked()
        for key, card in self.display_cards.items():
            style = lcd.STYLES.get(key)
            card.setVisible(style is None or style.pack == "core" or more)
        checked = self.display_group.checkedButton()
        if checked is None or checked.isHidden():
            self.display_cards["auto"].setChecked(True)
        display, scheme, segments, board, more = self._current()
        shown = {look: self._resolve(display, look, more) for look in LOOKS}
        for look, card in self.look_cards.items():
            card.setPreview(scheme, segments, shown[look], board)
        uses_vfd = "vfd" in shown.values()
        uses_segments = uses_vfd or any(lcd.STYLES[d].glyphs == "segments"
                                        for d in shown.values() if d in lcd.STYLES)
        uses_lcd = any(d in lcd.STYLES for d in shown.values())
        for card in self.colour_cards.values():
            card.setEnabled(uses_vfd)
        for card in self.segment_cards.values():
            card.setEnabled(uses_segments)
        self.board_caption.setVisible(more)
        for card in self.board_cards.values():
            card.setVisible(more)
            card.setEnabled(uses_lcd)
        for card in (*self.display_cards.values(), *self.colour_cards.values(),
                     *self.segment_cards.values(), *self.board_cards.values()):
            card.update()

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Where should takes go?", self.folder.text() or str(paths.default_recordings_dir())
        )
        if folder:
            self.folder.setText(folder)

    def _validate_template(self) -> None:
        error = naming.validate_template(self.template.text())
        if error:
            self.template_error.setText(error)
            self.template_error.setStyleSheet(f"color: {self.palette_.danger.name()};")
        else:
            preview = naming.render_template(
                self.template.text(), name="take one", device="Line In"
            )
            self.template_error.setText(f"Example:  {preview}.wav")
            self.template_error.setStyleSheet(f"color: {self.palette_.label_dim.name()};")

    def _open_data_folder(self) -> None:
        import os

        try:
            os.startfile(str(paths.data_dir()))
        except Exception:
            pass

    def _tour(self) -> None:
        self.tour_requested = True
        self._save()

    def _restore(self) -> None:
        answer = QMessageBox.question(
            self, "Restore defaults",
            "Put every setting back to how Ascolta shipped? Your takes are not touched.",
        )
        if answer == QMessageBox.Yes:
            self.settings.reset()
            self.accept()

    def _save(self) -> None:
        if naming.validate_template(self.template.text()) is not None:
            self.tabs.setCurrentIndex(0)
            self.template.setFocus()
            return
        hotkeys = self.settings.hotkeys
        # A cleared field means no key for that action (the Owner, 2026-09-27).
        keys = {name: edit.keySequence().toString() for name, edit in self.key_edits.items()}
        conflicts = hotkey_conflicts(keys)
        if conflicts:
            name, owner = next(iter(conflicts.items()))
            self.tabs.setCurrentIndex(0)
            who = owner if owner == "the tour" else owner.capitalize()
            QMessageBox.warning(
                self, "Keys",
                f"{keys[name]} is already {who}'s key. Give {name.capitalize()} its own.",
            )
            return

        ui = self.settings.ui
        checked = self.look_group.checkedButton()
        ui.look = checked.look if checked is not None else ui.look
        display, scheme, segments, _board, more = self._current()
        ui.readouts = scheme
        ui.segments = segments
        ui.display = display
        ui.display_board = self.board_group.checkedId() == 1
        ui.more_displays = more
        ui.show_advanced = self.advanced.isChecked()
        ui.glow_strength = self.glow.value() / 100.0
        ui.frame_rate = int(self.frame_rate.value())
        ui.ghost_segments = self.ghosts.isChecked()
        ui.splash = self.splash.isChecked()

        for name, key in keys.items():
            setattr(hotkeys, name, key)

        audio = self.settings.audio
        audio.catch_seconds = int(self.catch.value())
        audio.block_size = int(self.block_size.currentData())
        audio.exclusive_mode = self.exclusive.isChecked()
        audio.monitor_on_launch = self.monitor_launch.isChecked()
        audio.clip_guard_loopback = self.guard_loopback.isChecked()
        audio.clip_guard_inputs = self.guard_inputs.isChecked()
        audio.guard_reset = str(self.guard_reset.currentData())

        analysis = self.settings.analysis
        analysis.bands = int(self.bands.value())
        analysis.fft_size = int(self.fft_size.currentData())
        analysis.spectrum_floor_db = float(self.floor_db.value())
        analysis.spectrum_low = float(self.spectrum_low.value())
        analysis.spectrum_high = float(self.spectrum_high.value())
        analysis.tuning_reference = float(self.tuning.value())
        analysis.chord_sensitivity = self.sensitivity.value() / 100.0
        analysis.tempo_min = int(self.tempo_min.value())
        analysis.tempo_max = max(int(self.tempo_max.value()), analysis.tempo_min + 20)
        analysis.share_ears = self.share_ears.isChecked()
        analysis.share_mic_wave = self.share_mic_wave.isChecked()

        library = self.settings.library
        library.output_directory = self.folder.text().strip()
        library.filename_template = self.template.text()
        library.organize_by_date = self.organize.isChecked()
        library.confirm_delete = self.confirm_delete.isChecked()

        self.settings._validate()
        self.accept()
