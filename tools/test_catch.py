"""Catch: a take that starts in the past must be gapless, exact, and honest.

Drives the real CaptureEngine and WriterThread with a synthetic "capture thread"
feeding a sample-index ramp (left = +n, right = -n), so every sample in the written
file says exactly where it came from. Then checks:

  1. the file is one unbroken ramp: no gap, no repeat, where pre-roll meets live audio;
  2. it starts exactly `catch` seconds before the first live block;
  3. a Catch longer than the history available is trimmed to what exists, not padded;
  4. a normal RECORD (catch 0) is unchanged;
  5. the ramp check itself goes RED on a file with one repeated block (proven, below);
  6. a pre-roll that takes longer to write than the live queue can hold drops nothing:
     the live audio that arrives during the flush is kept, in order, behind it.

No sound card needed. Usage: python tools/test_catch.py
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import soundfile as sf

from ascolta.core.engine import CaptureEngine, EngineState, RecordingSpec, SessionInfo
from ascolta.core.formats import AudioFormat
from ascolta.core.ringbuffer import BlockQueue, HistoryRing
from ascolta.core.writer import WriterThread

RATE = 8000        # small, so the float32 ramp stays exact and the test is quick
BLOCK = 160        # 20 ms


class FakeFeeder:
    """Stands in for a backend's capture thread."""

    def __init__(self, engine: CaptureEngine) -> None:
        self.engine = engine
        self.n = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            idx = np.arange(self.n, self.n + BLOCK, dtype=np.float32)
            self.engine._on_block(np.stack([idx, -idx], axis=1))
            self.n += BLOCK
            time.sleep(BLOCK / RATE / 8)   # 8x real time at best; see wait_until

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()


def make_engine(history_seconds: float) -> CaptureEngine:
    engine = CaptureEngine()
    engine._stream = object()   # "a source is open"
    engine._session = SessionInfo(sample_rate=RATE, channels=2)
    engine._history = HistoryRing(int(RATE * history_seconds), 2)
    engine._state = EngineState.MONITORING
    return engine


def ramp_ok(left: np.ndarray, right: np.ndarray) -> tuple[bool, str]:
    if len(left) == 0:
        return False, "empty file"
    steps = np.diff(left)
    if not np.all(steps == 1.0):
        bad = int(np.argmax(steps != 1.0))
        return False, f"break at frame {bad}: {left[bad]:.0f} -> {left[bad + 1]:.0f}"
    if not np.array_equal(right, -left):
        return False, "channels disagree"
    return True, "unbroken"


def wait_until(feeder: FakeFeeder, frames: int, timeout: float = 60.0) -> None:
    """Block until the feeder has produced `frames` frames.

    Every case's premise is how much audio exists, never how long the wall clock ran.
    The feeder's sleep is 2.5 ms, and how long that really takes varies. On CI's one
    failed run (2026-12-06) the first case's feeder had made 3.3 s of audio in the second
    the old test slept, where 8 s was assumed; a later case in the same run ran near 8x.
    So the history held 3.3 s when the 5 s Catch began, the engine rightly trimmed the
    take, and the case failed. Why that first second was slow is not known. So wait on
    the frame count.
    """
    deadline = time.monotonic() + timeout
    while feeder.n < frames:
        if time.monotonic() > deadline:
            raise RuntimeError(f"the feeder made {feeder.n} of {frames} frames in {timeout:.0f} s")
        time.sleep(0.005)


def first_sample(data: np.ndarray) -> float:
    """The file's first sample, or NaN for an empty file, so a case can still report."""
    return float(data[0, 0]) if len(data) else float("nan")


def take(catch: float, history_seconds: float, before: float, during: float, folder: Path):
    engine = make_engine(history_seconds)
    feeder = FakeFeeder(engine)
    feeder.start()
    try:
        wait_until(feeder, int(before * RATE))
        first_live_guess = feeder.n
        spec = RecordingSpec(
            path=folder / f"catch_{catch:g}_{history_seconds:g}.wav",
            audio_format=AudioFormat.WAV, bit_depth=32, catch_seconds=catch,
        )
        assert engine.start_recording(spec), "start_recording refused"
        wait_until(feeder, first_live_guess + int(during * RATE))
        engine.stop_recording(wait=True)
    finally:
        feeder.stop()
    data, rate = sf.read(str(spec.path), dtype="float32", always_2d=True)
    return engine, data, first_live_guess


SLOW_RATE = 1000
SLOW_BLOCK = 100


class SlowFlushWriter(WriterThread):
    """Writes each one-second pre-roll chunk slowly, as a busy drive would; live
    blocks go at full speed, so any drop is the flush's doing alone."""

    def _write(self, block) -> None:
        if len(block) >= SLOW_RATE:
            time.sleep(0.25)
        super()._write(block)


def slow_flush(folder: Path) -> bool:
    """Six seconds of pre-roll at 0.25 s a chunk (1.5 s to flush) against a live
    queue that holds 0.8 s: the writer must keep what arrives meanwhile."""
    queue = BlockQueue(max_blocks=8)
    preroll_frames = 6 * SLOW_RATE
    preroll = np.arange(0, preroll_frames, dtype=np.float32).reshape(-1, 1)
    results: list = []
    path = folder / "slow_flush.wav"
    writer = SlowFlushWriter(
        path, SLOW_RATE, 1, AudioFormat.WAV, 32, queue,
        on_finished=results.append, on_error=lambda message: None,
        preroll=lambda: preroll,
    )
    writer.start()
    writer.wait_until_open()
    n, fed = preroll_frames, 0
    end = time.monotonic() + 2.0
    while time.monotonic() < end:   # live audio keeps coming while the past is written
        queue.put(np.arange(n, n + SLOW_BLOCK, dtype=np.float32).reshape(-1, 1))
        n += SLOW_BLOCK
        fed += SLOW_BLOCK
        time.sleep(SLOW_BLOCK / SLOW_RATE)
    writer.request_stop()
    writer.join(20)
    data, _ = sf.read(str(path), dtype="float32", always_2d=True)
    ok, why = ramp_ok(data[:, 0], -data[:, 0])
    expected = preroll_frames + fed
    complete = len(data) == expected and queue.dropped_frames == 0
    print(f"slow pre-roll flush: {why}; {len(data)} of {expected} frames written, "
          f"{queue.dropped_frames} dropped -> {'PASS' if ok and complete else 'FAIL'}")
    return ok and complete


def main() -> int:
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)

        # 1 + 2: a 5 s Catch with exactly enough history: the 20 s ring less the engine's
        # 15 s margin leaves 5 s to reach back into, and 8 s have been fed by then.
        engine, data, live = take(catch=5.0, history_seconds=20, before=8, during=3, folder=folder)
        ok, why = ramp_ok(data[:, 0], data[:, 1])
        mark = engine._catch_mark
        starts_right = (mark is not None and mark >= live
                        and first_sample(data) == mark - 5 * RATE)
        print(f"catch 5 s: {why}; first sample {first_sample(data):.0f}, mark {mark}, "
              f"pre-roll {5*RATE} frames -> {'PASS' if ok and starts_right else 'FAIL'}")
        failures += not (ok and starts_right)

        # 3: ask for 30 s when only ~2 s exist -> trimmed to what exists, from sample 0
        engine, data, _ = take(catch=30.0, history_seconds=60, before=2, during=2, folder=folder)
        ok, why = ramp_ok(data[:, 0], data[:, 1])
        trimmed = first_sample(data) == 0.0
        print(f"catch 30 s with ~2 s of history: {why}; starts at {first_sample(data):.0f} -> "
              f"{'PASS' if ok and trimmed else 'FAIL'}")
        failures += not (ok and trimmed)

        # 4: plain record, no Catch: starts at the first live block
        engine, data, live = take(catch=0.0, history_seconds=20, before=3, during=2, folder=folder)
        ok, why = ramp_ok(data[:, 0], data[:, 1])
        # Nothing from before the take. `live` is the feeder's count read just before the
        # take began, so a file that starts below it holds audio from the past. (This was
        # `>= 2 * RATE`, which let a full second of the past through unnoticed.)
        late = first_sample(data) >= live
        print(f"plain record: {why}; starts at {first_sample(data):.0f} -> "
              f"{'PASS' if ok and late else 'FAIL'}")
        failures += not (ok and late)

        # 6: a pre-roll flush slower than the live queue must not lose live audio
        failures += not slow_flush(folder)

    # 5: prove the checker can fail: repeat one block in an otherwise perfect ramp
    ramp = np.arange(0, 4000, dtype=np.float32)
    broken = np.concatenate([ramp[:2000], ramp[1840:]])
    ok, why = ramp_ok(broken, -broken)
    print(f"red case (a repeated block): {why} -> {'PASS' if not ok else 'FAIL (checker is blind)'}")
    failures += ok

    print("ALL PASS" if not failures else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
