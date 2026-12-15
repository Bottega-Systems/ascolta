"""The main window, driven the way a person drives it, with no sound card at all.

A fake capture backend stands in for the hardware (it lists two devices and refuses
to open either), and monitoring is stubbed, so nothing here can open a device or
touch the network. Settings goes through the real SETTINGS button and the real modal
loop, many rounds, every look, display and colour; then the window's objects are
counted. Everything is written under one temp folder.

Usage: python tools/test_w1_ui_window.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# The native platform, as test_looks.py uses: sizes depend on real font metrics, and
# offscreen Qt has no fonts (its "Sans Serif" makes every window ~600 px too wide).
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ["ASCOLTA_NO_TOUR"] = "1"
for forced in ("ASCOLTA_LOOK", "ASCOLTA_DISPLAY"):
    os.environ.pop(forced, None)

SCRATCH = Path(tempfile.mkdtemp(prefix="ascolta_w1_window_"))


def _remove_scratch() -> None:
    import logging
    import shutil

    import faulthandler

    faulthandler.disable()  # it holds native_crash.log open inside the scratch folder
    logging.shutdown()  # close any log file kept inside the scratch folder first
    shutil.rmtree(SCRATCH, ignore_errors=True)


import atexit  # noqa: E402

atexit.register(_remove_scratch)
os.environ["USERPROFILE"] = str(SCRATCH / "profile")

from ascolta import paths  # noqa: E402

paths._data_dir = SCRATCH / "data"

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication, QShortcut  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton  # noqa: E402

from ascolta.core import devices as devices_module  # noqa: E402
from ascolta.core.backends.base import BackendKind, CaptureBackend, DeviceInfo  # noqa: E402
from ascolta.core.engine import CaptureEngine, EngineEvent, EventType  # noqa: E402
from ascolta.core.writer import WriteResult  # noqa: E402

failures: list[str] = []
known: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


RATES = [44100, 48000, 88200, 96000, 192000]


class FakeBackend(CaptureBackend):
    """Two devices on paper. Opening one is a test failure, never a sound card."""

    kind = BackendKind.PORTAUDIO
    opened: list = []

    def available(self) -> bool:
        return True

    def enumerate(self) -> list[DeviceInfo]:
        return [
            DeviceInfo(BackendKind.PORTAUDIO, "1", "Test Mic ☃", "WASAPI", 2, 48000.0,
                       is_default=True),
            DeviceInfo(BackendKind.PORTAUDIO, "2", "Test Line", "MME", 1, 44100.0),
        ]

    def open(self, config):
        FakeBackend.opened.append(config)
        raise RuntimeError("tests never open a device")

    def supported_sample_rates(self, device, candidates):
        return list(RATES)


monitor_calls: list[tuple] = []


def fake_start_monitoring(self, device, rate, channels, **kwargs):
    monitor_calls.append((device.uid, rate, channels))
    return False


CaptureEngine.start_monitoring = fake_start_monitoring
RealRegistry = devices_module.DeviceRegistry

from ascolta.ui import main_window as mw  # noqa: E402
from ascolta.ui import theme  # noqa: E402
from ascolta.ui.settings_dialog import SettingsDialog  # noqa: E402
from ascolta.utils.library import RecordingEntry  # noqa: E402
from ascolta.utils.settings import SettingsManager  # noqa: E402

mw.DeviceRegistry = lambda: RealRegistry(backends=[FakeBackend()])

# No modal box may ever block a test. Each records what it was asked.
asked: list[tuple[str, str]] = []
answer = [QMessageBox.No]
QMessageBox.warning = staticmethod(lambda parent, title, text, *a, **k: asked.append((title, text)))
QMessageBox.question = staticmethod(
    lambda parent, title, text, *a, **k: (asked.append((title, text)), answer[0])[1])


class InstantMenu(QMenu):
    """A context menu that closes as soon as it opens, like a user pressing Esc."""

    def exec(self, *args, **kwargs):  # noqa: A003
        return None


def offscreen() -> bool:
    """The size checks depend on the machine's fonts and a real screen."""
    return QGuiApplication.platformName() == "offscreen"


def pump(app, n: int = 6) -> None:
    for _ in range(n):
        app.processEvents()
        # The real event loop runs deleteLater; processEvents alone does not.
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def objects(window) -> int:
    return len(window.findChildren(QObject))


def make_window(app, look: str = "notte"):
    settings = SettingsManager(path=SCRATCH / f"settings-{look}-{time.monotonic_ns()}.json")
    settings.audio.monitor_on_launch = False
    settings.ui.look = look
    settings.library.output_directory = str(SCRATCH / f"takes {look} ☃")
    theme.configure(look=look)
    window = mw.MainWindow(settings)
    window.library.path = SCRATCH / f"library-{look}-{time.monotonic_ns()}.json"
    window.library._entries = {}
    window.show()
    pump(app, 12)
    return window


def shut(window, app) -> None:
    window._closing = True
    window.analysis.stop()
    window.analysis.join(timeout=2.0)
    window.engine.close()
    window.close()
    window.deleteLater()
    pump(app, 4)


# ---------------------------------------------------------------- pure helpers


def test_helpers() -> None:
    print("small pure helpers")
    check("hz_label", [mw.hz_label(f) for f in (25, 160, 994, 995, 1250, 9949, 9950, 20000)]
          == ["25", "160", "994", "1k", "1.2k", "9.9k", "10k", "20k"],
          str([mw.hz_label(f) for f in (25, 160, 994, 995, 1250, 9949, 9950, 20000)]))
    notes = [SimpleNamespace(name=n) for n in ("C4", "A#3", "E1", "G#10", "B4", "D5", "F6")]
    table = mw.tabulate_notes(notes)
    check("tabulate_notes: fixed four-cell columns, six slots, long names cut",
          table == "C4  A#3 E1  G#1 B4  D5", repr(table))
    check("tabulate_notes of nothing is empty", mw.tabulate_notes([]) == "")
    check("pretty_key: sharps, flats after a letter or a digit, nothing else",
          [mw.pretty_key(k) for k in ("F#m", "Bbm7b5", "Ab", "Cdim", "b")]
          == ["F♯m", "B♭m7♭5", "A♭", "Cdim", "b"])
    entry = SimpleNamespace(filename="take.wav", duration_formatted="1:05", key="Bbm",
                            bpm=127.6, audio_format="flac")
    check("take_label: name, then length · key · BPM · format",
          mw.take_label(entry, "  (missing)")
          == "take.wav  (missing)\n1:05   ·   B♭m   ·   128 BPM   ·   FLAC")
    check("_format_clock",
          [mw._format_clock(s) for s in (0, 59.99, 3661.25, -5)]
          == ["00:00:00.0", "00:00:59.9", "01:01:01.2", "00:00:00.0"])


# ----------------------------------------------------------------- the window


def test_startup(window) -> None:
    print("start-up with no sound card")
    check("the fake devices are listed and the default one is picked",
          window.device_combo.count() == 2 and window.device_combo.currentIndex() == 0)
    rates = [window.rate_combo.itemData(i) for i in range(window.rate_combo.count())]
    check("rates 44.1-192 kHz offered, 48 kHz selected",
          rates == RATES and window.rate_combo.currentData() == 48000, str(rates))
    check("nothing tried to open a device", not FakeBackend.opened and not monitor_calls,
          str(monitor_calls))
    check("the status says monitoring is off",
          "Monitoring is off" in window.status_bar.text(), window.status_bar.text())
    check("five shortcuts: four hotkeys and F1",
          len(window._shortcuts) == 5 and len(window.findChildren(QShortcut)) == 5)


def test_view_and_range(window, app) -> None:
    print("analyser view and range")
    window._set_view("scope")
    pump(app)
    check("SCOPE: the tube shows, range presets hide, the transform runs",
          window.analyser_stack.currentWidget() is window.scope_page
          and window.range_bar.isHidden() and window.analysis.scope_enabled
          and window.settings.ui.analyser_view == "scope")
    window._set_view("waterfall")
    pump(app)
    check("an unknown view name is BARS",
          window.analyser_stack.currentWidget() is window.spectrum
          and not window.analysis.scope_enabled and window.settings.ui.analyser_view == "bars")
    window._set_spectrum_range(250.0, 5000.0)
    lit = [name for name, button in window.range_buttons.items() if button.isChecked()]
    check("a preset range lights only its button and is saved",
          lit == ["MID"] and window.settings.analysis.spectrum_low == 250.0, str(lit))
    window._set_spectrum_range(300.0, 3000.0)
    check("a custom range lights none",
          not any(b.isChecked() for b in window.range_buttons.values()))
    check("the status line says it's the display range only",
          "display range only" in window.status_bar.text())
    window._set_spectrum_range(25.0, 20000.0)


def test_status(window) -> None:
    print("status line")
    window._flash("hello there", warning=True)
    check("a flash shows for six seconds",
          window.status_bar.text() == "hello there"
          and 5.0 < window._status_until - time.monotonic() <= 6.0)
    window._status_until = time.monotonic() - 1
    window._on_slow_tick()
    check("after it expires the idle status returns",
          window.status_bar.text() != "hello there" and window._status_until == 0.0)


def test_take_tags(window) -> None:
    print("tags for a finished take")
    key = SimpleNamespace(valid=True, name="Dm")
    tempo = SimpleNamespace(locked=True, bpm=99.0)
    snap = SimpleNamespace(key=key, tempo=tempo)
    window._take_keys = {"Am": 5, "C": 2}
    check("the key that held longest wins", window._take_key(snap) == "Am")
    window._take_keys = {"Am": 2}
    check("too few votes: the key on screen", window._take_key(snap) == "Dm")
    window._take_bpms = [120.0, 240.0, 121.0, 60.0, 122.0]
    check("tempo is the median of the take", window._take_bpm(snap) == 121.0)
    window._take_bpms = [120.0]
    check("too few readings: the tempo on screen", window._take_bpm(snap) == 99.0)
    note = lambda name, midi, octave, cents, strength: SimpleNamespace(  # noqa: E731
        name=name, midi=midi, octave=octave, cents=cents, strength=strength)
    snap = SimpleNamespace(silent=False, notes=[note("E2", 40, 2, -3.0, 9.0),
                                                note("A4", 69, 4, 4.4, 2.0),
                                                note("C4", 60, 4, -12.0, 5.0)])
    check("the peak note skips a loud low note for a reliable one",
          window._peak_note(snap, 0) == "C4 -12")
    check("only low notes: the low note is quoted", window._peak_note(snap, 2) == "E2 -3")
    check("no notes in that octave: nothing", window._peak_note(snap, 7) == "")
    snap.silent = True
    check("silence: nothing", window._peak_note(snap, 0) == "")


def test_hours_left(window) -> None:
    print("time left on disk")
    window.format_combo.setCurrentIndex(0)   # WAV
    window.channels_combo.setCurrentIndex(1)  # stereo
    window.depth_combo.setCurrentIndex(window.depth_combo.findData(24))
    window.rate_combo.setCurrentIndex(window.rate_combo.findData(48000))
    hours = window._hours_left(48000 * 6 * 3600)
    check("one hour of 48 kHz 24-bit stereo WAV is one hour", abs(hours - 1.0) < 1e-9,
          str(hours))
    window.rate_combo.setCurrentIndex(window.rate_combo.findData(192000))
    check("at 192 kHz the same space is a quarter of that",
          abs(window._hours_left(48000 * 6 * 3600) - 0.25) < 1e-9)
    check("unknown free space: no estimate", window._hours_left(None) is None)
    line = window._health_line(2, 5, 0, "10.0 GB", 48000 * 6 * 3600)
    check("the health line names the trouble and the time",
          line.startswith("● 5 frames dropped, 2 glitches") and "0 h 15 m" in line, line)
    window.channels_combo.setCurrentIndex(0)
    window._save_format_settings()
    mono = window.settings.audio.channels
    window.channels_combo.setCurrentIndex(1)
    window._save_format_settings()
    check("format settings: the channel choice is saved as 1 for mono and 2 for stereo",
          (mono, window.settings.audio.channels) == (1, 2),
          f"{mono}, {window.settings.audio.channels}")
    window.rate_combo.setCurrentIndex(window.rate_combo.findData(48000))


def test_library_panel(window, app) -> None:
    print("the takes list")
    folder = SCRATCH / "list ☃"
    folder.mkdir(parents=True, exist_ok=True)
    real = folder / "here.wav"
    real.write_bytes(b"RIFF")
    lib = window.library
    lib._entries = {}
    window._populate_library()
    check("empty: one placeholder row that can't be selected",
          window.library_list.count() == 1
          and "No recordings yet" in window.library_list.item(0).text())
    lib.add(RecordingEntry(id="here", filename="here.wav", filepath=str(real),
                           created_at="2026-01-02T00:00:00", duration=65, key="F#m"))
    lib.add(RecordingEntry(id="gone", filename="gone.wav", filepath=str(folder / "gone.wav"),
                           created_at="2026-01-01T00:00:00"))
    window._populate_library()
    texts = [window.library_list.item(i).text() for i in range(window.library_list.count())]
    check("two rows, the missing take marked", len(texts) == 2 and "(missing)" in texts[1]
          and "(missing)" not in texts[0] and "F♯m" in texts[0], str(texts))
    check("the stats line counts them",
          window.library_stats.text().startswith("2 recordings"), window.library_stats.text())
    window.library_search.setText("zzz")
    check("a search with no match says so",
          "Nothing matches" in window.library_list.item(0).text())
    window.library_search.setText("")

    started: list[str] = []
    saved_startfile = getattr(os, "startfile", None)
    os.startfile = lambda path, *a: started.append(path)
    try:
        window._play_entry("gone")
        check("playing a missing take warns and opens nothing",
              not started and "no longer exists" in window.status_bar.text())
        window._play_entry("here")
        check("playing a take hands its path to Windows", started == [str(real)])
    finally:
        if saved_startfile is not None:
            os.startfile = saved_startfile

    window._toggle_favourite("here")
    check("favourite toggles and is saved", lib.get("here").favorite is True)
    answer[0] = QMessageBox.No
    window._remove_entry("here", True)
    check("delete answered No keeps the take and the file",
          lib.get("here") is not None and real.exists() and asked
          and "Permanently delete" in asked[-1][1])
    answer[0] = QMessageBox.Yes
    window._remove_entry("here", True)
    check("delete answered Yes removes both", lib.get("here") is None and not real.exists())
    window._remove_entry("gone", False)
    check("remove from the list", lib.count == 0)

    # The context menu, opened and dismissed again and again.
    for index in range(3):
        lib.add(RecordingEntry(id=f"m{index}", filename=f"m{index}.wav",
                               filepath=str(folder / f"m{index}.wav"),
                               created_at=f"2026-01-0{index + 1}T00:00:00"))
    window._populate_library()
    pump(app)
    saved_menu = mw.QMenu
    mw.QMenu = InstantMenu
    try:
        rect = window.library_list.visualItemRect(window.library_list.item(0))
        before_menus = len(window.findChildren(QMenu))
        before = objects(window)
        for _ in range(25):
            window._library_menu(rect.center())
            pump(app, 2)
        left = len(window.findChildren(QMenu)) - before_menus
        grown = objects(window) - before
    finally:
        mw.QMenu = saved_menu
    check("[O-12] 25 right-clicks on a take leave no menu behind", left == 0,
          f"{left} menus and {grown} objects still parented to the window")
    window._library_menu(QPoint(-50, -50))
    check("a right-click on empty space opens nothing",
          len(window.findChildren(QMenu)) - before_menus == left)


def test_events(window) -> None:
    print("engine events reach the window")
    events = [EngineEvent(EventType.WARNING, "a warning"),
              EngineEvent(EventType.ERROR, "it broke"),
              EngineEvent(EventType.DEVICE_LOST, "Test Mic")]
    saved = window.engine.poll_events
    window.engine.poll_events = lambda: events
    asked.clear()
    window._set_recording_ui(True)
    try:
        window._drain_events()
    finally:
        window.engine.poll_events = saved
    check("an error opens a warning box and unlocks the controls",
          asked == [("Ascolta", "it broke")] and window.device_combo.isEnabled()
          and not window.stop_button.isEnabled())
    check("device lost says how to recover",
          "plug it back in" in window.status_bar.text(), window.status_bar.text())

    folder = SCRATCH / "finished"
    folder.mkdir(exist_ok=True)
    one = folder / "song.wav"
    one.write_bytes(b"x" * 1000)
    window._take_keys, window._take_bpms = {"G": 4}, [100.0, 101.0, 102.0]
    before = window.library.count
    window._on_recording_finished(WriteResult(path=one, frames=96000, bytes_written=1000,
                                              dropped_frames=0))
    added = [e for e in window.library.all() if e.filename == "song.wav"]
    check("a finished take is indexed with its length, key and tempo",
          window.library.count == before + 1 and added and added[0].duration == 2.0
          and added[0].key == "G" and added[0].bpm == 101.0
          and window.settings.settings.recent_files[:1] == [str(one)],
          str(added[0] if added else None))
    check("and the status line names it", "Saved song.wav" in window.status_bar.text())
    parts = [(folder / "long.wav", 48000), (folder / "long_part2.wav", 24000)]
    window._on_recording_finished(WriteResult(path=parts[0][0], frames=72000,
                                              bytes_written=1, dropped_frames=0, parts=parts))
    check("a take in parts indexes every part",
          {"long.wav", "long_part2.wav"} <= {e.filename for e in window.library.all()}
          and "2 parts" in window.status_bar.text())
    before = window.library.count
    window._on_recording_finished(WriteResult(path=one, frames=0, bytes_written=0,
                                              dropped_frames=0, error="disk full"))
    check("an empty take with an error indexes nothing and says why",
          window.library.count == before and window.status_bar.text() == "disk full")


def test_path_preview(window, app) -> None:
    print("the next file's name")
    out = SCRATCH / "preview out ☃"
    window.settings.library.output_directory = str(out)
    window.settings.library.organize_by_date = True
    window.name_edit.setText("night radio")
    window._update_path_preview()
    check("the preview shows the next name",
          "night radio" in window.path_preview.text() and window.path_preview.text()
          .endswith(".wav"), window.path_preview.text())
    check("[O-14] looking at the next name creates no folder on disk",
          not out.exists() or list(out.iterdir()) == [],
          f"{[p.name for p in out.iterdir()] if out.exists() else []} made by the preview")
    window.settings.library.filename_template = "{oops"
    window._update_path_preview()
    check("a broken template still previews the default name",
          "night radio" in window.path_preview.text())
    window.settings.library.filename_template = "{date}_{time}_{name}"

    import logging

    complaints: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record):
            complaints.append(record.getMessage())

    grab = Grab()
    logger = logging.getLogger("ascolta.settings")
    logger.addHandler(grab)
    blocker = SCRATCH / "a file, not a folder"
    blocker.write_text("x", encoding="utf-8")
    window.settings.library.output_directory = str(blocker / "takes")
    try:
        for _ in range(14):  # two seconds of the 140 ms tick
            window._on_slow_tick()
    finally:
        logger.removeHandler(grab)
        window.settings.library.output_directory = str(out)
    unusable = [c for c in complaints if "unusable" in c]
    check("[O-19] an unusable output folder is reported once, not on every tick",
          len(unusable) == 1, f"{len(unusable)} errors in two seconds")


def test_shortcuts(window) -> None:
    print("hotkeys")
    window.settings.hotkeys.pause = ""
    window._bind_shortcuts()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    keys = sorted(s.key().toString() for s in window._shortcuts)
    check("an unbound action gets no shortcut, and old ones are deleted",
          keys == ["F1", "F11", "F8", "F9"] and len(window.findChildren(QShortcut)) == 4, str(keys))
    window.settings.hotkeys.pause = "F10"
    window._bind_shortcuts()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_tour(window, app) -> None:
    print("the tour")
    from ascolta.ui.tour import Tour, _stops

    window.settings.hotkeys.catch = ""
    window.settings.hotkeys.record = ""
    texts = " ".join(text for _title, text, _targets in _stops(window))
    window.settings.hotkeys.catch, window.settings.hotkeys.record = "F8", "F9"
    check("[O-15] with Catch and Record unbound the tour quotes no empty key",
          "Key: ." not in texts and ".  records" not in texts and " records," not in texts
          and "F10 pauses, F11 stops." in texts, texts[-160:])
    bound = " ".join(text for _title, text, _targets in _stops(window))
    check("... and with them bound it names them",
          "Key: F8." in bound and "F9 records, F10 pauses, F11 stops." in bound)
    for round_ in range(3):
        window._start_tour()
        pump(app, 3)
        tour = window.tour
        for _ in range(30):
            tour.next()
        pump(app, 3)
    check("three tours run to the end leave no overlay behind",
          window.tour is None and not window.findChildren(Tour))
    window._start_tour()
    first = window.tour
    window._start_tour()
    check("a second F1 while touring starts nothing new", window.tour is first)
    first.finish()
    pump(app, 3)


def test_settings_rounds(window, app) -> int:
    """Settings through the real button and modal loop, every choice, many times."""
    print("Settings, opened from its button again and again")
    from ascolta.ui.widgets import lcd

    displays = ["auto", "vfd", *lcd.STYLES]
    colours = list(theme.READOUTS)
    plan = []
    for index in range(max(len(displays), len(colours)) * 3):
        plan.append(dict(look=theme.LOOKS[index % 3], display=displays[index % len(displays)],
                         colours=colours[index % len(colours)], segments=(14, 16)[index % 2],
                         board=index % 3 == 1, more=index % 4 != 3, cancel=index % 5 == 4))
    home = dict(look="notte", display="auto", colours="aqua_amber", segments=14, board=False,
                more=False, cancel=False)
    seen_display: set[str] = set()
    errors: list[str] = []
    real_exec = SettingsDialog.exec

    def drive(dialog):
        step = drive.queue.pop(0)

        def act():
            try:
                dialog.more_displays.setChecked(step["more"])
                dialog.look_cards[step["look"]].setChecked(True)
                card = dialog.display_cards[step["display"]]
                if not card.isHidden():
                    card.setChecked(True)
                dialog.colour_cards[step["colours"]].setChecked(True)
                dialog.segment_cards[step["segments"]].setChecked(True)
                dialog.board_cards[int(step["board"])].setChecked(True)
                pump(app, 1)
                for card in dialog.findChildren(QObject):
                    if hasattr(card, "grab") and card.__class__.__name__ in ("ChoiceCard",
                                                                             "LookCard"):
                        card.grab()  # paint every preview, as a person would see them
                name = "Cancel" if step["cancel"] else "Save"
                button = next(b for b in dialog.findChildren(QPushButton) if b.text() == name)
                button.click()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")
                dialog.reject()

        QTimer.singleShot(0, act)
        return real_exec(dialog)

    def run(steps) -> None:
        drive.queue = list(steps)
        for step in steps:
            window.brand.settings_button.click()
            pump(app, 3)
            if not step["cancel"]:
                seen_display.add(window.settings.ui.display)
            alive = len(window.findChildren(SettingsDialog))
            if alive:  # name the round that leaked, before the heap is damaged
                errors.append(f"{alive} closed Settings dialog(s) still alive after {step}")
                break

    SettingsDialog.exec = drive
    try:
        run([home])
        pump(app, 6)
        baseline = objects(window)
        top_level = len(QApplication.topLevelWidgets())
        before_dialogs = len(window.findChildren(SettingsDialog))
        run(plan)
        run([home])
        pump(app, 6)
    finally:
        SettingsDialog.exec = real_exec
    check(f"{len(plan) + 2} rounds through the real modal loop, no errors",
          not errors, "; ".join(errors[:3]))
    check("every display was chosen at least once",
          set(displays) <= seen_display, str(set(displays) - seen_display))
    check("no closed Settings dialog stays alive",
          len(window.findChildren(SettingsDialog)) == before_dialogs == 0)
    grown = objects(window) - baseline
    check("back in the same look, the window holds the same number of objects",
          grown == 0, f"{grown:+d} objects")
    check("no top-level window was left behind",
          len(QApplication.topLevelWidgets()) == top_level,
          f"{len(QApplication.topLevelWidgets())} vs {top_level}")
    check("still five shortcuts", len(window.findChildren(QShortcut)) == 5)
    check("the look saved is the look shown",
          window.settings.ui.look == "notte" and window.palette_.style == "notte")
    before = (window.settings.ui.look, window.settings.audio.catch_seconds)
    drive_cancel = dict(home, look="officina", cancel=True)
    SettingsDialog.exec = drive
    try:
        run([drive_cancel])
    finally:
        SettingsDialog.exec = real_exec
    check("Cancel changes nothing", (window.settings.ui.look,
                                     window.settings.audio.catch_seconds) == before
          and window.palette_.style == "notte")
    return grown


def test_officina_fits(app) -> None:
    print("Officina on a laptop screen")
    window = make_window(app, "officina")
    widths, heights = {}, {}
    for view in ("bars", "scope"):
        window._set_view(view)
        window.resize(800, 600)
        pump(app, 10)
        window._fit_arrangement()
        widths[view] = window.minimumSize().width()
        heights[view] = window.minimumSize().height()
    frame = window.frameGeometry().width() - window.width()
    title = window.frameGeometry().height() - window.height()
    if offscreen():
        print("  SKIP  Officina's minimum size on a laptop screen: needs a real platform "
              "(fonts and a screen); run with QT_QPA_PLATFORM=windows")
    else:
        check("Officina's minimum, frame included, fits a 1280 px wide screen (bars and scope)",
              max(widths.values()) + frame <= 1280, f"{widths} + {frame} px frame")
        check("and its height, title bar included, fits a 1366x768 laptop above the taskbar",
              max(heights.values()) + title <= 768 - 40, f"{heights} + {title} px title")
    shut(window, app)


def test_geometry_and_close(app) -> None:
    print("window position, and closing")
    settings_path = SCRATCH / "geometry.json"
    settings = SettingsManager(path=settings_path)
    settings.audio.monitor_on_launch = False
    settings.library.output_directory = str(SCRATCH / "geo takes")
    settings.ui.window_x, settings.ui.window_y = 100000, 100000
    settings.ui.window_width, settings.ui.window_height = 6000, 4000
    theme.configure(look="notte")
    window = mw.MainWindow(settings)
    window.library.path = SCRATCH / "geo-library.json"
    window.library._entries = {}
    window.show()
    pump(app, 10)
    room = QApplication.primaryScreen().availableGeometry()
    if offscreen():
        print("  SKIP  a saved size bigger than the screen opens no bigger than it: the window's "
              "own minimum width can win on a small screen with other fonts; needs a real platform")
    else:
        check("a saved size bigger than the screen opens no bigger than it",
              window.width() <= room.width() and window.height() <= room.height(),
              f"{window.width()}x{window.height()} on {room.width()}x{room.height()}")
    check("an off-screen position is not restored: the window is on some screen",
          any(window.frameGeometry().intersects(screen.availableGeometry())
              for screen in QGuiApplication.screens()),
          str(window.frameGeometry()))
    window.resize(1200, 760)
    window.move(room.x() + 30, room.y() + 40)
    pump(app, 4)
    window.close()
    pump(app, 4)
    saved = SettingsManager(path=settings_path)
    check("closing saves the window's size and position",
          (saved.ui.window_width, saved.ui.window_height, saved.ui.window_x, saved.ui.window_y)
          == (window.width(), window.height(), window.x(), window.y())
          and saved.ui.maximised is False,
          f"{saved.ui.window_width}x{saved.ui.window_height} at "
          f"{saved.ui.window_x},{saved.ui.window_y}")
    check("closing stops the analysis thread", not window.analysis.is_alive())
    window.deleteLater()
    pump(app, 3)

    # The same, closed while maximised: what comes back is a maximised window that
    # remembers the size and place it had before.
    second_path = SCRATCH / "geometry2.json"
    again = SettingsManager(path=second_path)
    again.audio.monitor_on_launch = False
    again.library.output_directory = str(SCRATCH / "geo takes")
    again.ui.window_width, again.ui.window_height = 1200, 760
    again.ui.window_x, again.ui.window_y = room.x() + 30, room.y() + 40
    maxed = mw.MainWindow(again)
    maxed.library.path = SCRATCH / "geo-library2.json"
    maxed.library._entries = {}
    maxed.show()
    pump(app, 6)
    before = (maxed.width(), maxed.height(), maxed.x(), maxed.y())  # the minimum may win
    maxed.showMaximized()
    pump(app, 8)
    if not maxed.isMaximized():
        print("  SKIP  a window closed maximised is remembered as maximised: this platform "
              "does not maximise a window")
        maxed.close()
    else:
        maxed.close()
        pump(app, 4)
        back = SettingsManager(path=second_path)
        check("[O-20] a window closed maximised is remembered as maximised",
              back.ui.maximised is True, f"maximised={back.ui.maximised}")
        check("[OX-08] ... with the size and place it had before, not the screen-sized frame",
              (back.ui.window_width, back.ui.window_height) == before[:2]
              and abs(back.ui.window_x - before[2]) <= 12 and abs(back.ui.window_y - before[3]) <= 40,
              f"{back.ui.window_width}x{back.ui.window_height} at "
              f"{back.ui.window_x},{back.ui.window_y}, before {before}")
        reopened = mw.MainWindow(back)
        reopened.library.path = SCRATCH / "geo-library2.json"
        reopened.library._entries = {}
        reopened.show()
        pump(app, 8)
        check("[O-20] ... and the next launch opens maximised", reopened.isMaximized())
        reopened.close()
        reopened.deleteLater()
    maxed.deleteLater()
    pump(app, 3)


def test_scope_fine_building(window, app) -> None:
    print("the scope while FINE's kernel builds")
    from dataclasses import replace

    import numpy as np

    from ascolta.dsp.analyzer import AnalysisSnapshot
    from ascolta.dsp.scope import BINS_PER_OCTAVE, ScopeFrame

    window._set_view("scope")
    page = window.scope_page
    magnitudes = (1.0 + np.sin(np.arange(7 * BINS_PER_OCTAVE) / 9.0)).astype(np.float32)
    frame = ScopeFrame(magnitudes=magnitudes, window_seconds=0.34, resolution_cents=25.0,
                       sample_rate=48000)
    snapshot = AnalysisSnapshot(timestamp=time.monotonic(), active=True, silent=False,
                                scope=frame)
    window._scope_identity = None
    window._update_scope(snapshot, 0.1)
    shown = float(page.scope._ring.max())
    check("a scope frame draws a trace and no building hint",
          shown > 0.0 and page.peak_label.text() != "building…", f"{shown:.2f}")

    window._on_scope_fine(True)
    check("switching FINE on does not blank the trace on screen",
          float(page.scope._ring.max()) == shown)
    waiting = replace(snapshot, scope_building=True)  # what the analyser hands over
    window._update_scope(waiting, 0.1)
    check("... the old frame stays and the status says 'building…'",
          page.peak_label.text() == "building…" and float(page.scope._ring.max()) == shown,
          page.peak_label.text())
    window._update_scope(waiting, 0.1)
    check("... and it keeps saying so on every frame until the kernel is ready",
          page.peak_label.text() == "building…")
    ready = replace(snapshot, scope=replace(frame, fine=True, window_seconds=0.68),
                    scope_building=False)
    window._update_scope(ready, 0.1)
    check("the new frame replaces the hint with its own status",
          page.peak_label.text() != "building…" and page.window_label.text() == "0.68 s",
          f"{page.peak_label.text()!r} {page.window_label.text()!r}")
    window._on_scope_fine(False)
    window._set_view("bars")


def main() -> int:
    app = QApplication(sys.argv[:1])
    started = time.monotonic()
    test_helpers()
    window = make_window(app, "notte")
    try:
        test_startup(window)
        test_view_and_range(window, app)
        test_scope_fine_building(window, app)
        test_status(window)
        test_take_tags(window)
        test_hours_left(window)
        test_library_panel(window, app)
        test_events(window)
        test_path_preview(window, app)
        test_shortcuts(window)
        test_tour(window, app)
        test_settings_rounds(window, app)
    finally:
        shut(window, app)
    test_officina_fits(app)
    test_geometry_and_close(app)
    check("the whole file ran in under a minute", time.monotonic() - started < 60,
          f"{time.monotonic() - started:.1f} s")
    print()
    if known:
        print(f"KNOWN-FAIL ({len(known)}): " + "; ".join(known))
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
