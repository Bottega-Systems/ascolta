"""The tuning scope's transform and the analysis thread, driven frame by frame.

The analysis engine is not started as a thread here (except once, to check it starts
and stops): `_tick()` is called directly, so every assertion is about a known frame
of known audio. The audio is synthesised into the ring the capture thread would fill.

No sound card needed. Usage: python tools/test_w1_dsp_analyzer.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

import threading
import time

from ascolta.core.ringbuffer import AnalysisRing
from ascolta.dsp import analyzer as analyzer_module
from ascolta.dsp.analyzer import AnalysisEngine, AnalysisSnapshot, _cqt_size
from ascolta.dsp.scope import (
    BINS_PER_OCTAVE,
    MAX_FINE_FFT,
    ScopeAnalyzer,
    ScopeFrame,
    bin_width_cents,
    fold_ring,
    normalise_ring,
    ring_position,
)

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


def sine(freq: float, n: int, rate: int = RATE, level: float = 0.5) -> np.ndarray:
    t = np.arange(n, dtype=np.float64) / rate
    return (level * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def tick(engine: AnalysisEngine, times: int = 1) -> AnalysisSnapshot:
    """Run analysis frames now, with the slow cadences forced to fire."""
    for _ in range(times):
        engine._last_cqt = 0.0
        engine._last_scope = 0.0
        engine._tick()
    return engine.latest()


def wait_for(condition, seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_scope_frame() -> None:
    print("ScopeFrame and the dial helpers")
    empty = ScopeFrame()
    check("an empty frame is invalid, has no octaves and no resolution",
          not empty.valid and empty.octaves == 0 and empty.resolution_at(60) == 0.0)
    frame = ScopeFrame(magnitudes=np.ones(96 * 8, dtype=np.float32),
                       window_seconds=32768 / 48000, sample_rate=48000)
    check("a full frame has eight octaves, numbered from C1",
          frame.valid and frame.octaves == 8
          and (frame.octave_number(0), frame.octave_number(3)) == (1, 4))

    c4, c2 = 261.626, 65.406
    standard = bin_width_cents(c4, 48000, 32768)
    fine = bin_width_cents(c4, 48000, 65536)
    check("a bin at C4 is 18 cents wide at half power, with or without FINE",
          abs(standard - 18.0) < 0.5 and standard == fine, f"{standard:.2f}")
    low, low_fine = bin_width_cents(c2, 48000, 32768), bin_width_cents(c2, 48000, 65536)
    check("a bin at C2 is about 56 cents wide, and FINE halves it to about 28",
          abs(low - 56.0) < 1.0 and abs(low_fine - 28.0) < 1.0, f"{low:.1f}, {low_fine:.1f}")
    check("resolution_at() is bin_width_cents for the frame's own window and rate",
          frame.resolution_at(60) == bin_width_cents(midi_freq(60), 48000, 32768))
    check("a bin wider than its own frequency reports 0 instead of NaN",
          bin_width_cents(1.0, 48000, 64) == 0.0)
    widths = [bin_width_cents(c4, rate, _cqt_size(rate)) for rate in (44100, 48000, 88200, 96000, 192000)]
    check("the C4 width is the same 18 cents at 44.1, 48, 88.2 and 96 kHz",
          all(abs(w - 18.0) < 0.5 for w in widths[:4]), ", ".join(f"{w:.1f}" for w in widths))

    magnitudes = np.zeros(96 * 8, dtype=np.float32)
    magnitudes[96 * 3 + 72] = 1.0   # A4
    magnitudes[96 * 4 + 72] = 0.5   # A5
    magnitudes[96 * 1 + 10] = 0.25  # a little above C2
    frame = ScopeFrame(magnitudes=magnitudes)
    summed = fold_ring(frame)
    check("fold_ring(0) sums every octave onto one turn, C at index 0",
          summed.shape == (96,) and summed[72] == 1.5 and summed[10] == 0.25
          and summed.dtype == np.float32)
    only4 = fold_ring(frame, octave=4)
    check("fold_ring(4) keeps octave 4 alone",
          only4[72] == 1.0 and only4[10] == 0.0 and float(only4.sum()) == 1.0)
    check("an octave with nothing in it folds to zeros", not fold_ring(frame, octave=7).any())
    check("an empty frame folds to a ring of zeros, never an empty array",
          fold_ring(ScopeFrame()).shape == (96,) and not fold_ring(ScopeFrame()).any())
    partial = ScopeFrame(magnitudes=np.ones(100, dtype=np.float32), bins_per_octave=24)
    folded = fold_ring(partial)
    check("a top octave cut short by Nyquist is folded onto the part it covers",
          folded.shape == (24,) and np.array_equal(folded[:4], [5, 5, 5, 5])
          and np.array_equal(folded[4:], np.full(20, 4.0)))

    check("normalise_ring of silence, an empty ring or all zeros is zeros",
          not normalise_ring(summed, silent=True).any()
          and normalise_ring(np.zeros(0)).shape == (1,)
          and not normalise_ring(np.zeros(96, dtype=np.float32)).any())
    rng = np.random.default_rng(2)
    ring = (rng.random(96) * 0.01 + 0.001).astype(np.float32)
    ring[72] = 1.0
    drawn = normalise_ring(ring)
    check("the loudest point of the ring is drawn at 1.0 and everything stays in 0..1",
          drawn[72] == 1.0 and float(drawn.min()) >= 0.0 and float(drawn.max()) <= 1.0
          and drawn.dtype == np.float32)
    check("the trace is about shape, not level: 100 times quieter draws the same",
          np.allclose(normalise_ring(ring * np.float32(0.01)), drawn, atol=1e-4))
    check("points at or below the 40th percentile sit on the floor",
          float(drawn[ring <= np.percentile(ring, 40)].max()) < 1e-6)
    flat = normalise_ring(np.full(96, 0.3, dtype=np.float32))
    check("a perfectly flat ring is drawn at the top, not divided by zero",
          np.allclose(flat, 1.0, atol=1e-5))
    spike = np.full(96, 1e-9, dtype=np.float32)
    spike[5] = 1.0
    check("the dynamic range is capped at span_db: one spike over nothing is 1 and 0s",
          normalise_ring(spike)[5] == 1.0 and float(np.delete(normalise_ring(spike), 5).max()) == 0.0)

    check("ring_position: C is 0, A is 9/12, 50 cents sharp moves a 24th of a turn",
          ring_position(60) == 0.0 and abs(ring_position(69) - 0.75) < 1e-12
          and abs(ring_position(69, 50.0) - (0.75 + 1 / 24)) < 1e-12)
    check("ring_position wraps at the top: B plus 100 cents is C, C minus 50 is just under 1",
          ring_position(71, 100.0) == 0.0 and abs(ring_position(60, -50.0) - (1 - 1 / 24)) < 1e-12)


def midi_freq(midi: float) -> float:
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


def test_scope_analyzer() -> None:
    print("ScopeAnalyzer")
    check("window_size: the base window, or twice it in FINE, capped",
          ScopeAnalyzer.window_size(48000, False, 32768) == 32768
          and ScopeAnalyzer.window_size(48000, True, 32768) == 65536
          and ScopeAnalyzer.window_size(192000, True, 131072) == MAX_FINE_FFT)

    rate, n_fft = 8000, 8192
    ring = AnalysisRing(rate * 12)
    ring.sample_rate = float(rate)
    scope = ScopeAnalyzer()
    check("nothing is ready before it has been asked for", not scope.ready(rate, n_fft))
    first = scope.analyse(ring, rate, n_fft, fine=False)
    check("the first call starts the kernel build and returns a 'building' frame",
          first is not None and first.building and not first.valid)
    check("the kernel becomes ready on its own thread",
          wait_for(lambda: scope.ready(rate, n_fft)))
    check("with a kernel but not yet a window of audio, analyse() returns None",
          scope.analyse(ring, rate, n_fft, fine=False) is None)

    ring.write(sine(440.0, 10000, rate, level=1.0))
    frame = scope.analyse(ring, rate, n_fft, fine=False)
    check("a frame carries its rate, its window and the FINE flag",
          frame is not None and frame.valid and frame.sample_rate == rate
          and abs(frame.window_seconds - n_fft / rate) < 1e-9 and frame.fine is False
          and not frame.building and frame.bins_per_octave == BINS_PER_OCTAVE)
    folded = fold_ring(frame)
    check("a 440 Hz sine draws its peak at A on the dial (sample 72 of 96)",
          int(np.argmax(folded)) == 72, f"sample {int(np.argmax(folded))}")
    check("... in octave 4 and no other",
          int(np.argmax(fold_ring(frame, 4))) == 72
          and float(fold_ring(frame, 4).max()) > 20 * float(fold_ring(frame, 2).max()))
    check("a full-scale sine reads about 1.0 on the scope's own transform",
          abs(float(frame.magnitudes.max()) - 1.0) < 0.05, f"{frame.magnitudes.max():.3f}")
    sharp_ring = AnalysisRing(rate * 12)
    sharp_ring.write(sine(440.0 * 2 ** (25 / 1200), 10000, rate, level=1.0))
    sharp = fold_ring(scope.analyse(sharp_ring, rate, n_fft, fine=False))
    check("25 cents sharp moves the peak two samples round the dial (12.5 cents each)",
          int(np.argmax(sharp)) == 74, f"sample {int(np.argmax(sharp))}")

    builder = scope._kernels[(rate, n_fft)]
    scope.analyse(ring, rate, n_fft, fine=False)
    check("a kernel is built once and reused", scope._kernels[(rate, n_fft)] is builder)
    scope.reset()
    check("reset() drops the cached kernels", not scope.ready(rate, n_fft))


def test_engine_basics() -> None:
    print("AnalysisEngine: one frame at a time")
    sizes = {rate: _cqt_size(rate) for rate in (8000, 44100, 48000, 88200, 96000, 192000)}
    check("the detector window is the power of two nearest 0.7 s, within 8192..65536",
          sizes == {8000: 8192, 44100: 32768, 48000: 32768, 88200: 65536,
                    96000: 65536, 192000: 65536}, str(sizes))

    default = AnalysisSnapshot()
    check("the snapshot before any audio is inactive, silent and 31 bands wide",
          not default.active and default.silent and default.spectrum.shape == (31,)
          and not default.chord.valid and not default.key.valid and default.notes == ()
          and not default.scope.valid)

    ring = AnalysisRing(RATE * 12)
    engine = AnalysisEngine(ring)
    check("scope_window_seconds: 0.68 s at 48 kHz, doubled in FINE, 48 kHz assumed for rate 0",
          abs(engine.scope_window_seconds(48000, False) - 32768 / 48000) < 1e-9
          and abs(engine.scope_window_seconds(48000, True) - 65536 / 48000) < 1e-9
          and engine.scope_window_seconds(0, False) == engine.scope_window_seconds(48000, False))

    ring.sample_rate = 0.0
    engine._tick()
    check("with no sample rate yet, a frame does nothing", not engine.latest().active)
    ring.sample_rate = float(RATE)
    engine._tick()
    check("with a rate but no audio yet, the snapshot stays inactive",
          not engine.latest().active and engine._sample_rate == RATE)

    ring.write(sine(440.0, 40000))
    snapshot = tick(engine)
    check("a frame of A4 at half scale is active, not silent, at 48 kHz",
          snapshot.active and not snapshot.silent and snapshot.sample_rate == RATE)
    check("rms_db of a half-scale sine is -9.03 dBFS",
          abs(snapshot.rms_db + 9.03) < 0.05, f"{snapshot.rms_db:.2f}")
    band = int(np.argmax(snapshot.spectrum_db))
    check("the loudest band of the meter is the one holding 440 Hz",
          snapshot.band_centres.shape == (31,)
          and abs(np.log2(snapshot.band_centres[band] / 440.0)) < 0.2,
          f"{snapshot.band_centres[band]:.0f} Hz")
    snapshot = tick(engine)
    check("after two harmonic frames the note list is exactly A4",
          [note.midi for note in snapshot.notes] == [69], str([n.name for n in snapshot.notes]))
    check("the chroma points at A and sums to 1",
          int(np.argmax(snapshot.chroma)) == 9 and abs(float(snapshot.chroma.sum()) - 1.0) < 1e-4)
    check("the tuning estimate is near zero and cpu_ms is being measured",
          abs(snapshot.tuning_cents) < 5.0 and snapshot.cpu_ms > 0.0)
    check("the scope is not computed while it is not on screen", not snapshot.scope.valid)

    kept = snapshot.spectrum.copy()
    ring.write(np.zeros(40000, dtype=np.float32))
    tick(engine)
    check("a published snapshot is not altered by later frames",
          np.array_equal(snapshot.spectrum, kept))

    silent = tick(engine, 8)
    check("digital silence is flagged silent, at or below -120 dB",
          silent.silent and silent.rms_db <= -120.0)
    check("the notes and the chord clear in silence", silent.notes == () and not silent.chord.valid)

    triad = sine(261.626, 40000, level=0.25) + sine(329.628, 40000, level=0.25) \
        + sine(391.995, 40000, level=0.25)
    ring.write(triad.astype(np.float32))
    snapshot = tick(engine, 12)
    check("a C major triad reads as the notes C4 E4 G4",
          [note.midi for note in snapshot.notes] == [60, 64, 67])
    check("... the chord C, with C in the bass",
          snapshot.chord.name == "C" and snapshot.chord.bass == 0, snapshot.chord.name)
    check("... and, after enough frames, a key with C as its tonic or its relative",
          snapshot.key.valid and snapshot.key.name in ("C", "Am", "Em", "G"), snapshot.key.name)

    # The band meter's range is a display control: it must not disturb the detectors.
    cqt_before, key_before = engine._cqt, engine.keys.estimate
    engine.set_spectrum_range(100.0, 1000.0)
    snapshot = tick(engine)
    check("set_spectrum_range() retunes the meter",
          snapshot.band_centres[0] > 100.0 and snapshot.band_centres[-1] < 1000.0)
    check("... without rebuilding the detector kernels or forgetting the key",
          engine._cqt is cqt_before and engine.keys.estimate.name == key_before.name
          and [note.midi for note in snapshot.notes] == [60, 64, 67])

    engine.configure(bands=16, fft_size=2048)
    snapshot = tick(engine)
    check("configure(bands, fft_size) takes effect on the next frame",
          snapshot.spectrum.shape == (16,) and engine._spectrum.n_fft == 2048
          and snapshot.spectrum_peaks.shape == (16,) and snapshot.band_centres.shape == (16,))
    check("... and keeps the range chosen for the meter",
          snapshot.band_centres[0] > 100.0 and snapshot.band_centres[-1] < 1000.0)

    tick(engine, 10)
    cqt_before, key_before = engine._cqt, engine.keys.estimate
    engine.configure(chord_sensitivity=0.8)
    check("configure(chord_sensitivity) reaches the tone detector at once",
          engine._tones.sensitivity == 0.8)
    snapshot = tick(engine)
    scope_before = engine.scope
    check("[F-ANALYZER-2] a change of chord sensitivity alone does not rebuild the detector kernels",
          engine._cqt is cqt_before and engine.scope is scope_before)
    check("[F-ANALYZER-2] ... and does not forget the key the engine had worked out",
          snapshot.key.valid and key_before.valid and snapshot.key.name == key_before.name)
    engine.configure(bands=16, fft_size=2048, chord_sensitivity=0.8, tempo_range=(60, 200),
                     floor_db=engine.floor_db, spectrum_range=engine.spectrum_range,
                     reference=440.0)
    snapshot = tick(engine)
    check("[F-ANALYZER-2] a save that repeats every setting as it was disturbs nothing",
          engine._cqt is cqt_before and snapshot.key.valid and snapshot.chord.valid)
    onsets_before = engine._onsets
    engine.configure(bands=20)
    snapshot = tick(engine)
    check("[F-ANALYZER-2] a new band count rebuilds the meter and leaves the detectors alone",
          snapshot.spectrum.shape == (20,) and engine._cqt is cqt_before
          and engine._onsets is onsets_before and snapshot.key.valid)
    engine.configure(tempo_range=(80, 160))
    tick(engine)
    check("[F-ANALYZER-2] a new tempo range rebuilds only the tempo tracker",
          (engine._tempo.min_bpm, engine._tempo.max_bpm) == (80.0, 160.0)
          and engine._cqt is cqt_before and engine._onsets is onsets_before)
    engine.configure(reference=432.0)
    tick(engine)
    check("a new tuning reference does rebuild everything, and forgets the key",
          engine._cqt is not cqt_before and engine._tones.reference == 432.0
          and not engine.keys.estimate.valid)
    engine.configure(reference=440.0)
    tick(engine, 2)

    # The cursor part of reset() can only be seen if the ring has moved since the last frame.
    ring.write(sine(330.0, 5000))
    check("the ring has moved on without a frame", engine._cursor < ring.total_written)
    engine.reset()
    check("reset() puts the empty snapshot back and forgets the chord and key",
          not engine.latest().active and not engine.chords.current.valid
          and not engine.keys.estimate.valid and engine._cursor == ring.total_written)
    check("... and the onset envelope starts again", len(engine._onsets.envelope) == 0)

    tuned = AnalysisEngine(AnalysisRing(RATE * 4), reference=432.0)
    tuned.ring.sample_rate = float(RATE)
    tuned.ring.write(sine(432.0, 40000))
    snapshot = tick(tuned, 3)
    check("with A = 432 Hz, a 432 Hz tone is an in-tune A4",
          [n.midi for n in snapshot.notes] == [69] and abs(snapshot.notes[0].cents) < 6.0,
          str([(n.name, round(n.cents, 1)) for n in snapshot.notes]))


def test_engine_onsets_and_tempo() -> None:
    print("AnalysisEngine: onsets and tempo")
    ring = AnalysisRing(RATE * 12)
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring)
    ring.write(np.zeros(4096, dtype=np.float32))
    engine._tick()  # builds; the onset cursor starts at "now"
    rng = np.random.default_rng(9)
    ring.write((rng.standard_normal(48000) * 0.05).astype(np.float32))
    engine._tick()
    check("one frame walks at most 64 onset hops", len(engine._onsets.envelope) == 64)
    engine._tick()
    check("the next frame catches up the rest (93 hops in a second of audio)",
          len(engine._onsets.envelope) == 93, str(len(engine._onsets.envelope)))

    ring.write(np.zeros(ring.capacity + 5000, dtype=np.float32)[: ring.capacity - 1])
    ring.write(np.zeros(6000, dtype=np.float32))
    engine._tick()
    check("fallen a whole ring behind, the envelope restarts instead of reading a gap",
          len(engine._onsets.envelope) <= 4
          and engine._cursor >= ring.total_written - 2048 - 512)

    def clicks_through_engine(bpm: float) -> float:
        engine.reset()
        audio = np.zeros(RATE * 11, dtype=np.float32)
        burst = (rng.standard_normal(480) * np.exp(-np.arange(480) / 80.0) * 0.5).astype(np.float32)
        step = 60.0 / bpm * RATE
        for k in range(int(11 * bpm / 60)):
            start = int(round(k * step))
            audio[start:start + 480] += burst[: audio.size - start]
        for number, start in enumerate(range(0, audio.size, 4096)):
            ring.write(audio[start:start + 4096])
            if number % 6 == 0:  # the app's cadence: 0.5 s of audio between tempo readings
                engine._last_tempo = 0.0
            engine._tick()
        engine._last_tempo = 0.0
        engine._tick()
        return engine.latest().tempo.bpm

    got = clicks_through_engine(112.5)  # exactly 50 onset frames per beat
    check("11 s of clicks at 112.5 BPM through the ring reads 112.5 BPM",
          abs(got - 112.5) < 1.0, f"{got:.1f}")
    got = clicks_through_engine(126.0)  # 44.64 frames per beat
    check("[F-TEMPO-2] 11 s of clicks at 126 BPM through the ring reads 126 BPM",
          abs(got - 126.0) < 1.5, f"reads {got:.1f}")
    got = clicks_through_engine(150.0)  # 37.5 frames per beat
    check("[F-TEMPO-2] 11 s of clicks at 150 BPM through the ring reads 150 BPM",
          abs(got - 150.0) < 1.5, f"reads {got:.1f}")


def test_engine_scope() -> None:
    print("AnalysisEngine: the scope and the thread")
    rate = 8000
    ring = AnalysisRing(rate * 12)
    ring.sample_rate = float(rate)
    ring.write(sine(440.0, 20000, rate))
    engine = AnalysisEngine(ring)
    tick(engine)
    engine.scope_enabled = True
    snapshot = tick(engine)
    check("turning the scope on shows 'building' until its kernel exists",
          snapshot.scope.building and not snapshot.scope.valid)
    check("the scope kernel is built off the analysis thread and becomes ready",
          wait_for(lambda: engine.scope.ready(rate, 8192)))
    snapshot = tick(engine)
    check("then the snapshot carries a scope frame with A at sample 72",
          snapshot.scope.valid and int(np.argmax(fold_ring(snapshot.scope))) == 72)
    check("the frame can say how wide its bins are",
          snapshot.scope.resolution_at(69) == bin_width_cents(440.0, rate, 8192) > 0.0)

    builder = engine.scope._kernels.get((rate, 8192))
    engine.configure(chord_sensitivity=0.3)
    tick(engine)
    check("[F-ANALYZER-2] a settings change that does not touch the sample rate keeps the scope kernel",
          engine.scope._kernels.get((rate, 8192)) is builder)
    engine.configure(reference=435.0)
    tick(engine)
    check("... and so does a new tuning reference, which does not change the rate",
          engine.scope._kernels.get((rate, 8192)) is builder)
    wait_for(lambda: engine.scope.ready(rate, 8192))
    snapshot = tick(engine)

    engine.scope_fine = True
    fine = tick(engine)
    check("[F-SCOPE-1] switching FINE on keeps the previous trace up while the new kernel builds",
          fine.scope.valid and not fine.scope.building)
    check("[F-SCOPE-1] ... and the snapshot says the kept trace is waiting on a kernel",
          fine.scope_building)
    wait_for(lambda: engine.scope.ready(rate, 16384))
    fine = tick(engine)
    check("... which stops once the FINE kernel is ready", not fine.scope_building)
    check("the FINE frame is twice as long and says so",
          fine.scope.valid and fine.scope.fine
          and abs(fine.scope.window_seconds - 16384 / rate) < 1e-9)
    engine.scope_fine = False
    back = tick(engine)
    check("switching FINE off again is instant: the standard kernel was kept",
          back.scope.valid and not back.scope.fine)

    engine.scope_enabled = False
    snapshot = tick(engine)
    check("turning the scope off clears the frame", not snapshot.scope.valid)

    thread_ring = AnalysisRing(rate * 12)
    thread_ring.sample_rate = float(rate)
    thread_ring.write(sine(440.0, 20000, rate))
    worker = AnalysisEngine(thread_ring)
    worker.start()
    alive = wait_for(lambda: worker.latest().active, 10.0)
    worker.stop()
    worker.join(3.0)
    check("started as a thread it publishes snapshots, and stop() ends it",
          alive and not worker.is_alive())

    # The UI thread calls reset(), set_spectrum_range() and configure(). Each takes
    # the lock the analysis thread holds for the whole of a kernel rebuild.
    busy_ring = AnalysisRing(96000 * 12)
    busy_ring.sample_rate = 96000.0
    busy_ring.write(sine(440.0, 80000, 96000))
    busy = AnalysisEngine(busy_ring)
    inside = threading.Event()
    real_rebuild = busy._rebuild

    def slow_rebuild(rate_now: int) -> None:
        inside.set()
        real_rebuild(rate_now)

    busy._rebuild = slow_rebuild
    rebuild = threading.Thread(target=busy._tick, daemon=True)
    rebuild.start()
    entered = inside.wait(10.0)
    started = time.perf_counter()
    busy.set_spectrum_range(25.0, 20000.0)
    busy.configure(chord_sensitivity=0.7)
    busy.reset()
    waited = time.perf_counter() - started
    rebuild.join(10.0)
    check("[F-ANALYZER-1] calls from the UI thread return promptly while the analyser rebuilds",
          entered and waited < 0.1,
          f"set_spectrum_range, configure and reset waited {waited * 1000:.0f} ms "
          "for the 96 kHz kernel build")
    check("... and the build still lands afterwards", busy._sample_rate == 96000)


def test_stale_build_dropped() -> None:
    print("AnalysisEngine: a build made with an old tuning reference is dropped")
    rate = 8000
    ring = AnalysisRing(rate * 12)
    ring.sample_rate = float(rate)
    ring.write(sine(440.0, 20000, rate))
    engine = AnalysisEngine(ring, reference=440.0)
    real_tracker = analyzer_module.OnsetTracker

    def tracker_that_moves_the_reference(*args, **kwargs):
        # The UI thread changes the reference while the kernels are being built.
        engine.configure(reference=432.0)
        return real_tracker(*args, **kwargs)

    analyzer_module.OnsetTracker = tracker_that_moves_the_reference
    try:
        engine._tick()
    finally:
        analyzer_module.OnsetTracker = real_tracker
    check("a build started under reference 440 is not installed once 432 has arrived",
          engine._tones is None and engine._cqt is None and engine._sample_rate == 0,
          f"tones {engine._tones!r}, rate {engine._sample_rate}")
    engine._tick()
    check("the next frame builds again with the new reference",
          engine._tones is not None and engine._tones.reference == 432.0
          and engine._sample_rate == rate)


def main() -> int:
    test_scope_frame()
    test_scope_analyzer()
    test_engine_basics()
    test_engine_onsets_and_tempo()
    test_engine_scope()
    test_stale_build_dropped()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
