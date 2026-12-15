"""Validate the tuning scope's maths: fold, octave selection, and rotation.

The visual is only trustworthy if a note lands at the angle its label sits at, so these
check the mapping from pitch to dial position against synthesised audio.

Usage: python tools/test_scope.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core.ringbuffer import AnalysisRing
from ascolta.dsp.cqt import ConstantQ
from ascolta.dsp.notes import SHARP_NAMES, note_name
from ascolta.dsp.scope import (
    BINS_PER_OCTAVE,
    SCOPE_F_MIN,
    SCOPE_OCTAVES,
    ScopeAnalyzer,
    ScopeFrame,
    fold_ring,
    normalise_ring,
    ring_position,
)

RATE = 48000
N_FFT = 32768
failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global failures
    if not ok:
        failures += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{('  ' + detail) if detail else ''}")


def tone(midis, reference: float = 440.0, n: int = N_FFT) -> np.ndarray:
    t = np.arange(n) / RATE
    total = np.zeros(n)
    for midi in midis:
        freq = reference * 2 ** ((midi - 69) / 12)
        for harmonic in (1, 2, 3):
            if freq * harmonic < RATE / 2:
                total += np.sin(2 * np.pi * freq * harmonic * t) / harmonic**1.6
    return (total / np.abs(total).max() * 0.7).astype(np.float32)


def peak_turns(ring: np.ndarray) -> float:
    """Interpolated position of the ring's maximum, as a fraction of a turn."""
    index = int(np.argmax(ring))
    left = ring[(index - 1) % ring.size]
    centre = ring[index]
    right = ring[(index + 1) % ring.size]
    denominator = left - 2 * centre + right
    delta = 0.5 * (left - right) / denominator if abs(denominator) > 1e-12 else 0.0
    return ((index + np.clip(delta, -0.5, 0.5)) % ring.size) / ring.size


def measured_width_cents(cqt: ConstantQ, bin_index: int) -> float:
    """-3 dB (half power) width of one bin, from its response to a swept sine."""
    f0 = float(cqt.frequencies[bin_index])
    t = np.arange(cqt.n_fft) / cqt.sample_rate
    cents = np.arange(-250.0, 250.01, 0.5)
    response = np.empty(cents.size)
    for i, offset in enumerate(cents):
        x = np.sin(2 * np.pi * f0 * 2 ** (offset / 1200) * t).astype(np.float32)
        response[i] = cqt.transform(x, None)[bin_index]
    level = response.max() * 0.5 ** 0.5
    inside = np.nonzero(response >= level)[0]
    lo, hi = int(inside[0]), int(inside[-1])
    # Interpolate where the response crosses the half-power level on each side.
    left = cents[lo - 1] + (level - response[lo - 1]) / (response[lo] - response[lo - 1]) * 0.5
    right = cents[hi] + (response[hi] - level) / (response[hi] - response[hi + 1]) * 0.5
    return float(right - left)


def check_resolution_readout(analyzer: ScopeAnalyzer, ring_buffer: AnalysisRing) -> None:
    """The readout must be the width the transform really has, in both modes."""
    print("\n[resolution readout against the real kernels]")
    shown_widths: dict[tuple[bool, int], float] = {}
    for fine in (False, True):
        mode = "FINE" if fine else "standard"
        n_fft = ScopeAnalyzer.window_size(RATE, fine, N_FFT)
        deadline = time.time() + 30
        frame = None
        while time.time() < deadline:
            frame = analyzer.analyse(ring_buffer, RATE, n_fft, fine=fine)
            if frame is not None and frame.valid:
                break
            time.sleep(0.05)
        if frame is None or not frame.valid:
            check(f"{mode} kernel becomes ready", False)
            continue
        cqt = analyzer._kernels[(RATE, n_fft)].cqt
        for name, midi in (("C2", 36), ("C3", 48), ("C4", 60)):
            index = (midi - 24) * (BINS_PER_OCTAVE // 12)
            measured = measured_width_cents(cqt, index)
            shown = frame.resolution_at(midi)
            shown_widths[(fine, midi)] = shown
            check(
                f"{mode:>8} {name}: readout {shown:5.1f}, measured {measured:5.1f} cents",
                abs(shown - measured) <= 1.0,
            )
    if (False, 60) in shown_widths and (True, 60) in shown_widths:
        check("C4 reads the same in standard and FINE",
              abs(shown_widths[(False, 60)] - shown_widths[(True, 60)]) <= 1.0,
              f"{shown_widths[(False, 60)]:.1f} vs {shown_widths[(True, 60)]:.1f}")
    if (False, 36) in shown_widths and (True, 36) in shown_widths:
        check("FINE narrows C2",
              shown_widths[(True, 36)] < shown_widths[(False, 36)] * 0.7)


def main() -> int:
    print("Ascolta tuning-scope validation\n")

    print("[ring position mapping]")
    for midi, expected_name in ((60, "C"), (69, "A"), (66, "F#"), (71, "B")):
        turns = ring_position(midi)
        index = int(round(turns * 12)) % 12
        check(
            f"MIDI {midi} -> {SHARP_NAMES[index]} at {turns * 360:.0f}deg",
            SHARP_NAMES[index] == expected_name,
        )
    check(
        "octaves collapse to the same angle",
        abs(ring_position(60) - ring_position(72)) < 1e-9,
    )
    check(
        "+50 cents sits half a semitone round",
        abs(ring_position(60, 50.0) - (0.5 / 12.0)) < 1e-9,
        f"{ring_position(60, 50.0) * 360:.1f}deg",
    )

    print("\n[fold, one note per octave]")
    cqt = ConstantQ(
        RATE, f_min=SCOPE_F_MIN, octaves=SCOPE_OCTAVES,
        bins_per_octave=BINS_PER_OCTAVE, n_fft=N_FFT,
    )
    window = np.hanning(N_FFT).astype(np.float32)

    for midi in (48, 60, 64, 69):  # C3, C4, E4, A4
        magnitudes = cqt.transform(tone([midi]), window)
        frame = ScopeFrame(
            magnitudes=magnitudes,
            bins_per_octave=cqt.bins_per_octave,
            window_seconds=N_FFT / RATE,
        )
        ring = fold_ring(frame, octave=0)
        found = peak_turns(ring)
        expected = ring_position(midi)
        error_cents = abs(((found - expected + 0.5) % 1.0) - 0.5) * 1200
        check(
            f"{note_name(midi):>3} peaks at {found * 360:6.1f}deg "
            f"(label {expected * 360:5.1f}deg)",
            error_cents < 15.0,
            f"{error_cents:.1f} cents off",
        )

    print("\n[octave selection]")
    magnitudes = cqt.transform(tone([48, 60, 72]), window)  # C3 + C4 + C5
    frame = ScopeFrame(magnitudes=magnitudes, bins_per_octave=cqt.bins_per_octave,
                       window_seconds=N_FFT / RATE)
    everything = fold_ring(frame, octave=0)
    only_c4 = fold_ring(frame, octave=4)
    check("folding all octaves has more energy than one",
          everything.sum() > only_c4.sum() * 1.5,
          f"{everything.sum():.2f} vs {only_c4.sum():.2f}")
    check("a selected octave still peaks at C",
          abs(((peak_turns(only_c4) + 0.5) % 1.0) - 0.5) * 1200 < 15.0)
    check("an empty octave is silent",
          fold_ring(frame, octave=8).max() < only_c4.max() * 0.2)

    print("\n[detuning rotates the pattern]")
    for reference, expected in ((440.0, 0.0), (432.0, -31.8), (446.0, 23.4)):
        magnitudes = cqt.transform(tone([60, 64, 67], reference), window)
        frame = ScopeFrame(magnitudes=magnitudes, bins_per_octave=cqt.bins_per_octave,
                           window_seconds=N_FFT / RATE)
        ring = fold_ring(frame, octave=0)
        found = peak_turns(ring)
        cents = ((found + 0.5 / 12) % (1 / 12) - 0.5 / 12) * 1200
        check(
            f"A={reference:.0f} rotates {cents:+6.1f} cents",
            abs(cents - expected) < 8.0,
            f"expected {expected:+.1f}",
        )

    print("\n[normalisation]")
    ring = np.array([1.0, 0.5, 0.25, 0.0], dtype=np.float32)
    values = normalise_ring(ring, span_db=42.0)
    check("peak reaches the rim", abs(values.max() - 1.0) < 1e-6)
    check("floor sits at the hub", values.min() == 0.0)
    check("silence collapses to the hub",
          normalise_ring(ring, silent=True).max() == 0.0)
    check("all-zero input is safe",
          normalise_ring(np.zeros(8, dtype=np.float32)).max() == 0.0)

    print("\n[analyzer, off-thread kernel build]")
    ring_buffer = AnalysisRing(RATE * 4)
    ring_buffer.sample_rate = float(RATE)
    ring_buffer.write(tone([60, 64, 67], n=RATE * 2))

    analyzer = ScopeAnalyzer()
    started = time.perf_counter()
    first = analyzer.analyse(ring_buffer, RATE, N_FFT, fine=False)
    elapsed = time.perf_counter() - started
    check("first call returns immediately while building",
          first is not None and first.building and elapsed < 0.25,
          f"{elapsed * 1000:.0f} ms")

    deadline = time.time() + 20
    frame = None
    while time.time() < deadline:
        frame = analyzer.analyse(ring_buffer, RATE, N_FFT, fine=False)
        if frame is not None and frame.valid:
            break
        time.sleep(0.05)
    check("kernel becomes ready", frame is not None and frame.valid)

    if frame is not None and frame.valid:
        check(f"{frame.magnitudes.size} bins at {frame.bins_per_octave}/octave",
              frame.bins_per_octave == BINS_PER_OCTAVE)
        check(f"resolution at C4 is {frame.resolution_at(60):.0f} cents",
              5 < frame.resolution_at(60) < 40)
        check(f"resolution at C2 is {frame.resolution_at(36):.0f} cents",
              frame.resolution_at(36) > frame.resolution_at(60))

        started = time.perf_counter()
        for _ in range(10):
            analyzer.analyse(ring_buffer, RATE, N_FFT, fine=False)
        cost = (time.perf_counter() - started) / 10 * 1000
        check(f"transform costs {cost:.2f} ms", cost < 6.0)

    check_resolution_readout(analyzer, ring_buffer)

    print(f"\n{'ALL PASS' if not failures else f'{failures} FAILURES'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
