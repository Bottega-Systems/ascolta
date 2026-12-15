"""Real-time spectrum analyzer: log-spaced bands with ballistics."""

from __future__ import annotations

import numpy as np


class SpectrumAnalyzer:
    """Folds an FFT into musical (log-spaced) bands with attack/release smoothing.

    Ballistics matter as much as the maths here: raw FFT frames flicker badly, so bands
    rise almost instantly and fall slowly, the way a hardware analyzer behaves, with a
    separate slower peak-hold marker on top.
    """

    def __init__(
        self,
        sample_rate: int,
        n_fft: int = 4096,
        bands: int = 31,
        f_low: float = 25.0,
        f_high: float = 20000.0,
        floor_db: float = -78.0,
        ceiling_db: float = 0.0,
        tilt_db_per_octave: float = 3.0,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.n_fft = int(n_fft)
        self.bands = int(bands)
        self.floor_db = float(floor_db)
        self.ceiling_db = float(ceiling_db)

        self.window = np.hanning(self.n_fft).astype(np.float32)
        # Coherent gain of the window, so a full-scale sine reads 0 dBFS at its peak bin.
        self._scale = 2.0 / float(self.window.sum())
        # A band is a *sum* of power over bins, and a window spreads a sine over several:
        # for Hann their total is 1.5 times the peak bin. Dividing by that equivalent
        # noise bandwidth makes a band read the power in it, so the sine still reads 0.
        weights = self.window.astype(np.float64)
        self._enbw = float(self.n_fft * np.sum(weights**2) / np.sum(weights) ** 2)
        self.bin_frequencies = np.fft.rfftfreq(self.n_fft, 1.0 / self.sample_rate)

        nyquist = self.sample_rate / 2.0
        f_high = min(f_high, nyquist * 0.98)
        f_low = max(10.0, min(f_low, f_high / 4))
        self.edges = np.geomspace(f_low, f_high, self.bands + 1)
        self.centres = np.sqrt(self.edges[:-1] * self.edges[1:])

        self._band_slices = self._build_slices()
        # A gentle upward tilt makes real music look level rather than bass-heavy.
        octaves = np.log2(np.maximum(self.centres, 1.0) / 1000.0)
        self._tilt = (octaves * tilt_db_per_octave).astype(np.float32)

        self.values = np.zeros(self.bands, dtype=np.float32)  # normalised 0..1
        self.peaks = np.zeros(self.bands, dtype=np.float32)
        self._peak_age = np.zeros(self.bands, dtype=np.float32)
        self.db = np.full(self.bands, self.floor_db, dtype=np.float32)

    def _build_slices(self) -> list[tuple[int, int]]:
        slices: list[tuple[int, int]] = []
        n_bins = self.bin_frequencies.size
        for index in range(self.bands):
            lo = int(np.searchsorted(self.bin_frequencies, self.edges[index], "left"))
            hi = int(np.searchsorted(self.bin_frequencies, self.edges[index + 1], "right"))
            if hi <= lo:
                # Band narrower than the FFT resolution: use the nearest single bin.
                nearest = int(
                    np.clip(np.abs(self.bin_frequencies - self.centres[index]).argmin(), 0, n_bins - 1)
                )
                lo, hi = nearest, nearest + 1
            slices.append((lo, min(hi, n_bins)))
        return slices

    def reset(self) -> None:
        self.values[:] = 0.0
        self.peaks[:] = 0.0
        self._peak_age[:] = 0.0
        self.db[:] = self.floor_db

    def analyse(
        self,
        samples: np.ndarray,
        dt: float = 1.0 / 60.0,
        attack: float = 0.0035,
        release: float = 0.22,
        peak_hold: float = 1.1,
        peak_fall: float = 0.55,
    ) -> np.ndarray:
        """Process one window and return normalised band values in 0..1."""
        if samples.shape[0] != self.n_fft:
            return self.values

        spectrum = np.abs(np.fft.rfft(samples * self.window)) * self._scale
        power = np.square(spectrum) / self._enbw

        raw = np.empty(self.bands, dtype=np.float32)
        for index, (lo, hi) in enumerate(self._band_slices):
            raw[index] = power[lo:hi].sum()

        db = 10.0 * np.log10(raw + 1e-12) + self._tilt
        self.db = db.astype(np.float32)

        span = max(1e-6, self.ceiling_db - self.floor_db)
        target = np.clip((db - self.floor_db) / span, 0.0, 1.0).astype(np.float32)

        rising = target > self.values
        alpha_up = 1.0 - np.exp(-dt / max(1e-4, attack))
        alpha_down = 1.0 - np.exp(-dt / max(1e-4, release))
        alpha = np.where(rising, alpha_up, alpha_down).astype(np.float32)
        self.values += (target - self.values) * alpha

        held = self.values >= self.peaks
        self.peaks = np.where(held, self.values, self.peaks)
        self._peak_age = np.where(held, 0.0, self._peak_age + dt)
        falling = self._peak_age > peak_hold
        if falling.any():
            self.peaks[falling] -= dt / max(1e-3, peak_fall)
            np.maximum(self.peaks, self.values, out=self.peaks)
        np.clip(self.peaks, 0.0, 1.0, out=self.peaks)

        return self.values

    def band_label(self, index: int) -> str:
        centre = self.centres[index]
        if centre >= 1000:
            return f"{centre / 1000:.1f}k".replace(".0k", "k")
        return f"{centre:.0f}"
