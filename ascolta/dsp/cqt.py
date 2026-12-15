"""Constant-Q transform with pre-computed sparse spectral kernels.

Why not a plain FFT: at 48 kHz a 4096-point FFT has 11.7 Hz bins, but the gap between
E2 (82.4 Hz) and F2 (87.3 Hz) is 4.9 Hz -- a linear FFT simply cannot separate low notes
without an enormous window, while wasting resolution up high. The constant-Q transform
(Brown & Puckette 1992) gives every bin the same *relative* bandwidth, so each bin lands
on a musical interval.

Implementation notes:

* Each bin's temporal atom is a windowed complex exponential of length N_k = Q*fs/f_k.
  The atoms are transformed once at construction, thresholded, and stored as narrow
  slices -- an atom is a narrow-band signal, so its spectrum is nearly all zeros.
* Atoms longer than the analysis window are clamped to it. Rather than failing on the
  bottom octave this degrades gracefully to whatever resolution the window supports
  (at n_fft = 32768 / 48 kHz that is 1.46 Hz, still under a semitone at C1).
* Only the positive-frequency half of each kernel is kept, so a real-input `rfft` of the
  audio can be reused for the spectrum analyzer as well.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .notes import freq_to_midi, midi_to_freq


@dataclass(frozen=True)
class CQTSpec:
    sample_rate: int
    f_min: float
    bins_per_octave: int
    n_bins: int
    n_fft: int


class ConstantQ:
    """Maps an `n_fft` real spectrum onto logarithmically spaced musical bins."""

    def __init__(
        self,
        sample_rate: int,
        f_min: float = 32.703,  # C1
        octaves: int = 8,
        bins_per_octave: int = 24,
        n_fft: int = 32768,
        threshold: float = 0.0045,
        align: str = "centre",
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.bins_per_octave = int(bins_per_octave)
        self.n_fft = int(n_fft)
        self.threshold = float(threshold)
        #: Where each bin's atom sits inside the analysis buffer -- see `_build_kernels`.
        self.align = "right" if align == "right" else "centre"

        nyquist = self.sample_rate / 2.0
        n_bins = int(octaves * bins_per_octave)
        # Trim any bin that would sit above Nyquist (with a little headroom).
        while n_bins > 12 and f_min * 2 ** ((n_bins - 1) / bins_per_octave) > nyquist * 0.95:
            n_bins -= 1

        self.n_bins = n_bins
        self.f_min = float(f_min)
        self.frequencies = f_min * 2.0 ** (np.arange(n_bins) / bins_per_octave)
        self.midis = np.array(
            [freq_to_midi(f, 440.0) for f in self.frequencies], dtype=np.float64
        )
        # Q for a filter bank whose -3 dB bandwidths just touch.
        self.q = 1.0 / (2.0 ** (1.0 / bins_per_octave) - 1.0)

        self._starts, self._kernels = self._build_kernels()
        self._width = self._kernels.shape[1]
        self._gather = self._starts[:, None] + np.arange(self._width)[None, :]
        np.clip(self._gather, 0, self.n_fft // 2, out=self._gather)

    @property
    def spec(self) -> CQTSpec:
        return CQTSpec(
            self.sample_rate, self.f_min, self.bins_per_octave, self.n_bins, self.n_fft
        )

    def _build_kernels(self) -> tuple[np.ndarray, np.ndarray]:
        """Spectral kernels, one per bin.

        Each bin needs a different amount of *time*: constant-Q means a bin's atom is
        `Q * fs / f` samples long, so at 96 bins/octave a bin at C6 is resolved from
        0.13 s of audio while one at C2 needs the better part of two seconds. They all
        live inside the same buffer, and where they sit in it decides how current each
        bin's reading is.

        Centred is the conventional choice and it costs latency for nothing. A 0.13 s
        atom in the middle of a 1.37 s buffer ignores the newest 0.6 s entirely, so a
        high partial is reported from audio that is half a window old even though the
        time to resolve it had already passed. Right-aligned, every bin reads the most
        recent audio it can justify: the treble becomes nearly immediate and only the
        bass stays slow, which is both correct and how a hardware analyser behaves.

        Right-aligned kernels must be transformed *without* an outer window over the
        buffer, or its taper lands exactly on top of them and scales them to nothing.
        There is no loss in dropping it: every atom already carries its own Hanning.
        """
        half = self.n_fft // 2 + 1
        starts = np.zeros(self.n_bins, dtype=np.int64)
        slices: list[np.ndarray] = []
        width = 0

        for index, freq in enumerate(self.frequencies):
            length = int(np.ceil(self.q * self.sample_rate / freq))
            length = max(16, min(length, self.n_fft))

            n = np.arange(length)
            window = np.hanning(length + 2)[1:-1]
            atom = np.zeros(self.n_fft, dtype=np.complex128)
            if self.align == "right":
                offset = self.n_fft - length
            else:
                offset = (self.n_fft - length) // 2
            atom[offset : offset + length] = (
                window * np.exp(2j * np.pi * freq * n / self.sample_rate) / length
            )

            spectrum = np.fft.fft(atom)[:half]
            magnitude = np.abs(spectrum)
            peak = magnitude.max()
            if peak <= 0:
                slices.append(np.zeros(1, dtype=np.complex128))
                continue

            significant = np.nonzero(magnitude > peak * self.threshold)[0]
            lo, hi = int(significant[0]), int(significant[-1]) + 1
            starts[index] = lo
            kernel = np.conj(spectrum[lo:hi])
            slices.append(kernel)
            width = max(width, kernel.size)

        kernels = np.zeros((self.n_bins, width), dtype=np.complex64)
        for index, kernel in enumerate(slices):
            kernels[index, : kernel.size] = kernel
        return starts, kernels

    @property
    def kernel_density(self) -> float:
        """Fraction of a dense kernel matrix actually stored (diagnostics)."""
        return self._kernels.shape[1] / float(self.n_fft // 2 + 1)

    def transform_spectrum(self, spectrum: np.ndarray) -> np.ndarray:
        """CQT magnitudes from a pre-computed `rfft` of n_fft windowed samples.

        Scaled so that a full-scale sine sitting on a bin reads ~1.0.
        """
        gathered = spectrum[self._gather]
        raw = np.abs(np.einsum("ij,ij->i", gathered, self._kernels))
        return (raw * (4.0 / self.n_fft)).astype(np.float32)

    def transform(self, samples: np.ndarray, window: np.ndarray | None = None) -> np.ndarray:
        if samples.shape[0] != self.n_fft:
            raise ValueError(f"expected {self.n_fft} samples, got {samples.shape[0]}")
        data = samples if window is None else samples * window
        return self.transform_spectrum(np.fft.rfft(data).astype(np.complex64))

    def bin_frequency(self, position: float) -> float:
        """Frequency at a fractional bin index (for interpolated peaks)."""
        return float(self.f_min * 2.0 ** (position / self.bins_per_octave))

    def nearest_bin(self, freq: float) -> int:
        if freq <= 0:
            return 0
        position = self.bins_per_octave * np.log2(freq / self.f_min)
        return int(np.clip(round(position), 0, self.n_bins - 1))


def build_chroma_matrix(
    cqt: ConstantQ,
    tuning_cents: float = 0.0,
    reference: float = 440.0,
    min_midi: int = 36,
    max_midi: int = 96,
) -> np.ndarray:
    """Triangular fold from CQT bins to 12 pitch classes.

    Every bin contributes to the pitch class it is nearest, weighted by how close it is
    (a bin exactly on a semitone counts fully, one half-way between counts nothing).

    The default range is C2..C7. Below C2 a kick drum would inject its own pitch class
    into every chord, and above C7 there is little but cymbal wash and harmonics.
    """
    bins_per_semitone = cqt.bins_per_octave / 12.0
    midis = np.array(
        [freq_to_midi(f, reference) for f in cqt.frequencies]
    ) - tuning_cents / 100.0

    matrix = np.zeros((12, cqt.n_bins), dtype=np.float32)
    for index, midi in enumerate(midis):
        if not (min_midi - 0.5) <= midi <= (max_midi + 0.5):
            continue
        nearest = round(midi)
        distance = abs(midi - nearest) * bins_per_semitone  # in bins
        weight = max(0.0, 1.0 - distance / max(1.0, bins_per_semitone * 0.5))
        if weight > 0:
            matrix[int(nearest) % 12, index] = weight
    return matrix


def parabolic_peak(values: np.ndarray, index: int) -> tuple[float, float]:
    """Sub-bin peak position and height by fitting a parabola through 3 points."""
    if index <= 0 or index >= values.size - 1:
        return float(index), float(values[index])
    left, centre, right = (
        float(values[index - 1]),
        float(values[index]),
        float(values[index + 1]),
    )
    denominator = left - 2.0 * centre + right
    if abs(denominator) < 1e-12:
        return float(index), centre
    delta = 0.5 * (left - right) / denominator
    delta = max(-0.5, min(0.5, delta))
    return index + delta, centre - 0.25 * (left - right) * delta


def local_peak_indices(values: np.ndarray, floor: float = 0.0) -> np.ndarray:
    """Indices of strict local maxima above `floor`."""
    if values.size < 3:
        return np.empty(0, dtype=np.int64)
    interior = values[1:-1]
    mask = (interior > values[:-2]) & (interior >= values[2:]) & (interior > floor)
    return np.nonzero(mask)[0] + 1


def estimate_tuning(
    cqt: ConstantQ, magnitudes: np.ndarray, reference: float = 440.0
) -> float:
    """Global tuning offset in cents, in (-50, +50].

    Only *peak* bins are considered. Spectral leakage puts substantial energy in the
    bins either side of a partial, and including those would drag the estimate toward
    the half-semitone boundary.
    """
    if magnitudes.size != cqt.n_bins:
        return 0.0
    ceiling = float(magnitudes.max())
    if ceiling <= 0:
        return 0.0

    peaks = local_peak_indices(magnitudes, floor=ceiling * 0.12)
    if peaks.size == 0:
        return 0.0

    deviations = []
    weights = []
    for index in peaks:
        position, height = parabolic_peak(magnitudes, int(index))
        freq = cqt.bin_frequency(position)
        midi = freq_to_midi(freq, reference)
        deviations.append(midi - round(midi))
        weights.append(height)

    angles = 2 * np.pi * np.asarray(deviations)
    weight_array = np.asarray(weights)
    mean = np.arctan2(
        float(np.sum(weight_array * np.sin(angles))),
        float(np.sum(weight_array * np.cos(angles))),
    )
    return float(mean / (2 * np.pi) * 100.0)
