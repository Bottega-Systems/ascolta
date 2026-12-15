"""ALL as its own toggle: stepper range, ALL/last-octave interplay, persistence,
and survival across a live look rebuild.

Runs on the native platform with a real window (no audio needed). Usage:
python tools/test_octaves.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("ASCOLTA_NO_TOUR", "1")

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
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


#: Exceptions raised inside Qt slots never reach the caller: Qt hands them to
#: sys.excepthook, which the real app turns into an "Ascolta stopped" dialog. Collect
#: them here so a test fails on one instead of scrolling past it.
unhandled: list[str] = []


def _collect(exc_type, exc_value, exc_tb) -> None:
    import traceback

    unhandled.append("".join(traceback.format_exception_only(exc_type, exc_value)).strip())
    sys.__excepthook__(exc_type, exc_value, exc_tb)


sys.excepthook = _collect


def main() -> int:
    app = QApplication(sys.argv[:1])
    from ascolta.ui.widgets.scope import ScopePage
    from ascolta.utils.settings import SettingsManager

    print("stepper and toggle, standalone")
    page = ScopePage()
    seen: list[int] = []
    page.octaveChanged.connect(seen.append)

    check("starts as ALL", page.octave() == 0 and page.all_button.isChecked())
    check("default last octave is C4", page.lastOctave() == 4)
    check("stepper shows the last octave while ALL is on", page.octave_label.text() == "C4")
    check("tooltip says folded", "folded" in page.octave_label.toolTip())
    check("scope label is ALL", page.scope._octave_label == "ALL")
    check("stepper buttons stay live while ALL is on (they still turn it off)",
          page.down_button.isEnabled() and page.up_button.isEnabled())

    page.up_button.click()
    check("pressing up turns ALL off", not page.all_button.isChecked())
    check("...and moves one octave from the one shown (4 -> 5)", page.octave() == 5)
    check("octaveChanged carries the new octave", seen[-1] == 5)
    check("scope label follows (C5)", page.scope._octave_label == "C5")
    check("stepper label follows (C5)", page.octave_label.text() == "C5")
    check("tooltip follows (C5 to B5)", page.octave_label.toolTip() == "C5 to B5 only.")

    page.all_button.click()
    check("turning ALL back on", page.octave() == 0 and page.all_button.isChecked())
    check("octaveChanged carries 0 for ALL", seen[-1] == 0)
    check("returns to the last octave picked (5), dimmed", page.lastOctave() == 5
          and page.octave_label.text() == "C5")

    page.all_button.click()
    check("turning ALL off returns to the last octave picked", page.octave() == 5)
    check("octaveChanged carries 5 again", seen[-1] == 5)

    print("clamping 1..8, ALL off")
    # Direct stepOctave calls exercise the clamp itself, independent of the
    # buttons' own enabled/disabled gating (a disabled QPushButton.click() is a no-op).
    for _ in range(6):
        page.stepOctave(-1)
    check("down clamps at 1", page.octave() == 1)
    check("down disables at the bottom", not page.down_button.isEnabled())
    check("up stays enabled at the bottom", page.up_button.isEnabled())
    before = len(seen)
    page.stepOctave(-1)
    check("pressing an edge again is a no-op (no new octaveChanged)", len(seen) == before)

    for _ in range(9):
        page.stepOctave(1)
    check("up clamps at 8", page.octave() == 8)
    check("up disables at the top", not page.up_button.isEnabled())
    check("down stays enabled at the top", page.down_button.isEnabled())

    print("edges while ALL is on")
    page.setOctave(1)
    page.all_button.click()  # ALL on, last octave = 1
    check("ALL on, showing the bottom octave", page.octave() == 0 and page.lastOctave() == 1)
    before = len(seen)
    page.down_button.click()
    check("pressing down at the shown bottom still turns ALL off", page.octave() == 1)
    check("...and reports it (an edge press still has an effect)", seen[-1] == 1 and len(seen) == before + 1)

    page.setOctave(8)
    page.all_button.click()  # ALL on, last octave = 8
    page.up_button.click()
    check("pressing up at the shown top still turns ALL off, clamped", page.octave() == 8)

    print("setOctave/setLastOctave, the compat surface main_window uses")
    page2 = ScopePage()
    page2.setLastOctave(7)
    page2.setOctave(0)
    check("setOctave(0) turns ALL on and keeps the given last octave", page2.octave() == 0
          and page2.octave_label.text() == "C7")
    page2.setOctave(3)
    check("setOctave(n) turns ALL off and updates last octave", page2.octave() == 3
          and page2.lastOctave() == 3 and not page2.all_button.isChecked())
    page2.setLastOctave(0)  # out of range on purpose
    check("setLastOctave clamps to 1..8", page2.lastOctave() == 1)

    print("persistence through a settings save and reload")
    scratch = Path(tempfile.mkdtemp(prefix="ascolta_octave_test_"))
    settings_path = scratch / "settings.json"
    manager = SettingsManager(path=settings_path)
    manager.ui.scope_octave = 0
    manager.ui.scope_last_octave = 6
    check("field exists with the documented default before use", manager.ui.scope_last_octave == 6)
    manager.save()
    reloaded = SettingsManager(path=settings_path)
    check("scope_octave persists", reloaded.ui.scope_octave == 0)
    check("scope_last_octave persists", reloaded.ui.scope_last_octave == 6)

    print("a file with no scope_last_octave at all (older save) loads fine")
    import json

    old = scratch / "no_last_octave.json"
    old.write_text(json.dumps({"version": 4, "settings": {
        "ui": {"scope_octave": 5},
    }}), encoding="utf-8")
    fallback = SettingsManager(path=old)
    check("scope_octave from the file", fallback.ui.scope_octave == 5)
    check("scope_last_octave takes its default (4)", fallback.ui.scope_last_octave == 4)

    print("survival across window._rebuild_ui(), every look")
    settings = SettingsManager(path=scratch / "window_settings.json")
    settings.audio.monitor_on_launch = False
    settings.ui.look = "notte"
    settings.ui.scope_octave = 6
    settings.ui.scope_last_octave = 6
    from ascolta.ui import theme

    theme.configure(look="notte")
    from ascolta.ui.main_window import MainWindow

    window = MainWindow(settings)
    window.show()
    pump(app, 30)
    check("starts on the saved octave", window.scope_page.octave() == 6)
    check("stepper shows it", window.scope_page.octave_label.text() == "C6")

    # Turn ALL on, then rebuild: the toggle and the dimmed last octave must both
    # survive into every look, since _rebuild_ui tears down and rebuilds the page.
    window.scope_page.all_button.click()
    check("ALL is on before rebuilding", window.scope_page.octave() == 0)
    check("settings kept the last octave", settings.ui.scope_last_octave == 6)
    check("settings recorded ALL", settings.ui.scope_octave == 0)

    for look in ("giorno", "officina", "notte"):
        settings.ui.look = look
        try:
            window._rebuild_ui()
            pump(app, 10)
            ok = (
                window.palette_.style == look
                and window.scope_page.octave() == 0
                and window.scope_page.lastOctave() == 6
                and window.scope_page.all_button.isChecked()
                and window.scope_page.octave_label.text() == "C6"
                and window.scope_page.scope._octave_label == "ALL"
            )
        except Exception as exc:  # noqa: BLE001
            ok = False
            print("   ", type(exc).__name__, exc)
        check(f"ALL + last octave survive rebuild -> {look}", ok)

    # Now pick a concrete octave post-rebuild and rebuild again: that must survive too.
    window.scope_page.down_button.click()  # turns ALL off, moves from 6 -> 5
    check("stepper picked 5 and turned ALL off", window.scope_page.octave() == 5
          and not window.scope_page.all_button.isChecked())
    check("settings followed", settings.ui.scope_octave == 5 and settings.ui.scope_last_octave == 5)
    settings.ui.look = "giorno"
    window._rebuild_ui()
    pump(app, 10)
    check("a concrete octave survives rebuild too", window.scope_page.octave() == 5
          and not window.scope_page.all_button.isChecked()
          and window.scope_page.scope._octave_label == "C5")

    print("scope layout: nothing clipped, nothing overlapping, nothing reflowing")
    window.resize(1380, 902)
    for look in ("notte", "giorno", "officina"):
        settings.ui.look = look
        window._rebuild_ui()
        window._set_view("scope")
        pump(app, 20)
        page = window.scope_page
        tube = page.scope

        def box(widget):
            return widget.geometry().translated(widget.parentWidget().mapTo(window, widget.pos()) - widget.pos())

        stage = box(window.analyser_stage)
        check(f"{look}: the tube fits inside the analyser (no clipping)",
              stage.contains(box(tube)), f"{box(tube)} vs {stage}")
        check(f"{look}: the tube is square", abs(tube.width() - min(tube.width(), tube.height())) <= 1,
              f"{tube.width()}x{tube.height()}")
        column = box(page.all_button.parentWidget())
        readouts = [box(w) for w in (window.key_window, window.chord_window, window.notes_window)]
        check(f"{look}: the scope's column doesn't run under the readouts",
              all(not column.intersects(r) for r in readouts), f"{column} vs {readouts}")
        before = (page.all_button.geometry(), page.peak_label.geometry())
        page.stepOctave(1)
        page.setStatus(19.0, 0.68, "C#5 +12")
        pump(app, 5)
        page.all_button.click()
        pump(app, 5)
        check(f"{look}: changing octave moves nothing in the column",
              (page.all_button.geometry(), page.peak_label.geometry()) == before)
    window._set_view("bars")
    pump(app, 10)
    check("bars: the readouts go back under the spectrum",
          box(window.key_window).top() > box(window.spectrum).bottom())

    window._closing = True
    window.analysis.stop()
    window.engine.close()
    window.close()

    print("starting with SCOPE as the saved view")
    for look in ("notte", "officina"):
        fresh_settings = SettingsManager(path=scratch / f"scope_start_{look}.json")
        fresh_settings.audio.monitor_on_launch = False
        fresh_settings.ui.look = look
        fresh_settings.ui.analyser_view = "scope"
        theme.configure(look=look)
        before = len(unhandled)
        started = MainWindow(fresh_settings)
        started.resize(1380, 902)
        started.show()
        pump(app, 30)
        check(f"{look}: opens in SCOPE without an error dialog", len(unhandled) == before,
              "; ".join(unhandled[before:]))
        check(f"{look}: and the tube is laid out", started.scope_page.scope.width() > 200,
              str(started.scope_page.scope.width()))
        started._closing = True
        started.analysis.stop()
        started.engine.close()
        started.close()

    check("no unhandled exceptions anywhere in this run", not unhandled, "; ".join(unhandled))
    print()
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
