"""Mock up the tuning scope with real DSP over synthesised audio.

The audio is fake; the constant-Q analysis behind the trace is the real thing, so the
shapes on screen are what the widget will actually show.

Usage: python tools/preview_scope.py out.png [--tuning -32] [--accent green]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from ascolta.dsp.cqt import ConstantQ, local_peak_indices, parabolic_peak
from ascolta.dsp.notes import freq_to_midi, note_name
from ascolta.ui.theme import ACCENTS, load_fonts, palette_for, ui_font
from ascolta.ui.widgets.scope import TRACE_POINTS, TuningScope

RATE = 48000
BINS_PER_OCTAVE = 48


def synth(midis, reference: float, seconds: float) -> np.ndarray:
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    total = np.zeros(n)
    for midi in midis:
        freq = reference * 2 ** ((midi - 69) / 12)
        note = np.zeros(n)
        for harmonic in range(1, 8):
            if freq * harmonic > RATE / 2:
                break
            note += np.sin(2 * np.pi * freq * harmonic * t + harmonic) / harmonic**1.5
        total += note * np.exp(-t * 0.8)
    # A little broadband noise so the troughs are not artificially empty.
    total += np.random.default_rng(7).normal(0, 0.004, n)
    return (total / np.abs(total).max() * 0.7).astype(np.float32)


def ring_from_cqt(cqt: ConstantQ, magnitudes: np.ndarray, octave: int | None,
                  floor_db: float = -42.0) -> np.ndarray:
    """Fold constant-Q bins onto one octave and normalise to 0..1."""
    bpo = cqt.bins_per_octave
    folded = np.zeros(bpo, dtype=np.float64)
    for start in range(0, cqt.n_bins, bpo):
        chunk = magnitudes[start : start + bpo]
        if chunk.size < bpo:
            break
        index = start // bpo
        if octave is not None and index != octave:
            continue
        folded[: chunk.size] += chunk

    db = 20.0 * np.log10(np.maximum(folded, 1e-9))
    # Scale relative to this frame's peak: the shape of the tuning pattern matters
    # here, not the absolute level, and it keeps the trace filling the tube.
    ceiling = float(db.max())
    span = abs(floor_db)
    return np.clip((db - (ceiling - span)) / span, 0.0, 1.0)


def markers_from_cqt(cqt: ConstantQ, magnitudes: np.ndarray, ring: np.ndarray):
    out = []
    peaks = local_peak_indices(magnitudes, floor=float(magnitudes.max()) * 0.12)
    for index in peaks[:10]:
        position, _ = parabolic_peak(magnitudes, int(index))
        freq = cqt.bin_frequency(position)
        midi = freq_to_midi(freq)
        turns = ((midi - 60) % 12) / 12.0
        level = float(ring[int(turns * ring.size) % ring.size])
        out.append((turns, level, note_name(midi)))
    return out


def render(scope: TuningScope, size: int, background: QColor) -> QPixmap:
    scope.resize(size, size)
    pixmap = QPixmap(size, size)
    pixmap.fill(background)
    scope.render(pixmap)
    return pixmap


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(args[0] if args else "scope.png")
    accent = "red"
    if "--accent" in sys.argv:
        accent = sys.argv[sys.argv.index("--accent") + 1]

    app = QApplication([])
    load_fonts()
    app.setFont(ui_font(12))
    palette = palette_for(accent)

    cqt = ConstantQ(RATE, bins_per_octave=BINS_PER_OCTAVE, n_fft=32768)
    window = np.hanning(cqt.n_fft).astype(np.float32)
    print(f"scope CQT: {cqt.n_bins} bins, {BINS_PER_OCTAVE}/octave "
          f"({1200 / BINS_PER_OCTAVE:.0f} cents), kernel {cqt._kernels.nbytes / 1e6:.1f} MB")

    import time

    started = time.perf_counter()
    for _ in range(20):
        cqt.transform(np.zeros(cqt.n_fft, dtype=np.float32), window)
    print(f"scope transform: {(time.perf_counter() - started) / 20 * 1000:.2f} ms")

    cases = [
        ("in tune  ·  Am7  ·  all octaves", [45, 57, 60, 64, 67], 440.0, None),
        ("A=432  ·  the whole pattern rotates 32 cents", [45, 57, 60, 64, 67], 432.0, None),
        ("octave 4 only  ·  Cmaj7", [60, 64, 67, 71], 440.0, 4),
    ]

    size = 560
    gap = 22
    sheet = QPixmap(size * len(cases) + gap * (len(cases) + 1), size + 74)
    sheet.fill(QColor("#171313"))
    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.Antialiasing, True)

    for index, (caption, midis, reference, octave) in enumerate(cases):
        scope = TuningScope(palette=palette, colours=ACCENTS[accent])
        audio = synth(midis, reference, cqt.n_fft / RATE + 0.2)
        magnitudes = cqt.transform(audio[: cqt.n_fft], window)
        ring = ring_from_cqt(cqt, magnitudes, octave)

        # Feed a few frames so persistence and max-hold have something to show.
        for step in range(6):
            jitter = ring * (0.86 + 0.14 * np.cos(step * 0.9 + np.arange(ring.size) * 0.3))
            scope.setTrace(
                _to_trace(jitter),
                markers=markers_from_cqt(cqt, magnitudes, _to_trace(ring)),
                tuning_cents=1200 * np.log2(reference / 440.0),
                dt=1 / 30,
            )
        scope.setOctaveLabel(
            "ALL" if octave is None else f"C{octave}",
            resolution_cents=1200 / BINS_PER_OCTAVE,
        )

        x = gap + index * (size + gap)
        painter.drawPixmap(x, 16, render(scope, size, QColor("#171313")))
        painter.setFont(ui_font(11, letter_spacing=20))
        painter.setPen(QColor("#a2958c"))
        painter.drawText(x, size + 44, size, 20, Qt.AlignHCenter, caption.upper())
        del audio

    painter.end()
    sheet.save(str(out))
    print(f"wrote {out} ({sheet.width()}x{sheet.height()})")
    return 0


def _to_trace(ring: np.ndarray) -> np.ndarray:
    from ascolta.ui.widgets.scope import _resample_circular

    return _resample_circular(ring.astype(np.float32), TRACE_POINTS)


if __name__ == "__main__":
    sys.exit(main())
