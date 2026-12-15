"""Tempo (BPM) estimation from a spectral-flux onset envelope.

Pipeline, all in numpy:

1. Short FFTs at a fixed hop are folded onto ~96 log-spaced bands.
2. Each frame is split into percussive and harmonic parts, and only the percussive part
   is kept. Tempo is carried by drums; sustained instruments contribute energy that
   swells across a bar rather than landing on a beat, and letting them into the
   envelope makes the tracker follow the arrangement instead of the rhythm.
3. Half-wave-rectified differences across time give an onset-strength envelope --
   energy that is *appearing* is what a listener hears as an attack.
4. Autocorrelating a window of that envelope reveals its periodicity, and every lag in
   the search range is scored by how well it explains the *whole* metrical hierarchy,
   not just by how tall its own peak is.
5. A short history of estimates is smoothed so the readout does not flicker.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from .filters import PercussiveSplitter, log_band_matrix, maximum_filter_1d


#: How much better a rival has to be before the readout changes tempo. Applied to the
#: score, so 1.25 means "beat the standing answer by a quarter or leave it alone".
SWITCH_MARGIN = 1.25

#: A band whose percussive energy is this small a fraction of the loudest band's total
#: energy (about -50 dB) is leakage and rounding residue, not a drum. Whitening divides every band by
#: its own running maximum, which would otherwise scale that residue up to full size.
WHITEN_FLOOR = 3e-3

#: The tallest onset in the envelope has to reach this, or there is nothing to time. A
#: real drum hit scores about 200; a steady tone or a held chord leaves residue under 12.
#: The estimator rescales the envelope to 1.0, so without this floor it finds a "pulse"
#: in that residue and reports it with full confidence.
MIN_ONSET_PEAK = 20.0

#: With no onsets to time, confidence is multiplied by this on every call (the analyser
#: calls about twice a second), and the reading is dropped once it falls under
#: FADE_CLEAR. From 0.9 that unlocks in about 2.5 s and clears in about 7 s (14 calls).
FADE_PER_CALL = 0.85
FADE_CLEAR = 0.1

#: A reading is locked above this confidence (with enough history).
LOCK_CONFIDENCE = 0.45


@dataclass
class TempoEstimate:
    bpm: float = 0.0
    confidence: float = 0.0
    beat_phase: float = 0.0  # 0..1 position within the current beat
    beat_period: float = 0.0  # seconds
    locked: bool = False


class OnsetTracker:
    """Maintains the onset-strength envelope at a fixed frame rate."""

    def __init__(self, sample_rate: int, window: int = 2048, hop: int = 512,
                 history_seconds: float = 12.0, n_bands: int = 96) -> None:
        self.sample_rate = int(sample_rate)
        self.window_size = int(window)
        self.hop = int(hop)
        self.frame_rate = self.sample_rate / self.hop
        self.window = np.hanning(self.window_size).astype(np.float32)
        self.n_bands = int(n_bands)

        freqs = np.fft.rfftfreq(self.window_size, 1.0 / self.sample_rate)
        self._bands = log_band_matrix(freqs, self.n_bands)
        self._splitter = PercussiveSplitter(self.n_bands)

        self._previous: np.ndarray | None = None
        self._floor: np.ndarray | None = None
        self._level = 0.0
        capacity = max(64, int(history_seconds * self.frame_rate))
        self.envelope: deque[float] = deque(maxlen=capacity)
        self.frame_index = 0

    def reset(self) -> None:
        self._previous = None
        self._floor = None
        self._level = 0.0
        self._splitter.reset()
        self.envelope.clear()
        self.frame_index = 0

    def push(self, frame: np.ndarray) -> float:
        """Add one analysis frame (window_size samples) and return its onset strength.

        Three things happen before the difference is taken, each removing a different
        way for non-rhythmic material to fake an onset:

        * the spectrum is folded onto log bands, so one loud octave cannot outvote the
          rest of the range simply by owning more FFT bins;
        * the frame is split harmonic/percussive and only the percussive half is kept,
          so a pad swelling underneath the drums stops contributing;
        * each band is divided by its own decaying running maximum, so a quiet hi-hat
          counts as much as a loud kick.

        The difference is then taken against the *maximum* over neighbouring bands of
        the previous frame rather than against the previous frame directly. A vibrato
        or a slow detune drifts a partial from one band into the next, which looks
        exactly like a new onset in the band it arrives in; comparing against the
        neighbourhood makes that drift free (Boeck & Widmer's SuperFlux).
        """
        if frame.shape[0] != self.window_size:
            return 0.0
        spectrum = np.abs(np.fft.rfft(frame * self.window)).astype(np.float32)
        bands = self._bands @ spectrum
        percussive, _harmonic = self._splitter.push(bands)

        if self._floor is None:
            self._floor = percussive + 1e-6
        else:
            # Decay towards the current frame, but jump straight up on a rise.
            self._floor *= 0.94
            np.maximum(self._floor, percussive, out=self._floor)

        # How loud the loudest band has lately been, forgetting over about a second.
        self._level = max(self._level * 0.99, float(bands.max()))
        whitened = percussive / (self._floor + WHITEN_FLOOR * self._level + 1e-6)
        compressed = np.log1p(whitened * 8.0)

        if self._previous is None:
            self._previous = compressed
            self.envelope.append(0.0)
            self.frame_index += 1
            return 0.0

        reference = maximum_filter_1d(self._previous[None, :], 3)[0]
        difference = compressed - reference
        self._previous = compressed
        strength = float(np.maximum(difference, 0.0).sum())
        self.envelope.append(strength)
        self.frame_index += 1
        return strength

    def array(self) -> np.ndarray:
        return np.asarray(self.envelope, dtype=np.float32)


class TempoAnalyzer:
    def __init__(
        self,
        frame_rate: float,
        min_bpm: float = 60.0,
        max_bpm: float = 200.0,
        preferred_bpm: float = 120.0,
        history: int = 12,
    ) -> None:
        self.frame_rate = float(frame_rate)
        self.min_bpm = float(min_bpm)
        self.max_bpm = float(max_bpm)
        self.preferred_bpm = float(preferred_bpm)
        self._history: deque[float] = deque(maxlen=history)
        self._last = TempoEstimate()
        #: Running average of the autocorrelation itself. Averaging the *evidence*
        #: rather than a series of independent guesses is what stops the readout
        #: hopping between a tempo and its neighbours.
        self._accumulated: np.ndarray | None = None
        self._observations = 0
        #: Last *raw* choice. The reported BPM is a smoothed median of the history, so
        #: comparing a new candidate against that instead would compare it against a
        #: number that may sit between two metrical levels and match neither.
        self._chosen = 0.0

    def reset(self) -> None:
        self._history.clear()
        self._last = TempoEstimate()
        self._accumulated = None
        self._observations = 0
        self._chosen = 0.0

    @property
    def last(self) -> TempoEstimate:
        return self._last

    def _fade(self) -> TempoEstimate:
        """No pulse in the envelope: let the standing reading die away.

        Holding the last estimate unchanged would leave the readout locked, with high
        confidence, on a tempo that stopped when the drums did, for as long as
        pulseless material follows. Each call (about every half second) takes a
        fraction off the confidence, which unlocks the readout within a few seconds;
        once it is nearly gone the tracker starts afresh, so new drums are not
        averaged with the old ones.
        """
        last = self._last
        if last.bpm <= 0.0:
            return last
        confidence = last.confidence * FADE_PER_CALL
        if confidence < FADE_CLEAR:
            self.reset()
            return self._last
        self._last = TempoEstimate(
            bpm=last.bpm,
            confidence=confidence,
            beat_phase=last.beat_phase,
            beat_period=last.beat_period,
            locked=last.locked and confidence > LOCK_CONFIDENCE,
        )
        return self._last

    def analyse(self, envelope: np.ndarray) -> TempoEstimate:
        minimum_frames = int(self.frame_rate * 4.0)
        if envelope.size < minimum_frames:
            return self._last

        signal = envelope.astype(np.float64)
        # Remove the slow-moving floor so loud passages do not dominate the correlation.
        smoothed = _moving_average(signal, int(self.frame_rate * 0.5) | 1)
        signal = np.maximum(signal - smoothed, 0.0)
        if signal.max() < MIN_ONSET_PEAK:
            return self._fade()
        signal /= signal.max()

        current = _autocorrelate(signal)
        if current.size < 4:
            return self._last

        # Blend this frame's evidence into the running one.
        # The envelope grows for its first 12 s and the autocorrelation grows with it.
        # The evidence so far still describes the same lags, so keep it: restarting here
        # would make every reading in that stretch a fresh single-shot estimate.
        if self._accumulated is None:
            self._accumulated = current.copy()
        else:
            shared = min(self._accumulated.size, current.size)
            blended = current.copy()
            blended[:shared] = 0.78 * self._accumulated[:shared] + 0.22 * current[:shared]
            self._accumulated = blended
        self._observations += 1
        autocorr = self._accumulated

        min_lag = max(2, int(round(60.0 * self.frame_rate / self.max_bpm)))
        max_lag = min(autocorr.size - 2, int(round(60.0 * self.frame_rate / self.min_bpm)))
        if max_lag <= min_lag:
            return self._last

        # Score *every* lag in range rather than only the tallest few peaks. The
        # correct beat frequently is not the tallest peak, so peak-picking first and
        # judging afterwards throws the right answer away before it can be considered.
        lags = np.arange(min_lag, max_lag + 1)
        salience = _metrical_salience(autocorr, lags)
        bpms = 60.0 * self.frame_rate / lags
        scores = salience * _tempo_prior(bpms, self.preferred_bpm)
        if scores.max() <= 0:
            return self._last

        scored: list[tuple[float, float, float]] = []  # (bpm, score, salience)
        for index in _top_candidates(scores, count=5):
            lag = int(lags[index])
            period = _refine_lag(autocorr, lag)
            candidate_bpm = 60.0 * self.frame_rate / max(1e-6, period)
            # The refined lag can land a hair past the end of the range (59.89 BPM for
            # a true 60): allow a little slack so a tempo at the edge is not discarded.
            if not self.min_bpm * 0.98 <= candidate_bpm <= self.max_bpm * 1.02:
                continue
            score = float(scores[index]) * (0.4 + 0.6 * _comb_score(signal, period))
            scored.append((candidate_bpm, score, float(salience[index])))

        if not scored:
            return self._last

        scored.sort(key=lambda item: item[1], reverse=True)
        best_bpm, best_score, best_peak = scored[0]

        # How far clear the winner is of the best rival at a *different* metrical
        # level. On four-to-the-floor this is large; on sparse material where the
        # half-time and the dotted pulse are nearly as well supported it is not, and
        # the readout should say so rather than present a coin toss as a fact.
        separation = 1.0
        if len(scored) >= 2 and best_score > 0:
            separation = float(
                np.clip((best_score - scored[1][1]) / best_score, 0.0, 1.0)
            )

        # Hold the reading unless a rival is clearly better. Music almost never changes
        # tempo, so when two metrical levels are within a few per cent of each other
        # the honest report is "still the one I said, and I am not certain" -- not a
        # number that reshuffles every half second. Confidence carries the doubt; the
        # digits stay put.
        if self._chosen > 0:
            for candidate_bpm, score, support in scored:
                if abs(np.log2(candidate_bpm / self._chosen)) >= 0.03:
                    continue
                if score * SWITCH_MARGIN >= best_score:
                    best_bpm, best_score, best_peak = candidate_bpm, score, support
                break
        # Changing metrical level is a new answer, not a data point to be averaged with
        # the old one. Blending a half-time reading into a beat-level one produces a
        # BPM that is not a pulse in the recording at all -- 68 and 103 average to 85,
        # and 85 is simply not in the music.
        if self._chosen > 0 and abs(np.log2(best_bpm / self._chosen)) >= 0.03:
            self._history.clear()
        self._chosen = best_bpm

        self._history.append(best_bpm)
        stable = _stable_median(self._history)

        period_frames = 60.0 * self.frame_rate / stable
        phase, _strength = _beat_phase(signal, period_frames)

        # Confidence blends three things: how much periodicity there is at all, how
        # settled the recent history is, and how decisively this candidate beat the
        # others. Agreement alone is not enough -- a tracker that picks the same wrong
        # metrical level every time is perfectly self-consistent, and reporting a lock
        # on that basis is how a readout ends up confidently wrong.
        agreement = 0.0
        if len(self._history) >= 3:
            values = np.asarray(self._history, dtype=np.float64)
            spread = float(np.std(np.log2(values / max(1e-6, stable))))
            agreement = float(np.clip(1.0 - spread * 12.0, 0.0, 1.0))
        confidence = float(
            np.clip(
                (0.30 * best_peak + 0.40 * agreement + 0.30 * min(1.0, separation * 3.0)),
                0.0,
                1.0,
            )
        )

        self._last = TempoEstimate(
            bpm=float(stable),
            confidence=confidence,
            beat_phase=float(phase),
            beat_period=60.0 / stable,
            locked=confidence > LOCK_CONFIDENCE and len(self._history) >= 4,
        )
        return self._last


def _moving_average(values: np.ndarray, width: int) -> np.ndarray:
    if width < 3 or values.size < width:
        return np.zeros_like(values)
    kernel = np.ones(width) / width
    padded = np.pad(values, width // 2, mode="edge")
    return np.convolve(padded, kernel, mode="valid")[: values.size]


def _autocorrelate(signal: np.ndarray) -> np.ndarray:
    """Biased autocorrelation via FFT, normalised to 1.0 at lag 0.

    Biased (divide by the frame count) rather than unbiased (divide by the number of
    overlapping samples) on purpose. The unbiased estimator scales lag L by n/(n-L),
    which reaches 1.4x at the far end of the range -- harmless when you only look at
    one lag, but this scorer sums four multiples of each candidate, so the slower
    candidates get their whole family inflated and win comparisons they should lose.
    """
    n = signal.size
    size = 1 << int(np.ceil(np.log2(2 * n)))
    spectrum = np.fft.rfft(signal - signal.mean(), size)
    correlation = np.fft.irfft(spectrum * np.conj(spectrum), size)[:n]
    if correlation[0] > 0:
        correlation /= correlation[0]
    return correlation


def _tempo_prior(bpms: np.ndarray, preferred: float) -> np.ndarray:
    """Log-normal weighting; humans hear tempo on a log scale centred near 120 BPM."""
    octaves = np.log2(np.maximum(bpms, 1.0) / preferred)
    return np.exp(-0.5 * (octaves / 0.9) ** 2)


def _top_candidates(scores: np.ndarray, count: int) -> list[int]:
    order = np.argsort(scores)[::-1]
    chosen: list[int] = []
    for index in order:
        if len(chosen) >= count:
            break
        if all(abs(int(index) - other) > 2 for other in chosen):
            chosen.append(int(index))
    return chosen


#: (multiple of the beat, weight). A beat is not an isolated periodicity -- it is the
#: level of a hierarchy, and the levels above it are the half-bar and the bar. Duple
#: multiples get the larger weights because the overwhelming majority of the material
#: this analyser will ever see is in four.
_METRICAL_WEIGHTS: tuple[tuple[int, float], ...] = (
    (1, 1.00),
    (2, 0.65),
    (3, 0.30),
    (4, 0.45),
)


def _metrical_salience(autocorr: np.ndarray, lags: np.ndarray) -> np.ndarray:
    """How well each lag explains the metrical structure, not just its own peak.

    A dotted-eighth delay -- three notes in the space of four, which producers use
    constantly -- puts a genuinely strong pulse in the autocorrelation at three
    quarters of the beat. Judged on peak height alone it can easily win, and the
    readout lands on 4/3 of the real tempo.

    Summing the autocorrelation at *integer multiples* of a candidate settles it. The
    real beat's multiples are the two-beat and the bar, both of which are strongly
    self-similar in almost any music. The dotted pulse's multiples land at 1.5 and 2.25
    beats: the first is a real subdivision, but nothing whatsoever repeats every 2.25
    beats, so its sum comes up short however tall its own peak is.
    """
    # A beat that is not a whole number of frames puts its peak between two lags, and
    # the multiples fall between lags too (150 BPM is 37.5 frames: 0.48 at 37 and at
    # 38, against 0.93 at the whole-number 75). A lag that is half a frame out is
    # 0.5 * m frames out at its m-th multiple, so each multiple reads the tallest value
    # within that distance. Otherwise a tempo is marked down for where it falls on the
    # grid, and the reading drops to a whole-frame sub-multiple that is not in the audio.
    positive = np.maximum(autocorr, 0.0)
    total = np.zeros(lags.size, dtype=np.float64)
    weights = np.zeros(lags.size, dtype=np.float64)
    for multiple, weight in _METRICAL_WEIGHTS:
        reach = (multiple + 1) // 2
        nearby = positive.copy()
        for shift in range(1, reach + 1):
            np.maximum(nearby[shift:], positive[:-shift], out=nearby[shift:])
            np.maximum(nearby[:-shift], positive[shift:], out=nearby[:-shift])
        positions = np.rint(lags * multiple).astype(np.int64)
        valid = positions < autocorr.size
        if not valid.any():
            continue
        total[valid] += weight * nearby[positions[valid]]
        weights[valid] += weight
    return total / np.maximum(weights, 1e-9)


def _refine_lag(autocorr: np.ndarray, lag: int) -> float:
    if lag <= 0 or lag >= autocorr.size - 1:
        return float(lag)
    left, centre, right = autocorr[lag - 1], autocorr[lag], autocorr[lag + 1]
    denominator = left - 2 * centre + right
    if abs(denominator) < 1e-12:
        return float(lag)
    return float(lag + np.clip(0.5 * (left - right) / denominator, -0.5, 0.5))


def _comb_score(signal: np.ndarray, period: float) -> float:
    """How well onsets line up with a pulse train of the given period.

    Scores on-beat energy *relative to off-beat energy*. Taking the on-beat mean alone
    rewards any period that happens to land on loud frames, which is why a half-time or
    triplet reading could win: it hits the same strong onsets, just fewer of them.
    """
    if period < 2 or period >= signal.size / 2:
        return 0.0
    positions = np.arange(0, signal.size, period)
    if positions.size < 3:
        return 0.0

    # Try every whole-frame phase of the grid. A fixed handful of offsets (the old
    # twelve) is a gap of 8 frames at 60 BPM, wide enough to step clean over a one-frame
    # click and score a perfect pulse train at nothing.
    # Each look takes the tallest of three neighbouring frames, because a period that is
    # not a whole number of frames puts the events on alternate sides of the grid.
    signal = np.maximum(signal, np.maximum(np.roll(signal, 1), np.roll(signal, -1)))
    offsets = np.arange(0.0, period, 1.0)[:, None]
    on_beat = np.clip((positions[None, :] + offsets).astype(int), 0, signal.size - 1)
    # Half a period away is the strongest place to look for a competing pulse.
    off_beat = np.clip(
        (positions[None, :] + offsets + period / 2).astype(int), 0, signal.size - 1
    )
    contrast = signal[on_beat].mean(axis=1) - 0.55 * signal[off_beat].mean(axis=1)
    return max(0.0, float(contrast.max()))


def _beat_phase(signal: np.ndarray, period_frames: float) -> tuple[float, float]:
    """Phase of the beat grid (0..1) at the newest frame, plus alignment strength."""
    if period_frames < 2 or signal.size < period_frames * 2:
        return 0.0, 0.0
    angles = 2 * np.pi * np.arange(signal.size) / period_frames
    # Weight recent frames more; tempo drifts and the newest bar is what we display.
    weights = np.exp(np.linspace(-2.0, 0.0, signal.size))
    weighted = signal * weights
    real = float(np.sum(weighted * np.cos(angles)))
    imaginary = float(np.sum(weighted * np.sin(angles)))
    magnitude = np.hypot(real, imaginary)
    total = float(np.sum(weighted)) + 1e-9
    reference = np.arctan2(imaginary, real)
    current = 2 * np.pi * (signal.size - 1) / period_frames
    phase = ((current - reference) / (2 * np.pi)) % 1.0
    return phase, magnitude / total


def _stable_median(history) -> float:
    values = np.asarray(history, dtype=np.float64)
    if values.size == 0:
        return 0.0
    median = float(np.median(values))
    # Ignore octave-jumped outliers when averaging around the median.
    close = values[np.abs(np.log2(values / median)) < 0.15]
    return float(np.mean(close)) if close.size else median
