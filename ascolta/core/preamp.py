"""Gain stage with an automatic clip guard.

Pure DSP: no Qt, no threads, no locks. `process()` runs on the capture thread; the UI
hands over changes by setting plain attributes (`preamp_db`, `guard_enabled`) or the
`reset_requested` flag, which `process()` picks up at the start of the next block. That
is safe without a lock because attribute reads/writes are atomic under the GIL and
nothing here needs to observe a change "mid-block".

Two independent things happen:

- **Manual gain** (`preamp_db`, -24..+12 dB): a plain multiply, applied immediately.
- **The auto guard**, useful only where clipping happens in software: Windows mixes
  system audio in floating point, so WASAPI loopback capture can carry overs above
  0 dBFS intact -- they are only chopped when the file is quantised to 16- or 24-bit.
  A gain stage ahead of that quantisation can bring them back under a ceiling before
  it happens. The guard watches every block and, if the gain currently in effect would
  push a sample above the ceiling, drops to a new, lower gain -- ramped in over about
  10 ms, finishing before the first sample that would have clipped -- and holds that
  ceiling for the rest of the take. It never raises its own ceiling back up: that would
  be pumping. `reset()` (double-clicking PRE, or the end of a take when the setting says
  so) clears it, and the gain ramps back over the same 10 ms, so a reset never clicks.
  The engine resets at the END of a take, not the start: with Catch a take begins in
  the past, and a reset at the start would put a level step at the splice between the
  pre-roll and the live audio.

  A non-finite sample (NaN or inf, from a misbehaving driver) is written as silence and
  ignored by the guard: one bad sample must not pull the gain to nothing for the rest
  of the take.

  For a hardware input the clip already happened in the sound card before any of this
  code runs, so the guard is off there by default and cannot undo anything -- it only
  reports `input_clipped` so the UI can tell you to turn the source down. It never
  claims to have fixed it.
"""

from __future__ import annotations

import numpy as np

#: The guard's ceiling, -0.3 dBFS.
CEILING_DB = -0.3
CEILING = float(10.0 ** (CEILING_DB / 20.0))
#: Extra headroom folded into the guard's new gain so it lands comfortably under the
#: ceiling instead of exactly on it.
GUARD_MARGIN_DB = 1.0
GUARD_MARGIN = float(10.0 ** (-GUARD_MARGIN_DB / 20.0))
#: The ramp's nominal length; capped shorter when it has to finish before an over.
RAMP_SECONDS = 0.010

GAIN_MIN_DB = -24.0
GAIN_MAX_DB = 12.0


def db_to_lin(db: float) -> float:
    """Linear gain for a level in dB.

    Contract:
        requires db is a real number below about 6100 (a Python float above that
                 raises OverflowError; the callers pass _clamp_db's result)
        ensures  10 ** (db / 20) as a float, never negative: strictly increasing and
                 positive from about -6400 dB up (below that it underflows, and is 0.0
                 from about -6500 dB down), 1.0 at 0 dB, 0.0 at -inf, nan at nan
    """
    return float(10.0 ** (db / 20.0))


def lin_to_db(lin: float) -> float:
    if lin <= 0.0:
        return GAIN_MIN_DB
    return float(20.0 * np.log10(lin))


def _clamp_db(db: float) -> float:
    """Clamp a PRE gain in dB to its range. NaN or infinity is unity gain (0 dB), never the
    loudest setting: max(lo, min(hi, nan)) would return the top of the range.

    Contract:
        requires float(db) succeeds (a number, or text that reads as one)
        ensures  GAIN_MIN_DB <= result <= GAIN_MAX_DB; result == float(db) when that is
                 inside the range; the nearer bound when it is outside;
                 0.0 when it is not finite (NaN, +inf and -inf alike)
    """
    db = float(db)
    if not np.isfinite(db):
        return 0.0
    return max(GAIN_MIN_DB, min(GAIN_MAX_DB, db))


class Preamp:
    """A gain stage plus an optional automatic clip guard.

    `process(block)` takes and returns a float32 `(frames, channels)` array of the same
    shape. Call it once per capture block, in order, on one thread only -- the ramp and
    the "never raise" rule both depend on seeing every block in sequence.
    """

    def __init__(
        self,
        preamp_db: float = 0.0,
        guard_enabled: bool = False,
        sample_rate: int = 48000,
        is_loopback: bool = False,
    ) -> None:
        self.preamp_db = float(preamp_db)
        self.guard_enabled = bool(guard_enabled)
        self.sample_rate = int(sample_rate) or 48000
        self.is_loopback = bool(is_loopback)
        #: Set by the UI; process() consumes it at the start of the next block.
        self.reset_requested = False

        self.input_clipped = False
        self._clamped_count = 0

        self._gain = db_to_lin(_clamp_db(self.preamp_db))
        #: The guard's own ceiling on the gain, in linear units. +inf means "hasn't
        #: had to limit anything yet". Only ever moves down, until reset().
        self._guard_ceiling = float("inf")
        self._guard_db = 0.0

    # ---------------------------------------------------------------- state

    @property
    def guard_db(self) -> float:
        """The guard's current reduction, in dB. 0 or negative."""
        return self._guard_db

    @property
    def guarded(self) -> bool:
        return self._guard_db < 0.0

    @property
    def effective_db(self) -> float:
        return lin_to_db(self._gain)

    @property
    def clamped_count(self) -> int:
        return self._clamped_count

    def reset(self) -> None:
        """Guard cleared. The gain itself ramps back to the manual value over the next
        block (see process), so this is click-free. Capture thread only; the UI sets
        `reset_requested` instead."""
        self._guard_ceiling = float("inf")
        self._guard_db = 0.0
        self._clamped_count = 0

    # -------------------------------------------------------------- process

    def process(self, block: np.ndarray) -> np.ndarray:
        if self.reset_requested:
            # Clear the flag first: a request the UI makes while this runs survives
            # to the next block instead of being wiped.
            self.reset_requested = False
            self.reset()

        frames = block.shape[0]
        if frames == 0:
            return block

        # One read of each UI-owned attribute per block, so a change landing mid-call
        # can't leave half of this block's decisions on the old value.
        guard_enabled = self.guard_enabled
        manual_gain = db_to_lin(_clamp_db(self.preamp_db))
        pre_peak = float(np.abs(block).max()) if block.size else 0.0
        if not np.isfinite(pre_peak):
            block = np.nan_to_num(block, nan=0.0, posinf=0.0, neginf=0.0)
            pre_peak = float(np.abs(block).max())

        # A hardware input clips before this code ever sees it -- only meaningful,
        # and only reported, for a source that isn't loopback (see module docstring).
        self.input_clipped = (not self.is_loopback) and pre_peak >= 0.999

        start_gain = self._gain
        ceiling_gain = self._guard_ceiling if guard_enabled else float("inf")
        current_gain = min(manual_gain, ceiling_gain)

        guard_tightened = False
        if guard_enabled and pre_peak > 0.0 and pre_peak * current_gain > CEILING:
            new_ceiling = (CEILING / pre_peak) * GUARD_MARGIN
            if new_ceiling < self._guard_ceiling:
                self._guard_ceiling = new_ceiling
                guard_tightened = True
            current_gain = min(manual_gain, self._guard_ceiling)

        end_gain = current_gain
        if guard_enabled and self._guard_ceiling < float("inf") and manual_gain > 0.0:
            ratio = min(1.0, self._guard_ceiling / manual_gain)
            self._guard_db = min(0.0, lin_to_db(ratio)) if ratio > 0.0 else GAIN_MIN_DB
        else:
            self._guard_db = 0.0

        # Once the guard has ever had to limit this take, keep the safety clamp on for
        # every later block too -- a cheap net for whatever the ramp itself can't catch.
        guard_live = guard_enabled and self._guard_ceiling < float("inf")

        if end_gain == start_gain:
            out = block if end_gain == 1.0 else block * np.float32(end_gain)
            clamped = 0
            if guard_live:
                out, clamped = _safety_clamp(out, fresh=(out is not block))
            self._gain = end_gain
            self._clamped_count += clamped
            return out

        ramp_len = min(max(1, int(self.sample_rate * RAMP_SECONDS)), frames)
        if guard_tightened:
            # Must finish at or before the first sample that would have exceeded the
            # ceiling at the gain that was in effect before this block.
            frame_peak = np.abs(block).max(axis=1) if block.ndim == 2 else np.abs(block)
            over = frame_peak * start_gain > CEILING
            over_idx = int(np.argmax(over)) if np.any(over) else frames
            ramp_len = min(ramp_len, over_idx)

        out = np.empty_like(block)
        if ramp_len > 0:
            ramp = np.linspace(start_gain, end_gain, ramp_len, dtype=np.float64)
            out[:ramp_len] = block[:ramp_len] * ramp.astype(np.float32)[:, None]
        if ramp_len < frames:
            out[ramp_len:] = block[ramp_len:] * np.float32(end_gain)

        clamped = 0
        if guard_live:
            out, clamped = _safety_clamp(out, fresh=True)
        self._clamped_count += clamped
        self._gain = end_gain
        return out


def _safety_clamp(arr: np.ndarray, fresh: bool) -> tuple[np.ndarray, int]:
    """Clip to +/-CEILING, counting how many samples needed it. `fresh` says whether
    `arr` is a buffer this call already allocated (safe to clip in place) rather than
    the caller's own block (never touched in place)."""
    over = np.abs(arr) > CEILING
    count = int(np.count_nonzero(over))
    if count:
        if fresh:
            np.clip(arr, -CEILING, CEILING, out=arr)
        else:
            arr = np.clip(arr, -CEILING, CEILING)
    return arr, count
