"""The constant-Q transform and the helpers built on it.

Checks the numbers the rest of the analysis leans on: a full-scale sine on a bin reads
1.0, the peak lands on the right bin at every sample rate, right-aligned kernels read
the newest audio, and the peak / tuning / chroma helpers give exact answers on inputs
whose answer is known.

No sound card needed. Usage: python tools/test_w1_dsp_cqt.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.dsp.analyzer import _cqt_size
from ascolta.dsp.cqt import (
    ConstantQ,
    build_chroma_matrix,
    estimate_tuning,
    local_peak_indices,
    parabolic_peak,
)

failures: list[str] = []
known: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    """Asserts the correct behaviour for a reported finding; not in the exit code."""
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


def finish() -> int:
    print()
    if known:
        print(f"{len(known)} known finding(s) still open: {', '.join(known)}")
    if failures:
        print(f"{len(failures)} FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


RATE = 48000


def sine(freq: float, n: int, rate: int = RATE, level: float = 1.0) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / rate
    return (level * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_layout(cqt: ConstantQ) -> None:
    print("layout")
    spec = cqt.spec
    check("spec repeats the constructor's numbers",
          (spec.sample_rate, spec.bins_per_octave, spec.n_bins, spec.n_fft)
          == (RATE, 24, 192, 32768) and abs(spec.f_min - 32.703) < 1e-9)
    ratios = cqt.frequencies[1:] / cqt.frequencies[:-1]
    check("bins are spaced by a constant ratio, 24 to the octave",
          np.allclose(ratios, 2 ** (1 / 24)) and abs(cqt.frequencies[24] / cqt.frequencies[0] - 2) < 1e-12)
    check("bin 0 is C1 and bin 90 is A4 (MIDI 24 and 69)",
          abs(cqt.midis[0] - 24.0) < 0.01 and abs(cqt.midis[90] - 69.0) < 0.01)
    check("Q is 1 / (2^(1/bins) - 1)", abs(cqt.q - 1.0 / (2 ** (1 / 24) - 1)) < 1e-9)
    check("the stored kernels are a small fraction of a dense matrix",
          0.0 < cqt.kernel_density < 0.2, f"{cqt.kernel_density:.3f}")
    check("an unknown align value falls back to centred",
          ConstantQ(8000, n_fft=1024, octaves=2, align="sideways").align == "centre")

    low = ConstantQ(8000, n_fft=8192)
    check("bins above 95% of Nyquist are trimmed at a low sample rate",
          low.n_bins < 192 and low.frequencies[-1] <= 0.95 * 4000
          and low.frequencies[-1] * 2 ** (1 / 24) > 0.95 * 4000,
          f"{low.n_bins} bins, top {low.frequencies[-1]:.0f} Hz")
    tiny = ConstantQ(2000, n_fft=4096)
    check("trimming never goes below 12 bins", tiny.n_bins >= 12)


def test_bins(cqt: ConstantQ) -> None:
    print("bin lookups")
    check("bin_frequency(24) is one octave above f_min",
          abs(cqt.bin_frequency(24) - 2 * 32.703) < 1e-9)
    check("bin_frequency takes fractional positions",
          abs(cqt.bin_frequency(0.5) - 32.703 * 2 ** (0.5 / 24)) < 1e-9)
    check("nearest_bin inverts bin_frequency for every bin",
          all(cqt.nearest_bin(cqt.bin_frequency(i)) == i for i in range(cqt.n_bins)))
    check("nearest_bin of zero or a negative frequency is 0",
          cqt.nearest_bin(0.0) == 0 and cqt.nearest_bin(-5.0) == 0)
    check("nearest_bin clamps to the ends of the range",
          cqt.nearest_bin(1.0) == 0 and cqt.nearest_bin(1e6) == cqt.n_bins - 1)


def test_transform(cqt: ConstantQ) -> None:
    print("transform")
    n = cqt.n_fft
    a4 = sine(440.0, n)
    mags = cqt.transform(a4)
    check("the output is float32 with one value per bin",
          mags.dtype == np.float32 and mags.shape == (cqt.n_bins,))
    check("an A4 sine peaks on the A4 bin", int(np.argmax(mags)) == cqt.nearest_bin(440.0))
    check("a full-scale sine on a bin reads 1.0",
          abs(float(mags.max()) - 1.0) < 0.03, f"{mags.max():.4f}")
    check("the transform is linear in level",
          np.allclose(cqt.transform(a4 * np.float32(0.25)), mags * 0.25, atol=1e-5))
    check("silence transforms to exactly zero",
          not cqt.transform(np.zeros(n, dtype=np.float32)).any())
    check("a DC offset reads as nothing",
          float(cqt.transform(np.ones(n, dtype=np.float32)).max()) < 0.01)
    two = cqt.transform(sine(261.626, n, level=0.5) + sine(1046.5, n, level=0.25))
    c4, c6 = cqt.nearest_bin(261.626), cqt.nearest_bin(1046.5)
    check("two tones read at their own levels, independently",
          abs(float(two[c4]) - 0.5) < 0.03 and abs(float(two[c6]) - 0.25) < 0.02,
          f"{two[c4]:.3f}, {two[c6]:.3f}")
    far = np.ones(cqt.n_bins, dtype=bool)
    far[max(0, c4 - 3): c4 + 4] = False
    far[max(0, c6 - 3): c6 + 4] = False
    check("bins away from the tones stay below -40 dB",
          float(two[far].max()) < 0.01, f"{two[far].max():.5f}")

    try:
        cqt.transform(np.zeros(n - 1, dtype=np.float32))
        raised = False
    except ValueError:
        raised = True
    check("a buffer of the wrong length raises ValueError", raised)

    window = np.hanning(n).astype(np.float32)
    check("an outer window is applied as a plain multiply",
          np.allclose(cqt.transform(a4, window), cqt.transform(a4 * window), atol=1e-6))
    spectrum = np.fft.rfft(a4).astype(np.complex64)
    check("transform_spectrum on the rfft equals transform on the samples",
          np.array_equal(cqt.transform_spectrum(spectrum), mags))


def test_alignment() -> None:
    print("kernel alignment")
    n = 32768
    right = ConstantQ(RATE, n_fft=n, align="right")
    centre = ConstantQ(RATE, n_fft=n, align="centre")
    # A6 needs about 930 samples. Put a tone only in the newest 4096.
    newest = np.zeros(n, dtype=np.float32)
    newest[-4096:] = sine(1760.0, 4096)
    a6 = right.nearest_bin(1760.0)
    check("right-aligned kernels read a tone that has only just started",
          abs(float(right.transform(newest)[a6]) - 1.0) < 0.05,
          f"{right.transform(newest)[a6]:.3f}")
    check("centred kernels do not see it yet",
          float(centre.transform(newest)[a6]) < 0.02,
          f"{centre.transform(newest)[a6]:.4f}")
    oldest = np.zeros(n, dtype=np.float32)
    oldest[:4096] = sine(1760.0, 4096)
    check("right-aligned kernels have forgotten a tone that ended long ago",
          float(right.transform(oldest)[a6]) < 0.02)
    full = sine(1760.0, n)
    check("on a steady tone both alignments read the same level",
          abs(float(right.transform(full)[a6]) - float(centre.transform(full)[a6])) < 0.02)

    worst = 0.0
    wrong_bin = []
    for rate in (44100, 48000, 88200, 96000, 192000):
        size = _cqt_size(rate)
        cqt = ConstantQ(rate, n_fft=size, align="right")
        freq = float(cqt.frequencies[cqt.nearest_bin(440.0)])
        mags = cqt.transform(sine(freq, size, rate))
        worst = max(worst, abs(float(mags.max()) - 1.0))
        if int(np.argmax(mags)) != cqt.nearest_bin(440.0):
            wrong_bin.append(rate)
    check("a full-scale A4 reads 1.0 on the A4 bin at 44.1, 48, 88.2, 96 and 192 kHz",
          worst < 0.03 and not wrong_bin, f"worst error {worst:.4f}, wrong bin at {wrong_bin}")

    short = ConstantQ(RATE, n_fft=8192, align="right")
    c1 = short.transform(sine(32.703, 8192))
    check("an atom longer than the window is clamped, not dropped: C1 still reads",
          0.5 < float(c1[:6].max()) < 1.2 and int(np.argmax(c1)) < 12,
          f"peak {c1.max():.3f} at bin {int(np.argmax(c1))}")


def test_chroma_matrix(cqt: ConstantQ) -> None:
    print("chroma fold")
    matrix = build_chroma_matrix(cqt)
    check("the matrix is 12 pitch classes by n_bins, float32",
          matrix.shape == (12, cqt.n_bins) and matrix.dtype == np.float32)
    a4 = cqt.nearest_bin(440.0)
    check("a bin exactly on A counts fully towards A and nothing else",
          abs(matrix[9, a4] - 1.0) < 1e-3 and abs(matrix[:, a4].sum() - 1.0) < 1e-3)
    check("a bin half-way between two notes counts for nothing",
          matrix[:, a4 + 1].sum() < 1e-3)
    below = cqt.midis < 35.5
    above = cqt.midis > 96.5
    check("bins below C2 and above C7 are left out",
          not matrix[:, below].any() and not matrix[:, above].any())
    check("C2 and C7 themselves are in",
          matrix[0, cqt.nearest_bin(65.406)] > 0.999 and matrix[0, cqt.nearest_bin(2093.0)] > 0.999)
    check("every pitch class gets the same number of bins",
          len({int((matrix[pc] > 0).sum()) for pc in range(1, 12)}) == 1)
    shifted = build_chroma_matrix(cqt, tuning_cents=50.0)
    check("a 50-cent tuning offset moves the fold onto the in-between bins",
          shifted[:, a4].sum() < 1e-3 and abs(shifted[:, a4 + 1].sum() - 1.0) < 1e-3)
    narrow = build_chroma_matrix(cqt, min_midi=60, max_midi=72)
    check("min_midi and max_midi bound the fold",
          not narrow[:, cqt.midis < 59.5].any() and not narrow[:, cqt.midis > 72.5].any()
          and abs(narrow[:, ::2].sum() - 13.0) < 1e-2)
    mags = cqt.transform(sine(440.0, cqt.n_fft))
    chroma = matrix @ mags
    check("an A4 sine folds onto pitch class A",
          int(np.argmax(chroma)) == 9 and chroma[9] > 20 * np.delete(chroma, 9).max())


def test_peaks() -> None:
    print("peak helpers")
    x = np.arange(9, dtype=np.float64)
    parabola = 5.0 - (x - 4.3) ** 2
    position, height = parabolic_peak(parabola, 4)
    check("parabolic_peak finds the exact vertex of a sampled parabola",
          abs(position - 4.3) < 1e-9 and abs(height - 5.0) < 1e-9, f"{position:.4f}, {height:.4f}")
    check("at either end it returns the sample itself",
          parabolic_peak(parabola, 0) == (0.0, float(parabola[0]))
          and parabolic_peak(parabola, 8) == (8.0, float(parabola[8])))
    check("three equal points return the middle one",
          parabolic_peak(np.array([2.0, 2.0, 2.0]), 1) == (1.0, 2.0))
    position, _ = parabolic_peak(np.array([0.0, 1.0, 5.0]), 1)
    check("on a point that is not a peak the offset is still limited to half a bin",
          abs(position - 1.0) == 0.5)

    values = np.array([0, 3, 1, 1, 4, 4, 2, 5, 0, 0.5, 0], dtype=np.float64)
    check("local_peak_indices finds each peak, and the first sample of a plateau",
          list(local_peak_indices(values)) == [1, 4, 7, 9])
    check("peaks at or below the floor are left out",
          list(local_peak_indices(values, floor=3.0)) == [4, 7])
    check("fewer than three values have no interior peak",
          local_peak_indices(np.array([1.0, 5.0])).size == 0)
    check("a monotonic run has no peak (the ends are never peaks)",
          local_peak_indices(np.arange(10.0)).size == 0)


def test_tuning(cqt: ConstantQ) -> None:
    print("estimate_tuning")
    n = cqt.n_fft
    check("the wrong number of bins gives 0", estimate_tuning(cqt, np.ones(5)) == 0.0)
    check("an all-zero frame gives 0",
          estimate_tuning(cqt, np.zeros(cqt.n_bins, dtype=np.float32)) == 0.0)
    check("a flat frame (no peaks) gives 0",
          estimate_tuning(cqt, np.ones(cqt.n_bins, dtype=np.float32)) == 0.0)
    results = {}
    for cents in (0.0, 20.0, -30.0, 45.0):
        freq = 440.0 * 2 ** (cents / 1200.0)
        results[cents] = estimate_tuning(cqt, cqt.transform(sine(freq, n)))
    worst = max(abs(results[c] - c) for c in results)
    check("a detuned A4 is measured to within 5 cents (0, +20, -30, +45)",
          worst < 5.0, ", ".join(f"{c:+.0f}->{v:+.1f}" for c, v in results.items()))
    flat = estimate_tuning(cqt, cqt.transform(sine(432.0, n)), reference=432.0)
    check("the reference pitch is honoured: 432 Hz against A=432 is in tune",
          abs(flat) < 3.0, f"{flat:+.1f} cents")
    chord = sum(sine(f * 2 ** (15 / 1200.0), n, level=0.3) for f in (261.626, 329.628, 391.995))
    got = estimate_tuning(cqt, cqt.transform(chord.astype(np.float32)))
    check("a chord 15 cents sharp is measured as a whole",
          abs(got - 15.0) < 5.0, f"{got:+.1f} cents")


def _geometric_sum(alpha: np.ndarray, length: int) -> np.ndarray:
    """sum over n = 0..length-1 of exp(i * alpha * n)."""
    denominator = np.sin(alpha / 2.0)
    small = np.abs(denominator) < 1e-12
    value = (np.exp(1j * alpha * (length - 1) / 2.0) * np.sin(alpha * length / 2.0)
             / np.where(small, 1.0, denominator))
    return np.where(small, length + 0j, value)


def closed_form_kernels(cqt: ConstantQ) -> tuple[np.ndarray, np.ndarray]:
    """The same kernels ConstantQ builds, without a full-size FFT per bin.

    An atom is a Hann window times a complex exponential, and a Hann window is three
    complex exponentials, so its spectrum is three geometric sums. Only the bins near
    the atom's frequency are evaluated.
    """
    n_fft, rate = cqt.n_fft, cqt.sample_rate
    half = n_fft // 2 + 1
    starts = np.zeros(cqt.n_bins, dtype=np.int64)
    slices = []
    for index, freq in enumerate(cqt.frequencies):
        length = max(16, min(int(np.ceil(cqt.q * rate / freq)), n_fft))
        offset = n_fft - length if cqt.align == "right" else (n_fft - length) // 2
        centre = int(freq * n_fft / rate)
        reach = int(np.ceil(12 * n_fft / length)) + 4
        k = np.arange(max(0, centre - reach), min(half, centre + reach + 1))
        theta = 2 * np.pi * (freq / rate - k / n_fft)
        phi = 2 * np.pi / (length + 1)
        window_sum = (0.5 * _geometric_sum(theta, length)
                      - 0.25 * np.exp(1j * phi) * _geometric_sum(theta + phi, length)
                      - 0.25 * np.exp(-1j * phi) * _geometric_sum(theta - phi, length))
        spectrum = np.exp(-2j * np.pi * k * offset / n_fft) * window_sum / length
        magnitude = np.abs(spectrum)
        significant = np.nonzero(magnitude > magnitude.max() * cqt.threshold)[0]
        lo, hi = int(significant[0]), int(significant[-1]) + 1
        starts[index] = k[lo]
        slices.append(np.conj(spectrum[lo:hi]))
    kernels = np.zeros((cqt.n_bins, max(s.size for s in slices)), dtype=np.complex64)
    for index, kernel in enumerate(slices):
        kernels[index, : kernel.size] = kernel
    return starts, kernels


def test_closed_form() -> None:
    print("kernels against their closed form")
    worst = 0.0
    same_layout = True
    for align, bins, n_fft in (("right", 96, 16384), ("centre", 24, 8192), ("right", 24, 32768)):
        cqt = ConstantQ(RATE, bins_per_octave=bins, n_fft=n_fft, align=align)
        starts, kernels = closed_form_kernels(cqt)
        if kernels.shape != cqt._kernels.shape or not np.array_equal(starts, cqt._starts):
            same_layout = False
            continue
        worst = max(worst, float(np.abs(kernels - cqt._kernels).max()))
    check("every stored kernel starts on the bin, and has the width, the closed form gives",
          same_layout)
    check("... and the same values, to float32 precision",
          same_layout and worst < 1e-6, f"largest difference {worst:.1e}")


def main() -> int:
    cqt = ConstantQ(RATE)
    test_layout(cqt)
    test_bins(cqt)
    test_transform(cqt)
    test_alignment()
    test_chroma_matrix(cqt)
    test_peaks()
    test_tuning(cqt)
    test_closed_form()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
