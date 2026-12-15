"""Pitch, note-name and tuning helpers."""

from __future__ import annotations

import math

import numpy as np

SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")

#: MIDI note number of A4, the tuning reference.
A4_MIDI = 69

#: Keys whose signature uses flats; used to pick the nicer spelling of a note.
FLAT_KEYS = {"F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb", "d", "g", "c", "f", "bb", "eb"}


def midi_to_freq(midi: float, reference: float = 440.0) -> float:
    return reference * (2.0 ** ((midi - A4_MIDI) / 12.0))


def freq_to_midi(freq: float, reference: float = 440.0) -> float:
    if freq <= 0:
        return 0.0
    return A4_MIDI + 12.0 * math.log2(freq / reference)


def freq_to_midi_array(freqs: np.ndarray, reference: float = 440.0) -> np.ndarray:
    safe = np.maximum(freqs, 1e-9)
    return A4_MIDI + 12.0 * np.log2(safe / reference)


def pitch_class(midi: float) -> int:
    return int(round(midi)) % 12


def octave(midi: float) -> int:
    """Scientific pitch notation: C4 = middle C = MIDI 60."""
    return int(round(midi)) // 12 - 1


def note_name(midi: float, flats: bool = False, with_octave: bool = True) -> str:
    rounded = int(round(midi))
    names = FLAT_NAMES if flats else SHARP_NAMES
    name = names[rounded % 12]
    if with_octave:
        return f"{name}{rounded // 12 - 1}"
    return name


def cents_offset(freq: float, reference: float = 440.0) -> float:
    """Distance in cents from the nearest equal-tempered note (-50..+50)."""
    if freq <= 0:
        return 0.0
    midi = freq_to_midi(freq, reference)
    return (midi - round(midi)) * 100.0


def pitch_class_name(index: int, flats: bool = False) -> str:
    names = FLAT_NAMES if flats else SHARP_NAMES
    return names[index % 12]
