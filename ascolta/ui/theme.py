"""Visual language: colours, metals, and the readout colours.

The whole interface is built as a rack-mount instrument: brushed aluminium panels,
recessed smoked-glass windows, and 14-segment LED modules behind them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QLinearGradient,
    QRadialGradient,
)

from ..logging_setup import get_logger

log = get_logger("ui.theme")

import os

SEGMENT_FAMILY = "14 SegmentLED"

#: The three looks. Notte and Giorno are the standard dark and light modes; Officina
#: ("workshop") is Ascolta 3.0's rack-mount machine, kept faithfully for the people
#: who love it. All three share one layout engine and the same drawn VFD readouts.
LOOKS = ("notte", "giorno", "officina")
LOOK_TITLES = {
    "notte": "Notte  (dark)",
    "giorno": "Giorno  (light)",
    "officina": "Officina  (the rack)",
}

#: Readout colour schemes: (main, music, harmony). *Main* is the clock and the notes,
#: *music* is what the music is (key, tempo), *harmony* is what it's doing (chord).
READOUTS: dict[str, tuple[str, str, str]] = {
    "aqua_amber": ("vfd", "vfd_amber", "vfd"),
    "aqua": ("vfd", "vfd", "vfd"),
    "amber": ("vfd_amber", "vfd_amber", "vfd_amber"),
    "classic": ("red", "amber", "green"),
}
READOUT_TITLES = {
    "aqua_amber": "Aqua, with amber key and tempo",
    "aqua": "All aqua",
    "amber": "All amber",
    "classic": "Classic LED  (red, amber, green)",
}

_look: str | None = None
_readouts = "aqua_amber"


def normalise_look(name: str | None) -> str:
    name = (name or "").strip().lower()
    if name == "rack":  # the lab's working name, and the ASCOLTA_LOOK spelling
        name = "officina"
    return name if name in LOOKS else "notte"


def configure(look: str | None = None, readouts: str | None = None) -> None:
    """Set the look and readout scheme (from settings). Takes effect for widgets built
    afterwards; the main window rebuilds itself to apply a change."""
    global _look, _readouts, _ui_family
    if look is not None:
        new = normalise_look(look)
        if new != _look:
            _ui_family = None  # Officina keeps Segoe UI; the enamel looks use Bahnschrift
        _look = new
    if readouts is not None:
        _readouts = readouts if readouts in READOUTS else "aqua_amber"


#: Each look's own display when Settings says "auto". Giorno is the LCD look, in amber
#: dot matrix (the Owner's pick, 2026-09-26).
LOOK_DISPLAYS = {"notte": "vfd", "giorno": "amber_matrix", "officina": "vfd"}


def display_for(setting: str, more_displays: bool = False) -> str:
    """The display the readouts should use: "vfd" or an LCD style key. A style from
    the LCD pack only counts while "More displays" is on; otherwise each look's own."""
    from .widgets import lcd

    # ASCOLTA_DISPLAY wins, like ASCOLTA_LOOK, so render tools can draw every style.
    forced = os.environ.get("ASCOLTA_DISPLAY", "").strip()
    choice = forced or setting or "auto"
    style = lcd.STYLES.get(choice)
    if not forced and style is not None and style.pack != "core" and not more_displays:
        choice = "auto"
    if choice == "auto":
        return LOOK_DISPLAYS.get(current_look(), "vfd")
    return choice


def current_look() -> str:
    # ASCOLTA_LOOK still wins, so the render tools can draw each look side by side.
    forced = os.environ.get("ASCOLTA_LOOK", "").strip()
    return normalise_look(forced or _look)


def readout_colours(role: str = "main") -> "LEDColours":
    """LED colours for a readout: role is "main", "music" or "harmony"."""
    main, music, harmony = READOUTS.get(_readouts, READOUTS["aqua_amber"])
    return ACCENTS[{"music": music, "harmony": harmony}.get(role, main)]


def readout_scheme() -> str:
    return _readouts


UI_FAMILY = "Segoe UI"


def load_fonts() -> str:
    """Name the family the readouts' font object uses. Registers nothing.

    The app ships and loads no font file: every readout is drawn from geometry
    (ui/widgets/vfd.py). The name stays so existing callers keep working; it is an
    ordinary system family and only ever feeds metrics on the unused text path.
    """
    return "Consolas"


def segment_font_available() -> bool:
    """Always False: no segment font file is bundled or loaded.

    The old knockout path in the LED widget (lit = glyph(space) minus glyph(text))
    only works for a negative-face font, and it is dead code now that readouts are
    always drawn from geometry. Kept so those callers keep working.
    """
    return False


def segment_font(point_size: int) -> QFont:
    font = QFont(load_fonts())
    font.setPixelSize(max(6, int(point_size)))
    font.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
    font.setHintingPreference(QFont.PreferNoHinting)
    return font


#: Tried in order; the first family actually installed wins.
UI_FALLBACKS = ("Segoe UI", "Segoe UI Variable", "Tahoma", "Arial", "Helvetica")

#: The enamel looks use Bahnschrift, Windows' own DIN-style face (in every Windows
#: since 10 1709): the lettering of hi-fi faceplates and road signs, and free.
FRESH_FALLBACKS = ("Bahnschrift", "Segoe UI Variable", "Segoe UI", "Arial")

_ui_family: str | None = None


def ui_family() -> str:
    """Family for interface text.

    Never falls through to the segment family name (SEGMENT_FAMILY), in case a user
    has such a font installed: it sorts first alphabetically, and an unresolved
    family name would turn every label in the app into LED blocks.
    """
    global _ui_family
    if _ui_family is None:
        available = QFontDatabase.families()
        lookup = set(available)
        order = UI_FALLBACKS if current_look() == "officina" else FRESH_FALLBACKS
        chosen = next((name for name in order if name in lookup), None)
        if chosen is None:
            chosen = next(
                (
                    name
                    for name in available
                    if name != SEGMENT_FAMILY and not name.startswith(".")
                ),
                UI_FALLBACKS[0],
            )
        _ui_family = chosen
        if _ui_family != UI_FAMILY:
            log.info("Using '%s' for interface text", _ui_family)
    return _ui_family


def ui_font(pixel_size: int = 12, bold: bool = False, letter_spacing: float = 0.0) -> QFont:
    font = QFont(ui_family())
    font.setPixelSize(pixel_size)
    font.setBold(bold)
    if letter_spacing:
        font.setLetterSpacing(QFont.PercentageSpacing, 100 + letter_spacing)
    return font


@dataclass(frozen=True)
class LEDColours:
    name: str
    lit: QColor
    core: QColor
    ghost: QColor
    glow: QColor
    glass: QColor

    @staticmethod
    def make(name: str, lit: str, core: str, ghost: str, glass: str) -> "LEDColours":
        colour = QColor(lit)
        glow = QColor(colour)
        glow.setAlpha(160)
        return LEDColours(
            name=name,
            lit=colour,
            core=QColor(core),
            ghost=QColor(ghost),
            glow=glow,
            glass=QColor(glass),
        )


ACCENTS: dict[str, LEDColours] = {
    "red": LEDColours.make("red", "#ff2f1e", "#ffb9a8", "#3d0f09", "#1a0705"),
    "amber": LEDColours.make("amber", "#ffa514", "#ffe4a8", "#3a2405", "#170f04"),
    "green": LEDColours.make("green", "#2bff7a", "#c8ffdc", "#0b3a1d", "#04150b"),
    "ice": LEDColours.make("ice", "#41d5ff", "#d2f4ff", "#0b303d", "#04121a"),
    # Vacuum-fluorescent aqua: the colour of a 1980s hi-fi display.
    "vfd": LEDColours.make("vfd", "#5ff2d2", "#e4fff7", "#0c1917", "#070c0b"),
    "vfd_amber": LEDColours.make("vfd_amber", "#ffc46b", "#fff0d6", "#1a130a", "#0c0906"),
}


@dataclass(frozen=True)
class Palette:
    accent: LEDColours

    # Chassis
    metal_high: QColor = field(default_factory=lambda: QColor("#8d7f79"))
    metal_mid: QColor = field(default_factory=lambda: QColor("#5f5450"))
    metal_low: QColor = field(default_factory=lambda: QColor("#3c3532"))
    metal_edge: QColor = field(default_factory=lambda: QColor("#1d1917"))
    screw: QColor = field(default_factory=lambda: QColor("#2a2422"))

    # Panels and text
    panel: QColor = field(default_factory=lambda: QColor("#262120"))
    panel_deep: QColor = field(default_factory=lambda: QColor("#171313"))
    recess: QColor = field(default_factory=lambda: QColor("#0b0908"))
    hairline: QColor = field(default_factory=lambda: QColor("#6b605b"))
    label: QColor = field(default_factory=lambda: QColor("#c9bdb5"))
    label_dim: QColor = field(default_factory=lambda: QColor("#8b807a"))
    engraved: QColor = field(default_factory=lambda: QColor("#15110f"))

    # Status
    ok: QColor = field(default_factory=lambda: QColor("#57d98a"))
    warn: QColor = field(default_factory=lambda: QColor("#ffb020"))
    danger: QColor = field(default_factory=lambda: QColor("#ff4436"))
    inactive: QColor = field(default_factory=lambda: QColor("#4a4340"))

    # Meter ladder
    meter_low: QColor = field(default_factory=lambda: QColor("#43e07a"))
    meter_mid: QColor = field(default_factory=lambda: QColor("#e8d44a"))
    meter_high: QColor = field(default_factory=lambda: QColor("#ff8a2a"))
    meter_clip: QColor = field(default_factory=lambda: QColor("#ff3a24"))
    meter_off: QColor = field(default_factory=lambda: QColor("#1f1a19"))

    # Stock controls and trim (these were hard-coded in the style sheet)
    style: str = "officina"
    field_bg: QColor = field(default_factory=lambda: QColor("#14100f"))
    field_border: QColor = field(default_factory=lambda: QColor("#453c38"))
    button_top: QColor = field(default_factory=lambda: QColor("#4b4341"))
    button_bottom: QColor = field(default_factory=lambda: QColor("#322c2a"))
    button_text: QColor = field(default_factory=lambda: QColor("#ddd2ca"))
    trim: QColor = field(default_factory=lambda: QColor("#6b605b"))
    on_accent: QColor = field(default_factory=lambda: QColor("#120504"))


def _c(value: str) -> QColor:
    return QColor(value)


def _meter_colours() -> dict[str, QColor]:
    """The level ladder follows the readout scheme, so the whole face agrees."""
    scheme = readout_scheme()
    if scheme == "classic":
        low, mid, high = "#43e07a", "#e8d44a", "#ff8a2a"
    elif scheme == "amber":
        low, mid, high = "#d99a3a", "#ffd08a", "#ff7a2e"
    else:
        low, mid, high = "#4fd9bd", "#8ff5dd", "#f2b24c"
    return dict(meter_low=_c(low), meter_mid=_c(mid), meter_high=_c(high))


def palette_for(accent: str | None = None, look: str | None = None) -> Palette:
    """The palette for a look (default: the current one) and the readout scheme.
    `accent` is ignored; it was Ascolta 3.0's single LED colour, now replaced by
    the readout schemes."""
    look = normalise_look(look) if look else current_look()
    main = readout_colours("main")
    meters = _meter_colours()
    if look == "officina":
        # Ascolta 3.0's machine, faithfully: brushed metal, engraved legends. Only
        # the readouts (and the ladder that matches them) follow the scheme.
        return Palette(accent=main, style="officina", **meters)
    if look == "notte":
        # Black enamel, bone lettering, brass hairlines, aqua VFD glass.
        return Palette(
            accent=main, style="notte",
            metal_high=_c("#2a2825"), metal_mid=_c("#1f1e1b"), metal_low=_c("#181715"),
            metal_edge=_c("#0c0b0a"), screw=_c("#1f1e1b"),
            panel=_c("#1c1b19"), panel_deep=_c("#121110"), recess=_c("#0a0b0a"),
            hairline=_c("#3a3732"), label=_c("#ece6da"), label_dim=_c("#9a948a"),
            engraved=_c("#6f695f"),
            ok=_c("#5ff2d2"), warn=_c("#f2b24c"), danger=_c("#ef4a33"), inactive=_c("#34322e"),
            **meters,
            meter_clip=_c("#ef4a33"), meter_off=_c("#131a18"),
            field_bg=_c("#111110"), field_border=_c("#2f2d29"),
            button_top=_c("#2b2a27"), button_bottom=_c("#22211e"), button_text=_c("#e8e2d6"),
            trim=_c("#b8995a"), on_accent=_c("#06110e"),
        )
    if look == "giorno":
        # Bone enamel faceplate, espresso lettering, dark display glass, Olivetti red.
        return Palette(
            accent=main, style="giorno",
            metal_high=_c("#f4efe6"), metal_mid=_c("#e7e0d3"), metal_low=_c("#d9d1c2"),
            metal_edge=_c("#b9ae9b"), screw=_c("#d9d1c2"),
            panel=_c("#ece6da"), panel_deep=_c("#dcd4c5"), recess=_c("#101312"),
            hairline=_c("#c4b9a6"), label=_c("#2a2622"), label_dim=_c("#6f685e"),
            engraved=_c("#8c8475"),
            ok=_c("#1f9e86"), warn=_c("#c98a1c"), danger=_c("#d8392a"), inactive=_c("#c9c0b0"),
            **meters,
            meter_clip=_c("#ef4a33"), meter_off=_c("#131a18"),
            field_bg=_c("#f8f5ef"), field_border=_c("#cbc1ae"),
            button_top=_c("#faf7f1"), button_bottom=_c("#e9e2d5"), button_text=_c("#2a2622"),
            trim=_c("#a8854a"), on_accent=_c("#06110e"),
        )
    return Palette(accent=main, style="officina", **meters)


def brushed_metal(
    rect, palette: Palette, vertical: bool = True, bright: bool = False
) -> QBrush:
    """Anodised aluminium: a soft highlight band across the top of the panel.

    `bright` is for trim that carries no text (the brand plate, bezels). Panels that
    hold labels use the darker mix, otherwise the highlight band washes out any text
    that happens to sit at that height.
    """
    if vertical:
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    else:
        gradient = QLinearGradient(rect.topLeft(), rect.topRight())

    if palette.style != "officina":
        # Enamel, not metal: one colour with the faintest top light.
        gradient.setColorAt(0.0, palette.panel.lighter(104 if palette.style == "notte" else 101))
        gradient.setColorAt(1.0, palette.panel)
        return QBrush(gradient)

    if bright:
        gradient.setColorAt(0.0, palette.metal_low.lighter(112))
        gradient.setColorAt(0.18, palette.metal_high)
        gradient.setColorAt(0.42, palette.metal_mid)
        gradient.setColorAt(0.72, palette.metal_low)
        gradient.setColorAt(1.0, palette.metal_low.darker(118))
    else:
        gradient.setColorAt(0.0, QColor("#4c4441"))
        gradient.setColorAt(0.10, QColor("#443c39"))
        gradient.setColorAt(0.45, QColor("#38312f"))
        gradient.setColorAt(1.0, QColor("#2b2523"))
    return QBrush(gradient)


def glass_wash(rect, palette: Palette) -> QBrush:
    """Reflection across the smoked glass of a display window."""
    gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    top = QColor(255, 255, 255, 26)
    mid = QColor(255, 255, 255, 8)
    bottom = QColor(0, 0, 0, 40)
    gradient.setColorAt(0.0, top)
    gradient.setColorAt(0.35, mid)
    gradient.setColorAt(0.36, QColor(255, 255, 255, 3))
    gradient.setColorAt(1.0, bottom)
    return QBrush(gradient)


#: Alpha profile of a light source seen through the air, sampled at fractions of the
#: bloom radius. A straight linear ramp to zero looks like a cone with a visible rim;
#: real scattered light falls away fast near the source and then trails off, so the
#: eye never finds an edge. The last stop must be exactly zero -- whatever alpha is
#: left at the outer stop is the hard cut-off we are trying to get rid of.
_BLOOM_FALLOFF: tuple[tuple[float, float], ...] = (
    (0.00, 1.00),
    (0.12, 0.82),
    (0.26, 0.55),
    (0.42, 0.32),
    (0.60, 0.16),
    (0.78, 0.06),
    (0.90, 0.02),
    (1.00, 0.00),
)


def bloom(
    centre: QPointF,
    radius: float,
    colour: QColor,
    strength: float = 0.5,
    peak: float = 0.55,
    inner_radius: float = 0.0,
) -> QBrush:
    """Soft radial halo that reaches zero alpha exactly at `radius`.

    Callers must give the brush room: draw it into a circle of this radius and make
    sure the widget is big enough to hold that circle, or Qt clips the halo to the
    widget rectangle and the soft falloff is wasted behind a square edge.

    `inner_radius` is for a glow around something opaque -- a lens, a key cap. The
    falloff then starts at the edge of that object instead of at its centre, so the
    whole profile is spent on the part you can actually see rather than most of it
    being hidden underneath.
    """
    radius = max(1.0, radius)
    inner_radius = max(0.0, min(inner_radius, radius - 1.0))
    gradient = QRadialGradient(centre, radius, centre, inner_radius)
    for stop, level in _BLOOM_FALLOFF:
        tint = QColor(colour)
        tint.setAlphaF(min(1.0, peak * strength * level))
        gradient.setColorAt(stop, tint)
    return QBrush(gradient)


def stylesheet(palette: Palette) -> str:
    """Qt style sheet for the standard controls that sit on the chassis."""
    accent = (palette.accent.lit if palette.style == "officina" else palette.trim).name()
    radius = 3 if palette.style == "officina" else 6
    return f"""
    QWidget {{
        color: {palette.label.name()};
        font-family: "{ui_family()}";
        font-size: 12px;
    }}
    QToolTip {{
        background: {palette.field_bg.name()};
        color: {palette.label.name()};
        border: 1px solid {palette.hairline.name()};
        padding: 4px 6px;
    }}
    QComboBox, QLineEdit, QSpinBox, QAbstractSpinBox {{
        background: {palette.field_bg.name()};
        border: 1px solid {palette.field_border.name()};
        border-radius: {radius}px;
        padding: 5px 8px;
        selection-background-color: {accent};
        selection-color: {palette.on_accent.name()};
    }}
    QComboBox:hover, QLineEdit:hover {{ border-color: {palette.hairline.name()}; }}
    QComboBox:focus, QLineEdit:focus {{ border-color: {accent}; }}
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox::down-arrow {{
        image: none;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {palette.label_dim.name()};
        margin-right: 6px;
    }}
    QComboBox QAbstractItemView {{
        background: {palette.field_bg.name()};
        border: 1px solid {palette.field_border.name()};
        selection-background-color: {accent};
        selection-color: {palette.on_accent.name()};
        outline: none;
    }}
    QPushButton {{
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                    stop:0 {palette.button_top.name()}, stop:1 {palette.button_bottom.name()});
        border: 1px solid {palette.field_border.name()};
        border-radius: {radius}px;
        padding: 6px 10px;
        color: {palette.button_text.name()};
    }}
    QPushButton:hover {{ border-color: {palette.label_dim.name()}; }}
    QPushButton:pressed {{ background: {palette.button_bottom.darker(110).name()}; }}
    QPushButton:disabled {{ color: {palette.label_dim.name()}; background: {palette.button_bottom.name()}; }}
    QPushButton:checked {{ border-color: {accent}; color: {accent}; }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 13px; height: 13px;
        background: {palette.field_bg.name()};
        border: 1px solid {palette.field_border.name()};
        border-radius: 2px;
    }}
    QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar::handle:vertical {{
        background: {palette.hairline.name()}; border-radius: 5px; min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {palette.label_dim.name()}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QSlider::groove:horizontal {{
        height: 4px; background: {palette.field_bg.name()}; border: 1px solid {palette.field_border.name()}; border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        width: 12px; margin: -6px 0; border-radius: 2px;
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #8d7f79, stop:1 #4b4341);
        border: 1px solid #17110f;
    }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
    QGroupBox {{
        border: 1px solid {palette.field_border.name()}; border-radius: 4px;
        margin-top: 14px; padding-top: 8px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin; left: 8px; padding: 0 4px;
        color: {palette.label_dim.name()};
        font-size: 10px; letter-spacing: 1px;
    }}
    QTabWidget::pane {{ border: 1px solid {palette.field_border.name()}; top: -1px; }}
    QTabBar::tab {{
        background: {palette.button_bottom.name()}; border: 1px solid {palette.field_border.name()}; border-bottom: none;
        padding: 6px 14px; color: {palette.label_dim.name()};
    }}
    QTabBar::tab:selected {{ background: {palette.button_top.name()}; color: {palette.label.name()}; }}
    QMessageBox, QDialog {{ background: {palette.panel.name()}; }}
    """
