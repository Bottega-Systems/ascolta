"""The contracts at the edge of ascolta/utils/settings.py: _finite, _as_bool, _coerce and
the load-time clamping in _validate.

Data from a file is not trusted, so these helpers have no `requires`: every bad input must
become a defined answer. The load test writes settings files full of garbage for the
clamped fields (seeded, so a failure replays) and checks every field is inside its range.
Everything is written under one temp folder. No sound card, no Qt.
Usage: python tools/test_contract_settings.py
"""

from __future__ import annotations

import atexit
import json
import logging
import math
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCRATCH = Path(tempfile.mkdtemp(prefix="ascolta_contract_settings_")).resolve()
atexit.register(lambda: (logging.shutdown(), shutil.rmtree(SCRATCH, ignore_errors=True)))

import numpy as np  # noqa: E402

from ascolta import paths  # noqa: E402

paths._data_dir = SCRATCH / "data"  # before anything asks for it

from ascolta.utils.settings import (  # noqa: E402
    SCHEMA_VERSION,
    AudioSettings,
    Settings,
    UISettings,
    hotkey_conflicts,
    SettingsManager,
    _as_bool,
    _coerce,
    _finite,
)

logging.disable(logging.CRITICAL)  # the code logs every refusal; the test reads results

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


HUGE = 10 ** 400
# value, _finite expected, _as_bool expected (True, False or "raise")
TABLE = [
    (True, False, True), (False, False, False),
    (0, True, False), (1, True, True), (2, True, True), (-1, True, True),
    (0.0, True, False), (0.5, True, True), (-0.0, True, False),
    ("true", False, True), ("TRUE", False, True), (" Yes ", False, True),
    ("on", False, True), ("1", True, True),
    ("false", False, False), ("False", False, False), ("no", False, False),
    ("off", False, False), ("0", True, False), (" 0 ", True, False),
    ("2", True, "raise"), ("maybe", False, "raise"), ("", False, "raise"),
    ("5", True, "raise"), ("1e3", True, "raise"),
    (None, False, "raise"), ([], False, "raise"), ([1], False, "raise"),
    ({}, False, "raise"), ((1,), False, "raise"), (b"1", False, "raise"),
    (math.nan, False, "raise"), (math.inf, False, "raise"), (-math.inf, False, "raise"),
    ("nan", False, "raise"), ("inf", False, "raise"), ("-Infinity", False, "raise"),
    (HUGE, False, "raise"), (-HUGE, False, "raise"), (10 ** 30, True, True),
    (1e308, True, True), (np.float64(3.0), True, True),
]


def test_edge_helpers() -> None:
    print("_finite and _as_bool")
    bad_f = [repr(v) for v, f, _ in TABLE if _finite(v) is not f]
    check("_finite is True for finite numbers and numeric text, False for the rest",
          not bad_f, f"wrong on {bad_f}")

    def as_bool(v):
        try:
            return _as_bool(v)
        except ValueError:
            return "raise"
        except Exception as exc:  # anything else breaks the 'only ValueError' promise
            return f"other:{type(exc).__name__}"

    bad_b = [repr(v) for v, _, want in TABLE if as_bool(v) != want]
    check("_as_bool maps the plain words and finite numbers, and raises ValueError "
          "for everything else", not bad_b, f"wrong on {bad_b}")
    check('the text "false" never becomes True',
          as_bool("false") is False and as_bool("FALSE") is False)

    rng = np.random.default_rng(3)
    odd = [rng.standard_normal(3).tolist(), {"a": rng.random()}, object(), 3 + 4j,
           bytearray(b"x"), range(3), math.nan, "\x00", "٣"]
    check("random junk gives a bool or ValueError, never another exception",
          all(as_bool(v) in (True, False, "raise") for v in odd))


def test_coerce() -> None:
    print("_coerce")
    audio = AudioSettings()
    before = (audio.sample_rate, audio.preamp_db, audio.exclusive_mode, audio.device_uid)
    _coerce(audio, {"sample_rate": "nope", "preamp_db": math.nan, "exclusive_mode": "maybe",
                    "not_a_field": 5})
    check("values a field cannot take, and unknown keys, change nothing",
          (audio.sample_rate, audio.preamp_db, audio.exclusive_mode, audio.device_uid) == before
          and not hasattr(audio, "not_a_field"))
    _coerce(audio, {"sample_rate": 44100.9, "preamp_db": "3.5", "exclusive_mode": "yes",
                    "device_uid": 7})
    check("good values are taken in the field's own type",
          audio.sample_rate == 44100 and type(audio.sample_rate) is int
          and audio.preamp_db == 3.5 and audio.exclusive_mode is True
          and audio.device_uid == "7")
    for junk in (None, [], "text", 5, math.nan):
        _coerce(audio, junk)  # not a dict: ignored, nothing raised
    _coerce(audio, {"sample_rate": True})
    check("a bool is not a number for an int field", audio.sample_rate == 44100)


def test_coerce_list_and_position() -> None:
    print("_coerce: list fields and the window position")
    st = Settings()
    _coerce(st, {"recent_files": "abc"})
    check("a text for a list field becomes the list of its characters",
          st.recent_files == ["a", "b", "c"])
    _coerce(st, {"recent_files": ["x.wav", "y.wav"]})
    check("a list for a list field is taken", st.recent_files == ["x.wav", "y.wav"])
    _coerce(st, {"recent_files": 5})
    check("a number for a list field leaves it alone", st.recent_files == ["x.wav", "y.wav"])

    for value, want in [(50, 50), (-100000, -100000), (100000, 100000), (12.7, 12),
                        (100001, None), (-100001, None), ("5", None), (True, None),
                        (math.nan, None), (math.inf, None), (None, None), ([1], None)]:
        ui = UISettings()
        _coerce(ui, {"window_x": value, "window_y": value})
        check(f"window position {value!r} is {'taken as ' + str(want) if want is not None else 'refused'}",
              ui.window_x == want and ui.window_y == want, f"got {ui.window_x}")


def test_hotkey_clash() -> None:
    print("_validate: no two hotkeys clash")
    pool = ["F8", "F9", "F10", "F11", "F1", "", "Ctrl+R", "F8"]
    rng = np.random.default_rng(5)
    bad = []
    for case in range(200):
        keys = {a: pool[int(rng.integers(0, len(pool)))] for a in ("record", "pause", "stop", "catch")}
        path = SCRATCH / "cfg" / f"hk{case}.json"
        path.write_text(json.dumps({"version": SCHEMA_VERSION, "settings": {"hotkeys": keys}}),
                        encoding="utf-8")
        h = SettingsManager(path=path).hotkeys
        now = {a: getattr(h, a) for a in keys}
        if hotkey_conflicts(now):
            bad.append(f"{keys} -> {now}")
            break
    check("hotkeys loaded from a file never clash", not bad, bad[0] if bad else "")
    path = SCRATCH / "cfg" / "hk_fixed.json"
    path.write_text(json.dumps({"version": SCHEMA_VERSION, "settings": {"hotkeys": {
        "record": "F10", "pause": "F10"}}}), encoding="utf-8")
    h = SettingsManager(path=path).hotkeys
    check("a clash goes back to the action's default key, or to none if taken",
          h.record != h.pause and not hotkey_conflicts(
              {a: getattr(h, a) for a in ("record", "pause", "stop", "catch")}))


def garbage(rng: np.random.Generator):
    pool = [
        lambda: int(rng.integers(-10 ** 6, 10 ** 6)), lambda: float(rng.normal(0, 1e4)),
        lambda: float(rng.uniform(-1, 1) * 1e308), lambda: int(rng.integers(-3, 3)),
        lambda: HUGE, lambda: -HUGE, lambda: 10 ** 30, lambda: math.nan, lambda: math.inf,
        lambda: -math.inf, lambda: str(int(rng.integers(-500, 500))), lambda: "abc",
        lambda: "", lambda: None, lambda: True, lambda: False, lambda: [], lambda: {},
        lambda: [1, 2], lambda: "NaN", lambda: "1e400",
    ]
    return pool[int(rng.integers(0, len(pool)))]()


FIELDS = {
    "audio": ["channels", "sample_rate", "block_size", "bit_depth", "catch_seconds",
              "preamp_db", "guard_reset"],
    "analysis": ["fft_size", "bands", "tempo_min", "tempo_max", "tuning_reference",
                 "spectrum_low", "spectrum_high", "spectrum_floor_db",
                 "spectrum_ceiling_db", "chord_sensitivity", "peak_hold_seconds"],
    "ui": ["frame_rate", "window_width", "window_height", "look", "readouts", "display",
           "analyser_view", "scope_octave", "scope_last_octave"],
}


def in_range(m: SettingsManager) -> list[str]:
    a, n, u = m.audio, m.analysis, m.ui
    rules = {
        "channels": a.channels in (1, 2),
        "sample_rate": 8000 <= a.sample_rate <= 384000,
        "block_size": 128 <= a.block_size <= 8192,
        "bit_depth": a.bit_depth in (16, 24, 32),
        "catch_seconds": 5 <= a.catch_seconds <= 120,
        "preamp_db": -24.0 <= a.preamp_db <= 12.0 and (a.preamp_db * 2) == round(a.preamp_db * 2),
        "guard_reset": a.guard_reset in ("take", "keep"),
        "fft_size": 1024 <= n.fft_size <= 16384,
        "bands": 12 <= n.bands <= 96,
        "tempo_min": 40 <= n.tempo_min <= 160,
        "tempo_max": n.tempo_min + 20 <= n.tempo_max <= 260,
        "tuning_reference": 410.0 <= n.tuning_reference <= 470.0,
        "spectrum": 10.0 <= n.spectrum_low <= 8000.0 and n.spectrum_high <= 24000.0
                    and n.spectrum_low * 4.0 <= n.spectrum_high * (1 + 1e-12),
        "spectrum_db": -120.0 <= n.spectrum_floor_db <= -30.0
                       and n.spectrum_floor_db + 10.0 <= n.spectrum_ceiling_db <= 12.0,
        "chord_sensitivity": 0.0 <= n.chord_sensitivity <= 1.0,
        "peak_hold_seconds": 0.0 <= n.peak_hold_seconds <= 5.0,
        "frame_rate": 20 <= u.frame_rate <= 120,
        "window": 1100 <= u.window_width <= 6000 and 720 <= u.window_height <= 4000,
        "look": u.look in ("notte", "giorno", "officina"),
        "readouts": u.readouts in ("aqua_amber", "aqua", "amber", "classic"),
        "display": u.display in ("auto", "vfd", "calculator", "meter", "amber_matrix",
                                 "green_matrix", "blue_matrix"),
        "analyser_view": u.analyser_view in ("bars", "scope"),
        "scope_octave": 0 <= u.scope_octave <= 8 and 1 <= u.scope_last_octave <= 8,
    }
    values = [a.preamp_db, a.sample_rate, n.tempo_max, n.spectrum_high, n.spectrum_ceiling_db]
    finite = all(math.isfinite(v) for v in values)
    return [k for k, ok in rules.items() if not ok] + ([] if finite else ["finite"])


def test_load_clamps() -> None:
    print("load() and _validate")
    rng = np.random.default_rng(4)
    broken: list[str] = []
    for case in range(400):
        payload = {block: {name: garbage(rng) for name in names if rng.random() < 0.8}
                   for block, names in FIELDS.items()}
        path = SCRATCH / "cfg" / f"s{case}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": SCHEMA_VERSION, "settings": payload}),
                        encoding="utf-8")
        manager = SettingsManager(path=path)
        bad = in_range(manager)
        if bad:
            broken.append(f"case {case}: {bad} from {payload}")
            break
    check("garbage in any clamped field loads as an in-range value",
          not broken, broken[0] if broken else "")

    for bound, field, raw, want in [
        ("lower", "preamp_db", -1000, -24.0), ("upper", "preamp_db", 1000, 12.0),
        ("snap", "preamp_db", 3.3, 3.5), ("nan", "preamp_db", "NaN", 0.0),
    ]:
        path = SCRATCH / "cfg" / f"one_{bound}.json"
        path.write_text(json.dumps({"version": SCHEMA_VERSION,
                                    "settings": {"audio": {field: raw}}}), encoding="utf-8")
        got = SettingsManager(path=path).audio.preamp_db
        check(f"preamp_db {raw!r} loads as {want}", got == want, f"got {got}")


if __name__ == "__main__":
    test_edge_helpers()
    test_coerce()
    test_coerce_list_and_position()
    test_load_clamps()
    test_hotkey_clash()
    print()
    for f in failures:
        print("  FAIL  ", f)
    print(f"{'FAIL' if failures else 'PASS'}: settings contracts ({len(failures)} failed)")
    sys.exit(1 if failures else 0)
