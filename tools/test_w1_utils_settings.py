"""Settings, the JSON store, file naming, paths and logging: the plain-Python base.

No Qt, no audio, no network. Everything is written under one temp folder.
Usage: python tools/test_w1_utils_settings.py
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# resolved: the program resolves paths, and a temp dir can be an alias (8.3 name, junction)
SCRATCH = Path(tempfile.mkdtemp(prefix="ascolta_w1_settings_")).resolve()


def _remove_scratch() -> None:
    import logging
    import shutil

    import faulthandler

    faulthandler.disable()  # it holds native_crash.log open inside the scratch folder
    logging.shutdown()  # close any log file kept inside the scratch folder first
    shutil.rmtree(SCRATCH, ignore_errors=True)


import atexit  # noqa: E402

atexit.register(_remove_scratch)
# Nothing may land in the real profile: the default recordings folder and the home
# folder both follow USERPROFILE on Windows.
os.environ["USERPROFILE"] = str(SCRATCH / "profile")
os.environ["LOCALAPPDATA"] = str(SCRATCH / "localappdata")

from ascolta import paths  # noqa: E402

paths._data_dir = SCRATCH / "data"  # before anything asks for it

from ascolta import logging_setup  # noqa: E402
from ascolta.utils import jsonstore, naming  # noqa: E402
from ascolta.utils.settings import (  # noqa: E402
    SCHEMA_VERSION,
    HotkeySettings,
    Settings,
    SettingsManager,
    _key_id,
    hotkey_conflicts,
)

failures: list[str] = []
known: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    """A real defect, asserted the right way round. Reported, never counted."""
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


_counter = [0]


def settings_from(payload, raw: str | bytes | None = None) -> Path:
    _counter[0] += 1
    path = SCRATCH / "cfg" / f"s{_counter[0]}" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is None:
        path.write_text(json.dumps(payload), encoding="utf-8")
    elif isinstance(raw, bytes):
        path.write_bytes(raw)
    else:
        path.write_text(raw, encoding="utf-8")
    return path


def load_or_error(path: Path):
    try:
        return SettingsManager(path=path), ""
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def v4(**blocks) -> dict:
    return {"version": SCHEMA_VERSION, "settings": blocks}


def test_jsonstore() -> None:
    print("jsonstore")
    base = SCRATCH / "store" / "ñame with spaces ☃"
    target = base / "deep" / "data.json"
    data = {"a": 1, "text": "Città · ♯ ☃", "nested": {"list": [1, 2.5, None, True]}}
    check("save creates missing parent folders and returns True", jsonstore.save(target, data))
    check("round-trip is exact, unicode included", jsonstore.load(target) == data)
    check("unicode is written as text, not escapes",
          "Città" in target.read_text(encoding="utf-8"))

    jsonstore.save(target, {"generation": 2})
    bak = target.with_suffix(".json.bak")
    check("the previous generation is kept as .bak",
          bak.exists() and json.loads(bak.read_text(encoding="utf-8")) == data)
    leftovers = [p.name for p in target.parent.iterdir() if p.suffix == ".tmp"]
    check("no temporary files are left behind", not leftovers, str(leftovers))

    target.write_text("{ not json", encoding="utf-8")
    check("a corrupt file falls back to the .bak", jsonstore.load(target) == data)
    check("nothing at all gives the default",
          jsonstore.load(SCRATCH / "store" / "missing.json", default={"d": 1}) == {"d": 1})

    good = SCRATCH / "store" / "keep.json"
    jsonstore.save(good, {"keep": True})
    ok = jsonstore.save(good, {"bad": object()})
    leftovers = [p.name for p in good.parent.iterdir() if p.name.endswith(".tmp")]
    check("an unserialisable payload fails cleanly",
          ok is False and jsonstore.load(good) == {"keep": True} and not leftovers,
          f"ok={ok} leftovers={leftovers}")

    binary = SCRATCH / "store" / "binary.json"
    binary.write_bytes(b"\xff\xfe\x00garbage")
    try:
        result, detail = jsonstore.load(binary, default="DEFAULT"), ""
    except Exception as exc:  # noqa: BLE001
        result, detail = None, f"{type(exc).__name__}: {exc}"
    check("[O-01] a file of invalid UTF-8 reads as unreadable, not an exception",
          result == "DEFAULT", detail)
    binary.with_suffix(".json.bak").write_text('{"from": "backup"}', encoding="utf-8")
    check("[O-01] ... and a good .bak beside it is used",
          jsonstore.load(binary, default="DEFAULT") == {"from": "backup"})


def test_settings_basics() -> None:
    print("settings: load, save, round-trip")
    missing = SCRATCH / "cfg" / "never" / "settings.json"
    manager = SettingsManager(path=missing)
    check("a missing file gives defaults and load() says so",
          manager.load() is False and manager.settings == Settings())

    manager.audio.sample_rate = 96000
    manager.audio.preamp_db = -3.5
    manager.ui.look = "giorno"
    manager.ui.window_x, manager.ui.window_y = 40, 60
    manager.library.output_directory = str(SCRATCH / "out dir ☃")
    manager.hotkeys.catch = "Ctrl+Shift+C"
    manager.settings.recent_files = ["a.wav", "b.wav"]
    check("save() succeeds into a new folder", manager.save() and missing.exists())
    on_disk = json.loads(missing.read_text(encoding="utf-8"))
    check("the file carries the schema version and a settings block",
          on_disk.get("version") == SCHEMA_VERSION and isinstance(on_disk.get("settings"), dict))
    again = SettingsManager(path=missing)
    check("every field round-trips", again.settings == manager.settings)

    flat = settings_from({"audio": {"sample_rate": 44100}})
    check("a payload without the settings wrapper is still read",
          SettingsManager(path=flat).audio.sample_rate == 44100)

    reset_path = settings_from(v4(audio={"sample_rate": 44100}))
    resetting = SettingsManager(path=reset_path)
    resetting.reset()
    check("reset() puts defaults in memory and on disk",
          resetting.audio.sample_rate == 48000
          and SettingsManager(path=reset_path).audio.sample_rate == 48000)


def test_settings_migration() -> None:
    print("settings: migration")
    old = SettingsManager(path=settings_from({"version": 1, "settings": {"audio": {
        "default_sample_rate": 44100, "default_format": "flac", "default_channels": 1,
        "default_bit_depth": 16, "preferred_device_name": "Line In",
        "preferred_device_id": 7}}}))
    audio = old.audio
    check("v1 audio names move to their v2+ fields",
          (audio.sample_rate, audio.audio_format, audio.channels, audio.bit_depth,
           audio.device_name) == (44100, "flac", 1, 16, "Line In"),
          str(audio))
    v2 = SettingsManager(path=settings_from({"version": 2, "settings": {
        "ui": {"theme": "x", "compact_mode": True, "frame_rate": 30}}}))
    check("v2 drops theme and compact mode and keeps the rest", v2.ui.frame_rate == 30)
    check("unknown keys anywhere are ignored",
          SettingsManager(path=settings_from(v4(ui={"nonsense": 1}, extra={"x": 1},
                                                audio={"zzz": 2}))).ui.look == "notte")


def test_settings_coercion_and_clamps() -> None:
    print("settings: types and ranges")
    m = SettingsManager(path=settings_from(v4(audio={"sample_rate": "abc"})))
    check("an unparseable number keeps the default", m.audio.sample_rate == 48000)
    m = SettingsManager(path=settings_from(v4(audio={"sample_rate": "44100", "block_size": 512.9})))
    check("numeric text and floats become ints",
          m.audio.sample_rate == 44100 and m.audio.block_size == 512,
          f"{m.audio.sample_rate} {m.audio.block_size}")
    lows = SettingsManager(path=settings_from(v4(audio={
        "sample_rate": 1, "block_size": 1, "bit_depth": 20, "channels": 0, "catch_seconds": 1,
        "preamp_db": -100, "guard_reset": "never"})))
    a = lows.audio
    check("audio lower bounds",
          (a.sample_rate, a.block_size, a.bit_depth, a.channels, a.catch_seconds,
           a.preamp_db, a.guard_reset) == (8000, 128, 24, 1, 5, -24.0, "take"), str(a))
    highs = SettingsManager(path=settings_from(v4(audio={
        "sample_rate": 10**9, "block_size": 10**6, "channels": 6, "catch_seconds": 999,
        "preamp_db": 99})))
    a = highs.audio
    check("audio upper bounds",
          (a.sample_rate, a.block_size, a.channels, a.catch_seconds, a.preamp_db)
          == (384000, 8192, 2, 120, 12.0), str(a))
    snapped = SettingsManager(path=settings_from(v4(audio={"preamp_db": 3.26})))
    check("preamp snaps to the half-dB grid", snapped.audio.preamp_db == 3.5,
          str(snapped.audio.preamp_db))
    for rate in (44100, 48000, 88200, 96000, 192000):
        if SettingsManager(path=settings_from(v4(audio={"sample_rate": rate}))).audio.sample_rate != rate:
            check(f"{rate} Hz survives validation", False)
            break
    else:
        check("44.1/48/88.2/96/192 kHz all survive validation", True)

    an = SettingsManager(path=settings_from(v4(analysis={
        "fft_size": 10, "bands": 500, "tempo_min": 150, "tempo_max": 100,
        "tuning_reference": 300, "peak_hold_seconds": -4}))).analysis
    check("analysis clamps, and tempo_max stays 20 above tempo_min",
          (an.fft_size, an.bands, an.tempo_min, an.tempo_max, an.tuning_reference,
           an.peak_hold_seconds) == (1024, 96, 150, 170, 410.0, 0.0), str(an))
    span = SettingsManager(path=settings_from(v4(analysis={
        "spectrum_low": 1000, "spectrum_high": 1100}))).analysis
    check("the spectrum keeps at least two octaves of span",
          span.spectrum_high == 4000.0, str(span.spectrum_high))

    ui = SettingsManager(path=settings_from(v4(ui={
        "window_width": 10, "window_height": 10**6, "frame_rate": 500, "look": "rack",
        "display": "plasma", "analyser_view": "waterfall", "scope_octave": 12,
        "scope_last_octave": 0, "segments": 15, "glow_strength": -1}))).ui
    check("ui clamps and the old 'rack' name",
          (ui.window_width, ui.window_height, ui.frame_rate, ui.look, ui.display,
           ui.analyser_view, ui.scope_octave, ui.scope_last_octave, ui.segments,
           ui.glow_strength) == (1100, 4000, 120, "officina", "auto", "bars", 8, 1, 14, 0.0),
          str(ui))
    bad_look = SettingsManager(path=settings_from(v4(ui={"look": "neon"})))
    check("an unknown look is Notte", bad_look.ui.look == "notte")
    tmpl = SettingsManager(path=settings_from(v4(library={"filename_template": "{nope}"})))
    check("an invalid file-name template goes back to the default",
          tmpl.library.filename_template == naming.DEFAULT_TEMPLATE)

    recent = SettingsManager(path=settings_from(v4(recent_files=[f"t{i}.wav" for i in range(50)])))
    check("recent files are capped on load", len(recent.settings.recent_files) == 30)
    not_list = SettingsManager(path=settings_from(v4(recent_files="t.wav")))
    check("recent files that aren't a list are dropped", not_list.settings.recent_files == [])
    recent.add_recent("t5.wav")
    check("add_recent moves an existing take to the front and caps the list at 20",
          recent.settings.recent_files[0] == "t5.wav"
          and recent.settings.recent_files.count("t5.wav") == 1
          and len(recent.settings.recent_files) == 20)


def test_settings_hostile_files() -> None:
    print("settings: hostile and corrupt files")
    no_backup = settings_from({"version": 4, "settings": "not a block"})
    m, detail = load_or_error(no_backup)
    check("a settings block that isn't an object, no backup: defaults, file set aside",
          m is not None and m.settings == Settings()
          and no_backup.with_suffix(".json.bad").exists(), detail)

    m, detail = load_or_error(settings_from(None, raw='{"version":4,"settings":'
                                                      '{"audio":{"sample_rate":1e999}}}'))
    check("[O-02] an infinite number in the file loads as the default, not a crash",
          m is not None and m.audio.sample_rate == 48000, detail)
    m, detail = load_or_error(settings_from(None, raw='{"version":1e999,"settings":{}}'))
    check("[OX-03] an infinite schema version loads defaults, not a crash",
          m is not None, detail)

    m, detail = load_or_error(settings_from(None, raw=b"\xff\xfe{\"version\": 4}"))
    check("[O-01] a settings file of invalid UTF-8 loads defaults, not a crash",
          m is not None and m.settings == Settings(), detail)

    for template in ("{date.year}", "{name[x]}"):
        m, detail = load_or_error(settings_from(v4(library={"filename_template": template})))
        check(f"[O-03] template {template!r} in the file is reset, not a launch crash",
              m is not None and m.library.filename_template == naming.DEFAULT_TEMPLATE, detail)

    m, detail = load_or_error(settings_from(v4(ui={"window_x": "abc", "window_y": [1]})))
    check("[O-04] a window position that isn't a number is dropped (it reaches QSize)",
          m is not None and m.ui.window_x is None and m.ui.window_y is None,
          f"window_x={m.ui.window_x!r}" if m else detail)
    m, detail = load_or_error(settings_from(v4(ui={"window_x": 10**12, "window_y": 5})))
    check("[OX-02] a window position too big for Qt is dropped too",
          m is not None and m.ui.window_x is None, f"window_x={m.ui.window_x!r}" if m else detail)
    m, detail = load_or_error(settings_from(v4(ui={"window_x": 120.0, "window_y": -8})))
    check("a sensible position is kept", m is not None and (m.ui.window_x, m.ui.window_y) == (120, -8))

    m, detail = load_or_error(settings_from(None, raw='{"version":4,"settings":{"audio":'
                                                      '{"preamp_db":NaN},"analysis":'
                                                      '{"tuning_reference":NaN}}}'))
    check("[O-05] NaN gain in the file means the default 0 dB, not +12 dB",
          m is not None and m.audio.preamp_db == 0.0,
          f"preamp_db={m.audio.preamp_db}" if m else detail)
    check("[O-05] NaN tuning in the file means 440 Hz",
          m is not None and m.analysis.tuning_reference == 440.0,
          f"tuning={m.analysis.tuning_reference}" if m else detail)
    m, detail = load_or_error(settings_from(None, raw='{"version":4,"settings":{"audio":'
                                                      '{"preamp_db":Infinity}}}'))
    check("[O-05] an infinite gain is the default too, not the +12 dB ceiling",
          m is not None and m.audio.preamp_db == 0.0, detail)

    m, detail = load_or_error(settings_from(v4(audio={"sample_rate": True, "channels": True,
                                                      "block_size": True},
                                               analysis={"fft_size": True})))
    check("[OX-04] true and false in a whole-number field are ignored, not read as 1 and 0",
          m is not None and (m.audio.sample_rate, m.audio.channels, m.audio.block_size,
                             m.analysis.fft_size) == (48000, 2, 1024, 4096),
          str((m.audio.sample_rate, m.audio.channels, m.audio.block_size,
               m.analysis.fft_size)) if m else detail)

    m = SettingsManager(path=settings_from(v4(analysis={"spectrum_floor_db": 50,
                                                        "chord_sensitivity": 99})))
    check("[O-06] spectrum floor, ceiling and chord sensitivity are kept in range on load",
          -120 <= m.analysis.spectrum_floor_db <= -30
          and m.analysis.spectrum_floor_db < m.analysis.spectrum_ceiling_db <= 12
          and 0.0 <= m.analysis.chord_sensitivity <= 1.0,
          f"floor={m.analysis.spectrum_floor_db} ceiling={m.analysis.spectrum_ceiling_db} "
          f"sensitivity={m.analysis.chord_sensitivity}")

    m = SettingsManager(path=settings_from(v4(analysis={"spectrum_low": 8000,
                                                        "spectrum_high": 100})))
    check("[O-07] spectrum_high never passes its own 24 kHz cap, and keeps two octaves",
          m.analysis.spectrum_high <= 24000.0
          and m.analysis.spectrum_high >= 4 * m.analysis.spectrum_low,
          f"low={m.analysis.spectrum_low} high={m.analysis.spectrum_high}")

    m = SettingsManager(path=settings_from(v4(audio={"exclusive_mode": "false"})))
    check("[O-08] the text 'false' does not switch a setting on",
          m.audio.exclusive_mode is False, f"{m.audio.exclusive_mode!r}")
    m = SettingsManager(path=settings_from(v4(audio={"exclusive_mode": "true"},
                                              ui={"splash": 0, "ghost_segments": "maybe"})))
    check("[O-08] 'true' and 0 are read as what they say, and a word that is neither is ignored",
          m.audio.exclusive_mode is True and m.ui.splash is False and m.ui.ghost_segments is True)


def test_hotkeys() -> None:
    print("hotkeys")
    clash = SettingsManager(path=settings_from(v4(hotkeys={"record": "F9", "catch": "F9"})))
    check("a clash read from a file sends the later action back to its default",
          (clash.hotkeys.record, clash.hotkeys.catch) == ("F9", HotkeySettings().catch))
    taken = SettingsManager(path=settings_from(v4(hotkeys={"catch": HotkeySettings().record,
                                                           "record": HotkeySettings().record})))
    check("... and to no key at all when that default is taken too",
          taken.hotkeys.record == HotkeySettings().record
          and taken.hotkeys.catch in ("", HotkeySettings().catch)
          and taken.hotkeys.catch != taken.hotkeys.record)
    check("one spelling per key: modifier order, case and spaces don't count",
          _key_id("Ctrl+Shift+R") == _key_id(" shift + ctrl + r ") == "ctrl+shift+r")
    check("the plus key itself", _key_id("Ctrl++") == "ctrl++" and _key_id("+") == "+",
          f"{_key_id('Ctrl++')} {_key_id('+')}")
    check("empty and None are no key", _key_id("") == "" and _key_id(None) == "")
    check("no clashes in the defaults", hotkey_conflicts(vars(HotkeySettings())) == {})
    check("F1 belongs to the tour", hotkey_conflicts({"stop": "f1"}) == {"stop": "the tour"})
    check("the earlier action keeps a shared key",
          hotkey_conflicts({"record": "F5", "catch": "f5", "pause": ""}) == {"catch": "record"})


def test_output_directory() -> None:
    print("output folder")
    m = SettingsManager(path=settings_from(v4()))
    chosen = SCRATCH / "takes ☃ with spaces" / "nested"
    m.library.output_directory = f"  {chosen}  "
    got = m.output_directory()
    check("a configured folder (unicode, spaces, padding) is created and used",
          got == chosen and got.is_dir(), str(got))
    m.library.output_directory = ""
    got = m.output_directory()
    expected = Path(os.environ["USERPROFILE"]) / "Music" / "Ascolta"
    check("no folder set: Music\\Ascolta in the profile", got == expected and got.is_dir(),
          str(got))
    blocker = SCRATCH / "a file"
    blocker.write_text("x", encoding="utf-8")
    m.library.output_directory = str(blocker / "sub")
    got = m.output_directory()
    check("an unusable folder falls back to the default", got == expected, str(got))


def test_naming() -> None:
    print("naming")
    check("illegal characters become underscores",
          naming.sanitize('a<b>c:d"e/f\\g|h?i*j\x01k') == "a_b_c_d_e_f_g_h_i_j_k",
          naming.sanitize('a<b>c:d"e/f\\g|h?i*j\x01k'))
    check("reserved device names get a prefix",
          [naming.sanitize(n) for n in ("con", "COM1.wav", "lpt9", "console")]
          == ["_con", "_COM1.wav", "_lpt9", "console"])
    check("empty, dots and spaces give the fallback",
          naming.sanitize("") == "recording" and naming.sanitize(" ... ", "x") == "x")
    check("whitespace collapses and runs of underscores shorten",
          naming.sanitize("a   b____c") == "a b__c" and naming.sanitize("a\tb") == "a_b",
          naming.sanitize("a   b____c"))
    check("names are capped at 120 characters", len(naming.sanitize("x" * 500)) == 120)
    check("an empty template is refused", naming.validate_template("  ") is not None)
    check("an unknown field names the available ones",
          "Available" in (naming.validate_template("{bogus}") or ""))
    check("malformed braces are refused",
          (naming.validate_template("{date") or "").startswith("Malformed"))
    check("a template of only dots is refused",
          naming.validate_template("...") == "Template produces an empty filename.")
    check("every documented field is accepted",
          naming.validate_template("_".join("{" + f + "}" for f in naming.TEMPLATE_FIELDS))
          is None)
    for template in ("{name.real}", "{name[k]}"):
        try:
            result, detail = naming.validate_template(template), ""
        except Exception as exc:  # noqa: BLE001
            result, detail = None, f"{type(exc).__name__}: {exc}"
        check(f"[O-03] validate_template({template!r}) returns a message, never raises",
              isinstance(result, str), detail)

    now = datetime(2026, 3, 4, 5, 6, 7)
    rendered = naming.render_template(
        "{year}-{month}-{day} {hour}{minute}{second} {name} {device} {rate} {format}",
        name="take/1", device="Line: In", sample_rate=88200, audio_format="FLAC", now=now)
    check("every field renders, sanitised",
          rendered == "2026-03-04 050607 take_1 Line_ In 88200 flac", rendered)
    check("a broken template falls back to the default",
          naming.render_template("{oops", name="n", now=now) == "2026-03-04_05-06-07_n")

    folder = SCRATCH / "unique ☃"
    first = naming.unique_path(folder, "take", "wav")
    check("unique_path adds the dot and creates the folder",
          first == folder / "take.wav" and folder.is_dir())
    first.write_bytes(b"")
    check("unique_path with only take.wav present gives take_2.wav",
          naming.unique_path(folder, "take", ".wav") == folder / "take_2.wav")
    (folder / "take_2.wav").write_bytes(b"")
    check("unique_path skips taken names", naming.unique_path(folder, "take", ".wav")
          == folder / "take_3.wav")


def test_paths() -> None:
    print("paths")
    saved_meipass = getattr(sys, "_MEIPASS", None)
    sys._MEIPASS = str(SCRATCH / "bundle")
    try:
        check("resource_path reads the one-file bundle when frozen",
              paths.resource_path("a", "b.ico") == SCRATCH / "bundle" / "a" / "b.ico")
    finally:
        if saved_meipass is None:
            del sys._MEIPASS
        else:
            sys._MEIPASS = saved_meipass
    check("resource_path from source is the package folder",
          paths.resource_path("x") == Path(paths.__file__).resolve().parent / "x")
    saved_frozen, saved_exe = getattr(sys, "frozen", None), sys.executable
    sys.frozen, sys.executable = True, str(SCRATCH / "portable" / "Ascolta.exe")
    try:
        check("frozen: the app folder is the exe's", paths.app_dir() == SCRATCH / "portable")
    finally:
        sys.executable = saved_exe
        if saved_frozen is None:
            del sys.frozen
        else:
            sys.frozen = saved_frozen

    blocker = SCRATCH / "not a folder"
    blocker.write_text("x", encoding="utf-8")
    writable = SCRATCH / "writable ☃"
    check("_writable: yes for a folder, no for one under a file",
          paths._writable(writable) and not paths._writable(blocker / "sub"))
    check("_writable leaves no probe behind", list(writable.iterdir()) == [])

    saved_dir, saved_app = paths._data_dir, paths.app_dir
    paths._data_dir = None
    paths.app_dir = lambda: blocker  # "Ascolta Data" under a file can't be made
    try:
        chosen = paths.data_dir()
        check("an unwritable portable folder falls through to LOCALAPPDATA",
              chosen == Path(os.environ["LOCALAPPDATA"]) / "Ascolta", str(chosen))
        check("data_dir is cached", paths.data_dir() is chosen)
    finally:
        paths._data_dir, paths.app_dir = saved_dir, saved_app
    check("settings, library and logs live in the data folder",
          paths.settings_file() == saved_dir / "settings.json"
          and paths.library_file() == saved_dir / "library.json"
          and paths.log_dir() == saved_dir / "logs" and paths.log_dir().is_dir())
    profile = os.environ.pop("USERPROFILE")
    try:
        check("no profile: recordings go beside the data",
              paths.default_recordings_dir() == saved_dir / "Recordings")
    finally:
        os.environ["USERPROFILE"] = profile


def test_logging() -> None:
    print("logging")
    check("loggers live under 'ascolta.'",
          logging_setup.get_logger("x.y").name == "ascolta.x.y")
    crash_log = paths.log_dir() / "native_crash.log"
    crash_log.write_text("x" * (300 * 1024), encoding="utf-8")
    root = logging_setup.setup(console=False)
    handlers = len(root.handlers)
    check("setup() twice adds nothing the second time",
          logging_setup.setup(console=False) is root and len(root.handlers) == handlers)
    check("a native crash log past 256 KB starts over",
          crash_log.stat().st_size < 1024, str(crash_log.stat().st_size))
    logging_setup.get_logger("w1").info("marker-w1-logging")
    for handler in root.handlers:
        handler.flush()
    text = (paths.log_dir() / "ascolta.log").read_text(encoding="utf-8")
    check("records reach ascolta.log in the data folder", "marker-w1-logging" in text)

    seen: list[tuple[str, str]] = []
    logging_setup.crash_handler = lambda title, detail: seen.append((title, detail))
    try:
        raise ValueError("boom")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    check("an unhandled exception reaches the crash dialog with its type and text",
          len(seen) == 1 and seen[0][0] == "ValueError: boom" and "Traceback" in seen[0][1])
    seen.clear()
    saved_stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
    try:
        sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    finally:
        sys.stderr.close()
        sys.stderr = saved_stderr
    check("Ctrl+C never opens the crash dialog", seen == [])

    def angry(title, detail):
        raise RuntimeError("the dialog itself failed")

    logging_setup.crash_handler = angry
    try:
        sys.excepthook(ValueError, ValueError("x"), None)
        ok = True
    except Exception:  # noqa: BLE001
        ok = False
    check("a failing crash dialog is swallowed", ok)
    logging_setup.crash_handler = None

    records: list[logging.LogRecord] = []

    class Grab(logging.Handler):
        def emit(self, record):
            records.append(record)

    grab = Grab()
    logging.getLogger("ascolta.crash").addHandler(grab)
    try:
        worker = threading.Thread(target=lambda: 1 / 0, name="w1-worker")
        worker.start()
        worker.join()
        quiet = threading.Thread(target=lambda: sys.exit(0), name="w1-exit")
        quiet.start()
        quiet.join()
    finally:
        logging.getLogger("ascolta.crash").removeHandler(grab)
    messages = [r.getMessage() for r in records]
    check("a thread's exception is logged as critical with the thread's name, "
          "SystemExit is not",
          len(records) == 1 and records[0].levelno == logging.CRITICAL
          and "w1-worker" in messages[0] and "ZeroDivisionError" in messages[0], str(messages))


def main() -> int:
    test_jsonstore()
    test_settings_basics()
    test_settings_migration()
    test_settings_coercion_and_clamps()
    test_settings_hostile_files()
    test_hotkeys()
    test_output_directory()
    test_naming()
    test_paths()
    test_logging()
    print()
    if known:
        print(f"KNOWN-FAIL ({len(known)}): " + "; ".join(known))
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
