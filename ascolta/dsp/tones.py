"""Multi-tone detection: pull individual notes out of polyphonic audio.

A spectrum peak is not a note -- a single piano note produces a dozen peaks, and the
octave and fifth above a fundamental are the loudest of them. Deciding "which peaks are
notes someone played" is the job here.

Because the CQT is logarithmic in frequency, a harmonic series lands at *fixed bin
offsets* regardless of pitch (the octave is always +bins_per_octave, the fifth always
+bins_per_octave*log2(3)). That turns harmonic summation into a handful of shifted
adds, so the whole thing costs microseconds.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .cqt import ConstantQ, local_peak_indices, parabolic_peak
from .filters import denoise_spectrum
from .notes import freq_to_midi, note_name

#: Weight per harmonic. Falls off faster than 1/h so a strong octave partial cannot
#: outvote a real fundamental.
HARMONIC_WEIGHTS = (1.0, 0.55, 0.42, 0.30, 0.24, 0.18, 0.14, 0.11)


@dataclass(frozen=True)
class DetectedNote:
    midi: int
    frequency: float
    cents: float
    strength: float  # 0..1 relative to the strongest note in the frame

    @property
    def name(self) -> str:
        return note_name(self.midi)

    @property
    def pitch_class(self) -> int:
        return self.midi % 12

    @property
    def octave(self) -> int:
        return self.midi // 12 - 1

    def label(self, show_cents: bool = False) -> str:
        if not show_cents:
            return self.name
        return f"{self.name}{self.cents:+.0f}"


class ToneDetector:
    def __init__(
        self,
        cqt: ConstantQ,
        max_notes: int = 8,
        sensitivity: float = 0.5,
        reference: float = 440.0,
        magnitude_gate: float = 0.06,
        min_midi: int = 28,
        floor_strength: float = 1.0,
    ) -> None:
        self.cqt = cqt
        self.max_notes = int(max_notes)
        self.sensitivity = float(sensitivity)
        self.reference = float(reference)
        #: How much of the estimated noise floor to subtract. 1.0 removes all of it.
        self.floor_strength = float(floor_strength)
        #: Roughly a minor third: wide enough to average over the gaps between
        #: partials, narrow enough that the floor still tracks the spectral envelope.
        self._floor_width = int(cqt.bins_per_octave // 4) | 1
        #: A candidate must have real energy at its own frequency, not just at its
        #: harmonics -- otherwise C4+C5 also "explains" a phantom C3 an octave below.
        self.magnitude_gate = float(magnitude_gate)
        #: E1, the lowest note a bass guitar produces. Below this is almost always
        #: kick drum or rumble rather than a played pitch.
        self.min_midi = int(min_midi)
        self._offsets = self._harmonic_offsets()
        self._salience = np.zeros(cqt.n_bins, dtype=np.float32)

    def _harmonic_offsets(self) -> list[tuple[int, float]]:
        offsets: list[tuple[int, float]] = []
        for index, weight in enumerate(HARMONIC_WEIGHTS):
            harmonic = index + 1
            shift = int(round(self.cqt.bins_per_octave * np.log2(harmonic)))
            offsets.append((shift, weight))
        return offsets

    def clean(self, magnitudes: np.ndarray) -> np.ndarray:
        """Remove the broadband floor, leaving only narrow spectral features.

        Hiss, cymbal wash, reverb tail and room tone are all locally flat across
        frequency: over a few semitones they have no shape. A played note is the
        opposite -- a partial occupies a couple of bins and nothing either side. So
        subtracting a *median* taken over roughly a minor third removes the noise
        almost entirely while barely touching the partials, and it is the median
        rather than a mean that makes this true, since a mean over a window containing
        a peak is raised by that peak and subtracts part of the note along with the
        noise.
        """
        return denoise_spectrum(magnitudes, self._floor_width, self.floor_strength)

    def salience(self, magnitudes: np.ndarray) -> np.ndarray:
        """Harmonic-sum salience: energy attributable to a fundamental at each bin."""
        n = magnitudes.size
        total = np.zeros(n, dtype=np.float32)
        for shift, weight in self._offsets:
            if shift == 0:
                total += magnitudes * weight
            elif shift < n:
                total[: n - shift] += magnitudes[shift:] * weight
        return total

    def detect(
        self,
        magnitudes: np.ndarray,
        tuning_cents: float = 0.0,
        denoise: bool = True,
    ) -> list[DetectedNote]:
        """Notes in this frame. Pass `denoise=False` if `clean()` was already applied."""
        if magnitudes.size != self.cqt.n_bins:
            return []
        if float(magnitudes.max()) < 1e-4:
            return []

        # Everything downstream works on the denoised spectrum, including the "does
        # this candidate have energy of its own" gate. Gating against the raw
        # magnitudes would measure the noise sitting at that frequency as if it were
        # evidence for a note there.
        if denoise:
            magnitudes = self.clean(magnitudes)
        peak_magnitude = float(magnitudes.max())
        if peak_magnitude <= 0:
            return []

        salience = self.salience(magnitudes)
        self._salience = salience
        ceiling = float(salience.max())
        if ceiling <= 0:
            return []

        # sensitivity 0 -> only the most obvious notes; 1 -> everything plausible.
        threshold = ceiling * float(np.interp(self.sensitivity, [0.0, 1.0], [0.35, 0.04]))
        peaks = local_peak_indices(salience, floor=threshold)
        if peaks.size == 0:
            return []

        gate = peak_magnitude * self.magnitude_gate
        candidates: list[tuple[float, float, float]] = []  # (midi, freq, strength)
        for index in peaks:
            # Reject subharmonic ghosts: no energy of its own, no note.
            neighbourhood = magnitudes[max(0, int(index) - 1) : int(index) + 2]
            if float(neighbourhood.max()) < gate:
                continue
            position, height = parabolic_peak(salience, int(index))
            frequency = self.cqt.bin_frequency(position)
            midi = freq_to_midi(frequency, self.reference) - tuning_cents / 100.0
            if midi < self.min_midi - 0.5:
                continue
            if midi < 48 and not self._has_harmonic_support(magnitudes, int(index), gate):
                # Low transients (kick drums, thumps) have a fundamental and almost
                # nothing above it; a played bass note has a harmonic series.
                continue
            candidates.append((midi, frequency, height))

        candidates.sort(key=lambda item: item[2], reverse=True)

        chosen: list[DetectedNote] = []
        used: set[int] = set()
        for midi, frequency, height in candidates:
            rounded = int(round(midi))
            if rounded in used:
                continue
            if abs(midi - rounded) > 0.45:  # closer to the crack than to a note
                continue
            # In the bass, adjacent semitones are nearly always one smeared transient
            # rather than a cluster someone played.
            if rounded < 48 and any(abs(rounded - other) <= 1 for other in used):
                continue
            used.add(rounded)
            chosen.append(
                DetectedNote(
                    midi=rounded,
                    frequency=float(frequency),
                    cents=float((midi - rounded) * 100.0),
                    strength=float(height / ceiling),
                )
            )
            if len(chosen) >= self.max_notes:
                break

        chosen = _suppress_harmonics(chosen)
        chosen.sort(key=lambda note: note.midi)
        return chosen


    def _has_harmonic_support(
        self, magnitudes: np.ndarray, index: int, gate: float, needed: int = 2
    ) -> bool:
        found = 0
        for shift, _weight in self._offsets[1:5]:  # harmonics 2..5
            position = index + shift
            if position >= magnitudes.size:
                break
            window = magnitudes[max(0, position - 1) : position + 2]
            if window.size and float(window.max()) >= gate * 0.4:
                found += 1
                if found >= needed:
                    return True
        return False


class NoteTracker:
    """Smooths the note readout across frames.

    Frame-by-frame detection is inherently jumpy: a note near the threshold flickers in
    and out, and a cymbal crash briefly manufactures a handful of pitches. Requiring a
    note to survive a couple of frames before it appears, and holding it for a moment
    after it stops being detected, turns a twitching list into a readable one without
    adding meaningful latency.
    """

    def __init__(
        self,
        attack_frames: int = 2,
        release_seconds: float = 0.28,
        max_notes: int = 8,
    ) -> None:
        self.attack_frames = int(attack_frames)
        self.release_seconds = float(release_seconds)
        self.max_notes = int(max_notes)
        self._tracks: dict[int, dict] = {}

    def reset(self) -> None:
        self._tracks.clear()

    def update(self, detected: list[DetectedNote], now: float) -> list[DetectedNote]:
        seen: set[int] = set()
        for note in detected:
            seen.add(note.midi)
            track = self._tracks.get(note.midi)
            if track is None:
                self._tracks[note.midi] = {
                    "hits": 1,
                    "strength": note.strength,
                    "cents": note.cents,
                    "frequency": note.frequency,
                    "last_seen": now,
                }
            else:
                track["hits"] = min(track["hits"] + 1, self.attack_frames + 4)
                # Ease the reported values so the cents figure does not jitter.
                track["strength"] = 0.55 * track["strength"] + 0.45 * note.strength
                track["cents"] = 0.6 * track["cents"] + 0.4 * note.cents
                track["frequency"] = note.frequency
                track["last_seen"] = now

        for midi in list(self._tracks):
            if midi in seen:
                continue
            track = self._tracks[midi]
            if now - track["last_seen"] > self.release_seconds:
                del self._tracks[midi]
            else:
                track["strength"] *= 0.75
                track["hits"] = max(0, track["hits"] - 1)

        established = [
            DetectedNote(
                midi=midi,
                frequency=track["frequency"],
                cents=track["cents"],
                strength=track["strength"],
            )
            for midi, track in self._tracks.items()
            if track["hits"] >= self.attack_frames
        ]
        established.sort(key=lambda note: note.strength, reverse=True)
        established = established[: self.max_notes]
        established.sort(key=lambda note: note.midi)
        return established


def _suppress_harmonics(notes: list[DetectedNote]) -> list[DetectedNote]:
    """Drop notes that are plausibly just partials of a stronger, lower note."""
    if len(notes) < 2:
        return notes
    ordered = sorted(notes, key=lambda note: note.strength, reverse=True)
    keep: list[DetectedNote] = []
    for note in ordered:
        redundant = False
        for stronger in keep:
            if note.midi <= stronger.midi:
                continue
            interval = note.midi - stronger.midi
            # 12 = octave, 19 = octave+fifth, 24 = two octaves, 28 = +major third
            if interval in (12, 19, 24, 28, 31, 36) and note.strength < stronger.strength * 0.5:
                redundant = True
                break
        if not redundant:
            keep.append(note)
    return keep


