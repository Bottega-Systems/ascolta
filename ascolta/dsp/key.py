"""Musical key detection by chroma-profile correlation.

Uses the Krumhansl-Kessler key profiles: listeners rate how well each pitch class "fits"
a key, and correlating a long-term chroma average against all 24 rotations of those
profiles is the standard, well-behaved way to name a key.

The chroma average is exponentially decayed rather than reset, so the readout follows a
modulation within a few seconds instead of being anchored to the first bar it heard.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .notes import pitch_class_name

MAJOR_PROFILE = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
)
MINOR_PROFILE = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
)

#: Number of sharps (+) or flats (-) in each major key, index = tonic pitch class.
_MAJOR_ACCIDENTALS = {0: 0, 7: 1, 2: 2, 9: 3, 4: 4, 11: 5, 6: 6, 1: -5, 8: -4, 3: -3, 10: -2, 5: -1}


@dataclass(frozen=True)
class KeyEstimate:
    tonic: int = -1
    is_minor: bool = False
    correlation: float = 0.0
    confidence: float = 0.0

    @property
    def valid(self) -> bool:
        return self.tonic >= 0

    @property
    def uses_flats(self) -> bool:
        if not self.valid:
            return False
        relative_major = (self.tonic + 3) % 12 if self.is_minor else self.tonic
        return _MAJOR_ACCIDENTALS.get(relative_major, 0) < 0

    @property
    def name(self) -> str:
        """e.g. 'F#m' or 'Bb'."""
        if not self.valid:
            return ""
        root = pitch_class_name(self.tonic, flats=self.uses_flats)
        return f"{root}m" if self.is_minor else root

    @property
    def long_name(self) -> str:
        if not self.valid:
            return ""
        root = pitch_class_name(self.tonic, flats=self.uses_flats)
        return f"{root} {'minor' if self.is_minor else 'major'}"


class KeyAnalyzer:
    def __init__(self, half_life_seconds: float = 8.0, minimum_energy: float = 1e-4) -> None:
        self.half_life = float(half_life_seconds)
        self.minimum_energy = float(minimum_energy)
        self._accumulator = np.zeros(12, dtype=np.float64)
        self._observations = 0
        self._estimate = KeyEstimate()
        self._profiles = self._build_profiles()

    @staticmethod
    def _build_profiles() -> np.ndarray:
        """24 x 12 matrix of z-scored, rotated key profiles."""
        rows = []
        for profile in (MAJOR_PROFILE, MINOR_PROFILE):
            centred = (profile - profile.mean()) / profile.std()
            for rotation in range(12):
                rows.append(np.roll(centred, rotation))
        return np.asarray(rows)

    def reset(self) -> None:
        self._accumulator[:] = 0.0
        self._observations = 0
        self._estimate = KeyEstimate()

    @property
    def estimate(self) -> KeyEstimate:
        return self._estimate

    @property
    def chroma(self) -> np.ndarray:
        total = self._accumulator.sum()
        if total <= 0:
            return np.zeros(12, dtype=np.float32)
        return (self._accumulator / total).astype(np.float32)

    def push(self, chroma: np.ndarray, dt: float) -> KeyEstimate:
        if chroma.size != 12:
            return self._estimate
        energy = float(chroma.sum())
        if energy < self.minimum_energy:
            return self._estimate

        decay = 0.5 ** (dt / max(0.1, self.half_life))
        self._accumulator *= decay
        self._accumulator += chroma / energy
        self._observations += 1

        if self._observations < 8:
            return self._estimate

        return self._evaluate()

    def _evaluate(self) -> KeyEstimate:
        vector = self._accumulator
        centred = vector - vector.mean()
        norm = np.linalg.norm(centred)
        if norm <= 1e-9:
            return self._estimate

        correlations = self._profiles @ (centred / norm) / np.sqrt(12.0)
        best = int(np.argmax(correlations))
        best_value = float(correlations[best])

        ranked = np.sort(correlations)[::-1]
        margin = float(ranked[0] - ranked[1])
        confidence = float(np.clip(best_value * 0.8 + margin * 3.0, 0.0, 1.0))

        self._estimate = KeyEstimate(
            tonic=best % 12,
            is_minor=best >= 12,
            correlation=best_value,
            confidence=confidence,
        )
        return self._estimate
