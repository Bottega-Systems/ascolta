"""Offline validation of the DSP stack against synthesised music.

Generates signals whose key/chords/tempo/notes are known by construction and checks the
detectors agree. Run:  python tools/test_dsp.py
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
from ascolta.dsp.chords import ChordDetector
from ascolta.dsp.cqt import ConstantQ, build_chroma_matrix, estimate_tuning
from ascolta.dsp.key import KeyAnalyzer
from ascolta.dsp.notes import midi_to_freq, note_name
from ascolta.dsp.tones import ToneDetector

RATE = 48000
PASS, FAIL = "  PASS", "  FAIL"
_failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global _failures
    if not ok:
        _failures += 1
    print(f"{PASS if ok else FAIL}  {label}{('  ' + detail) if detail else ''}")


def pluck(midi: int, duration: float, rate: int = RATE, harmonics: int = 7) -> np.ndarray:
    """A note with a plausible harmonic series and an exponential decay."""
    n = int(duration * rate)
    t = np.arange(n) / rate
    freq = midi_to_freq(midi)
    signal = np.zeros(n)
    for harmonic in range(1, harmonics + 1):
        if freq * harmonic > rate / 2:
            break
        signal += np.sin(2 * np.pi * freq * harmonic * t + harmonic) / (harmonic**1.4)
    envelope = np.exp(-t * 2.2) * (1 - np.exp(-t * 400))
    return signal * envelope


def kick(duration: float, rate: int = RATE) -> np.ndarray:
    n = int(duration * rate)
    t = np.arange(n) / rate
    sweep = 110 * np.exp(-t * 28) + 42
    phase = 2 * np.pi * np.cumsum(sweep) / rate
    return np.sin(phase) * np.exp(-t * 9.0)


def chord_signal(midis: list[int], duration: float = 1.6) -> np.ndarray:
    total = np.zeros(int(duration * RATE))
    for midi in midis:
        note = pluck(midi, duration)
        total[: note.size] += note
    return total / max(1e-9, np.abs(total).max()) * 0.6


def test_tones() -> None:
    print("\n[tone detection]")
    cqt = ConstantQ(RATE)
    detector = ToneDetector(cqt, sensitivity=0.5)
    window = np.hanning(cqt.n_fft).astype(np.float32)

    cases = {
        "C major triad": [60, 64, 67],
        "A minor 7 (spread)": [45, 60, 64, 67],
        "single low E": [40],
        "octaves C3+C4": [48, 60],
    }
    for label, midis in cases.items():
        signal = chord_signal(midis, duration=cqt.n_fft / RATE + 0.2)
        frame = signal[: cqt.n_fft].astype(np.float32)
        magnitudes = cqt.transform(frame, window)
        detected = detector.detect(magnitudes)
        found = [note.midi for note in detected]
        names = " ".join(note.label() for note in detected)
        wanted = set(midis)
        hits = wanted & set(found)
        check(
            f"{label:22s} -> {names or '(none)'}",
            len(hits) >= len(wanted) - (1 if len(wanted) > 2 else 0),
            f"expected {[note_name(m) for m in midis]}",
        )
        worst = max((abs(note.cents) for note in detected), default=0.0)
        check(f"{'':22s}    cents error < 12", worst < 12.0, f"max {worst:.1f}")


def test_chords() -> None:
    print("\n[chord naming]")
    cqt = ConstantQ(RATE)
    matrix = build_chroma_matrix(cqt)
    window = np.hanning(cqt.n_fft).astype(np.float32)
    duration = cqt.n_fft / RATE + 0.2

    cases = {
        "C": [48, 60, 64, 67],           # C  E  G
        "Am": [45, 57, 60, 64],          # A  C  E
        "G7": [43, 59, 62, 65],          # G  B  D  F
        "Fmaj7": [41, 57, 60, 64],       # F  A  C  E
        "Dm7": [38, 53, 57, 60],         # D  F  A  C
        "Esus4": [40, 59, 64, 69],       # E  B  E  A
        "Bdim": [47, 62, 65],            # B  D  F
        "Cmaj7": [48, 64, 67, 71],       # C  E  G  B
        "Em": [40, 59, 64, 67],          # E  B  E  G
    }
    for expected, midis in cases.items():
        detector = ChordDetector(stability=1)
        signal = chord_signal(midis, duration)
        magnitudes = cqt.transform(signal[: cqt.n_fft].astype(np.float32), window)
        chroma = (matrix @ magnitudes).astype(np.float32)
        chroma /= max(1e-9, chroma.sum())
        bass = int(round(min(midis))) % 12
        estimate = detector.match(chroma, bass)
        check(
            f"{expected:8s} -> {estimate.name or '(none)':10s}",
            estimate.short_name == expected,
            f"conf {estimate.confidence:.2f}",
        )


def test_key() -> None:
    print("\n[key detection]")
    cqt = ConstantQ(RATE)
    matrix = build_chroma_matrix(cqt)
    window = np.hanning(cqt.n_fft).astype(np.float32)
    duration = cqt.n_fft / RATE + 0.2

    progressions = {
        "C": [[48, 60, 64, 67], [43, 59, 62, 67], [45, 57, 60, 64], [41, 57, 60, 65]],
        "Am": [[45, 57, 60, 64], [41, 57, 60, 65], [43, 59, 62, 67], [40, 56, 59, 64]],
        "G": [[43, 55, 59, 62], [50, 57, 62, 66], [47, 59, 62, 67], [48, 55, 60, 64]],
    }
    for expected, chords in progressions.items():
        analyzer = KeyAnalyzer(half_life_seconds=30.0)
        for _ in range(3):
            for midis in chords:
                signal = chord_signal(midis, duration)
                magnitudes = cqt.transform(signal[: cqt.n_fft].astype(np.float32), window)
                chroma = (matrix @ magnitudes).astype(np.float32)
                analyzer.push(chroma, dt=0.5)
        estimate = analyzer.estimate
        check(
            f"{expected:4s} -> {estimate.name:4s} ({estimate.long_name})",
            estimate.name == expected,
            f"r={estimate.correlation:.2f} conf={estimate.confidence:.2f}",
        )


def build_track(bpm: float, bars: int = 8) -> np.ndarray:
    """A I-V-vi-IV progression in C with a four-on-the-floor kick."""
    beat = 60.0 / bpm
    bar = beat * 4
    total = np.zeros(int(bars * bar * RATE) + RATE)
    progression = [[48, 60, 64, 67], [43, 59, 62, 67], [45, 57, 60, 64], [41, 57, 60, 65]]

    for index in range(bars):
        start = int(index * bar * RATE)
        chord = chord_signal(progression[index % 4], duration=bar)
        total[start : start + chord.size] += chord * 0.7
        for beat_index in range(4):
            offset = start + int(beat_index * beat * RATE)
            drum = kick(min(0.28, beat))
            total[offset : offset + drum.size] += drum * 0.9

    total /= max(1e-9, np.abs(total).max())
    return (total * 0.7).astype(np.float32)


def test_tempo_and_pipeline() -> None:
    print("\n[full pipeline, real time]")
    logging_setup.setup(console=False)

    for bpm in (96.0, 128.0):
        track = build_track(bpm, bars=10)
        ring = AnalysisRing(int(RATE * 12))
        ring.sample_rate = float(RATE)
        engine = AnalysisEngine(ring, bands=31, fft_size=4096)
        engine.start()

        block = 1024
        started = time.perf_counter()
        position = 0
        mid_track = []
        while position + block <= track.size:
            ring.write(track[position : position + block])
            position += block
            # Feed at real-time pace so the analyzer's timers behave as they will live.
            target = started + position / RATE
            delay = target - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            # Sample while music is actually playing; the track ends with silence and
            # the detectors correctly report nothing once it does. Spread the samples
            # across the whole track so several chords of the progression are seen.
            if position / RATE > 3.0 and position % (block * 8) == 0:
                mid_track.append(engine.latest())

        time.sleep(0.5)
        snapshot = engine.latest()
        engine.stop()
        engine.join(timeout=2.0)

        chorded = [snap for snap in mid_track if snap.chord.valid]
        noted = [snap for snap in mid_track if snap.notes]

        detected = snapshot.tempo.bpm
        error = abs(detected - bpm)
        octave_ok = min(error, abs(detected * 2 - bpm), abs(detected / 2 - bpm))
        check(
            f"{bpm:5.0f} BPM -> {detected:6.1f} BPM",
            error < 2.0,
            f"conf {snapshot.tempo.confidence:.2f}"
            + ("" if error < 2.0 else f" (octave error {octave_ok:.1f})"),
        )
        check(
            f"      key -> {snapshot.key.name or '(none)'}",
            snapshot.key.name in ("C", "Am"),
            f"conf {snapshot.key.confidence:.2f}",
        )
        seen = sorted({snap.chord.short_name for snap in chorded})
        expected = {"C", "G", "Am", "F"}
        check(
            f"      chords while playing -> {' '.join(seen) or '(none)'}",
            len(expected & set(seen)) >= 3,
            f"{len(chorded)}/{len(mid_track)} frames named a chord",
        )
        # Judge note detection across the whole passage: any single frame can land on a
        # chord change or a decayed note and legitimately show only two.
        counts = sorted(len(snap.notes) for snap in mid_track)
        median = counts[len(counts) // 2] if counts else 0
        example = noted[len(noted) // 2] if noted else None
        check(
            "      notes while playing",
            median >= 3 and len(noted) > len(mid_track) * 0.8,
            f"median {median} notes, {len(noted)}/{len(mid_track)} frames"
            + (f"; e.g. {' '.join(n.label() for n in example.notes)}" if example else ""),
        )
        check(
            f"      silence clears the chord readout",
            not snapshot.chord.valid and not snapshot.notes,
        )
        check(f"      cpu {snapshot.cpu_ms:.2f} ms/frame", snapshot.cpu_ms < 15.0)


def test_tuning() -> None:
    print("\n[tuning]")
    cqt = ConstantQ(RATE)
    window = np.hanning(cqt.n_fft).astype(np.float32)
    t = np.arange(cqt.n_fft) / RATE
    for reference, expected in ((440.0, 0.0), (432.0, -31.8), (444.0, 15.7)):
        freqs = [reference * 2 ** ((m - 69) / 12) for m in (52, 57, 61, 64)]
        signal = sum(np.sin(2 * np.pi * f * t) for f in freqs) / 4
        magnitudes = cqt.transform(signal.astype(np.float32), window)
        estimate = estimate_tuning(cqt, magnitudes)
        check(
            f"A={reference:.0f} Hz -> {estimate:+6.1f} cents",
            abs(estimate - expected) < 4.0,
            f"expected {expected:+.1f}",
        )


def main() -> int:
    print("Ascolta DSP validation")
    test_tones()
    test_chords()
    test_key()
    test_tuning()
    test_tempo_and_pipeline()
    print(f"\n{'ALL PASS' if _failures == 0 else str(_failures) + ' FAILURES'}")
    return 1 if _failures else 0


if __name__ == "__main__":
    sys.exit(main())
