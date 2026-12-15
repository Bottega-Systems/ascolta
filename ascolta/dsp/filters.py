"""Shared spectral clean-up: log filterbanks, median filters, harmonic/percussive split.

The theme running through this module is that *music is structured and noise is not*.
A played note is narrow in frequency and long in time. A drum hit is wide in frequency
and short in time. Broadband hiss is wide in frequency and long in time, and nothing at
all is both narrow and short. Two median filters -- one along time, one along frequency
-- separate those cases cheaply and without any training, which is why this idea
(Fitzgerald 2010) turns up in every serious analyser.

Medians rather than means throughout, deliberately: a mean is dragged upwards by the
very peaks we are trying to measure the floor *between*, so subtracting a local mean
subtracts part of the signal. A median ignores them.
"""

from __future__ import annotations

import numpy as np


def log_band_matrix(
    freqs: np.ndarray, n_bands: int, f_min: float = 40.0, f_max: float = 16000.0
) -> np.ndarray:
    """Triangular filterbank on a log frequency axis, rows summing to one.

    Onset detection does not want 1025 linear FFT bins: the top half of them describe
    cymbal wash in enormous detail while the octave that carries the kick drum gets
    three. Folding onto ~100 log-spaced bands costs one small matrix multiply and makes
    every octave count the same.
    """
    n_bands = int(n_bands)
    f_max = min(float(f_max), float(freqs[-1]) * 0.99)
    edges = np.geomspace(max(1.0, f_min), f_max, n_bands + 2)
    matrix = np.zeros((n_bands, freqs.size), dtype=np.float32)

    for index in range(n_bands):
        low, centre, high = edges[index], edges[index + 1], edges[index + 2]
        rising = (freqs - low) / max(1e-9, centre - low)
        falling = (high - freqs) / max(1e-9, high - centre)
        triangle = np.maximum(0.0, np.minimum(rising, falling))
        total = float(triangle.sum())
        if total > 0:
            matrix[index] = triangle / total
        else:
            # Narrower than one FFT bin (happens at the bottom): take the nearest.
            matrix[index, int(np.argmin(np.abs(freqs - centre)))] = 1.0
    return matrix


def median_filter_1d(values: np.ndarray, width: int) -> np.ndarray:
    """Running median along the last axis, edges extended.

    Used to estimate what a spectrum would look like *without* its peaks.
    """
    width = int(width) | 1
    if width < 3 or values.shape[-1] < width:
        return values.copy()
    padded = np.pad(values, ((0, 0),) * (values.ndim - 1) + ((width // 2, width // 2),),
                    mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, width, axis=-1)
    return np.median(windows, axis=-1).astype(values.dtype)


def maximum_filter_1d(values: np.ndarray, width: int) -> np.ndarray:
    """Running maximum along the last axis, edges extended."""
    width = int(width) | 1
    if width < 3 or values.shape[-1] < width:
        return values.copy()
    padded = np.pad(values, ((0, 0),) * (values.ndim - 1) + ((width // 2, width // 2),),
                    mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, width, axis=-1)
    return windows.max(axis=-1).astype(values.dtype)


def noise_floor(values: np.ndarray, width: int) -> np.ndarray:
    """Estimated broadband floor under a spectrum, from a wide running median."""
    return median_filter_1d(values[None, :], width)[0]


def denoise_spectrum(
    values: np.ndarray, width: int, strength: float = 1.0
) -> np.ndarray:
    """Subtract the local median floor, keeping only what stands above it.

    Everything a sustained noise source contributes is, by construction, part of the
    floor: hiss, room tone, cymbal wash and reverb tail are all locally flat across
    frequency. A partial from a played note is not, so it survives.
    """
    floor = noise_floor(values, width)
    return np.maximum(values - floor * float(strength), 0.0).astype(values.dtype)


class PercussiveSplitter:
    """Streaming harmonic/percussive separation over a short rolling history.

    Keeps the last `span` band vectors and compares two smoothed views of the newest
    one: the median across *time* (what has been sounding for a while -- the harmonic
    part) and the median across *frequency* (what is broadband right now -- the
    percussive part). A soft Wiener-style mask built from the two splits the frame.

    The time median is causal, using only frames already seen. A centred window would
    separate slightly better but would put the whole onset envelope half a window
    behind the audio, which shows up directly as a beat lamp that flashes late.

    `span` wants to be comfortably longer than a drum hit and comfortably shorter than
    a musical phrase; a third of a second is the usual choice and measurably the right
    one here. Too short is the failure that matters: a kick with a 0.4 s decay looks
    perfectly *sustained* to a 0.1 s window, so the splitter files the loudest thing in
    the rhythm section under "harmonic" and throws it away.
    """

    def __init__(self, n_bands: int, span: int = 31, width: int = 7) -> None:
        self.n_bands = int(n_bands)
        self.span = int(span)
        self.width = int(width) | 1
        self._history = np.zeros((self.span, self.n_bands), dtype=np.float32)
        self._filled = 0
        self._cursor = 0

    def reset(self) -> None:
        self._history[:] = 0.0
        self._filled = 0
        self._cursor = 0

    def push(self, bands: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Add a frame; return (percussive, harmonic) versions of it."""
        self._history[self._cursor] = bands
        self._cursor = (self._cursor + 1) % self.span
        self._filled = min(self._filled + 1, self.span)

        if self._filled < 3:
            # Not enough history to judge yet; treat everything as percussive rather
            # than inventing a harmonic estimate out of two frames.
            return bands.copy(), np.zeros_like(bands)

        harmonic = np.median(self._history[: self._filled], axis=0)
        percussive = median_filter_1d(bands[None, :], self.width)[0]

        h2 = harmonic.astype(np.float32) ** 2
        p2 = percussive.astype(np.float32) ** 2
        denominator = h2 + p2 + 1e-9
        return (bands * (p2 / denominator), bands * (h2 / denominator))
