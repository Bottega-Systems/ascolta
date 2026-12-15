"""The gain stage and its clip guard, block by block.

Exact gains and exact sample values where the maths gives them; the guard's promises
(never above the ceiling, never raises itself, finishes its ramp before the over, a
bad sample is silence) as properties.

No sound card needed. Usage: python tools/test_w1_core_preamp.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core import preamp as preamp_module
from ascolta.core.preamp import (
    CEILING,
    GAIN_MAX_DB,
    GAIN_MIN_DB,
    GUARD_MARGIN,
    Preamp,
    db_to_lin,
    lin_to_db,
)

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


def tone(level: float, frames: int = 960, channels: int = 2) -> np.ndarray:
    t = np.arange(frames, dtype=np.float32)
    wave = level * np.sin(2 * np.pi * 1000.0 * t / 48000.0)
    return np.repeat(wave[:, None], channels, axis=1).astype(np.float32)


def test_conversions() -> None:
    print("dB helpers")
    check("db_to_lin: 0 dB is 1, -6.0206 dB is a half, +20 dB is 10",
          db_to_lin(0.0) == 1.0 and abs(db_to_lin(-6.0206) - 0.5) < 1e-5
          and abs(db_to_lin(20.0) - 10.0) < 1e-12)
    check("lin_to_db is the inverse of db_to_lin",
          all(abs(lin_to_db(db_to_lin(db)) - db) < 1e-9 for db in (-24, -3.3, 0, 7.5, 12)))
    check("lin_to_db of zero or a negative gain is the bottom of the range, not -inf",
          lin_to_db(0.0) == GAIN_MIN_DB and lin_to_db(-1.0) == GAIN_MIN_DB)
    check("the ceiling is -0.3 dBFS", abs(20 * np.log10(CEILING) + 0.3) < 1e-9)
    from ascolta.core.preamp import _clamp_db
    check("a gain that is not a number (NaN, +inf, -inf) is unity, 0 dB, not +12 dB",
          all(_clamp_db(v) == 0.0 for v in (float("nan"), float("inf"), float("-inf"))),
          str([_clamp_db(v) for v in (float("nan"), float("inf"), float("-inf"))]))
    check("finite gains still clamp to the PRE range",
          (_clamp_db(99), _clamp_db(-99), _clamp_db(3.5)) == (GAIN_MAX_DB, GAIN_MIN_DB, 3.5))


def test_manual_gain() -> None:
    print("manual gain")
    block = tone(0.25)
    unity = Preamp()
    out = unity.process(block)
    check("unity gain hands back the very same block (no copy)", out is block)

    empty = np.zeros((0, 2), dtype=np.float32)
    check("an empty block passes straight through", unity.process(empty) is empty)

    plus = Preamp(preamp_db=6.0)
    out = plus.process(block)
    check("+6 dB multiplies every sample by 10^(6/20)",
          np.allclose(out, block * db_to_lin(6.0), rtol=1e-6) and out.dtype == np.float32)
    check("the caller's block is not modified", np.array_equal(block, tone(0.25)))
    check("effective_db reports the gain in effect", abs(plus.effective_db - 6.0) < 1e-6)

    hot = Preamp(preamp_db=99.0)
    hot.process(block)
    cold = Preamp(preamp_db=-99.0)
    cold.process(block)
    check("the manual gain is clamped to -24..+12 dB",
          abs(hot.effective_db - GAIN_MAX_DB) < 1e-6
          and abs(cold.effective_db - GAIN_MIN_DB) < 1e-6)

    # A change of gain ramps over 10 ms, so there is no click.
    mover = Preamp(preamp_db=0.0)
    ones = np.ones((960, 2), dtype=np.float32) * 0.1
    mover.process(ones)
    mover.preamp_db = -6.0
    out = mover.process(ones)
    target = 0.1 * db_to_lin(-6.0)
    ramp_frames = int(48000 * preamp_module.RAMP_SECONDS)
    check("a gain change starts from the old gain",
          abs(float(out[0, 0]) - 0.1) < 1e-6, f"first sample {out[0, 0]:.4f}")
    check("a gain change ramps monotonically over 10 ms",
          np.all(np.diff(out[:ramp_frames, 0]) <= 1e-9)
          and abs(float(out[ramp_frames - 1, 0]) - target) < 1e-6)
    check("after the ramp the block is at the new gain",
          np.allclose(out[ramp_frames:], target, rtol=1e-6))
    out = mover.process(ones)
    check("the next block is at the new gain throughout",
          np.allclose(out, target, rtol=1e-6))

    short = Preamp(preamp_db=0.0)
    short.process(ones[:16])
    short.preamp_db = -12.0
    out = short.process(ones[:16])
    check("a block shorter than the ramp still ends on the new gain",
          abs(float(out[-1, 0]) - 0.1 * db_to_lin(-12.0)) < 1e-6)


def test_guard() -> None:
    print("clip guard")
    loud = tone(1.5)

    off = Preamp(guard_enabled=False, is_loopback=True)
    out = off.process(loud)
    check("with the guard off, overs pass through untouched",
          out is loud and not off.guarded and off.guard_db == 0.0)

    guard = Preamp(guard_enabled=True, is_loopback=True)
    out = guard.process(loud)
    peak = float(np.abs(out).max())
    check("with the guard on, nothing leaves above the ceiling",
          peak <= CEILING + 1e-6, f"peak {peak:.4f}")
    expected_gain = CEILING / float(np.abs(loud).max()) * GUARD_MARGIN
    check("the guard's gain is ceiling / peak, less the 1 dB margin",
          abs(db_to_lin(guard.effective_db) - expected_gain) < 1e-6)
    check("the margin is exactly 1 dB, written out and not read back from the module",
          abs(20.0 * np.log10(GUARD_MARGIN) + 1.0) < 1e-9
          and abs(GUARD_MARGIN - 10 ** (-1 / 20)) < 1e-12
          and abs(db_to_lin(guard.effective_db) - CEILING / float(np.abs(loud).max()) * 10 ** (-1 / 20)) < 1e-6)
    check("guarded is set and guard_db is the reduction in dB",
          guard.guarded and abs(guard.guard_db - lin_to_db(expected_gain)) < 1e-6)
    check("the caller's block is never clipped in place",
          float(np.abs(loud).max()) > 1.4)

    quiet = tone(0.1)
    out = guard.process(quiet)
    check("the guard never raises itself: a quiet block keeps the reduced gain",
          np.allclose(out, quiet * np.float32(expected_gain), rtol=1e-5))

    louder = tone(3.0)
    out = guard.process(louder)
    lower = CEILING / 3.0 * GUARD_MARGIN
    check("a louder over tightens the guard further",
          abs(db_to_lin(guard.effective_db) - lower) < 1e-5
          and float(np.abs(out).max()) <= CEILING + 1e-6)

    # The ramp has to be over before the first sample that would have clipped.
    late = np.zeros((960, 2), dtype=np.float32)
    late[:] = 0.2
    late[100:] = 2.0
    ramping = Preamp(guard_enabled=True, is_loopback=True)
    out = ramping.process(late)
    end_gain = CEILING / 2.0 * GUARD_MARGIN
    check("the ramp starts at the old gain",
          abs(float(out[0, 0]) - 0.2) < 1e-6)
    check("the ramp finishes before the first over",
          abs(float(out[99, 0]) - 0.2 * end_gain) < 1e-6
          and np.allclose(out[100:], 2.0 * end_gain, rtol=1e-6))

    first = np.full((64, 2), 2.0, dtype=np.float32)
    instant = Preamp(guard_enabled=True, is_loopback=True)
    out = instant.process(first)
    check("an over on the very first sample is caught with no ramp at all",
          np.allclose(out, 2.0 * end_gain, rtol=1e-6))

    # Manual gain below the guard's ceiling: the guard is no longer what limits.
    guard2 = Preamp(guard_enabled=True, is_loopback=True)
    guard2.process(tone(1.5))
    guard2.preamp_db = -20.0
    guard2.process(tone(0.1))
    guard2.process(tone(0.1))
    check("guard_db returns to 0 when the manual gain is below the guard's ceiling",
          guard2.guard_db == 0.0 and abs(guard2.effective_db + 20.0) < 1e-6)

    boosted = Preamp(preamp_db=12.0, guard_enabled=True, is_loopback=True)
    out = boosted.process(tone(0.5))  # 0.5 * 3.98 = 1.99, an over made by the gain
    check("the guard also catches an over the manual gain created",
          float(np.abs(out).max()) <= CEILING + 1e-6 and boosted.guarded)


def test_reset() -> None:
    print("reset")
    guard = Preamp(guard_enabled=True, is_loopback=True)
    guard.process(tone(2.0))
    check("the guard is holding before the reset", guard.guarded)
    guard.reset_requested = True
    quiet = np.full((960, 2), 0.1, dtype=np.float32)
    out = guard.process(quiet)
    check("reset_requested is consumed by the next block",
          guard.reset_requested is False and not guard.guarded and guard.guard_db == 0.0)
    held = CEILING / 2.0 * GUARD_MARGIN
    check("the gain ramps back up from the guarded value (no click)",
          abs(float(out[0, 0]) - 0.1 * held) < 1e-6
          and np.all(np.diff(out[:480, 0]) >= -1e-9)
          and abs(float(out[-1, 0]) - 0.1) < 1e-6)
    check("clamped_count is cleared by a reset", guard.clamped_count == 0)

    turned_off = Preamp(guard_enabled=True, is_loopback=True)
    turned_off.process(tone(2.0))
    turned_off.guard_enabled = False
    out = turned_off.process(quiet)
    check("turning the guard off releases its reduction",
          not turned_off.guarded and abs(float(out[-1, 0]) - 0.1) < 1e-6)


def test_input_clipped() -> None:
    print("input_clipped and bad samples")
    hardware = Preamp(is_loopback=False)
    hardware.process(tone(1.0))
    check("a full-scale block on a hardware input sets input_clipped",
          hardware.input_clipped)
    edge = Preamp(is_loopback=False)
    edge.process(np.full((64, 2), np.float32(0.999), dtype=np.float32))
    check("a block peaking at exactly 0.999 counts as clipped", edge.input_clipped)
    edge.process(np.full((64, 2), np.float32(0.9989), dtype=np.float32))
    check("a block peaking at 0.9989 does not", not edge.input_clipped)
    hardware.process(tone(0.5))
    check("input_clipped clears on the next clean block", not hardware.input_clipped)
    loopback = Preamp(is_loopback=True)
    loopback.process(tone(1.2))
    check("input_clipped is never set for system audio", not loopback.input_clipped)

    bad = tone(0.25)
    bad[10, 0] = np.nan
    bad[20, 1] = np.inf
    bad[30, 0] = -np.inf
    guard = Preamp(guard_enabled=True, is_loopback=True)
    out = guard.process(bad)
    check("NaN and infinities are written as silence",
          np.all(np.isfinite(out)) and out[10, 0] == 0.0 and out[20, 1] == 0.0
          and out[30, 0] == 0.0)
    check("a bad sample does not trip the guard", not guard.guarded)
    check("the caller's block still holds the bad samples (it was not edited)",
          np.isnan(bad[10, 0]))
    good_rows = np.ones(bad.shape[0], dtype=bool)
    good_rows[[10, 20, 30]] = False
    check("the good samples around a bad one are unchanged",
          np.array_equal(out[good_rows], tone(0.25)[good_rows]))

    for rate in (44100, 48000, 88200, 96000, 192000):
        p = Preamp(sample_rate=rate)
        p.process(np.full((rate // 10, 1), 0.1, dtype=np.float32))
        p.preamp_db = -6.0
        out = p.process(np.full((rate // 10, 1), 0.1, dtype=np.float32))
        ramp_frames = int(rate * 0.010)
        settled = np.isclose(out[:, 0], 0.1 * db_to_lin(-6.0), rtol=1e-6)
        if not (settled[ramp_frames:].all() and not settled[: ramp_frames - 2].any()):
            check("the ramp is 10 ms at every sample rate", False, f"{rate} Hz")
            break
    else:
        check("the ramp is 10 ms at every sample rate", True)

    zero_rate = Preamp(sample_rate=0)
    check("a sample rate of 0 falls back to 48000", zero_rate.sample_rate == 48000)


def main() -> int:
    test_conversions()
    test_manual_gain()
    test_guard()
    test_reset()
    test_input_clipped()
    print()
    if known:
        print(f"{len(known)} known finding(s) still open: {', '.join(known)}")
    if failures:
        print(f"{len(failures)} FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
