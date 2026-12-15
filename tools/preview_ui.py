"""Render the full window offscreen to a PNG, for design iteration without a session.

Usage: python tools/preview_ui.py [output.png] [--fake] [--look notte|giorno|officina]
       [--readouts aqua_amber|aqua|amber|classic] [--segments 14|16] [--tour N]
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ASCOLTA_NO_TOUR", "1")

import numpy as np
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from ascolta import logging_setup
from ascolta.ui.main_window import hz_label, tabulate_notes
from ascolta.utils.settings import SettingsManager


FAKE_TAKES = (
    ("2026-09-26 night radio -- the bridge", "3:42", "F#m", 128, "WAV"),
    ("vinyl rip -- side B opener (caught)", "0:47", "Bbm", 92, "FLAC"),
    ("jam session -- take 4", "6:18", "E", 104, "WAV"),
    ("that synth pad from the stream", "1:05", "Dm", 0, "WAV"),
    ("field -- rain on the grill", "2:30", "", 0, "FLAC"),
)


def fake_takes(window) -> None:
    """A few invented takes, drawn straight into the list (nothing is saved)."""
    from ascolta.ui.main_window import take_label

    window.library_list.clear()
    for name, length, key, bpm, fmt in FAKE_TAKES:
        entry = SimpleNamespace(filename=name + "." + fmt.lower(), duration_formatted=length,
                                key=key, bpm=bpm, audio_format=fmt, exists=True)
        window.library_list.addItem(take_label(entry))
    window.library_stats.setText(f"{len(FAKE_TAKES)} takes · 0h 14m · 612 MB")


def fake_state(window) -> None:
    """Fill every readout with plausible values so the layout can be judged."""
    if window.palette_.style != "officina":
        fake_takes(window)
    bands = window.spectrum._bands
    x = np.linspace(0, 1, bands)
    values = (
        0.82 * np.exp(-((x - 0.12) ** 2) / 0.02)
        + 0.55 * np.exp(-((x - 0.35) ** 2) / 0.05)
        + 0.40 * np.exp(-((x - 0.68) ** 2) / 0.09)
        + 0.18
    )
    values = np.clip(values, 0.02, 1.0).astype(np.float32)
    window.spectrum.setSpectrum(values, np.clip(values + 0.08, 0, 1))
    low = window.settings.analysis.spectrum_low
    high = window.settings.analysis.spectrum_high
    window.spectrum.setLabels(
        [hz_label(f) for f in np.geomspace(low, high, bands)]
    )

    window.meter.setLevels((0.72, 0.61), 0.033)
    window.timer_display.setText("00:04:17.3")
    window.size_label.setText("48.2 MB")
    window.state_label.setText("RECORDING")
    window.state_label.setStyleSheet(f"color: {window.palette_.danger.name()};")
    window.stream_label.setText("48 kHz · stereo · 21 ms")

    window.key_display.setText("F#m")
    window.bpm_display.setText("128.4")
    window.chord_display.setText("C#m7/G#")
    window.notes_display.setText(
        tabulate_notes(
            [
                SimpleNamespace(name=name)
                for name in ("C#3", "E4", "G#4", "B4", "C#5", "E5")
            ]
        )
    )

    window.brand.lamp_signal.setLevel(0.9)
    window.brand.lamp_rec.setLevel(1.0)
    window.brand.lamp_beat.setLevel(0.8)
    window.record_button.setLit(1.0)
    window.pause_button.setEnabled(True)
    window.stop_button.setEnabled(True)
    window._set_status(
        "Speakers (FiiO Q series)   ·   system audio   ·   tuning +3 cents"
    )


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else "preview.png")
    def option(name, default=None):
        return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default

    logging_setup.setup(console=False)
    app = QApplication([])

    settings = SettingsManager()
    settings.ui.look = option("--look", settings.ui.look)
    settings.ui.readouts = option("--readouts", settings.ui.readouts)
    settings.ui.segments = int(option("--segments", settings.ui.segments))
    if "--view" in sys.argv:
        settings.ui.analyser_view = sys.argv[sys.argv.index("--view") + 1]

    from ascolta.ui import theme
    from ascolta.ui.theme import load_fonts, ui_font

    theme.configure(look=settings.ui.look)
    load_fonts()
    app.setFont(ui_font(12))

    from ascolta.ui.main_window import MainWindow

    window = MainWindow(settings)
    window.resize(settings.ui.window_width, settings.ui.window_height)
    if "--notimers" in sys.argv:
        window._fast_timer.stop()
        window._slow_timer.stop()
    if "--noshow" not in sys.argv:
        window.show()

    deadline = time.time() + 1.5
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)

    if "--fake" in sys.argv:
        window._fast_timer.stop()
        window._slow_timer.stop()
        fake_state(window)
        app.processEvents()

    if "--tour" in sys.argv:
        # Open the tour at stop N and let it settle (typing done, spotlight arrived).
        window._start_tour()
        stop = int(option("--tour", "0"))
        window.tour._show_stop(stop, animate=False)
        window.tour._typed = 10_000
        window.tour._update_text()
        window.tour._pose.glow = 1.0
        end = time.time() + 0.6
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        window.tour._timer.stop()
        window.tour._typed = 10_000
        window.tour._update_text()
        window.tour._pose.blink = 0.0
        window.tour.update()
        app.processEvents()

    pixmap = QPixmap(window.size())
    pixmap.fill(QColor("#171313"))
    window.render(pixmap)
    pixmap.save(str(out))
    print(f"wrote {out} ({pixmap.width()}x{pixmap.height()})")

    window.analysis.stop()
    window.engine.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
