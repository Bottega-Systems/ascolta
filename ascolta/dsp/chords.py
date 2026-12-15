"""Chord recognition from a chroma vector plus the detected bass note."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .notes import SHARP_NAMES, pitch_class_name

#: (suffix, intervals from root, prior). The prior mildly favours common chords so a
#: plain major triad is not beaten by a 9th that happens to fit one stray partial.
CHORD_TEMPLATES: tuple[tuple[str, tuple[int, ...], float], ...] = (
    ("", (0, 4, 7), 1.00),            # major
    ("m", (0, 3, 7), 1.00),           # minor
    ("5", (0, 7), 0.86),              # power chord
    ("7", (0, 4, 7, 10), 0.95),
    ("m7", (0, 3, 7, 10), 0.95),
    ("maj7", (0, 4, 7, 11), 0.93),
    ("m(maj7)", (0, 3, 7, 11), 0.82),
    ("6", (0, 4, 7, 9), 0.88),
    ("m6", (0, 3, 7, 9), 0.86),
    ("sus2", (0, 2, 7), 0.86),
    ("sus4", (0, 5, 7), 0.88),
    ("7sus4", (0, 5, 7, 10), 0.84),
    ("dim", (0, 3, 6), 0.84),
    ("dim7", (0, 3, 6, 9), 0.82),
    ("m7b5", (0, 3, 6, 10), 0.86),
    ("aug", (0, 4, 8), 0.80),
    ("add9", (0, 2, 4, 7), 0.86),
    ("m(add9)", (0, 2, 3, 7), 0.82),
    ("9", (0, 2, 4, 7, 10), 0.86),
    ("m9", (0, 2, 3, 7, 10), 0.86),
    ("maj9", (0, 2, 4, 7, 11), 0.84),
    ("11", (0, 2, 4, 5, 7, 10), 0.76),
    ("13", (0, 2, 4, 7, 9, 10), 0.76),
)


@dataclass(frozen=True)
class ChordEstimate:
    root: int = -1
    suffix: str = ""
    bass: int = -1
    score: float = 0.0
    confidence: float = 0.0
    intervals: tuple[int, ...] = ()

    @property
    def valid(self) -> bool:
        return self.root >= 0

    @property
    def name(self) -> str:
        if not self.valid:
            return ""
        base = f"{pitch_class_name(self.root)}{self.suffix}"
        if self.bass >= 0 and self.bass != self.root:
            return f"{base}/{pitch_class_name(self.bass)}"
        return base

    @property
    def short_name(self) -> str:
        """Name without the slash-bass, for narrow displays."""
        if not self.valid:
            return ""
        return f"{pitch_class_name(self.root)}{self.suffix}"

    @property
    def quality(self) -> str:
        return self.suffix or "maj"

    def note_names(self) -> list[str]:
        return [SHARP_NAMES[(self.root + i) % 12] for i in self.intervals]


_TEMPLATE_VECTORS = []
for _suffix, _intervals, _prior in CHORD_TEMPLATES:
    _vector = np.zeros(12, dtype=np.float32)
    for _position, _interval in enumerate(_intervals):
        # Root and fifth carry the identity; upper extensions matter less.
        _vector[_interval % 12] = 1.0 if _position < 3 else 0.8
    _TEMPLATE_VECTORS.append(
        (_suffix, _intervals, _prior, _vector, float(np.linalg.norm(_vector)))
    )


class ChordDetector:
    def __init__(self, threshold: float = 0.42, stability: int = 3) -> None:
        self.threshold = float(threshold)
        self.stability = int(stability)
        self._pending: ChordEstimate | None = None
        self._pending_count = 0
        self._current = ChordEstimate()

    def reset(self) -> None:
        self._pending = None
        self._pending_count = 0
        self._current = ChordEstimate()

    @property
    def current(self) -> ChordEstimate:
        return self._current

    def detect(self, chroma: np.ndarray, bass: int = -1) -> ChordEstimate:
        """Best chord for this chroma frame, smoothed over consecutive frames."""
        estimate = self.match(chroma, bass)
        if not estimate.valid:
            self._pending, self._pending_count = None, 0
            if self._current.valid:
                self._current = ChordEstimate()
            return self._current

        if (
            self._pending is not None
            and self._pending.root == estimate.root
            and self._pending.suffix == estimate.suffix
        ):
            self._pending_count += 1
        else:
            self._pending, self._pending_count = estimate, 1

        # Require a chord to survive a few frames before replacing the display, so
        # passing tones and the moment of a chord change do not flicker names.
        same_as_current = (
            estimate.root == self._current.root and estimate.suffix == self._current.suffix
        )
        if same_as_current or self._pending_count >= self.stability:
            self._current = estimate
        return self._current

    def match(self, chroma: np.ndarray, bass: int = -1) -> ChordEstimate:
        if chroma.size != 12:
            return ChordEstimate()
        total = float(chroma.sum())
        if total <= 1e-6:
            return ChordEstimate()

        normalised = (chroma / total).astype(np.float32)
        # Emphasise the difference between present and absent classes.
        sharpened = normalised / max(1e-6, float(normalised.max()))

        best_score = -np.inf
        best: tuple[str, tuple[int, ...], int] | None = None
        second_score = -np.inf

        for root in range(12):
            rotated = np.roll(sharpened, -root)
            for suffix, intervals, prior, vector, norm in _TEMPLATE_VECTORS:
                # Cosine similarity against the template. Dividing by the template's
                # norm (rather than its size) is what lets a genuine 7th earn its place
                # without every triad being reported as some extended chord.
                present = float(np.dot(rotated, vector)) / norm
                absent = float(np.dot(rotated, 1.0 - vector)) / (12.0 - vector.sum())
                score = (present - 0.55 * absent) * prior
                if bass >= 0 and (bass - root) % 12 in intervals:
                    score *= 1.06  # the bass belongs to this chord: mild evidence
                # Favour the chord already being shown. Real progressions hold a chord
                # for at least a beat, so a rival that only just edges ahead is far
                # more likely to be noise than a change.
                if root == self._current.root and suffix == self._current.suffix:
                    score *= 1.12
                if score > best_score:
                    second_score = best_score
                    best_score = score
                    best = (suffix, intervals, root)
                elif score > second_score:
                    second_score = score

        if best is None or best_score < self.threshold:
            return ChordEstimate()

        suffix, intervals, root = best
        margin = best_score - max(0.0, second_score)
        confidence = float(np.clip(0.5 * best_score + 2.5 * margin, 0.0, 1.0))
        return ChordEstimate(
            root=root,
            suffix=suffix,
            bass=bass,
            score=float(best_score),
            confidence=confidence,
            intervals=intervals,
        )
