"""Looks, live rebuild, the tour, the encoder and the v4 settings migration.

Runs on the native platform with a real window (no audio needed: monitoring is off,
and the device list may be empty). Usage: python tools/test_looks.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("ASCOLTA_NO_TOUR", "1")
os.environ.pop("ASCOLTA_LOOK", None)  # the setting must drive the look here

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def pump(app, n: int = 10) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    for _ in range(n):
        app.processEvents()
        # processEvents alone never runs deleteLater outside exec(); the real app
        # does, which is exactly when a stale reference starts to crash.
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def main() -> int:
    app = QApplication(sys.argv[:1])
    from ascolta.ui import theme
    from ascolta.ui.widgets import vfd
    from ascolta.ui.widgets.encoder import Encoder
    from ascolta.utils.settings import SCHEMA_VERSION, SettingsManager

    scratch = Path(tempfile.mkdtemp(prefix="ascolta_test_"))

    print("settings migration")
    old = scratch / "v3.json"
    old.write_text(json.dumps({"version": 3, "settings": {
        "ui": {"accent": "amber", "show_grain": False, "frame_rate": 50},
        "hotkeys": {"record": "F5"},
        "audio": {"block_size": 512},
    }}), encoding="utf-8")
    migrated = SettingsManager(path=old)
    check("v3 file loads", migrated.ui.frame_rate == 50 and migrated.audio.block_size == 512)
    check("new fields take defaults", migrated.ui.look == "notte" and migrated.ui.segments == 14
          and migrated.audio.catch_seconds == 30 and migrated.hotkeys.catch == "F8")
    check("old hotkeys kept", migrated.hotkeys.record == "F5")
    check("schema is v4", SCHEMA_VERSION == 4)
    bad = scratch / "bad.json"
    bad.write_text(json.dumps({"version": 4, "settings": {
        "ui": {"look": "rack", "segments": 15, "readouts": "neon", "glow_strength": 9},
        "audio": {"catch_seconds": 999}}}), encoding="utf-8")
    cleaned = SettingsManager(path=bad)
    check("'rack' means officina", cleaned.ui.look == "officina")
    check("bad values clamp", cleaned.ui.segments == 14 and cleaned.ui.readouts == "aqua_amber"
          and cleaned.ui.glow_strength == 2.0 and cleaned.audio.catch_seconds == 120)

    print("settings files that don't have the expected shape")
    shapes = {
        "version_text": {"version": "x", "settings": {"audio": {"sample_rate": 44100}}},
        "version_null": {"version": None, "settings": {}},
        "settings_list": {"version": 4, "settings": []},
        "blocks_wrong_in_old_file": {"version": 1, "settings": {"audio": [1], "ui": "dark"}},
        "top_level_list": [1, 2, 3],
    }
    for name, payload in shapes.items():
        path = scratch / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        detail = ""
        try:
            loaded = SettingsManager(path=path)
            ok = loaded.audio.block_size == 1024 and loaded.ui.look == "notte"
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        check(f"{name} loads with defaults", ok, detail)
    numeric = scratch / "numeric_text.json"
    numeric.write_text(json.dumps({"version": "3", "settings": {"ui": {"accent": "amber",
                                                                       "frame_rate": 50}}}))
    check("a numeric-text version still migrates", SettingsManager(path=numeric).ui.frame_rate == 50)

    print("a broken settings file doesn't take the good backup with it")
    guarded = scratch / "guarded.json"
    backup = guarded.with_suffix(".json.bak")
    backup.write_text(json.dumps({"version": 4, "settings": {"audio": {"sample_rate": 96000}}}))
    guarded.write_text(json.dumps({"version": [1, 2, 3], "settings": "not-a-dict"}))
    loaded = SettingsManager(path=guarded)
    check("the last good settings come back", loaded.audio.sample_rate == 96000,
          str(loaded.audio.sample_rate))
    loaded.save()
    check("the backup still holds them",
          json.loads(backup.read_text())["settings"]["audio"]["sample_rate"] == 96000)
    check("the broken file is set aside to look at", guarded.with_suffix(".json.bad").exists())

    print("hotkeys that collide")

    def hotkeys_from(**keys):
        path = scratch / ("keys_" + "_".join(f"{name}{key}" for name, key in keys.items()) + ".json")
        path.write_text(json.dumps({"version": 4, "settings": {"hotkeys": keys}}), encoding="utf-8")
        return SettingsManager(path=path).hotkeys

    keys = hotkeys_from(record="F9", pause="F9")
    check("a duplicate on load goes back to its default", keys.record == "F9" and keys.pause == "F10",
          f"{keys.record}/{keys.pause}")
    keys = hotkeys_from(catch="F1")
    check("F1 stays the tour's", keys.catch == "F8", keys.catch)
    keys = hotkeys_from(record="F10", pause="F9")
    check("swapped keys are kept", keys.record == "F10" and keys.pause == "F9")
    keys = hotkeys_from(record="Ctrl+Shift+R", pause="Shift+Ctrl+R")
    check("the same key spelt with the modifiers swapped is a duplicate",
          keys.record == "Ctrl+Shift+R" and keys.pause == "F10", f"{keys.record}/{keys.pause}")
    keys = hotkeys_from(record="F10", pause="F10", stop="F10", catch="F10")
    check("a key with no free default goes unbound rather than dead",
          (keys.record, keys.pause, keys.stop, keys.catch) == ("F10", "", "F11", "F8"),
          f"{keys.record}/{keys.pause}/{keys.stop}/{keys.catch}")

    print("encoder")
    enc = Encoder("Test", 5, 120, 30, step=5, fine_step=1, default=30)
    enc.show()
    pump(app)
    seen: list[float] = []
    enc.valueChanged.connect(seen.append)
    enc.setFocus()
    QTest.keyClick(enc, Qt.Key_Up)
    check("arrow up = one detent", enc.value() == 35, str(enc.value()))
    QTest.keyClick(enc, Qt.Key_Down, Qt.ShiftModifier)
    check("shift = fine step", enc.value() == 34, str(enc.value()))
    QTest.keyClick(enc, Qt.Key_End)
    check("end = maximum", enc.value() == 120)
    QTest.keyClick(enc, Qt.Key_Up)
    check("clamps at the top", enc.value() == 120)
    QTest.mouseDClick(enc, Qt.LeftButton)
    check("double-click resets", enc.value() == 30, str(enc.value()))
    check("signals fire", len(seen) >= 4, str(seen))
    tuning = Encoder("A4", 410, 470, 440, step=1, fine_step=0.1)
    for _ in range(3):
        tuning._nudge(1, fine=True)
    check("fine steps don't drift", tuning.value() == 440.3, repr(tuning.value()))
    enc.close()

    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    wheel = Encoder("Wheel", 0, 100, 50, step=1, fine_step=0.5, default=50)
    wheel.show()
    pump(app)

    def spin(delta: int, times: int = 1, modifiers=Qt.NoModifier) -> float:
        """A precision wheel or a touchpad splits one notch (120) into many small
        events; the knob must move once per notch, however it arrives."""
        before = wheel.value()
        for _ in range(times):
            event = QWheelEvent(QPointF(10, 10), QPointF(wheel.mapToGlobal(QPoint(10, 10))),
                                QPoint(0, 0), QPoint(0, delta), Qt.NoButton, modifiers,
                                Qt.ScrollUpdate, False)
            app.sendEvent(wheel, event)
        return wheel.value() - before

    check("one notch = one detent", spin(120) == 1, str(wheel.value()))
    check("a notch split in eight = one detent", spin(15, 8) == 1, str(wheel.value()))
    check("a notch in 120 crumbs = one detent", spin(1, 120) == 1, str(wheel.value()))
    check("two notches at once = two detents", spin(240) == 2, str(wheel.value()))
    check("seven eighths of a notch = nothing yet", spin(15, 7) == 0, str(wheel.value()))
    check("the eighth completes it", spin(15) == 1, str(wheel.value()))
    # 100 then -250: with the partial notch dropped on the reversal that is two
    # detents back; carried over it would be only one.
    check("a reversal starts fresh", spin(100) == 0 and spin(-250) == -2, str(wheel.value()))
    check("shift wheels the fine step", spin(120, modifiers=Qt.ShiftModifier) == 0.5,
          str(wheel.value()))
    wheel.close()

    print("glyphs")
    check("16-seg splits A", vfd.glyph("E", 16)[:2] == ("A1", "A2") or "A1" in vfd.glyph("E", 16))
    check("14-seg has no split bars", not any(s in ("A1", "A2", "D1", "D2") for s in vfd.glyph("8", 14)))
    check("every 14 glyph has a 16 form", set(vfd.GLYPHS) <= set(vfd.GLYPHS16))
    check("minor stays lowercase", vfd.normalise("F#m7") == "F#m7" and vfd.normalise("dim") == "DIm")

    print("window, looks and live rebuild")
    settings = SettingsManager(path=scratch / "settings.json")
    settings.audio.monitor_on_launch = False
    settings.ui.look = "notte"
    theme.configure(look="notte")
    from ascolta.ui.main_window import MainWindow

    window = MainWindow(settings)
    window.show()
    pump(app, 30)
    check("starts in Notte", window.palette_.style == "notte")
    check("title is Ascolta", window.windowTitle() == "Ascolta")
    window.name_edit.setText("night radio")
    # At the window's floor, where a short screen lives: a rebuild must not push
    # the window up past the size the user had (the grown size would be saved).
    window.resize(window.minimumSize())
    pump(app, 10)
    for look in ("giorno", "officina", "notte"):
        for segments in (14, 16):
            settings.ui.look = look
            settings.ui.segments = segments
            settings.ui.readouts = "classic" if look == "officina" else "aqua_amber"
            before = window.size()
            try:
                window._rebuild_ui()
                pump(app, 10)
                # Run the timers' work straight away: the Owner's crash (a stale
                # footer label written by the slow tick) hid from a test that
                # never let a tick happen after a rebuild.
                window._on_fast_tick()
                window._on_slow_tick()
                window._update_health(window.analysis.latest())
                window._load_format_settings()
                ok = window.palette_.style == look and vfd.options.segments == segments
            except Exception as exc:  # noqa: BLE001
                ok = False
                print("   ", type(exc).__name__, exc)
            check(f"rebuild -> {look} / {segments} seg", ok)
            check(f"  the window keeps its size ({before.width()}x{before.height()})",
                  window.size() == before.expandedTo(window.minimumSize()),
                  f"{window.size().width()}x{window.size().height()}, minimum "
                  f"{window.minimumSize().width()}x{window.minimumSize().height()}")
    check("the take's name survives every rebuild", window.name_edit.text() == "night radio",
          repr(window.name_edit.text()))
    check("and so does the next file's name", "night radio" in window._next_path().name,
          window._next_path().name)
    settings.ui.look = "officina"
    window._rebuild_ui()
    pump(app)
    check("officina has Catch", window.catch_button.isVisible())
    check("officina has Time left", "Time left" in window._health_values)
    check("classic readouts on the key", window.key_display._colours is theme.ACCENTS["amber"]
          or settings.ui.readouts != "classic")
    window.resize(window.minimumSize())
    pump(app, 10)
    before = window.size()
    window._rebuild_ui()   # the same look: a segments or colour change does this too
    pump(app, 10)
    check("a same-look rebuild keeps the window's size", window.size() == before,
          f"{before.width()}x{before.height()} -> {window.size().width()}x{window.size().height()}")
    # Maximised, the window's size is the screen's business: coming back to the
    # size the rebuild started from must not pop it out of that state.
    window.showMaximized()
    pump(app, 10)
    for look in ("notte", "officina"):
        settings.ui.look = look
        window._rebuild_ui()
        pump(app, 10)
        check(f"a maximised window stays maximised through a rebuild to {look}",
              window.isMaximized(), f"{window.size().width()}x{window.size().height()}")
    window.showNormal()
    pump(app, 10)

    print("catch length follows settings")
    settings.audio.catch_seconds = 45
    window.catch_seconds = 45.0
    window._refresh_labels()
    check("catch caption", window.catch_button._caption == "CATCH 45s")
    check("hotkey hint", settings.hotkeys.catch in window.hotkey_hint.text())

    print("tour, every stop, every look")
    for look in ("notte", "giorno", "officina"):
        settings.ui.look = look
        window._rebuild_ui()
        pump(app, 5)
        window._start_tour()
        pump(app, 5)
        tour = window.tour
        stops = len(tour._stops)
        # The truth is what the key readout draws, not the setting the tour reads.
        readouts = next(text for title, text, _ in tour._stops if title == "Key, tempo, chord")
        vfd = window.key_display.display_style() is None
        check(f"{look}: its own display ({'VFD' if vfd else 'LCD'})", vfd == (look != "giorno"))
        check(f"{look}: Tubo names the readouts as they are ({'VFD' if vfd else 'LCD'})",
              ("in my cousins the VFD tubes" in readouts) == vfd and ("LCD" in readouts) != vfd,
              readouts)
        spots = 0
        for index in range(stops):
            tour._show_stop(index, animate=False)
            pump(app, 2)
            spots += 0 if tour._spot_to.isNull() else 1
            inside = window.rect().contains(tour.bubble.geometry())
            if not inside:
                check(f"{look} stop {index} bubble on screen", False, str(tour.bubble.geometry()))
        check(f"{look}: {stops} stops, spotlights on {spots}", spots == stops - 1, f"{spots}/{stops}")
        QTest.keyClick(tour, Qt.Key_Escape)
        pump(app, 5)
        check(f"{look}: Esc ends the tour", window.tour is None)
    check("tour marked as offered", settings.ui.tour_offered)

    print("settings dialog saves")
    from ascolta.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(window, settings, window.palette_)
    dialog.look_cards["giorno"].setChecked(True)
    dialog.segment_group.button(16).setChecked(True)
    dialog.catch.setValue(60)
    dialog.key_edits["catch"].setKeySequence("F7")
    dialog._save()
    check("look saved", settings.ui.look == "giorno")
    check("segments saved", settings.ui.segments == 16)
    check("catch saved", settings.audio.catch_seconds == 60)
    check("hotkey saved", settings.hotkeys.catch == "F7")
    from PySide6.QtWidgets import QMessageBox

    QMessageBox.warning = staticmethod(lambda *args, **kwargs: None)  # no modal in a test
    dialog2 = SettingsDialog(window, settings, window.palette_)
    dialog2.key_edits["catch"].setKeySequence("F9")  # same as record
    dialog2._save()
    check("duplicate keys refused", settings.hotkeys.catch == "F7")
    dialog2.close()
    dialog3 = SettingsDialog(window, settings, window.palette_)
    dialog3.key_edits["catch"].setKeySequence("F1")
    dialog3._save()
    check("F1, the tour's key, is refused", settings.hotkeys.catch == "F7", settings.hotkeys.catch)
    dialog3.close()
    dialog4 = SettingsDialog(window, settings, window.palette_)
    dialog4.key_edits["record"].clear()               # a cleared field means no key...
    dialog4.key_edits["pause"].setKeySequence("F9")   # ...so F9 is free for Pause
    dialog4._save()
    check("a cleared field unbinds that action, freeing its key",
          settings.hotkeys.record == "" and settings.hotkeys.pause == "F9",
          f"{settings.hotkeys.record!r}/{settings.hotkeys.pause}")
    dialog4.close()
    window._bind_shortcuts()
    keys = [shortcut.key().toString() for shortcut in window._shortcuts]
    check("no shortcut is bound to an empty key", "" not in keys and len(keys) == 4, str(keys))
    check("the hint leaves the unbound action out", "record" not in window._hotkey_hint()
          and "F9 pause" in window._hotkey_hint(), window._hotkey_hint())
    from ascolta.ui import splash as splash_module
    import random
    picks = [splash_module.pick_tip(settings.hotkeys, 30, random.Random(seed))
             for seed in range(300)]
    check("no tip quotes an unbound key", not any(" records," in t and t.startswith(" ")
                                                   or "  " in t for t in picks),
          next((t for t in picks if "  " in t), ""))
    settings.hotkeys.catch = ""
    picks = [splash_module.pick_tip(settings.hotkeys, 30, random.Random(seed))
             for seed in range(300)]
    check("with Catch unbound, no tip says Press nothing",
          not any("Press ." in t or t.startswith(" is Catch") or "literally: ." in t.lower()
                  for t in picks))
    settings.hotkeys.catch = "F7"
    bound = [key for key in (settings.hotkeys.record, settings.hotkeys.pause,
                             settings.hotkeys.stop, settings.hotkeys.catch, "F1") if key]
    check("every bound key is unique", len(set(bound)) == len(bound), str(bound))

    # The Owner's crash (2026-09-27): heap corruption on clicking Settings after a few
    # look changes. Every closed dialog stayed a hidden child of the window, and each
    # rebuild restyled them all until Qt's style engine corrupted the heap. This opens
    # Settings through the real modal loop, the way a click does, changing the look and
    # display each time; a crash here kills the process, and a leak fails the count.
    print("settings opened again and again through its real modal loop")
    from PySide6.QtCore import QTimer

    real_exec = SettingsDialog.exec
    looks = list(theme.LOOKS)
    rounds = 40

    def user_in_the_loop(dialog, turn=[0]):
        def act():
            look = looks[turn[0] % len(looks)]
            if look in dialog.look_cards:
                dialog.look_cards[look].setChecked(True)
            shown = [key for key, card in dialog.display_cards.items() if not card.isHidden()]
            dialog.display_cards[shown[turn[0] % len(shown)]].setChecked(True)
            turn[0] += 1
            dialog._save()
        QTimer.singleShot(20, act)
        return real_exec(dialog)

    pump(app, 5)
    before = len(window.findChildren(SettingsDialog))
    SettingsDialog.exec = user_in_the_loop
    try:
        for _ in range(rounds):
            window._open_settings()
            pump(app, 4)
    finally:
        SettingsDialog.exec = real_exec
    left = len(window.findChildren(SettingsDialog)) - before
    check(f"{rounds} rounds, no crash, and no closed dialog left behind", left == 0,
          f"{left} dialogs still alive")

    window._closing = True
    window.analysis.stop()
    window.engine.close()
    window.close()
    print()
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
