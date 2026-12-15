"""The gain stage and its automatic clip guard: correctness on the real-time path.

Covers, in order: overs quantised to 16/24-bit come back clean; the guard's own
ceiling never relaxes during a take (no pumping) and `reset()` restores the manual
gain; a gain change never produces a bigger sample-to-sample jump than the signal
itself could already make; the ramp finishes at or before the first sample that
would have clipped; manual gain is exact; `CaptureEngine._on_block` feeds the
meters post-gain audio; a hardware-clipped input is reported, not "fixed"; the
identity fast path returns the same array; and a rough per-block cost.

No sound card needed. Usage: python tools/test_preamp.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core.preamp import CEILING, GAIN_MAX_DB, Preamp, db_to_lin, lin_to_db

RATE = 48000
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def blocks_of(signal: np.ndarray, size: int) -> list[np.ndarray]:
    return [signal[start:start + size] for start in range(0, len(signal), size)]


def make_signal(seconds: float, peak_db: float, kind: str, freq: float = 220.0) -> np.ndarray:
    n = int(RATE * seconds)
    t = np.arange(n) / RATE
    if kind == "sine":
        mono = np.sin(2 * np.pi * freq * t)
    elif kind == "square":
        mono = np.sign(np.sin(2 * np.pi * freq * t))
    else:
        raise ValueError(kind)
    mono = mono * db_to_lin(peak_db)
    return np.stack([mono, mono * 0.8], axis=1).astype(np.float32)


def overs_in_none_out() -> None:
    print("overs in (+6 dBFS), none out (16- and 24-bit)")
    for block_size in (256, 480, 1024, 333):
        signal = make_signal(1.0, peak_db=6.0, kind="sine", freq=220.0)
        preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
        outs = []
        clamped_after_first = 0
        for i, block in enumerate(blocks_of(signal, block_size)):
            outs.append(preamp.process(block))
            if i == 0:
                clamped_after_first = preamp.clamped_count
        out = np.concatenate(outs, axis=0)

        peak = float(np.abs(out).max())
        check(f"block {block_size}: peak stays under 0 dBFS", peak < 1.0, f"peak {peak:.4f}")

        extra_clamps = preamp.clamped_count - clamped_after_first
        check(f"block {block_size}: no safety clamps after the first block",
              extra_clamps == 0, f"{extra_clamps} extra clamped samples")

        pcm16 = np.round(np.clip(out, -1.0, 1.0) * 32767.0).astype(np.int16)
        check(f"block {block_size}: no 16-bit sample at full scale",
              int(np.max(np.abs(pcm16))) < 32767, f"max {int(np.max(np.abs(pcm16)))}")

        scale24 = float(2 ** 23 - 1)
        pcm24 = np.round(np.clip(out, -1.0, 1.0) * scale24)
        check(f"block {block_size}: no 24-bit sample at full scale",
              float(np.max(np.abs(pcm24))) < scale24, f"max {np.max(np.abs(pcm24)):.0f}")


def monotonic_gain() -> None:
    print("monotonic: the guard never raises gain during a take")
    preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    loud = make_signal(0.3, peak_db=6.0, kind="sine", freq=440.0)
    quiet = make_signal(1.0, peak_db=-30.0, kind="sine", freq=440.0)  # signal gets quieter

    trace = []
    for block in blocks_of(loud, 480) + blocks_of(quiet, 480):
        preamp.process(block)
        trace.append(preamp.effective_db)

    rises = [i for i in range(1, len(trace)) if trace[i] > trace[i - 1] + 1e-6]
    check("effective gain never rises while the guard is holding",
          not rises, f"rose at steps {rises[:5]}")
    check("the take did get guarded at all (test is meaningful)", preamp.guarded)

    preamp.reset_requested = True
    preamp.process(blocks_of(quiet, 480)[0])
    check("a reset restores the manual gain (by the end of the next block) and clears the guard",
          abs(preamp.effective_db) < 1e-6 and preamp.guard_db == 0.0 and not preamp.guarded,
          f"effective {preamp.effective_db}, guard_db {preamp.guard_db}")


def no_discontinuity() -> None:
    print("no discontinuity: a gain change can't jump further than the signal itself")
    for kind in ("sine", "square"):
        signal = make_signal(1.0, peak_db=6.0, kind=kind, freq=300.0)
        preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
        out = np.concatenate([preamp.process(b) for b in blocks_of(signal, 480)], axis=0)

        in_step = float(np.max(np.abs(np.diff(signal, axis=0))))
        out_step = float(np.max(np.abs(np.diff(out, axis=0))))
        # At 0 dB the gain only ever falls from 1.0, and every fall is ramped: the
        # output can't step further than the input does, plus a hair for the ramp.
        bound = in_step + 0.02
        check(f"{kind}: output step stays within input step x max gain",
              out_step <= bound, f"step {out_step:.4f} > bound {bound:.4f}")


def reset_is_ramped() -> None:
    print("a reset ramps back to the manual gain: no click")
    # The skeptic's case: a steady signal, the guard holding about -5 dB from an earlier
    # over, then a reset. An instant jump would step 0.043 between two samples.
    preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    preamp.process(np.full((480, 2), 1.5, dtype=np.float32))
    steady = np.full((480, 2), 0.1, dtype=np.float32)
    before = preamp.process(steady)
    preamp.reset_requested = True
    after = preamp.process(steady)
    joined = np.concatenate([before, after], axis=0)
    step = float(np.max(np.abs(np.diff(joined, axis=0))))
    check("largest sample-to-sample step across the reset is tiny", step < 0.002, f"{step:.4f}")
    check("and it does get back to the manual gain", abs(float(after[-1, 0]) - 0.1) < 1e-6,
          f"{float(after[-1, 0]):.5f}")


def non_finite_samples() -> None:
    print("NaN or inf from a driver: written as silence, and the guard ignores it")
    preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    bad = np.full((480, 2), 0.5, dtype=np.float32)
    bad[100, 0] = np.inf
    bad[200, 1] = np.nan
    bad[300, 0] = -np.inf
    out = preamp.process(bad)
    check("output is all finite", bool(np.all(np.isfinite(out))))
    check("the bad samples became silence", out[100, 0] == 0.0 and out[200, 1] == 0.0)
    check("the guard did not collapse the gain", not preamp.guarded and preamp.effective_db == 0.0,
          f"effective {preamp.effective_db}")
    good = preamp.process(np.full((480, 2), 0.5, dtype=np.float32))
    check("the next clean block passes at full gain", float(good.max()) == 0.5)
    # An inf on its own (a NaN alongside would mask it from max()).
    lone = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    spike = np.full((480, 2), 0.5, dtype=np.float32)
    spike[10, 1] = np.inf
    lone.process(spike)
    after = lone.process(np.full((480, 2), 0.5, dtype=np.float32))
    check("a lone inf doesn't silence the rest of the take", float(after.max()) == 0.5,
          f"next block peak {float(after.max()):.3f}, guard {lone.guard_db:.1f} dB")


def ramp_before_over() -> None:
    print("the ramp finishes at or before the first sample that would clip")

    # A steady low level, then a sudden jump to an over partway through the block.
    frames = 480
    over_at = 200
    block = np.full((frames, 2), 0.1, dtype=np.float32)
    block[over_at:, :] = 1.5

    preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    out = preamp.process(block)

    end_gain = db_to_lin(preamp.effective_db)
    gain_series = out[:over_at, 0] / block[:over_at, 0]
    settled = np.flatnonzero(np.abs(gain_series - end_gain) < 1e-4)
    finished_at = int(settled[0]) if settled.size else frames
    check("the ramp reaches the guarded gain at or before the over",
          finished_at <= over_at, f"reached at {finished_at}, over at {over_at}")

    post_peak = float(np.abs(out[over_at:]).max())
    check("nothing at or after the over exceeds the ceiling",
          post_peak <= CEILING + 1e-6, f"peak {post_peak:.5f}")

    # k = 0: the very first sample of a fresh block is already over -> immediate change.
    preamp2 = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    block2 = np.full((256, 2), 1.5, dtype=np.float32)
    out2 = preamp2.process(block2)
    expected = block2[0] * db_to_lin(preamp2.effective_db)
    check("k=0: the very first sample is already at the guarded gain",
          bool(np.allclose(out2[0], expected, atol=1e-5)))


def manual_gain_exact() -> None:
    print("manual gain is exact to 0.01 dB")
    block = np.full((64, 2), 0.01, dtype=np.float32)  # far under the ceiling
    for db in (-24.0, -2.5, 0.0, 6.0, 12.0):
        preamp = Preamp(preamp_db=db, guard_enabled=False)
        out = preamp.process(block)
        actual_db = lin_to_db(float(out[0, 0] / block[0, 0]))
        err = abs(actual_db - db)
        check(f"{db:+.1f} dB", err <= 0.01, f"error {err:.4f} dB")


def meters_post_gain() -> None:
    print("the meters read post-gain audio (_on_block order)")
    from ascolta.core.engine import CaptureEngine, EngineState, SessionInfo

    engine = CaptureEngine()
    engine._stream = object()  # "a source is open"
    engine._session = SessionInfo(sample_rate=RATE, channels=2)
    engine._state = EngineState.MONITORING
    engine.preamp.preamp_db = 6.0
    engine.preamp.guard_enabled = False

    block = np.full((480, 2), 0.1, dtype=np.float32)
    engine._on_block(block)

    expected_peak = 0.1 * db_to_lin(6.0)
    actual_peak = engine.levels.peak_max
    check("levels.peak matches the gained signal, not the raw input",
          abs(actual_peak - expected_peak) < 1e-4,
          f"expected {expected_peak:.4f}, got {actual_peak:.4f}")
    check("levels.clipping is off (post-gain peak is well under the ceiling)",
          not engine.levels.clipping)


def hardware_clip_input() -> None:
    print("a hardware-clipped input is reported, never claimed fixed")
    frames = 256
    t = np.arange(frames) / RATE
    flat = np.clip(np.sin(2 * np.pi * 300 * t) * 2.0, -1.0, 1.0).astype(np.float32)
    block = np.stack([flat, flat], axis=1)

    # Off by default for inputs (see AudioSettings.clip_guard_inputs) -- the guard
    # cannot undo a clip that already happened in the sound card.
    preamp = Preamp(preamp_db=0.0, guard_enabled=False, sample_rate=RATE, is_loopback=False)
    out = preamp.process(block)

    check("input_clipped is set for a flat-topped non-loopback block", preamp.input_clipped)
    check("the guard did not engage", not preamp.guarded, f"guard_db {preamp.guard_db}")
    check("the signal passes through unscaled -- nothing claims a fix",
          bool(np.array_equal(out, block)))

    # The same waveform on loopback never sets input_clipped: that flag is only
    # meaningful for a source that clips in hardware before Ascolta sees it.
    preamp_lb = Preamp(preamp_db=0.0, guard_enabled=False, sample_rate=RATE, is_loopback=True)
    preamp_lb.process(block)
    check("input_clipped stays False on a loopback source", not preamp_lb.input_clipped)


def unchanged_path() -> None:
    print("0 dB, guard idle: the identity fast path returns the same array")
    preamp = Preamp(preamp_db=0.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    block = (np.random.default_rng(2).standard_normal((480, 2)) * 0.05).astype(np.float32)
    out = preamp.process(block)
    check("same object, no copy", out is block)


def rough_cost() -> None:
    print("rough cost: process() on a 480-frame stereo block")
    preamp = Preamp(preamp_db=3.0, guard_enabled=True, sample_rate=RATE, is_loopback=True)
    block = (np.random.default_rng(3).standard_normal((480, 2)) * 0.3).astype(np.float32)

    for _ in range(50):
        preamp.process(block)  # warm up

    iterations = 3000
    start = time.perf_counter()
    for _ in range(iterations):
        preamp.process(block)
    elapsed = time.perf_counter() - start

    us_per_block = elapsed / iterations * 1e6
    print(f"  {us_per_block:.2f} us/block over {iterations} iterations")
    check("well under 50 us/block", us_per_block < 50.0, f"{us_per_block:.2f} us")


def main() -> int:
    overs_in_none_out()
    monotonic_gain()
    no_discontinuity()
    reset_is_ramped()
    non_finite_samples()
    ramp_before_over()
    manual_gain_exact()
    meters_post_gain()
    hardware_clip_input()
    unchanged_path()
    rough_cost()
    print()
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
