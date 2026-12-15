"""Onset envelope and tempo estimation.

Click tracks at known tempos, in and out of the search range, and each helper of the
estimator on an input whose answer can be worked out by hand.

No sound card needed. Usage: python tools/test_w1_dsp_tempo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.dsp import tempo as tempo_module
from ascolta.dsp.tempo import OnsetTracker, TempoAnalyzer, TempoEstimate

RATE = 48000
FRAME_RATE = RATE / 512.0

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


def pulse_train(bpm: float, seconds: float = 12.0, frame_rate: float = FRAME_RATE,
                strength: float = 100.0) -> np.ndarray:
    """An onset envelope with one impulse per beat. A real drum hit scores about 200."""
    n = int(seconds * frame_rate)
    envelope = np.zeros(n, dtype=np.float32)
    period = 60.0 * frame_rate / bpm
    positions = np.round(np.arange(0, n, period)).astype(int)
    envelope[positions[positions < n]] = strength
    return envelope


def settle(analyzer: TempoAnalyzer, envelope: np.ndarray, times: int = 6) -> TempoEstimate:
    estimate = TempoEstimate()
    for _ in range(times):
        estimate = analyzer.analyse(envelope)
    return estimate


def click_track(bpm: float, seconds: float) -> np.ndarray:
    """Audio: a short noise burst on every beat."""
    rng = np.random.default_rng(3)
    audio = np.zeros(int(seconds * RATE), dtype=np.float32)
    burst = (rng.standard_normal(480) * np.exp(-np.arange(480) / 80.0)).astype(np.float32)
    step = 60.0 / bpm * RATE
    for k in range(int(seconds * bpm / 60.0)):
        start = int(round(k * step))
        audio[start:start + 480] += burst[: audio.size - start]
    return audio


def test_onsets() -> None:
    print("OnsetTracker")
    tracker = OnsetTracker(RATE)
    check("the frame rate is sample rate / hop", tracker.frame_rate == RATE / 512)
    check("the envelope keeps 12 s of frames", tracker.envelope.maxlen == int(12.0 * RATE / 512))
    check("a frame of the wrong length is ignored",
          tracker.push(np.zeros(100, dtype=np.float32)) == 0.0 and len(tracker.envelope) == 0)
    silence = np.zeros(2048, dtype=np.float32)
    check("the first frame scores 0 (nothing to compare with)",
          tracker.push(silence) == 0.0 and len(tracker.envelope) == 1 and tracker.frame_index == 1)
    strengths = [tracker.push(silence) for _ in range(10)]
    check("silence after silence scores 0, with no NaN", strengths == [0.0] * 10)

    rng = np.random.default_rng(5)
    burst = (rng.standard_normal(2048) * 0.5).astype(np.float32)
    hit = tracker.push(burst)
    check("a broadband burst after silence is a strong onset", hit > 10.0, f"{hit:.1f}")
    after = [tracker.push(silence) for _ in range(4)]
    check("the frames after the burst are not onsets", max(after) < 0.05 * hit, f"{max(after):.2f}")
    check("an onset strength is never negative, whatever the frame does",
          min(after) >= 0.0 and all(v >= 0.0 for v in tracker.envelope))

    # Whitening: a soft hi-hat 0.5 s after a loud kick still counts, and a slow swell
    # does not. The kick sits low and the hat high, so they are different bands.
    levels = np.random.default_rng(2)
    rate = RATE
    drums = np.zeros(2048 + 512 * 120, dtype=np.float32)
    k = np.arange(1500)
    kick_at, hat_at = 600 + 5120, 600 + 5120 + 47 * 512
    drums[kick_at:kick_at + 1500] += (0.8 * np.sin(2 * np.pi * 80 * k / rate)
                                      * np.exp(-k / 500)).astype(np.float32)
    hat = np.diff(levels.standard_normal(300) * np.exp(-np.arange(300) / 60), prepend=0.0)
    drums[hat_at:hat_at + 300] += (0.2 * hat).astype(np.float32)
    kit = OnsetTracker(rate)
    scores = np.array([kit.push(drums[i * 512: i * 512 + 2048]) for i in range(110)])
    kick_hit, hat_hit = float(scores[8:22].max()), float(scores[55:75].max())
    check("a hat 12 dB under the kick, half a second later, scores at least a quarter of it",
          hat_hit >= 0.25 * kick_hit, f"kick {kick_hit:.0f}, hat {hat_hit:.0f}")
    swell = (np.linspace(0.01, 0.5, 2048 + 512 * 300)
             * np.sin(2 * np.pi * 440.0 * np.arange(2048 + 512 * 300) / rate)).astype(np.float32)
    ramp = OnsetTracker(rate)
    ramped = [ramp.push(swell[i * 512: i * 512 + 2048]) for i in range(300)]
    check("a slow swell of one tone gives next to no onsets",
          max(ramped[60:]) < 0.02 * hit, f"up to {max(ramped[60:]):.2f}")

    steady = OnsetTracker(RATE)
    t = np.arange(2048 + 512 * 60) / RATE
    tone = (0.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    scores = [steady.push(tone[i * 512: i * 512 + 2048]) for i in range(60)]
    check("[F-TEMPO-1] a steady tone stops producing onsets once it has been heard for a while",
          max(scores[40:]) < 0.05 * hit,
          f"strength up to {max(scores[40:]):.1f} per frame, against {hit:.1f} for a real burst")

    array = tracker.array()
    check("array() is the envelope as float32",
          array.dtype == np.float32 and array.size == len(tracker.envelope))
    tracker.reset()
    check("reset() clears the envelope and the frame count",
          len(tracker.envelope) == 0 and tracker.frame_index == 0
          and tracker.push(burst) == 0.0)

    for rate in (44100, 48000, 88200, 96000, 192000):
        other = OnsetTracker(rate)
        value = [other.push((rng.standard_normal(2048) * 0.1).astype(np.float32)) for _ in range(5)]
        if not (np.all(np.isfinite(value)) and other._bands.shape == (96, 1025)):
            check("the tracker builds and runs at 44.1, 48, 88.2, 96 and 192 kHz", False, str(rate))
            break
    else:
        check("the tracker builds and runs at 44.1, 48, 88.2, 96 and 192 kHz", True)


def test_tempo() -> None:
    print("TempoAnalyzer")
    analyzer = TempoAnalyzer(FRAME_RATE)
    default = analyzer.analyse(np.zeros(100, dtype=np.float32))
    check("an envelope shorter than four seconds gives no tempo",
          default.bpm == 0.0 and not default.locked)
    check("a silent envelope gives no tempo",
          analyzer.analyse(np.zeros(1125, dtype=np.float32)).bpm == 0.0)
    check("a constant envelope gives no tempo",
          analyzer.analyse(np.ones(1125, dtype=np.float32)).bpm == 0.0)

    results = {}
    for bpm in (75.0, 93.75, 112.5, 125.0, 187.5):  # whole numbers of frames per beat
        results[bpm] = settle(TempoAnalyzer(FRAME_RATE), pulse_train(bpm)).bpm
    worst = max(abs(got - bpm) / bpm for bpm, got in results.items())
    check("impulse trains with a whole number of frames per beat read within 1%",
          worst < 0.01, ", ".join(f"{b:g}->{g:.1f}" for b, g in results.items()))

    estimate = settle(analyzer, pulse_train(120.0))
    check("beat_period is 60 / bpm", abs(estimate.beat_period - 60.0 / estimate.bpm) < 1e-9)
    check("confidence and beat phase stay inside 0..1",
          0.0 <= estimate.confidence <= 1.0 and 0.0 <= estimate.beat_phase < 1.0)
    check("a clean click track locks", estimate.locked and estimate.confidence > 0.45,
          f"confidence {estimate.confidence:.2f}")
    check("last returns the standing estimate", analyzer.last is estimate)

    short = analyzer.analyse(np.zeros(10, dtype=np.float32))
    check("a bad frame keeps the standing estimate instead of blanking it", short is estimate)

    fast = settle(TempoAnalyzer(FRAME_RATE), pulse_train(240.0)).bpm
    check("a pulse faster than the range is reported an octave down (240 -> 120)",
          abs(fast - 120.0) < 2.0, f"{fast:.1f}")
    narrow = settle(TempoAnalyzer(FRAME_RATE, min_bpm=100, max_bpm=140), pulse_train(128.0)).bpm
    check("a custom range is honoured", 100.0 <= narrow <= 140.0 and abs(narrow - 128.0) < 2.0)

    # Hold: a standing 120 is not replaced by one odd frame of something else.
    holder = TempoAnalyzer(FRAME_RATE)
    settle(holder, pulse_train(120.0), times=8)
    once = holder.analyse(pulse_train(97.0)).bpm
    check("one frame of different evidence does not move a settled reading",
          abs(once - 120.0) < 2.0, f"{once:.1f}")
    moved = settle(holder, pulse_train(97.0), times=30).bpm
    check("sustained new evidence does move it", abs(moved - 97.0) < 2.0, f"{moved:.1f}")

    # [FX-1] The envelope grows for 12 s; the running evidence must grow with it. The odd
    # frame has to arrive while the envelope is still growing (a longer frame than any
    # before it), because that is the case where the evidence used to be thrown away.
    growing = TempoAnalyzer(FRAME_RATE)
    full = pulse_train(120.0)
    for size in range(400, 800, 100):
        growing.analyse(full[:size])
    first = growing.analyse(full[:800]).bpm
    odd = pulse_train(97.0, seconds=900 / FRAME_RATE)
    assert odd.size > 800
    after_one = growing.analyse(odd).bpm
    check("[FX-1] one longer frame of different evidence does not move a reading that is "
          "still being built up while the envelope grows",
          abs(first - 120.0) < 2.0 and abs(after_one - 120.0) < 2.0,
          f"{first:.1f} then {after_one:.1f}")

    analyzer.reset()
    check("reset() clears the estimate and the accumulated evidence",
          analyzer.last.bpm == 0.0 and analyzer._accumulated is None)

    other_rate = settle(TempoAnalyzer(96000 / 512.0), pulse_train(120.0, frame_rate=96000 / 512.0)).bpm
    check("the answer does not depend on the frame rate (96 kHz stream)",
          abs(other_rate - 120.0) < 2.0, f"{other_rate:.1f}")


def test_hold() -> None:
    """The hold rule on crafted scores: a rival has to win by SWITCH_MARGIN (25%)."""
    print("hold rule")
    standing, rival = 47, 56  # lags: about 120 and 100 BPM
    plan = {"a": 1.0, "b": 0.5}
    real_salience, real_prior, real_comb = (tempo_module._metrical_salience,
                                            tempo_module._tempo_prior, tempo_module._comb_score)

    def salience(autocorr, lags):
        return np.where(lags == standing, plan["a"], np.where(lags == rival, plan["b"], 0.0))

    tempo_module._metrical_salience = salience
    tempo_module._tempo_prior = lambda bpms, preferred: np.ones_like(bpms)
    tempo_module._comb_score = lambda signal, period: 1.0
    try:
        analyzer = TempoAnalyzer(FRAME_RATE)
        envelope = pulse_train(120.0)
        # Both lags need something to refine against: use a train with both periods.
        envelope = np.maximum(envelope, pulse_train(100.4))
        read = [analyzer.analyse(envelope).bpm]
        plan.update(a=0.85, b=1.0)  # the rival is 1.18 times better: under the margin
        read.append(analyzer.analyse(envelope).bpm)
        plan.update(a=0.7, b=1.0)  # 1.43 times better: over it
        read.append(analyzer.analyse(envelope).bpm)
    finally:
        (tempo_module._metrical_salience, tempo_module._tempo_prior,
         tempo_module._comb_score) = real_salience, real_prior, real_comb
    check("the first reading is the better-scoring candidate (about 120)",
          abs(read[0] - 120.0) < 3.0, f"{read[0]:.1f}")
    check("a rival 18% better does not displace the standing answer",
          abs(read[1] - 120.0) < 3.0, f"{read[1]:.1f}")
    check("a rival 43% better does", abs(read[2] - 100.4) < 3.0, f"{read[2]:.1f}")


def audio_tempo(audio: np.ndarray) -> TempoEstimate:
    """Run audio through the onset tracker and the estimator, as the engine does."""
    tracker = OnsetTracker(RATE)
    analyzer = TempoAnalyzer(tracker.frame_rate)
    estimate = TempoEstimate()
    for i in range((audio.size - 2048) // 512):
        tracker.push(audio[i * 512: i * 512 + 2048])
        if i > 400 and i % 47 == 0:
            estimate = analyzer.analyse(tracker.array())
    return estimate


def test_end_to_end() -> None:
    print("audio to tempo")
    results = {bpm: audio_tempo(click_track(bpm, 12.0)) for bpm in
               (72.0, 90.0, 100.0, 120.0, 126.0, 140.0, 174.0)}
    worst = max(abs(e.bpm - bpm) / bpm for bpm, e in results.items())
    check("12 s of clicks at 72, 90, 100, 120, 126, 140 and 174 BPM read within 1%",
          worst < 0.01, ", ".join(f"{b:g}->{e.bpm:.1f}" for b, e in results.items()))
    check("... and every one of them locks", all(e.locked for e in results.values()))

    # At 150 BPM a beat is 37.5 frames, so the autocorrelation peak is split across
    # lags 37 and 38 (0.48 each) while the half-time lag, 75, is whole (0.93) and wins.
    halves = {bpm: audio_tempo(click_track(bpm, 12.0)).bpm for bpm in (150.0, 190.0)}
    check("[F-TEMPO-2] clicks at 150 and 190 BPM read their own tempo, not half of it",
          all(abs(got - bpm) / bpm < 0.01 for bpm, got in halves.items()),
          ", ".join(f"{b:g}->{g:.1f}" for b, g in halves.items()))
    sweep = {bpm: audio_tempo(click_track(float(bpm), 12.0)) for bpm in range(65, 196, 10)}
    check("[F-TEMPO-2] clicks every 10 BPM from 65 to 195, on and off the frame grid, "
          "read within 1% and lock",
          all(abs(e.bpm - bpm) / bpm < 0.01 and e.locked for bpm, e in sweep.items()),
          ", ".join(f"{b}->{e.bpm:.1f}" for b, e in sweep.items()
                    if abs(e.bpm - b) / b >= 0.01 or not e.locked))
    # At the ends of the range the refined lag lands a hair outside it (59.89 BPM,
    # 200.58 BPM) and the true candidate is thrown away.
    edges = {bpm: audio_tempo(click_track(bpm, 12.0)).bpm for bpm in (60.0, 200.0)}
    check("[F-TEMPO-3] clicks at 60 and 200 BPM, the ends of the range, read 60 and 200",
          all(abs(got - bpm) / bpm < 0.01 for bpm, got in edges.items()),
          ", ".join(f"{b:g}->{g:.1f}" for b, g in edges.items()))

    t = np.arange(RATE * 12) / RATE
    steady = audio_tempo((0.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32))
    check("[F-TEMPO-1] a steady sine, which has no pulse at all, does not lock a tempo",
          not steady.locked, f"{steady.bpm:.1f} BPM, confidence {steady.confidence:.2f}")
    chord = sum(0.2 * np.sin(2 * np.pi * f * t) for f in (261.626, 329.628, 391.995))
    held = audio_tempo(chord.astype(np.float32))
    check("[F-TEMPO-1] a held chord does not lock a tempo", not held.locked,
          f"{held.bpm:.1f} BPM, confidence {held.confidence:.2f}")
    quiet = audio_tempo(np.zeros(RATE * 12, dtype=np.float32))
    check("digital silence gives no tempo and no lock", quiet.bpm == 0.0 and not quiet.locked)


def test_helpers() -> None:
    print("helpers")
    t = tempo_module
    check("_moving_average of a constant is that constant",
          np.allclose(t._moving_average(np.full(50, 3.0), 9), 3.0))
    check("_moving_average with a width under 3, or wider than the input, is zeros",
          not t._moving_average(np.ones(50), 1).any() and not t._moving_average(np.ones(5), 9).any())
    check("_moving_average keeps the length", t._moving_average(np.arange(40.0), 7).size == 40)

    signal = np.zeros(400)
    signal[::25] = 1.0
    corr = t._autocorrelate(signal)
    check("_autocorrelate is 1 at lag 0 and peaks at the period",
          abs(corr[0] - 1.0) < 1e-9 and int(np.argmax(corr[10:40])) + 10 == 25)
    check("the autocorrelation is biased: the peak at 4 periods is lower than at 1",
          corr[100] < corr[25])
    flat = t._autocorrelate(np.ones(64))
    check("a constant signal autocorrelates to zeros, not NaN",
          np.all(np.isfinite(flat)) and float(np.abs(flat).max()) < 1e-9)

    prior = t._tempo_prior(np.array([60.0, 120.0, 240.0]), 120.0)
    check("_tempo_prior is 1 at the preferred tempo and symmetric in octaves",
          prior[1] == 1.0 and abs(prior[0] - prior[2]) < 1e-12 and prior[0] < 1.0)

    scores = np.array([0.1, 0.9, 1.0, 0.8, 0.1, 0.1, 0.7, 0.1, 0.1, 0.1, 0.6])
    check("_top_candidates takes the best, skipping anything within two lags of a pick",
          t._top_candidates(scores, 3) == [2, 6, 10])
    check("_top_candidates returns fewer when there are not enough apart",
          t._top_candidates(np.array([1.0, 0.9, 0.8]), 5) == [0])

    autocorr = np.zeros(200)
    autocorr[[20, 40, 60, 80]] = 1.0
    salience = t._metrical_salience(autocorr, np.array([20, 30, 150]))
    check("_metrical_salience is 1 for a lag whose multiples all repeat",
          abs(salience[0] - 1.0) < 1e-12)
    check("... lower for one that only shares some of them",
          0.0 < salience[1] < salience[0])
    check("... and multiples past the end of the autocorrelation are left out, not wrapped",
          salience[2] == 0.0)
    negative = t._metrical_salience(-np.ones(100), np.array([10]))
    check("negative correlation counts as none", negative[0] == 0.0)

    x = np.arange(12, dtype=np.float64)
    peak = 1.0 - 0.01 * (x - 6.4) ** 2
    check("_refine_lag finds the vertex between two lags",
          abs(t._refine_lag(peak, 6) - 6.4) < 1e-9)
    check("_refine_lag leaves the first and last lags alone",
          t._refine_lag(peak, 0) == 0.0 and t._refine_lag(peak, 11) == 11.0)
    check("_refine_lag on a flat stretch returns the lag itself",
          t._refine_lag(np.ones(10), 4) == 4.0)

    train = np.zeros(600)
    train[::30] = 1.0
    rng = np.random.default_rng(11)
    check("_comb_score is high for the true period and low for a wrong one",
          t._comb_score(train, 30.0) > 0.9 and t._comb_score(train, 23.0) < 0.3,
          f"{t._comb_score(train, 30.0):.2f} vs {t._comb_score(train, 23.0):.2f}")
    check("_comb_score is 0 for a period under 2 frames or over half the signal",
          t._comb_score(train, 1.5) == 0.0 and t._comb_score(train, 300.0) == 0.0)
    check("_comb_score of noise is never negative",
          t._comb_score(rng.random(600), 30.0) >= 0.0)

    on_beat = np.zeros(601)
    on_beat[::30] = 1.0  # last impulse on the newest frame
    phase, strength = t._beat_phase(on_beat, 30.0)
    check("_beat_phase is 0 when the newest frame is on the beat",
          min(phase, 1.0 - phase) < 0.02 and strength > 0.9, f"phase {phase:.3f}")
    half = np.zeros(601)
    half[15::30] = 1.0  # last impulse half a beat before the newest frame
    phase, _ = t._beat_phase(half, 30.0)
    check("... and 0.5 when the last beat was half a period ago",
          abs(phase - 0.5) < 0.02, f"phase {phase:.3f}")
    check("_beat_phase of too short a signal is (0, 0)",
          t._beat_phase(np.ones(20), 30.0) == (0.0, 0.0)
          and t._beat_phase(np.ones(200), 1.0) == (0.0, 0.0))

    check("_stable_median of nothing is 0", t._stable_median([]) == 0.0)
    check("_stable_median ignores an octave-jumped outlier",
          abs(t._stable_median([120.0, 121.0, 119.0, 60.0, 120.0]) - 120.0) < 1e-9)


def test_pulse_stops() -> None:
    """When the drums stop, the readout must let go instead of freezing."""
    print("drums, then no pulse")
    seconds_of_drums, seconds_of_tone = 12, 24
    t = np.arange(RATE * seconds_of_tone) / RATE
    tone = (0.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    audio = np.concatenate([click_track(120.0, seconds_of_drums), tone])
    tracker = OnsetTracker(RATE)
    analyzer = TempoAnalyzer(tracker.frame_rate)
    timeline: list[tuple[float, TempoEstimate]] = []
    for i in range((audio.size - 2048) // 512):
        tracker.push(audio[i * 512: i * 512 + 2048])
        if i > 400 and i % 47 == 0:  # about twice a second, as the engine calls it
            timeline.append((i * 512 / RATE, analyzer.analyse(tracker.array())))
    at_end_of_drums = [e for when, e in timeline if when <= seconds_of_drums][-1]
    check("the drums lock first (120 BPM)",
          at_end_of_drums.locked and abs(at_end_of_drums.bpm - 120.0) < 1.5,
          f"{at_end_of_drums.bpm:.1f} BPM, confidence {at_end_of_drums.confidence:.2f}")
    unlocked_at = next((when for when, e in timeline
                        if when > seconds_of_drums and not e.locked), None)
    # The 12 s envelope still holds the last drum hits for 12 s after the drums stop;
    # from the moment the tone is all it holds, the fade takes a few seconds.
    check("after the drums stop and a tone follows, the readout unlocks within a few "
          "seconds of the last hit leaving the envelope",
          unlocked_at is not None and unlocked_at <= 2 * seconds_of_drums + 4.0,
          f"unlocked at {unlocked_at} s")
    final = timeline[-1][1]
    check("... and the stale tempo is not still showing at the end of the tone",
          not final.locked and final.confidence < 0.45,
          f"{final.bpm:.1f} BPM, confidence {final.confidence:.2f}")
    check("a lull of nothing but a tone never produces a lock by itself",
          unlocked_at is not None
          and all(not e.locked for when, e in timeline if when > unlocked_at))


def main() -> int:
    test_onsets()
    test_tempo()
    test_hold()
    test_end_to_end()
    test_pulse_stops()
    test_helpers()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
