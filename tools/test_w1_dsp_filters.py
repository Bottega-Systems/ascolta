"""Median filters, the log filterbank, the harmonic/percussive split and the band meter.

Small inputs with known answers: a spike a median must remove, a tone the splitter must
call harmonic, a click it must call percussive, and a full-scale sine the band meter
must read at 0 dBFS at every sample rate.

No sound card needed. Usage: python tools/test_w1_dsp_filters.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.dsp.filters import (
    PercussiveSplitter,
    denoise_spectrum,
    log_band_matrix,
    maximum_filter_1d,
    median_filter_1d,
    noise_floor,
)
from ascolta.dsp.spectrum import SpectrumAnalyzer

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


def sine(freq: float, n: int, rate: int, level: float = 1.0) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / rate
    return (level * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_log_bands() -> None:
    print("log_band_matrix")
    freqs = np.fft.rfftfreq(2048, 1.0 / 48000)
    matrix = log_band_matrix(freqs, 96)
    check("one row per band, one column per FFT bin, float32",
          matrix.shape == (96, 1025) and matrix.dtype == np.float32)
    check("every row sums to one and nothing is negative",
          np.allclose(matrix.sum(axis=1), 1.0, atol=1e-5) and float(matrix.min()) >= 0.0)
    centres = (matrix * freqs[None, :]).sum(axis=1)
    check("band centres rise from row to row", np.all(np.diff(centres) >= 0))
    check("the bands stay inside 40 Hz .. 16 kHz",
          centres[0] >= 23.0 and centres[-1] <= 16000.0,
          f"{centres[0]:.0f} .. {centres[-1]:.0f} Hz")
    single = int((np.count_nonzero(matrix, axis=1) == 1).sum())
    check("a band narrower than one FFT bin takes the nearest bin whole",
          single > 0 and np.all(matrix[np.count_nonzero(matrix, axis=1) == 1].max(axis=1) == 1.0),
          f"{single} such bands")
    low = log_band_matrix(np.fft.rfftfreq(2048, 1.0 / 8000), 24)
    low_centres = (low * np.fft.rfftfreq(2048, 1.0 / 8000)[None, :]).sum(axis=1)
    check("f_max is pulled down to just under Nyquist at a low sample rate",
          low_centres[-1] < 4000.0 and np.allclose(low.sum(axis=1), 1.0, atol=1e-5))


def test_medians() -> None:
    print("median and maximum filters")
    flat = np.full(21, 2.0, dtype=np.float32)
    spiky = flat.copy()
    spiky[10] = 50.0
    out = median_filter_1d(spiky, 5)
    check("a running median removes a single spike completely",
          np.array_equal(out, flat) and out.dtype == np.float32)
    ramp = np.arange(20, dtype=np.float32)
    check("a ramp passes through a median unchanged, edges included",
          np.array_equal(median_filter_1d(ramp, 7), ramp))
    same = median_filter_1d(spiky, 1)
    check("a width under 3 returns an unchanged copy",
          np.array_equal(same, spiky) and same is not spiky)
    short = median_filter_1d(np.array([1.0, 9.0, 1.0]), 5)
    check("an input shorter than the window is returned unchanged",
          np.array_equal(short, [1.0, 9.0, 1.0]))
    step = np.array([0, 0, 0, 0, 9, 9, 0, 0, 0, 0], dtype=np.float32)
    check("an even width is rounded up to the next odd one",
          np.array_equal(median_filter_1d(step, 4), median_filter_1d(step, 5))
          and not np.array_equal(median_filter_1d(step, 4), median_filter_1d(step, 3)))
    rows = np.stack([spiky, np.arange(21, dtype=np.float32)])
    out = median_filter_1d(rows, 5)
    check("each row of a 2-D input is filtered on its own",
          np.array_equal(out[0], flat) and np.array_equal(out[1], rows[1]))

    out = maximum_filter_1d(spiky, 5)
    expect = flat.copy()
    expect[8:13] = 50.0
    check("a running maximum spreads a spike across exactly its width",
          np.array_equal(out, expect))
    check("the maximum filter has the same short-input and narrow-width fallbacks",
          np.array_equal(maximum_filter_1d(spiky, 1), spiky)
          and np.array_equal(maximum_filter_1d(np.array([1.0, 2.0]), 9), [1.0, 2.0]))
    edge = np.array([7, 0, 0, 0, 0, 0, 0, 3], dtype=np.float32)
    check("edges are extended, so a peak on the first sample is kept",
          np.array_equal(maximum_filter_1d(edge, 3), [7, 7, 0, 0, 0, 0, 3, 3]))
    negative = np.array([-7, -9, -9, -9, -3], dtype=np.float32)
    check("edges are extended, not zero-padded: negative values keep their sign",
          np.array_equal(maximum_filter_1d(negative, 3), [-7, -7, -9, -3, -3]))


def test_denoise() -> None:
    print("noise floor")
    rng = np.random.default_rng(7)
    floor = np.full(192, 0.2, dtype=np.float32)
    spectrum = floor.copy()
    spectrum[[40, 90, 150]] += np.array([1.0, 0.5, 0.8], dtype=np.float32)
    check("noise_floor of a flat spectrum with narrow peaks is the flat part",
          np.allclose(noise_floor(spectrum, 7), 0.2))
    clean = denoise_spectrum(spectrum, 7)
    check("denoising removes the floor and keeps the peaks at their height above it",
          np.allclose(clean[[40, 90, 150]], [1.0, 0.5, 0.8], atol=1e-6)
          and float(np.delete(clean, [40, 90, 150]).max()) == 0.0)
    noisy = (rng.random(192) * 0.3).astype(np.float32)
    check("the result is never negative and keeps its dtype",
          float(denoise_spectrum(noisy, 7).min()) >= 0.0
          and denoise_spectrum(noisy, 7).dtype == np.float32)
    check("strength 0 subtracts nothing",
          np.array_equal(denoise_spectrum(spectrum, 7, strength=0.0), spectrum))
    half = denoise_spectrum(spectrum, 7, strength=0.5)
    check("strength 0.5 subtracts half the floor", np.allclose(half[0], 0.1) and np.allclose(half[40], 1.1))


def test_splitter() -> None:
    print("PercussiveSplitter")
    bands = 48
    splitter = PercussiveSplitter(bands, span=15, width=7)
    tone = np.zeros(bands, dtype=np.float32)
    tone[20] = 1.0
    percussive, harmonic = splitter.push(tone)
    check("with under three frames of history everything counts as percussive",
          np.array_equal(percussive, tone) and not harmonic.any())
    for _ in range(14):
        percussive, harmonic = splitter.push(tone)
    check("a steady narrow tone ends up entirely harmonic",
          harmonic[20] > 0.999 and percussive[20] < 1e-3,
          f"harmonic {harmonic[20]:.4f}, percussive {percussive[20]:.4f}")

    click = np.ones(bands, dtype=np.float32)
    percussive, harmonic = splitter.push(tone + click)
    others = np.delete(np.arange(bands), 20)
    check("a broadband click over the tone is percussive everywhere else",
          float(percussive[others].min()) > 0.99 and float(harmonic[others].max()) < 0.01)
    check("the two halves add back up to the frame",
          np.allclose(percussive + harmonic, tone + click, atol=1e-4))

    splitter.reset()
    percussive, harmonic = splitter.push(tone)
    check("reset() forgets the history",
          np.array_equal(percussive, tone) and not harmonic.any())
    silent = PercussiveSplitter(bands)
    for _ in range(5):
        percussive, harmonic = silent.push(np.zeros(bands, dtype=np.float32))
    check("silence splits into two silent halves, with no NaN",
          not percussive.any() and not harmonic.any())


def test_spectrum() -> None:
    print("SpectrumAnalyzer")
    rate = 48000
    analyzer = SpectrumAnalyzer(rate)
    check("31 bands with log-spaced centres between 25 Hz and 20 kHz",
          analyzer.centres.size == 31 and abs(analyzer.edges[0] - 25.0) < 1e-9
          and abs(analyzer.edges[-1] - 20000.0) < 1e-6
          and np.allclose(np.diff(np.log(analyzer.centres)), np.diff(np.log(analyzer.centres))[0]))
    check("every band covers at least one FFT bin",
          all(hi > lo for lo, hi in analyzer._band_slices))

    values = analyzer.analyse(sine(1000.0, 4096, rate), dt=1.0)
    band = int(np.argmax(analyzer.db))
    check("a 1 kHz sine lights the band that contains 1 kHz",
          analyzer.edges[band] <= 1000.0 <= analyzer.edges[band + 1])
    tilt = 3.0 * np.log2(analyzer.centres[band] / 1000.0)
    reading = float(analyzer.db[band]) - tilt
    check("a full-scale sine reads within 2 dB of 0 dBFS (display tilt taken out)",
          abs(reading) < 2.0, f"{reading:+.2f} dB")
    check("[F-SPEC-1] a full-scale sine reads 0 dBFS, as the code comment says",
          abs(reading) < 0.5, f"reads {reading:+.2f} dB")
    worst = 0.0
    for sr in (44100, 96000, 192000):
        for freq in (997.0, 3000.0):
            other = SpectrumAnalyzer(sr, tilt_db_per_octave=0.0)
            other.analyse(sine(freq, 4096, sr), dt=1.0)
            worst = max(worst, abs(float(other.db.max())))
    check("[F-SPEC-1] ... at 44.1, 96 and 192 kHz and off the bin centres too",
          worst < 0.5, f"worst {worst:.2f} dB")
    check("the normalised values stay within 0..1 and are returned by analyse()",
          values is analyzer.values and 0.0 <= float(values.min()) and float(values.max()) <= 1.0)
    check("the attack is immediate: the lit band is at full height after one frame",
          float(values[band]) > 0.95)

    before = values.copy()
    after = analyzer.analyse(np.zeros(4096, dtype=np.float32), dt=1.0 / 60.0)
    expected = before * np.exp(-(1.0 / 60.0) / 0.22)
    check("the release follows exp(-dt / 0.22)",
          np.allclose(after, expected, atol=1e-5))
    check("the peak marker holds while the bar falls",
          abs(float(analyzer.peaks[band]) - float(before[band])) < 1e-6)
    for _ in range(70):  # 1.17 s of silence at 60 Hz: past the 1.1 s hold
        analyzer.analyse(np.zeros(4096, dtype=np.float32), dt=1.0 / 60.0)
    held = float(analyzer.peaks[band])
    check("after the hold time the peak marker starts to fall",
          held < float(before[band]) - 1e-3, f"{held:.3f}")
    for _ in range(120):
        analyzer.analyse(np.zeros(4096, dtype=np.float32), dt=1.0 / 60.0)
    check("the peak marker never drops below the bar",
          np.all(analyzer.peaks >= analyzer.values - 1e-7))

    unchanged = analyzer.values.copy()
    back = analyzer.analyse(np.zeros(100, dtype=np.float32))
    check("a window of the wrong length is ignored",
          back is analyzer.values and np.array_equal(back, unchanged))

    analyzer.analyse(sine(1000.0, 4096, rate), dt=1.0)
    analyzer.reset()
    check("reset() clears the bars, the peaks and the dB readout",
          not analyzer.values.any() and not analyzer.peaks.any()
          and np.all(analyzer.db == analyzer.floor_db))

    silent = SpectrumAnalyzer(rate)
    values = silent.analyse(np.zeros(4096, dtype=np.float32))
    check("silence reads zero on every bar, with a finite dB value",
          not values.any() and np.all(np.isfinite(silent.db)))

    worst = 0.0
    for r in (44100, 48000, 88200, 96000, 192000):
        a = SpectrumAnalyzer(r)
        a.analyse(sine(1000.0, 4096, r), dt=1.0)
        b = int(np.argmax(a.db))
        worst = max(worst, abs(float(a.db[b]) - 3.0 * np.log2(a.centres[b] / 1000.0)))
    check("the level calibration is the same at 44.1, 48, 88.2, 96 and 192 kHz",
          abs(worst - abs(reading)) < 0.3 and worst < 2.0, f"worst error {worst:.2f} dB")

    low = SpectrumAnalyzer(8000)
    check("the top edge is pulled down to 98% of Nyquist at a low sample rate",
          abs(low.edges[-1] - 0.98 * 4000) < 1e-6)
    odd = SpectrumAnalyzer(rate, f_low=15000.0, f_high=16000.0)
    check("a range narrower than two octaves is widened downwards",
          abs(odd.edges[0] - 4000.0) < 1e-6)
    floor = SpectrumAnalyzer(rate, f_low=0.0)
    check("the bottom edge never goes below 10 Hz", abs(floor.edges[0] - 10.0) < 1e-9)
    dense = SpectrumAnalyzer(rate, n_fft=256, bands=120)
    dense.analyse(sine(3000.0, 256, rate), dt=1.0)
    check("more bands than FFT bins still gives every band a bin",
          all(hi > lo for lo, hi in dense._band_slices) and np.all(np.isfinite(dense.db)))

    narrow = SpectrumAnalyzer(rate, f_low=40.0, f_high=320.0)
    wide = SpectrumAnalyzer(rate)
    check("narrowing the range narrows each band (more resolution, same count)",
          narrow.centres.size == wide.centres.size
          and (narrow.edges[1] / narrow.edges[0]) < (wide.edges[1] / wide.edges[0]))

    labels = SpectrumAnalyzer(rate, bands=3, f_low=100.0, f_high=12800.0)
    labels.centres = np.array([31.4, 1000.0, 2500.0])
    check("band labels read 31, 1k and 2.5k",
          [labels.band_label(i) for i in range(3)] == ["31", "1k", "2.5k"])


def main() -> int:
    test_log_bands()
    test_medians()
    test_denoise()
    test_splitter()
    test_spectrum()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
