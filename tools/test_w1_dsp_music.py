"""Note names, key, chords and the multi-tone detector.

Inputs whose musical answer is not in doubt: a profile rotated to each of the 24 keys,
a chroma vector holding exactly one chord, sines with a harmonic series. The note
detector is driven through the real constant-Q transform, not a mock.

No sound card needed. Usage: python tools/test_w1_dsp_music.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.dsp import notes as notes_module
from ascolta.dsp.chords import CHORD_TEMPLATES, ChordDetector, ChordEstimate
from ascolta.dsp.cqt import ConstantQ
from ascolta.dsp.key import MAJOR_PROFILE, MINOR_PROFILE, KeyAnalyzer, KeyEstimate
from ascolta.dsp.notes import (
    cents_offset,
    freq_to_midi,
    freq_to_midi_array,
    midi_to_freq,
    note_name,
    octave,
    pitch_class,
    pitch_class_name,
)
from ascolta.dsp.tones import DetectedNote, NoteTracker, ToneDetector, _suppress_harmonics

RATE = 48000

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


def test_notes() -> None:
    print("notes")
    check("midi_to_freq: A4 is 440 Hz, middle C is 261.626 Hz, A5 is 880 Hz",
          midi_to_freq(69) == 440.0 and abs(midi_to_freq(60) - 261.6256) < 1e-3
          and abs(midi_to_freq(81) - 880.0) < 1e-9)
    check("freq_to_midi inverts midi_to_freq across the keyboard",
          all(abs(freq_to_midi(midi_to_freq(m)) - m) < 1e-9 for m in range(0, 128)))
    check("both honour the tuning reference",
          midi_to_freq(69, 432.0) == 432.0 and abs(freq_to_midi(432.0, 432.0) - 69.0) < 1e-12)
    check("freq_to_midi of zero or a negative frequency is 0, not an exception",
          freq_to_midi(0.0) == 0.0 and freq_to_midi(-10.0) == 0.0)
    freqs = np.array([0.0, 27.5, 440.0, 4186.0])
    array = freq_to_midi_array(freqs)
    check("freq_to_midi_array matches the scalar and stays finite at 0 Hz",
          np.all(np.isfinite(array)) and abs(array[2] - 69.0) < 1e-12
          and abs(array[1] - freq_to_midi(27.5)) < 1e-12)
    check("pitch_class rounds to the nearest note: 60 -> C, 61.6 -> D, 71.5 -> C",
          (pitch_class(60), pitch_class(61.6), pitch_class(71.6)) == (0, 2, 0))
    check("octave: MIDI 60 is octave 4, 59.6 rounds up into it, MIDI 0 is octave -1",
          (octave(60), octave(59.6), octave(0), octave(127)) == (4, 4, -1, 9))
    check("note_name spells sharps by default and flats on request",
          note_name(61) == "C#4" and note_name(61, flats=True) == "Db4"
          and note_name(69, with_octave=False) == "A" and note_name(21) == "A0")
    check("cents_offset: in tune is 0, 25 cents sharp is +25, 40 flat is -40",
          abs(cents_offset(440.0)) < 1e-9
          and abs(cents_offset(440.0 * 2 ** (25 / 1200)) - 25.0) < 1e-6
          and abs(cents_offset(440.0 * 2 ** (-40 / 1200)) + 40.0) < 1e-6)
    check("cents_offset of a non-positive frequency is 0",
          cents_offset(0.0) == 0.0 and cents_offset(-1.0) == 0.0)
    check("pitch_class_name wraps past 11 and spells flats",
          pitch_class_name(13) == "C#" and pitch_class_name(13, flats=True) == "Db"
          and pitch_class_name(-1) == "B")
    check("the sharp and flat tables name the same seven naturals",
          [n for n in notes_module.SHARP_NAMES if len(n) == 1]
          == [n for n in notes_module.FLAT_NAMES if len(n) == 1])


def test_key() -> None:
    print("key")
    empty = KeyEstimate()
    check("an empty estimate is invalid and has no name",
          not empty.valid and empty.name == "" and empty.long_name == "" and not empty.uses_flats)
    names = [
        KeyEstimate(tonic=6).name, KeyEstimate(tonic=10).name, KeyEstimate(tonic=1).name,
        KeyEstimate(tonic=2, is_minor=True).name, KeyEstimate(tonic=4, is_minor=True).name,
        KeyEstimate(tonic=9, is_minor=True).long_name, KeyEstimate(tonic=0).long_name,
    ]
    check("keys are spelled the way their signature is: F#, Bb, Db, Dm, Em",
          names == ["F#", "Bb", "Db", "Dm", "Em", "A minor", "C major"], str(names))
    check("a minor key takes its accidentals from its relative major",
          KeyEstimate(tonic=7, is_minor=True).uses_flats  # G minor, two flats
          and not KeyEstimate(tonic=11, is_minor=True).uses_flats)  # B minor, two sharps

    analyzer = KeyAnalyzer()
    for count in range(7):
        estimate = analyzer.push(MAJOR_PROFILE.astype(np.float32), dt=0.1)
    check("no key is named before eight observations", not estimate.valid)
    estimate = analyzer.push(MAJOR_PROFILE.astype(np.float32), dt=0.1)
    check("the Krumhansl major profile is read as C major",
          estimate.valid and estimate.tonic == 0 and not estimate.is_minor)
    check("an exact profile correlates at 1.0, and confidence stays in 0..1",
          abs(estimate.correlation - 1.0) < 1e-6 and 0.0 <= estimate.confidence <= 1.0,
          f"r={estimate.correlation:.4f}, confidence {estimate.confidence:.2f}")
    check("the estimate property returns the standing answer", analyzer.estimate is estimate)
    chroma = analyzer.chroma
    check("the accumulated chroma is normalised to sum to 1",
          abs(float(chroma.sum()) - 1.0) < 1e-5 and chroma.dtype == np.float32)

    wrong = []
    for tonic in range(12):
        for minor, profile in ((False, MAJOR_PROFILE), (True, MINOR_PROFILE)):
            fresh = KeyAnalyzer()
            for _ in range(10):
                got = fresh.push(np.roll(profile, tonic).astype(np.float32), dt=0.1)
            if (got.tonic, got.is_minor) != (tonic, minor):
                wrong.append((tonic, minor, got.name))
    check("each of the 24 keys is recognised from its own profile", not wrong, str(wrong))

    before = analyzer.estimate
    check("a chroma vector of the wrong size is ignored",
          analyzer.push(np.ones(11, dtype=np.float32), dt=0.1) is before)
    check("a chroma vector with no energy is ignored",
          analyzer.push(np.zeros(12, dtype=np.float32), dt=0.1) is before)

    # Scale independence: the same shape at 1000 times the level is the same key.
    loud = KeyAnalyzer()
    for _ in range(10):
        got = loud.push((np.roll(MINOR_PROFILE, 9) * 1000.0).astype(np.float32), dt=0.1)
    check("the level of the chroma does not matter, only its shape",
          got.tonic == 9 and got.is_minor)

    for _ in range(300):  # 30 s of A major against an 8 s half-life
        moved = analyzer.push(np.roll(MAJOR_PROFILE, 9).astype(np.float32), dt=0.1)
    check("the readout follows a modulation (C major to A major)",
          moved.tonic == 9 and not moved.is_minor, moved.name)

    analyzer.reset()
    check("reset() forgets the key and the accumulated chroma",
          not analyzer.estimate.valid and not analyzer.chroma.any())
    flat = KeyAnalyzer()
    for _ in range(12):
        got = flat.push(np.ones(12, dtype=np.float32), dt=0.1)
    check("a perfectly flat chroma names no key", not got.valid)


def chroma_of(root: int, intervals: tuple[int, ...]) -> np.ndarray:
    chroma = np.zeros(12, dtype=np.float32)
    for interval in intervals:
        chroma[(root + interval) % 12] = 1.0
    return chroma


def test_chords() -> None:
    print("chords")
    empty = ChordEstimate()
    check("an empty estimate is invalid and has no name",
          not empty.valid and empty.name == "" and empty.short_name == "")
    slash = ChordEstimate(root=0, suffix="", bass=4, intervals=(0, 4, 7))
    check("a bass note other than the root makes a slash chord",
          slash.name == "C/E" and slash.short_name == "C" and slash.quality == "maj")
    check("a bass note equal to the root adds nothing",
          ChordEstimate(root=9, suffix="m7", bass=9).name == "Am7")
    check("note_names lists the chord tones from the root",
          ChordEstimate(root=0, suffix="7", intervals=(0, 4, 7, 10)).note_names()
          == ["C", "E", "G", "A#"])
    check("every template starts on its root and has a unique suffix",
          all(t[1][0] == 0 for t in CHORD_TEMPLATES)
          and len({t[0] for t in CHORD_TEMPLATES}) == len(CHORD_TEMPLATES))

    detector = ChordDetector()
    check("a chroma vector of the wrong size matches nothing",
          not detector.match(np.ones(7, dtype=np.float32)).valid)
    check("an empty chroma vector matches nothing",
          not detector.match(np.zeros(12, dtype=np.float32)).valid)

    wrong = []
    for root in range(12):
        for suffix, intervals in (("", (0, 4, 7)), ("m", (0, 3, 7))):
            got = ChordDetector().match(chroma_of(root, intervals))
            if (got.root, got.suffix) != (root, suffix):
                wrong.append((root, suffix, got.name))
    check("all 12 major and all 12 minor triads are named correctly", not wrong, str(wrong))

    wrong = []
    for suffix, intervals in (("7", (0, 4, 7, 10)), ("maj7", (0, 4, 7, 11)),
                              ("m7", (0, 3, 7, 10)), ("dim", (0, 3, 6)),
                              ("sus4", (0, 5, 7)), ("5", (0, 7)), ("aug", (0, 4, 8))):
        got = ChordDetector().match(chroma_of(2, intervals))
        if (got.root, got.suffix) != (2, suffix) and not (
            suffix == "aug" and got.suffix == "aug" and got.root in (2, 6, 10)
        ):
            wrong.append((suffix, got.name))
    check("sevenths, diminished, suspended, power and augmented chords on D are named",
          not wrong, str(wrong))

    got = ChordDetector().match(chroma_of(0, (0, 4, 7)), bass=4)
    check("the detected bass is carried into the name", got.name == "C/E" and got.bass == 4)
    check("score and confidence are reported, confidence within 0..1",
          got.score > 1.0 and 0.0 <= got.confidence <= 1.0 and got.intervals == (0, 4, 7))
    quiet = ChordDetector().match(chroma_of(0, (0, 4, 7)) * 1e-3)
    check("the level of the chroma does not matter, only its shape",
          quiet.valid and quiet.root == 0 and quiet.suffix == "")
    strict = ChordDetector(threshold=5.0)
    check("nothing is reported under the threshold",
          not strict.match(chroma_of(0, (0, 4, 7))).valid)

    # C6 and Am7 are the same four notes. The m7 template has the higher prior and C
    # is a chord tone of both, so the bass changes the slash, not the root.
    c6 = chroma_of(0, (0, 4, 7, 9))
    check("C-E-G-A is named Am7 over A and Am7/C over C",
          ChordDetector().match(c6, bass=9).name == "Am7"
          and ChordDetector().match(c6, bass=0).name == "Am7/C",
          f"{ChordDetector().match(c6, bass=9).name}, {ChordDetector().match(c6, bass=0).name}")
    plain = ChordDetector().match(chroma_of(0, (0, 4, 7))).score
    with_bass = ChordDetector().match(chroma_of(0, (0, 4, 7)), bass=7).score
    outside = ChordDetector().match(chroma_of(0, (0, 4, 7)), bass=1).score
    check("a bass note that belongs to the chord adds 6% to its score, any other adds nothing",
          abs(with_bass / plain - 1.06) < 1e-6 and outside == plain)
    standing = ChordDetector()
    for _ in range(3):
        standing.detect(chroma_of(0, (0, 4, 7)))
    check("the chord already on screen scores 12% higher than it would cold",
          abs(standing.match(chroma_of(0, (0, 4, 7))).score / plain - 1.12) < 1e-6)

    detector = ChordDetector(stability=3)
    c_major, a_minor = chroma_of(0, (0, 4, 7)), chroma_of(9, (0, 3, 7))
    first = [detector.detect(c_major).valid for _ in range(3)]
    check("a new chord has to survive three frames before it is shown",
          first == [False, False, True] and detector.current.name == "C")
    once = detector.detect(a_minor)
    check("one frame of another chord does not replace the standing one", once.name == "C")
    detector.detect(c_major)
    twice = [detector.detect(a_minor).name for _ in range(3)]
    check("an interrupted run starts counting again",
          twice == ["C", "C", "Am"], str(twice))
    gone = detector.detect(np.zeros(12, dtype=np.float32))
    check("silence clears the chord at once", not gone.valid and not detector.current.valid)
    detector.detect(c_major)
    detector.reset()
    check("reset() clears the standing and the pending chord",
          not detector.current.valid and [detector.detect(c_major).valid for _ in range(3)]
          == [False, False, True])


def tone_mix(parts: list[tuple[float, float, int]], n: int) -> np.ndarray:
    """Sum of harmonic tones: (fundamental Hz, level, number of harmonics)."""
    t = np.arange(n, dtype=np.float64) / RATE
    out = np.zeros(n, dtype=np.float64)
    for freq, level, harmonics in parts:
        for h in range(1, harmonics + 1):
            out += level * (0.5 ** (h - 1)) * np.sin(2 * np.pi * freq * h * t)
    return out.astype(np.float32)


def test_tones() -> None:
    print("tone detector")
    cqt = ConstantQ(RATE, align="right")
    detector = ToneDetector(cqt)
    n = cqt.n_fft

    def midis(parts, **kwargs) -> list[int]:
        return [note.midi for note in detector.detect(cqt.transform(tone_mix(parts, n)), **kwargs)]

    check("a frame of the wrong size gives no notes", detector.detect(np.ones(10)) == [])
    check("a frame with nothing in it gives no notes",
          detector.detect(np.zeros(cqt.n_bins, dtype=np.float32)) == []
          and detector.detect(np.full(cqt.n_bins, 1e-5, dtype=np.float32)) == [])

    notes = detector.detect(cqt.transform(tone_mix([(440.0, 0.5, 4)], n)))
    check("one A4 with four harmonics is one note, not four",
          [note.midi for note in notes] == [69], str([note.name for note in notes]))
    check("its frequency, cents and strength are reported",
          abs(notes[0].frequency - 440.0) < 2.0 and abs(notes[0].cents) < 6.0
          and 0.99 <= notes[0].strength < 1.1,
          f"{notes[0].frequency:.1f} Hz, {notes[0].cents:+.1f} cents")
    check("a pure sine with no harmonics is still a note above C3",
          midis([(440.0, 0.5, 1)]) == [69])
    triad = midis([(261.626, 0.3, 4), (329.628, 0.3, 4), (391.995, 0.3, 4)])
    check("a C major triad gives C4, E4 and G4 in ascending order",
          triad == [60, 64, 67], str(triad))
    check("an octave played as two notes is kept as two notes",
          midis([(220.0, 0.4, 3), (440.0, 0.4, 3)]) == [57, 69])

    sharp = detector.detect(cqt.transform(tone_mix([(440.0 * 2 ** (30 / 1200), 0.5, 3)], n)))
    check("a note 30 cents sharp reads as A4 +30",
          len(sharp) == 1 and sharp[0].midi == 69 and abs(sharp[0].cents - 30.0) < 6.0,
          f"{sharp[0].cents:+.1f}" if sharp else "no note")
    retuned = detector.detect(
        cqt.transform(tone_mix([(440.0 * 2 ** (30 / 1200), 0.5, 3)], n)), tuning_cents=30.0
    )
    check("with the global tuning taken out it reads as in tune",
          len(retuned) == 1 and abs(retuned[0].cents) < 6.0)
    crack = midis([(440.0 * 2 ** (50 / 1200), 0.5, 3)])
    check("a pitch exactly between two notes is not given either name", crack == [])

    check("a low thump with no harmonics is not a bass note",
          midis([(82.407, 0.6, 1)]) == [])
    check("the same pitch with a harmonic series is E2",
          midis([(82.407, 0.6, 5)]) == [40])
    below = midis([(32.703, 0.6, 6)])
    check("nothing is reported below E1", all(m >= 28 for m in below), str(below))
    bass = midis([(82.407, 0.5, 5), (87.307, 0.3, 5)])
    check("two bass notes a semitone apart are reported as one", len(bass) == 1, str(bass))

    weak = [(261.626, 0.5, 3), (466.164, 0.08, 2)]
    detector.sensitivity = 0.0
    cautious = midis(weak)
    detector.sensitivity = 1.0
    eager = midis(weak)
    detector.sensitivity = 0.5
    check("sensitivity decides whether a faint second note is listed",
          cautious == [60] and 70 in eager, f"0.0: {cautious}, 1.0: {eager}")

    capped = ToneDetector(cqt, max_notes=3)
    many = [(f, 0.2, 2) for f in (261.626, 293.665, 329.628, 349.228, 391.995, 440.0)]
    check("max_notes caps the list",
          len(capped.detect(cqt.transform(tone_mix(many, n)))) <= 3)

    magnitudes = cqt.transform(tone_mix([(440.0, 0.5, 4)], n))
    hissy = magnitudes + np.float32(0.05)
    cleaned = detector.clean(hissy)
    a4 = cqt.nearest_bin(440.0)
    check("clean() removes a flat floor and leaves the partial standing",
          float(np.median(cleaned)) == 0.0 and abs(float(cleaned[a4]) - float(magnitudes[a4])) < 0.02)
    check("a note under a flat noise floor is still found",
          [note.midi for note in detector.detect(hissy)] == [69])
    salience = detector.salience(magnitudes)
    check("salience has one value per bin and peaks on the fundamental",
          salience.shape == (cqt.n_bins,) and int(np.argmax(salience)) == a4)

    note = DetectedNote(midi=61, frequency=277.18, cents=12.4, strength=1.0)
    check("a DetectedNote names itself: C#4, pitch class 1, octave 4, 'C#4+12'",
          (note.name, note.pitch_class, note.octave, note.label(), note.label(True))
          == ("C#4", 1, 4, "C#4", "C#4+12"))

    def n_(midi: int, strength: float) -> DetectedNote:
        return DetectedNote(midi=midi, frequency=0.0, cents=0.0, strength=strength)

    kept = _suppress_harmonics([n_(48, 1.0), n_(60, 0.3), n_(67, 0.2), n_(64, 0.3)])
    check("a weak octave and twelfth above a strong note are dropped as partials",
          sorted(note.midi for note in kept) == [48, 64])
    kept = _suppress_harmonics([n_(48, 1.0), n_(60, 0.6)])
    check("an octave at more than half the strength is a note in its own right",
          sorted(note.midi for note in kept) == [48, 60])
    kept = _suppress_harmonics([n_(48, 0.2), n_(60, 1.0)])
    check("a weaker note below is never dropped",
          sorted(note.midi for note in kept) == [48, 60])


def test_tracker() -> None:
    print("note tracker")

    def n_(midi: int, strength: float = 1.0, cents: float = 0.0) -> DetectedNote:
        return DetectedNote(midi=midi, frequency=440.0, cents=cents, strength=strength)

    tracker = NoteTracker()
    check("a note seen once is not shown yet", tracker.update([n_(69)], 0.00) == [])
    shown = tracker.update([n_(69)], 0.07)
    check("a note seen in two consecutive frames is shown", [n.midi for n in shown] == [69])
    tracker.update([n_(69)], 0.14)
    tracker.update([n_(69)], 0.21)
    held = tracker.update([], 0.28)
    check("an established note that goes missing is held, at three quarters strength",
          [n.midi for n in held] == [69] and abs(held[0].strength - 0.75) < 1e-9)
    check("0.28 s after it was last detected the note is gone",
          tracker.update([], 0.50) == [])
    check("... and coming back, it has to earn its two frames again",
          tracker.update([n_(69)], 0.57) == []
          and [n.midi for n in tracker.update([n_(69)], 0.64)] == [69])
    brief = NoteTracker()
    brief.update([n_(62)], 0.0)
    brief.update([n_(62)], 0.07)
    check("a note seen for only two frames is hidden by its first missed frame",
          brief.update([], 0.14) == [])

    flicker = NoteTracker()
    flicker.update([n_(60)], 0.00)
    flicker.update([], 0.07)
    check("seen, missed, seen again is still not enough to show a note",
          flicker.update([n_(60)], 0.14) == [])

    smooth = NoteTracker()
    smooth.update([n_(69, 1.0, 10.0)], 0.0)
    out = smooth.update([n_(69, 0.5, 20.0)], 0.07)
    check("cents and strength are eased, not replaced",
          abs(out[0].cents - 14.0) < 1e-9 and abs(out[0].strength - 0.775) < 1e-9)

    crowded = NoteTracker(max_notes=2)
    frame = [n_(72, 0.2), n_(60, 0.9), n_(64, 0.5)]
    crowded.update(frame, 0.0)
    out = crowded.update(frame, 0.07)
    check("max_notes keeps the strongest, listed low to high",
          [n.midi for n in out] == [60, 64])

    tracker.update([n_(50)], 1.0)
    tracker.update([n_(50)], 1.07)
    tracker.reset()
    check("reset() forgets every track", tracker.update([], 1.14) == [])


def main() -> int:
    test_notes()
    test_key()
    test_chords()
    test_tones()
    test_tracker()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
