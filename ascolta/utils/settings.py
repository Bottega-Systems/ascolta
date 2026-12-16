"""Application settings: typed, versioned, atomically persisted."""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Mapping

from .. import paths
from ..logging_setup import get_logger
from . import jsonstore, naming

log = get_logger("settings")

SCHEMA_VERSION = 4


@dataclass
class AudioSettings:
    sample_rate: int = 48000
    channels: int = 2
    audio_format: str = "wav"
    bit_depth: int = 24
    block_size: int = 1024
    exclusive_mode: bool = False
    device_uid: str = ""
    device_name: str = ""
    monitor_on_launch: bool = True
    #: Catch: how far back a caught take starts, in seconds. The history buffer is
    #: sized from this when the input opens.
    catch_seconds: int = 30
    #: The gain stage ahead of everything else, in dB. -24..12, snapped to 0.5.
    preamp_db: float = 0.0
    #: Auto clip guard: on by default for system audio (WASAPI loopback can carry
    #: overs above 0 dBFS that only clip when quantised on save), off by default for
    #: mic/line inputs (there the clip already happened in the sound card).
    clip_guard_loopback: bool = True
    clip_guard_inputs: bool = False
    #: "take" resets the guard when each recording ends; "keep" carries it over.
    guard_reset: str = "take"


@dataclass
class AnalysisSettings:
    enabled: bool = True
    fft_size: int = 4096
    bands: int = 31
    #: Frequency span the spectrum display covers. Narrowing it does not filter
    #: anything -- the detectors always see the whole spectrum -- it spreads the same
    #: number of bands across less range, which is a straight resolution gain over
    #: whatever you are actually looking at.
    spectrum_low: float = 25.0
    spectrum_high: float = 20000.0
    spectrum_floor_db: float = -78.0
    spectrum_ceiling_db: float = 0.0
    peak_hold_seconds: float = 1.2
    tuning_reference: float = 440.0
    chord_sensitivity: float = 0.5
    tempo_min: int = 60
    tempo_max: int = 200
    #: Share the live analysis with other apps on this computer through shared
    #: memory, the Ears wire (ascolta.core.ears_wire). Nothing leaves the machine.
    share_ears: bool = True
    #: Share full detail (spectrum and the wire's 1,024-sample wave) when the source is a
    #: microphone or line input. Off by default: then those sources publish key, chord,
    #: tempo, notes and level a few times a second and no spectrum or wave. Playback
    #: (loopback) and the DAW bridge always share full detail while share_ears is on.
    #: (The key keeps its old name: settings files exist.)
    share_mic_wave: bool = False


@dataclass
class UISettings:
    window_width: int = 1380
    window_height: int = 880
    window_x: int | None = None
    window_y: int | None = None
    maximised: bool = False
    #: "notte" (dark), "giorno" (light) or "officina" (the rack).
    look: str = "notte"
    #: Readout colour scheme; see theme.READOUTS.
    readouts: str = "aqua_amber"
    #: 14 or 16 segments per readout character.
    segments: int = 14
    #: Readout bloom, 0..2 (1 = as designed).
    glow_strength: float = 1.0
    #: Show the dark, unlit segments behind the lit ones, like real glass.
    ghost_segments: bool = True
    #: The readouts' display: "auto" (each look's own: VFD in Notte and Officina, an
    #: LCD in Giorno), "vfd", or an LCD style key (see ui.widgets.lcd.STYLES).
    display: str = "auto"
    #: Show the circuit board around each LCD module (part of the LCD pack).
    display_board: bool = False
    #: Offer the LCD pack's displays in Settings. Bundled; folded away until wanted.
    more_displays: bool = False
    #: Show the animated start-up screen (at least four seconds, with a tip).
    splash: bool = True
    frame_rate: int = 60
    #: The quick-start tour has been offered once (it stays in Settings after that).
    tour_offered: bool = False
    #: Settings dialog: show the advanced tabs.
    show_advanced: bool = False

    #: Analyser panel: "bars" or "scope".
    analyser_view: str = "bars"
    #: 0 = every octave folded together, 1..8 = that octave only.
    scope_octave: int = 0
    #: Last octave picked with the stepper (1..8); shown, dimmed, while ALL is on.
    scope_last_octave: int = 4
    #: Doubles the scope's analysis window: sharper low notes (below about 200 Hz at
    #: 48 kHz), a slower trace down there. Higher up it changes nothing.
    scope_fine: bool = False


@dataclass
class LibrarySettings:
    output_directory: str = ""
    filename_template: str = naming.DEFAULT_TEMPLATE
    organize_by_date: bool = True
    confirm_delete: bool = True


@dataclass
class HotkeySettings:
    record: str = "F9"
    pause: str = "F10"
    stop: str = "F11"
    catch: str = "F8"


#: Keys the window binds itself; a hotkey may not take one. F1 opens the tour.
RESERVED_HOTKEYS = ("F1",)
#: When two actions ask for one key, the earlier one here keeps it.
HOTKEY_ORDER = ("record", "pause", "stop", "catch")


def _key_id(key: object) -> str:
    """One spelling for one key. Qt binds "Shift+Ctrl+R" and "Ctrl+Shift+R" as the
    same shortcut, so the modifiers are sorted; case and spaces don't count."""
    text = str(key or "").strip().lower()
    if not text:
        return ""
    if text.endswith("+"):  # the key itself is "+", as in "Ctrl++"
        main, modifiers = "+", [part for part in text[:-1].split("+") if part]
    else:
        *modifiers, main = [part.strip() for part in text.split("+") if part.strip()]
    return "+".join(sorted(set(modifiers)) + [main])


def hotkey_conflicts(keys: Mapping[str, str]) -> dict[str, str]:
    """The actions whose key is already taken, and by what: "the tour", or the
    name of the action that has it. Qt treats two shortcuts on one key as
    ambiguous and fires neither, so a clash must never reach the window."""
    taken = {_key_id(key): "the tour" for key in RESERVED_HOTKEYS}
    conflicts: dict[str, str] = {}
    for name in HOTKEY_ORDER:
        key = _key_id(keys.get(name, ""))
        if not key:
            continue
        if key in taken:
            conflicts[name] = taken[key]
        else:
            taken[key] = name
    return conflicts


@dataclass
class Settings:
    audio: AudioSettings = field(default_factory=AudioSettings)
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    ui: UISettings = field(default_factory=UISettings)
    library: LibrarySettings = field(default_factory=LibrarySettings)
    hotkeys: HotkeySettings = field(default_factory=HotkeySettings)
    recent_files: list[str] = field(default_factory=list)


def _coerce(target: Any, data: dict[str, Any]) -> None:
    """Copy known keys onto a dataclass instance, ignoring unknown/ill-typed ones.

    Contract:
        An edge: the data comes from a file, so there is no requires; any value is
        accepted and nothing raises.
        updates  the fields of target (and of nested dataclasses) named by keys of data
        ensures  a key that is not a field is ignored, and so is data that is not a dict;
                 a value the field's type cannot take (see _finite and _as_bool) leaves
                 that field as it was; an int field takes int(value) of a finite number
                 or of text int() accepts ("5" yes; "48000.0" and " 1e3 " no, they leave
                 the field alone), a float field float(value) of a finite number or
                 numeric text, a bool field _as_bool(value), a str field str(value) of
                 anything (None becomes "None"; on Python 3.11 an int of over 4300 digits
                 cannot become text, so the field is left alone), a list field
                 list(value) of anything iterable (a text becomes its characters, a
                 number leaves the field alone). A field whose default is None (the
                 window position) takes int(value) of a finite number whose size is at
                 most 100000, and refuses anything else, text included; once it holds an
                 int, later values take the int rule above, without the size limit.
    """
    if not isinstance(data, dict):
        return
    by_name = {f.name: f for f in fields(target)}
    for key, value in data.items():
        spec = by_name.get(key)
        if spec is None:
            continue
        current = getattr(target, key)
        if is_dataclass(current):
            _coerce(current, value)
            continue
        try:
            if isinstance(current, bool):
                setattr(target, key, _as_bool(value))
            elif isinstance(current, int):
                if isinstance(value, bool) or not _finite(value):
                    raise ValueError("not a whole number")
                setattr(target, key, int(value))
            elif isinstance(current, float):
                if isinstance(value, bool) or not _finite(value):
                    raise ValueError("not a finite number")
                setattr(target, key, float(value))
            elif isinstance(current, str):
                setattr(target, key, str(value))
            elif isinstance(current, list):
                setattr(target, key, list(value))
            elif current is None:
                # Optional numbers (the window position): a number or nothing. They reach
                # Qt, which refuses anything else and anything too big for an int.
                if isinstance(value, bool) or not _finite(value) or abs(value) > 100000:
                    raise ValueError("not a plausible position")
                setattr(target, key, int(value))
            else:
                setattr(target, key, value)
        except (TypeError, ValueError, OverflowError):
            log.warning("Ignoring bad value for %s: %r", key, value)


def _finite(value: Any) -> bool:
    """True for a real, finite number. Not for text, None, NaN or infinity.

    Contract:
        An edge: no requires; any value is accepted and nothing raises.
        ensures  True iff value is an int or float (not a bool) that is finite, or a str
                 that float() reads as a finite number (so "5" and " 1e3 " are True);
                 False for bool, None, lists, NaN, +-inf, an int too big for a float,
                 and text that is not a number
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return False
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an int too big for a float
        return False


def _as_bool(value: Any) -> bool:
    """A real boolean, or a number, or the plain words. Anything else is refused,
    so the text "false" cannot switch a setting on.

    Contract:
        An edge: no requires; any value is accepted.
        ensures  a bool is returned as it is; a finite int or float gives value != 0;
                 a str, stripped and lower-cased, gives True for true/1/yes/on and False
                 for false/0/no/off; every other input (None, lists, NaN, +-inf, an int
                 too big for a float, other text) raises ValueError, never a guessed bool
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if not _finite(value):
            raise ValueError("not a boolean")
        return value != 0
    if isinstance(value, str):
        word = value.strip().lower()
        if word in ("true", "1", "yes", "on"):
            return True
        if word in ("false", "0", "no", "off"):
            return False
    raise ValueError("not a boolean")


class SettingsManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.settings_file()
        self.settings = Settings()
        self.load()

    # Convenience accessors used throughout the UI.
    @property
    def audio(self) -> AudioSettings:
        return self.settings.audio

    @property
    def analysis(self) -> AnalysisSettings:
        return self.settings.analysis

    @property
    def ui(self) -> UISettings:
        return self.settings.ui

    @property
    def library(self) -> LibrarySettings:
        return self.settings.library

    @property
    def hotkeys(self) -> HotkeySettings:
        return self.settings.hotkeys

    def _primary_parses(self) -> bool:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                json.load(handle)
            return True
        except (OSError, ValueError):
            return False

    def load(self) -> bool:
        data = jsonstore.load(self.path)
        if not isinstance(data, dict):
            return False
        # Read from the .bak, or from a file set aside below: an older generation.
        recovered = not self._primary_parses()

        # The file parsed, but nothing says it has the shape this code wrote. A
        # hand edit or another tool can leave a text where the version goes or a
        # list where a block goes; that must mean defaults, never a launch failure.
        payload = data.get("settings", data)
        if not isinstance(payload, dict):
            # Not this file's shape at all. Set it aside: left in place, the next
            # save would rotate it into the .bak that still holds the last good
            # settings. With it out of the way, the .bak is what loads now.
            log.warning("Settings are not a JSON object; setting the file aside")
            self._quarantine()
            recovered = True
            data = jsonstore.load(self.path)
            if not isinstance(data, dict):
                data = {}
            payload = data.get("settings", data)
            if not isinstance(payload, dict):
                data, payload = {}, {}
        try:
            version = int(data.get("version", 0))
        except (TypeError, ValueError, OverflowError):
            log.warning("Ignoring unreadable settings version %r", data.get("version"))
            version = 0
        if version < SCHEMA_VERSION:
            payload = self._migrate(payload, version)

        settings = Settings()
        for name in ("audio", "analysis", "ui", "library", "hotkeys"):
            _coerce(getattr(settings, name), payload.get(name, {}))
        recent = payload.get("recent_files", [])
        if isinstance(recent, list):
            settings.recent_files = [str(item) for item in recent][:30]

        if recovered and settings.analysis.share_mic_wave:
            # An opt-in to share microphone audio must be given afresh: it never comes
            # back from an older generation of the file.
            log.warning("Settings recovered from a backup: microphone waveform sharing is off")
            settings.analysis.share_mic_wave = False
        self.settings = settings
        self._validate()
        return True

    def _quarantine(self) -> None:
        """Move a settings file that parsed but made no sense to settings.json.bad,
        where it can be looked at and where no save will rotate it into the .bak."""
        bad = self.path.with_suffix(self.path.suffix + ".bad")
        try:
            os.replace(self.path, bad)
            log.warning("Moved %s to %s", self.path.name, bad.name)
        except OSError:
            log.warning("Could not set %s aside", self.path.name, exc_info=True)

    def _migrate(self, payload: dict, version: int) -> dict:
        """Bring older config files forward. Unknown versions are read best-effort."""
        payload = dict(payload)

        def block(name: str) -> dict:
            value = payload.get(name)
            return dict(value) if isinstance(value, dict) else {}

        if version < 2:
            # v1 stored format/rate under different names and had no analysis block.
            audio = block("audio")
            if "default_sample_rate" in audio:
                audio["sample_rate"] = audio.pop("default_sample_rate")
            if "default_format" in audio:
                audio["audio_format"] = audio.pop("default_format")
            if "default_channels" in audio:
                audio["channels"] = audio.pop("default_channels")
            if "default_bit_depth" in audio:
                audio["bit_depth"] = audio.pop("default_bit_depth")
            if "preferred_device_name" in audio:
                audio["device_name"] = audio.pop("preferred_device_name")
            audio.pop("preferred_device_id", None)
            payload["audio"] = audio
            log.info("Migrated settings from v%d", version)
        if version < 3:
            ui = block("ui")
            ui.pop("theme", None)  # single themed look now
            ui.pop("compact_mode", None)
            payload["ui"] = ui
        if version < 4:
            # Ascolta: the single LED accent became looks plus readout schemes. Grain
            # and scanline switches were never wired to anything.
            ui = block("ui")
            for gone in ("accent", "show_grain", "show_scanlines"):
                ui.pop(gone, None)
            payload["ui"] = ui
            log.info("Migrated settings from v%d to v4", version)
        return payload

    def _validate(self) -> None:
        """Clamp every loaded value into the range the program can run with.

        Contract:
            requires every numeric field is finite (load() has that, since _coerce
                     refuses NaN and infinity; max(lo, min(hi, nan)) would give hi, so
                     a NaN preamp_db would become 12.0)
            updates  the fields of self.settings
            ensures  for finite values: a number outside its range becomes the nearest
                     bound, and a name outside its set becomes that field's default.
                     audio.channels is 1 or 2 (anything above 1 is 2), sample_rate is in
                     [8000, 384000], block_size in [128, 8192], catch_seconds in
                     [5, 120], preamp_db in [-24, 12] and a multiple of 0.5; bit_depth
                     not in (16, 24, 32) becomes 24, guard_reset not in ("take", "keep")
                     becomes "take". analysis.fft_size is in [1024, 16384], bands in
                     [12, 96], tempo_min in [40, 160], tempo_max in [tempo_min + 20, 260],
                     tuning_reference in [410, 470], chord_sensitivity in [0, 1].
                     spectrum_low and spectrum_high are fixed as a pair: low in
                     [10, 8000], high at most 24000, high >= 4 x low (so a low of 8000
                     under a high of 9000 becomes 6000 and 24000). ui.frame_rate is in
                     [20, 120]; look "rack" becomes "officina", an unknown look becomes
                     "notte", readouts and display and analyser_view become their defaults
                     when unknown. No two hotkeys clash: a clashing action goes back to
                     its default key, or to "" when that is taken too. The other fields
                     follow the same two rules.
        """
        audio = self.settings.audio
        audio.channels = 1 if audio.channels <= 1 else 2
        audio.sample_rate = max(8000, min(384000, audio.sample_rate))
        audio.block_size = max(128, min(8192, audio.block_size))
        if audio.bit_depth not in (16, 24, 32):
            audio.bit_depth = 24

        analysis = self.settings.analysis
        analysis.fft_size = max(1024, min(16384, analysis.fft_size))
        analysis.bands = max(12, min(96, analysis.bands))
        analysis.tempo_min = max(40, min(160, analysis.tempo_min))
        analysis.tempo_max = max(analysis.tempo_min + 20, min(260, analysis.tempo_max))
        analysis.tuning_reference = max(410.0, min(470.0, analysis.tuning_reference))
        analysis.spectrum_low = max(10.0, min(8000.0, analysis.spectrum_low))
        # At least two octaves of span, or the band edges collapse onto each other and
        # the display becomes a row of identical bars.
        # The 24 kHz cap wins: if the two-octave rule would pass it, the low edge moves.
        analysis.spectrum_high = min(24000.0, max(analysis.spectrum_low * 4.0,
                                                  analysis.spectrum_high))
        analysis.spectrum_low = min(analysis.spectrum_low, analysis.spectrum_high / 4.0)
        analysis.spectrum_floor_db = max(-120.0, min(-30.0, analysis.spectrum_floor_db))
        analysis.spectrum_ceiling_db = max(analysis.spectrum_floor_db + 10.0,
                                           min(12.0, analysis.spectrum_ceiling_db))
        analysis.chord_sensitivity = max(0.0, min(1.0, analysis.chord_sensitivity))

        library = self.settings.library
        if naming.validate_template(library.filename_template) is not None:
            log.warning("Resetting invalid filename template")
            library.filename_template = naming.DEFAULT_TEMPLATE

        ui = self.settings.ui
        ui.window_width = max(1100, min(6000, ui.window_width))
        ui.window_height = max(720, min(4000, ui.window_height))
        ui.frame_rate = max(20, min(120, ui.frame_rate))
        if ui.look == "rack":
            ui.look = "officina"
        if ui.look not in ("notte", "giorno", "officina"):
            ui.look = "notte"
        if ui.readouts not in ("aqua_amber", "aqua", "amber", "classic"):
            ui.readouts = "aqua_amber"
        ui.segments = 16 if ui.segments == 16 else 14
        if ui.display not in ("auto", "vfd", "calculator", "meter", "amber_matrix",
                              "green_matrix", "blue_matrix"):
            ui.display = "auto"
        ui.glow_strength = max(0.0, min(2.0, ui.glow_strength))
        audio.catch_seconds = max(5, min(120, audio.catch_seconds))
        audio.preamp_db = round(max(-24.0, min(12.0, audio.preamp_db)) * 2.0) / 2.0
        if audio.guard_reset not in ("take", "keep"):
            audio.guard_reset = "take"
        analysis.peak_hold_seconds = max(0.0, min(5.0, analysis.peak_hold_seconds))
        if ui.analyser_view not in ("bars", "scope"):
            ui.analyser_view = "bars"
        ui.scope_octave = max(0, min(8, ui.scope_octave))
        ui.scope_last_octave = max(1, min(8, ui.scope_last_octave))

        # A key bound twice fires nothing at all, so a clash from the file goes back
        # to that action's default, or to no key when the default is taken too.
        hotkeys = self.settings.hotkeys
        defaults = HotkeySettings()
        for name in HOTKEY_ORDER:
            current = {action: getattr(hotkeys, action) for action in HOTKEY_ORDER}
            owner = hotkey_conflicts(current).get(name)
            if owner is None:
                continue
            fallback = getattr(defaults, name)
            current[name] = fallback
            if name in hotkey_conflicts(current):
                fallback = ""
            log.warning("Hotkey %s (%r) is already %s's; using %r",
                        name, getattr(hotkeys, name), owner, fallback)
            setattr(hotkeys, name, fallback)

    def save(self) -> bool:
        return jsonstore.save(
            self.path,
            {"version": SCHEMA_VERSION, "settings": asdict(self.settings)},
        )

    def reset(self) -> None:
        self.settings = Settings()
        self.save()

    def output_directory(self) -> Path:
        configured = self.settings.library.output_directory.strip()
        directory = Path(configured) if configured else paths.default_recordings_dir()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            if getattr(self, "_unusable_logged", None) != directory:
                self._unusable_logged = directory  # once: this runs on every 140 ms tick
                log.error("Output directory %s unusable; falling back", directory)
            directory = paths.default_recordings_dir()
            directory.mkdir(parents=True, exist_ok=True)
        return directory

    def add_recent(self, path: str) -> None:
        recent = self.settings.recent_files
        if path in recent:
            recent.remove(path)
        recent.insert(0, path)
        del recent[20:]
