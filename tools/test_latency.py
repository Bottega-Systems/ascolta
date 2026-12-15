"""How long after a sound arrives does each readout react?

Every display in this app is a compromise between time and frequency resolution, and
the compromises are different, so they do not all react together. This measures the gap
instead of reasoning about it: feed silence, drop in a sustained note, and record the
wall-clock delay before each readout notices.

The number that matters is not the window length -- it is what you perceive, which
includes the analysis cadence, the UI tick and any smoothing on top.

Usage: python tools/test_latency.py [--fine] [--repeats 5]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta import logging_setup
from ascolta.core.ringbuffer import AnalysisRing
from ascolta.dsp.analyzer import AnalysisEngine

RATE = 48000
BLOCK = 512
NOTE_MIDI = 69  # A4


def tone(seconds: float, midi: int = NOTE_MIDI) -> np.ndarray:
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    freq = 440.0 * 2 ** ((midi - 69) / 12.0)
    signal = np.zeros(n)
    for harmonic in range(1, 7):
        if freq * harmonic > RATE / 2:
            break
        signal += np.sin(2 * np.pi * freq * harmonic * t) / harmonic**1.3
    # Hard onset: no attack ramp, so the only delay measured is the analyser's.
    return (signal / np.abs(signal).max() * 0.7).astype(np.float32)


def measure(engine: AnalysisEngine, ring: AnalysisRing, fine: bool) -> dict:
    """One silence-then-tone transition, timed against each readout."""
    engine.scope_fine = fine
    quiet = np.zeros(int(RATE * 2.5), dtype=np.float32)
    burst = tone(3.0)

    # Flush the previous burst out of every window before timing the next one.
    _stream(ring, quiet, None)

    results: dict[str, float] = {}
    started = _stream(ring, burst, lambda now: _capture(engine, results, now))
    return {k: (v - started) * 1000.0 for k, v in results.items()}


def _stream(ring: AnalysisRing, audio: np.ndarray, watch) -> float:
    """Feed audio in real time; call `watch(now)` between blocks."""
    begin = time.perf_counter()
    position = 0
    while position + BLOCK <= audio.size:
        ring.write(audio[position : position + BLOCK])
        position += BLOCK
        target = begin + position / RATE
        if watch is not None:
            watch(time.perf_counter())
        delay = target - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
    return begin


def _capture(engine: AnalysisEngine, results: dict, now: float) -> None:
    snap = engine.latest()
    if not snap.active:
        return
    # Bars: any band clearly above the noise floor.
    if "bars" not in results and float(snap.spectrum.max()) > 0.25:
        results["bars"] = now
    # Scope: the polar trace carrying real energy.
    if "scope" not in results and snap.scope.valid:
        magnitudes = snap.scope.magnitudes
        if magnitudes.size and float(magnitudes.max()) > 0.02:
            results["scope"] = now
    if "notes" not in results and any(n.midi == NOTE_MIDI for n in snap.notes):
        results["notes"] = now
    if "chord" not in results and snap.chord.valid:
        results["chord"] = now


def main() -> int:
    fine_only = "--fine" in sys.argv
    repeats = 3
    if "--repeats" in sys.argv:
        repeats = int(sys.argv[sys.argv.index("--repeats") + 1])

    logging_setup.setup(console=False)
    ring = AnalysisRing(int(RATE * 12))
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring)
    engine.scope_enabled = True
    engine.start()

    print("Warming up (building constant-Q kernels)...")
    for fine in (False, True):
        engine.scope_fine = fine
        _stream(ring, tone(4.0), lambda _now: engine.latest())

    modes = [True] if fine_only else [False, True]
    print(f"\n{'mode':<8} {'bars':>9} {'scope':>9} {'notes':>9} {'chord':>9}")
    summary: dict[bool, dict[str, list[float]]] = {}
    for fine in modes:
        gathered: dict[str, list[float]] = {}
        for _ in range(repeats):
            result = measure(engine, ring, fine)
            for key, value in result.items():
                gathered.setdefault(key, []).append(value)
        summary[fine] = gathered
        label = "FINE" if fine else "normal"
        cells = " ".join(
            f"{np.median(gathered[k]):8.0f}m" if k in gathered else f"{'--':>9}"
            for k in ("bars", "scope", "notes", "chord")
        )
        print(f"{label:<8} {cells}")

    engine.stop()
    engine.join(timeout=2.0)

    print("\n(median milliseconds from the first sample of the note reaching the ring)")
    for fine in modes:
        gathered = summary[fine]
        if "bars" in gathered and "scope" in gathered:
            gap = np.median(gathered["scope"]) - np.median(gathered["bars"])
            label = "FINE" if fine else "normal"
            print(f"  {label}: the scope trails the bars by {gap:.0f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
