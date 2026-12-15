"""End-to-end GUI flow: record, pause, stop, library, settings dialog.

Drives the real window on the native platform. Usage: python tools/test_gui_flow.py
"""

from __future__ import annotations

import os

os.environ.setdefault("ASCOLTA_NO_TOUR", "1")

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ascolta import logging_setup, paths
from ascolta.ui.theme import load_fonts, ui_font
from ascolta.utils.settings import SettingsManager

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    if not ok:
        failures.append(label)
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{('  ' + detail) if detail else ''}")


def pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    logging_setup.setup(console=False)
    app = QApplication(sys.argv[:1])
    load_fonts()
    app.setFont(ui_font(12))

    from ascolta.ui.main_window import MainWindow

    settings = SettingsManager()
    original_directory = settings.library.output_directory
    original_organise = settings.library.organize_by_date
    settings.library.output_directory = str(
        Path(__file__).resolve().parent.parent / "_smoke" / "gui"
    )
    settings.library.organize_by_date = False

    window = MainWindow(settings)
    window.show()
    pump(app, 2.0)

    print("\n[startup]")
    check("window is up", window.isVisible())
    check(
        "a capture source is selected",
        window.device_combo.count() > 0 and window._current_device() is not None,
        window.device_combo.currentText(),
    )
    check("monitoring is running", window.engine.is_streaming,
          window.engine.state.value)
    check("analysis thread alive", window.analysis.is_alive())

    before = window.library.count

    print("\n[record]")
    window._start_record()
    pump(app, 1.5)
    check("engine is recording", window.engine.is_recording,
          f"{window.engine.recorded_duration:.2f}s")
    path = window.engine.output_path
    check("timer is counting", window.timer_display.text() != "00:00:00.0",
          window.timer_display.text())
    check("controls locked while recording", not window.device_combo.isEnabled())

    window._toggle_pause()
    pump(app, 0.6)
    check("pause holds the clock", window.engine.is_paused)
    paused_at = window.engine.recorded_duration
    pump(app, 0.5)
    check("no frames written while paused",
          abs(window.engine.recorded_duration - paused_at) < 0.05,
          f"{window.engine.recorded_duration:.2f}s")

    window._toggle_pause()
    pump(app, 1.0)
    check("resume continues", window.engine.recorded_duration > paused_at + 0.5)

    window._stop_record()
    pump(app, 0.8)

    print("\n[after stop]")
    check("engine stopped", not window.engine.is_recording)
    check("controls unlocked", window.device_combo.isEnabled())
    check("file exists", path is not None and path.exists(),
          str(path.name) if path else "no path")
    if path and path.exists():
        import soundfile as sf

        info = sf.info(str(path))
        check("file is readable and non-empty", info.frames > 0,
              f"{info.duration:.2f}s {info.samplerate} Hz {info.subtype}")
    check("library gained an entry", window.library.count == before + 1,
          f"{before} -> {window.library.count}")
    check("still monitoring after stop", window.engine.is_streaming)

    print("\n[settings dialog]")
    from ascolta.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(window, settings, window.palette_)
    dialog.show()
    pump(app, 0.4)
    check("dialog opens", dialog.isVisible())
    dialog.template.setText("{date}_{nope}")
    pump(app, 0.2)
    check("bad template is rejected", "Unknown field" in dialog.template_error.text())
    dialog.template.setText("{date}_{time}_{name}")
    pump(app, 0.2)
    check("good template previews", "Example:" in dialog.template_error.text(),
          dialog.template_error.text())
    dialog.reject()
    pump(app, 0.3)

    print("\n[meter geometry]")
    # The LED ladders divide a panel into dozens of cells. If the cell pitch is
    # fractional the rasteriser rounds each edge on its own, and wherever two
    # neighbours round the same way their one-pixel gap disappears and the pair
    # renders as a single fused LED. It depends on the exact panel width, so it
    # looks like a random rendering artefact rather than a layout bug -- worth
    # pinning down, because nothing else in the suite would notice it coming back.
    from ascolta.ui.widgets.meters import _cells

    worst_gap = 0
    worst_width = 0
    off_grid = 0
    for ratio in (1.0, 1.25, 1.5, 2.0):
        for span in range(120, 1400, 13):
            for count, gap in ((44, 1.0), (31, 2.0), (26, 1.0), (2, 3.0)):
                cells = _cells(6.0, float(span), count, gap, ratio)
                if len(cells) != count:
                    worst_gap = 99
                    break
                gaps = {
                    round((cells[i + 1][0] - cells[i][0] - cells[i][1]) * ratio)
                    for i in range(count - 1)
                }
                widths = {round(w * ratio) for _x, w in cells}
                worst_gap = max(worst_gap, len(gaps))
                worst_width = max(worst_width, max(widths) - min(widths))
                off_grid += sum(
                    1
                    for x, w in cells
                    if abs(x * ratio - round(x * ratio)) > 1e-6
                    or abs(w * ratio - round(w * ratio)) > 1e-6
                )
                if min(widths) < 1:
                    worst_width = 99

    check("every LED gap identical, at every size", worst_gap == 1,
          f"{worst_gap} distinct gap widths")
    check("LED widths vary by at most one pixel", worst_width <= 1,
          f"spread {worst_width}px")
    check("cell edges land on whole device pixels", off_grid == 0,
          f"{off_grid} off grid")

    print("\n[shutdown]")
    window.close()
    pump(app, 1.0)
    check("analysis thread stopped", not window.analysis.is_alive())
    check("engine closed", not window.engine.is_streaming)
    check("settings written", paths.settings_file().exists())

    # Leave the user's real settings alone: the window saved the test folder on close.
    settings.load()
    settings.library.output_directory = original_directory
    settings.library.organize_by_date = original_organise
    settings.save()
    window.library.prune_missing()

    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILURES'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
