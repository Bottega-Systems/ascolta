"""High-resolution constant-Q analysis for the tuning scope.

The chord and note detectors run at 24 bins/octave, which is all they need. The scope
draws a *curve*, so it needs the shape between the notes as well as the peaks, and at 24
bins the trace is visibly under-sampled -- the spline rounds off peaks the transform had
already resolved.

Raising the bin count turns out to be nearly free: as bins/octave goes up each kernel
gets narrower in frequency (higher Q means a longer atom), so the total work stays flat.
Measured on this machine at 48 kHz:

    48 bins/octave, 0.68 s window -> 1.9 MB kernel, 1.17 ms
    96 bins/octave, 0.68 s window -> 1.9 MB kernel, 1.02 ms
    96 bins/octave, 1.37 s window -> 3.8 MB kernel, 2.35 ms   (FINE)

FINE sharpens only the low notes: an atom is Q*fs/f samples long, so above about 200 Hz
at 48 kHz it already fits the standard window and a bin is 18 cents wide in either mode.
Below that FINE relaxes the clamp, and the low end of the trace takes up to about 1.5 s to move.

Kernels take the best part of a second to build, so they are built on a throwaway thread
and adopted when ready; the scope shows its previous frame until then.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import numpy as np

from ..logging_setup import get_logger
from .cqt import ConstantQ
from .notes import A4_MIDI

log = get_logger("dsp.scope")

#: Angular sampling of the dial. 96 per octave is 12.5 cents per sample.
BINS_PER_OCTAVE = 96

#: Lowest note the scope covers, and how many octaves above it.
SCOPE_F_MIN = 32.703  # C1
SCOPE_OCTAVES = 8
SCOPE_BASE_MIDI = 24  # C1

#: Dynamic range of the trace, measured down from the loudest point of the frame.
DEFAULT_SPAN_DB = 42.0

#: Cap on the FINE window, so a 192 kHz stream cannot ask for a 3-second transform.
MAX_FINE_FFT = 131072

#: -3 dB (half power) width of a Hann window's response, in FFT bins of its own length.
HANN_HALF_POWER_BINS = 1.4382


@dataclass(frozen=True)
class ScopeFrame:
    """One high-resolution constant-Q frame, ready to be folded onto the dial."""

    magnitudes: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    bins_per_octave: int = BINS_PER_OCTAVE
    base_midi: int = SCOPE_BASE_MIDI
    window_seconds: float = 0.0
    resolution_cents: float = 0.0
    fine: bool = False
    building: bool = False
    #: Rate and window of the transform that made this frame (0 = not known).
    sample_rate: int = 0

    @property
    def valid(self) -> bool:
        return self.magnitudes.size > 0

    @property
    def octaves(self) -> int:
        return int(self.magnitudes.size // self.bins_per_octave)

    def octave_number(self, index: int) -> int:
        """Scientific octave number of the `index`-th octave block (C1 -> 1)."""
        return self.base_midi // 12 - 1 + index

    def resolution_at(self, midi: float) -> float:
        """Width in cents of the scope's bin at a pitch, where it has fallen to half power.

        Worked out from the length of the atom the transform really uses there, so it
        follows the window, the sample rate and the clamp. Above the clamp it is the same
        in standard and FINE.
        """
        if self.window_seconds <= 0 or self.sample_rate <= 0:
            return 0.0
        freq = 440.0 * 2.0 ** ((midi - A4_MIDI) / 12.0)
        n_fft = int(round(self.window_seconds * self.sample_rate))
        return bin_width_cents(freq, self.sample_rate, n_fft, self.bins_per_octave)


def bin_width_cents(
    freq: float, sample_rate: int, n_fft: int, bins_per_octave: int = BINS_PER_OCTAVE
) -> float:
    """-3 dB width, in cents, of a constant-Q bin at `freq` (same rules as ConstantQ).

    The atom is a Hann window `Q * fs / f` samples long, clamped to the window, and
    a Hann of length L is 1.44 * fs / L hertz wide at half power.
    """
    q = 1.0 / (2.0 ** (1.0 / bins_per_octave) - 1.0)
    length = max(16, min(int(np.ceil(q * sample_rate / freq)), int(n_fft)))
    half = 0.5 * HANN_HALF_POWER_BINS * sample_rate / length
    if half >= freq:
        return 0.0
    return float(1200.0 * np.log2((freq + half) / (freq - half)))


def fold_ring(frame: ScopeFrame, octave: int = 0) -> np.ndarray:
    """Collapse the constant-Q bins onto a single octave.

    `octave` 0 sums every octave together; 1..8 selects one. The result is indexed so
    that element 0 is C and the array spans exactly one turn of the dial.
    """
    bpo = frame.bins_per_octave
    if not frame.valid or bpo <= 0:
        return np.zeros(max(1, bpo), dtype=np.float32)

    magnitudes = frame.magnitudes
    ring = np.zeros(bpo, dtype=np.float64)
    for start in range(0, magnitudes.size, bpo):
        block = magnitudes[start : start + bpo]
        index = start // bpo
        if octave and frame.octave_number(index) != octave:
            continue
        ring[: block.size] += block
    return ring.astype(np.float32)


def normalise_ring(
    ring: np.ndarray,
    span_db: float = DEFAULT_SPAN_DB,
    silent: bool = False,
    floor_percentile: float = 40.0,
) -> np.ndarray:
    """Scale a folded ring to 0..1 for drawing.

    Both ends of the scale are taken from the frame itself. The top is its peak, because
    the scope is about the *shape* of the tuning pattern and a fixed ceiling would leave
    the trace collapsed at the hub in quiet passages.

    The bottom is a low percentile of the ring, which is a direct estimate of the
    "between the notes" level for this material -- the very thing that should read as a
    trough. A fixed span cannot do that job: dense music with a kick drum and seven
    harmonics per note sits well above any floor you would pick for a clean chord, and
    the trace fills the tube instead of showing petals.
    """
    if silent or ring.size == 0:
        return np.zeros(ring.size or 1, dtype=np.float32)
    if float(ring.max()) <= 1e-9:
        return np.zeros(ring.size, dtype=np.float32)

    db = 20.0 * np.log10(np.maximum(ring, 1e-12))
    ceiling = float(db.max())
    floor = float(np.percentile(db, np.clip(floor_percentile, 1.0, 90.0)))

    # Keep a sane range when the material is unusually flat or unusually peaky.
    span = float(np.clip(ceiling - floor, 9.0, max(12.0, span_db)))
    return np.clip((db - (ceiling - span)) / span, 0.0, 1.0).astype(np.float32)


def ring_position(midi: float, cents: float = 0.0) -> float:
    """Where a pitch sits around the dial, as a fraction of a turn (C at 0)."""
    return (((midi % 12) + cents / 100.0) % 12.0) / 12.0


class _KernelBuilder(threading.Thread):
    def __init__(self, sample_rate: int, n_fft: int) -> None:
        super().__init__(name=f"scope-kernel-{n_fft}", daemon=True)
        self.sample_rate = int(sample_rate)
        self.n_fft = int(n_fft)
        self.cqt: ConstantQ | None = None
        self.window: np.ndarray | None = None
        self.done = threading.Event()

    def run(self) -> None:
        started = time.perf_counter()
        try:
            cqt = ConstantQ(
                self.sample_rate,
                f_min=SCOPE_F_MIN,
                octaves=SCOPE_OCTAVES,
                bins_per_octave=BINS_PER_OCTAVE,
                n_fft=self.n_fft,
                align="right",
            )
            # No outer window: right-aligned atoms sit against the newest edge of the
            # buffer, which is exactly where a Hanning taper would erase them. Each
            # atom is windowed individually, so nothing is lost.
            window = None
        except Exception:
            log.exception("Scope kernel build failed (%d Hz, %d)", self.sample_rate,
                          self.n_fft)
            self.done.set()
            return

        self.cqt = cqt
        self.window = window
        self.done.set()
        log.info(
            "Scope kernel ready: %d Hz, %d-point (%.2f s), %d bins, %.1f MB, %.0f ms",
            self.sample_rate,
            self.n_fft,
            self.n_fft / self.sample_rate,
            cqt.n_bins,
            cqt._kernels.nbytes / 1e6,
            (time.perf_counter() - started) * 1000,
        )


class ScopeAnalyzer:
    """Produces :class:`ScopeFrame` objects, building kernels off the analysis thread."""

    def __init__(self) -> None:
        self._kernels: dict[tuple[int, int], _KernelBuilder] = {}
        self._buffers: dict[int, np.ndarray] = {}
        self._sample_rate = 0

    def reset(self) -> None:
        """Drop cached kernels (the stream's sample rate changed)."""
        self._kernels.clear()
        self._buffers.clear()

    @staticmethod
    def window_size(sample_rate: int, fine: bool, base: int) -> int:
        if not fine:
            return base
        return int(min(base * 2, MAX_FINE_FFT))

    def _builder(self, sample_rate: int, n_fft: int) -> _KernelBuilder:
        key = (sample_rate, n_fft)
        builder = self._kernels.get(key)
        if builder is None:
            builder = _KernelBuilder(sample_rate, n_fft)
            self._kernels[key] = builder
            builder.start()
            log.info("Building scope kernel for %d Hz / %d-point", sample_rate, n_fft)
        return builder

    def ready(self, sample_rate: int, n_fft: int) -> bool:
        builder = self._kernels.get((sample_rate, n_fft))
        return bool(builder and builder.done.is_set() and builder.cqt is not None)

    def analyse(
        self, ring, sample_rate: int, n_fft: int, fine: bool
    ) -> ScopeFrame | None:
        """Pull the newest window from `ring` and transform it.

        Returns a frame flagged `building` while the kernel is still being prepared, or
        None if there is not yet enough audio.
        """
        builder = self._builder(sample_rate, n_fft)
        if not (builder.done.is_set() and builder.cqt is not None):
            return ScopeFrame(building=True, fine=fine)

        cqt = builder.cqt
        window = builder.window
        buffer = self._buffers.get(n_fft)
        if buffer is None or buffer.shape[0] != n_fft:
            buffer = np.empty(n_fft, dtype=np.float32)
            self._buffers[n_fft] = buffer

        samples = ring.latest(n_fft, buffer)
        if samples is None:
            return None

        magnitudes = cqt.transform(samples, window)
        seconds = n_fft / float(sample_rate)
        frame = ScopeFrame(
            magnitudes=magnitudes,
            bins_per_octave=cqt.bins_per_octave,
            base_midi=SCOPE_BASE_MIDI,
            window_seconds=seconds,
            resolution_cents=0.0,
            fine=fine,
            sample_rate=int(sample_rate),
        )
        return frame
