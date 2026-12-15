"""Where does the frame time actually go?

Instruments every custom widget's paintEvent, runs the real window against live audio,
and reports achieved frame rate plus a per-widget breakdown for both analyser views.

Usage: python tools/profile_ui.py [seconds]
"""

from __future__ import annotations

import ctypes
import statistics
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ascolta import logging_setup
from ascolta.ui.theme import load_fonts, ui_font
from ascolta.utils.settings import SettingsManager

RATE = 48000
paint_times: dict[str, list[float]] = defaultdict(list)
frame_stamps: list[float] = []
tick_times: list[float] = []


def instrument(widget) -> None:
    """Wrap a widget's paintEvent with a timer, keyed by class name."""
    name = type(widget).__name__
    original = widget.paintEvent

    def timed(event, _original=original, _name=name):
        started = time.perf_counter()
        _original(event)
        paint_times[_name].append((time.perf_counter() - started) * 1000.0)

    widget.paintEvent = timed


def instrument_tree(root) -> None:
    from PySide6.QtWidgets import QWidget

    seen = set()
    stack = [root]
    interesting = {
        "SegmentDisplay", "SegmentWindow", "SpectrumMeter", "LadderMeter",
        "TuningScope", "Panel", "StatusLamp", "TransportButton", "BrandPlate",
        "Chassis",
    }
    while stack:
        widget = stack.pop()
        if id(widget) in seen:
            continue
        seen.add(id(widget))
        if type(widget).__name__ in interesting:
            instrument(widget)
        for child in widget.children():
            if isinstance(child, QWidget):
                stack.append(child)


def play(stop: threading.Event) -> None:
    """Busy, realistic material: chords, a kick, a hat and some noise."""
    import soundcard as sc

    ctypes.windll.ole32.CoInitializeEx(None, 0)
    beat = 60.0 / 128.0
    bar = beat * 4
    rng = np.random.default_rng(3)
    prog = [[45, 57, 60, 64], [41, 57, 60, 65], [48, 60, 64, 67], [43, 59, 62, 67]]

    def pluck(midi, dur):
        n = int(dur * RATE)
        t = np.arange(n) / RATE
        f = 440 * 2 ** ((midi - 69) / 12)
        s = sum(np.sin(2 * np.pi * f * h * t + h) / h**1.4
                for h in range(1, 8) if f * h < RATE / 2)
        return s * np.exp(-t * 1.5) * (1 - np.exp(-t * 400))

    def kick(dur):
        n = int(dur * RATE)
        t = np.arange(n) / RATE
        sw = 110 * np.exp(-t * 28) + 45
        return np.sin(2 * np.pi * np.cumsum(sw) / RATE) * np.exp(-t * 9)

    def hat(dur):
        n = int(dur * RATE)
        t = np.arange(n) / RATE
        return rng.normal(0, 1, n) * np.exp(-t * 60)

    bars = []
    for chord in prog:
        buf = np.zeros(int(bar * RATE))
        for m in chord:
            p = pluck(m, bar)
            buf[: p.size] += p * 0.7
        for b in range(8):
            o = int(b * beat / 2 * RATE)
            if b % 2 == 0:
                k = kick(min(0.3, beat)); buf[o : o + k.size] += k * 0.8
            h = hat(0.05); buf[o : o + h.size] += h * 0.12
        buf += rng.normal(0, 0.006, buf.size)
        bars.append((buf / np.abs(buf).max() * 0.55).astype(np.float32))

    speaker = sc.default_speaker()
    with speaker.player(samplerate=RATE, channels=2, blocksize=2048) as player:
        index = 0
        while not stop.is_set():
            b = bars[index % 4]
            index += 1
            player.play(np.column_stack([b, b]))


def summarise(label: str, window: float) -> None:
    print(f"\n--- {label} ---")
    if len(frame_stamps) > 2:
        deltas = np.diff(frame_stamps) * 1000.0
        fps = 1000.0 / np.mean(deltas)
        print(f"  achieved {fps:5.1f} fps over {len(frame_stamps)} frames "
              f"({window:.1f}s)")
        print(f"  frame interval: mean {np.mean(deltas):5.2f} ms   "
              f"p50 {np.percentile(deltas, 50):5.2f}   "
              f"p95 {np.percentile(deltas, 95):5.2f}   "
              f"p99 {np.percentile(deltas, 99):5.2f}   "
              f"max {np.max(deltas):6.2f}")
        slow = int((deltas > 33.3).sum())
        print(f"  frames slower than 33 ms (below 30 fps): {slow} "
              f"({slow / len(deltas) * 100:.1f}%)")
    if tick_times:
        arr = np.array(tick_times)
        print(f"  UI tick handler: mean {arr.mean():5.2f} ms   "
              f"p95 {np.percentile(arr, 95):5.2f}   max {arr.max():6.2f}")

    print("  paint cost per frame, by widget:")
    rows = []
    for name, samples in paint_times.items():
        if not samples:
            continue
        total = sum(samples)
        rows.append((total, name, len(samples), statistics.mean(samples),
                     max(samples)))
    rows.sort(reverse=True)
    for total, name, count, mean, worst in rows[:12]:
        per_frame = total / max(1, len(frame_stamps))
        print(f"    {name:<18} {count:>5} paints  mean {mean:6.3f} ms  "
              f"max {worst:6.2f}  -> {per_frame:6.3f} ms/frame")
    grand = sum(r[0] for r in rows) / max(1, len(frame_stamps))
    print(f"    {'TOTAL PAINT':<18} {'':>5}          "
          f"{'':>16}          -> {grand:6.3f} ms/frame")


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 12.0

    logging_setup.setup(console=False)
    app = QApplication(sys.argv[:1])
    load_fonts()
    app.setFont(ui_font(12))

    stop = threading.Event()
    threading.Thread(target=play, args=(stop,), daemon=True).start()

    from ascolta.ui.main_window import MainWindow

    settings = SettingsManager()
    settings.ui.frame_rate = 60
    window = MainWindow(settings)
    window.show()

    original_tick = window._on_fast_tick

    def timed_tick():
        started = time.perf_counter()
        original_tick()
        tick_times.append((time.perf_counter() - started) * 1000.0)
        frame_stamps.append(time.perf_counter())

    window._on_fast_tick = timed_tick
    window._fast_timer.timeout.disconnect()
    window._fast_timer.timeout.connect(timed_tick)

    def settle_then_run(view: str, done):
        window._set_view(view)
        QTimer.singleShot(2500, lambda: begin(view, done))

    def begin(view, done):
        paint_times.clear()
        frame_stamps.clear()
        tick_times.clear()
        instrument_tree(window)
        QTimer.singleShot(int(seconds * 1000),
                          lambda: (summarise(f"analyser view: {view.upper()}", seconds),
                                   done()))

    print(f"Profiling {seconds:.0f}s per view. Analysis load and paint cost follow.\n")

    def finish():
        snapshot = window.analysis.latest()
        print(f"\n--- DSP thread ---")
        print(f"  analysis cost: {snapshot.cpu_ms:.2f} ms/frame (its own thread)")
        print(f"  engine xruns: {window.engine.xrun_count}   "
              f"dropped: {window.engine.dropped_frames}")
        stop.set()
        window.close()
        app.quit()

    settle_then_run("bars", lambda: settle_then_run("scope", finish))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
