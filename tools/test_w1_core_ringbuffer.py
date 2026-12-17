"""The three buffers between the capture thread and everything else.

AnalysisRing (mono, newest-window, overwrite-oldest), HistoryRing (all channels, for
Catch) and BlockQueue (bounded, counts what it drops). Exact contents are checked with
ramps, so a read that is off by one sample fails.

No sound card needed. Usage: python tools/test_w1_core_ringbuffer.py
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core.ringbuffer import AnalysisRing, BlockQueue, HistoryRing

failures: list[str] = []
known: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    """A check that asserts the correct behaviour for a reported finding. It does not
    count toward the exit code: it says KNOWN-FAIL until the finding is fixed."""
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


def ramp(start: int, count: int) -> np.ndarray:
    return np.arange(start, start + count, dtype=np.float32)


def test_analysis_ring() -> None:
    print("AnalysisRing")
    ring = AnalysisRing(100)
    check("a new ring is empty and reports its capacity",
          ring.capacity == 100 and ring.total_written == 0)
    check("latest() is None until enough has been written", ring.latest(10) is None)

    ring.write(ramp(0, 30))
    got = ring.latest(10)
    check("latest() returns the newest samples in order",
          got is not None and np.array_equal(got, ramp(20, 10)))
    check("latest() of exactly what was written returns all of it",
          np.array_equal(ring.latest(30), ramp(0, 30)))
    check("latest() of one more than was written is None", ring.latest(31) is None)

    ring.write(ramp(30, 90))  # wraps: 120 written into 100
    check("total_written counts every sample, past the wrap", ring.total_written == 120)
    check("latest() across the wrap point is contiguous",
          np.array_equal(ring.latest(100), ramp(20, 100)))
    check("latest() of a short window after a wrap",
          np.array_equal(ring.latest(25), ramp(95, 25)))

    out = np.empty(25, dtype=np.float32)
    back = ring.latest(25, out)
    check("latest() fills and returns the caller's buffer", back is out)
    wrong = np.empty(7, dtype=np.float32)
    back = ring.latest(25, wrong)
    check("latest() ignores a buffer of the wrong length",
          back is not wrong and back.shape == (25,))

    try:
        ring.latest(101)
        raised = False
    except ValueError:
        raised = True
    check("latest() of more than the capacity raises ValueError", raised)

    ring.write(np.zeros(0, dtype=np.float32))
    check("an empty write changes nothing", ring.total_written == 120)

    # A block longer than the ring keeps only its tail.
    ring.write(ramp(1000, 250))
    check("a block longer than the ring is counted in full", ring.total_written == 370)
    check("[F-RING-1] a block longer than the ring keeps its newest samples, in order",
          np.array_equal(ring.latest(100), ramp(1150, 100)))

    # After an over-long block the write position must still agree with the counter:
    # the next small block has to land right after the tail, not somewhere inside it.
    ring.write(ramp(5000, 10))
    expect = np.concatenate([ramp(1160, 90), ramp(5000, 10)])
    check("[F-RING-1] a small block after an over-long one is read back in order",
          np.array_equal(ring.latest(100), expect))

    ring.reset()
    check("reset() empties the ring",
          ring.total_written == 0 and ring.latest(1) is None)
    check("reset() puts the tear guard's reach back to zero too", ring._reach == 0,
          f"_reach {ring._reach}")


def test_analysis_ring_forget() -> None:
    # forget() is what the engine calls on a change of source, while both other threads
    # run: the past goes out of reach, and the sample counter keeps counting.
    print("AnalysisRing.forget")
    ring = AnalysisRing(100)
    ring.write(ramp(0, 30))
    ring.forget()
    check("forget() leaves the sample counter where it was", ring.total_written == 30)
    check("after forget() nothing written before it can be read",
          ring.latest(1) is None and ring.read_range(20, 5) is None
          and ring.read_range(29, 1) is None)
    ring.write(ramp(30, 10))
    check("latest() returns what was written since, and no more",
          np.array_equal(ring.latest(10), ramp(30, 10)) and ring.latest(11) is None)
    check("read_range() returns what was written since, and refuses a range that starts "
          "before it",
          np.array_equal(ring.read_range(30, 10), ramp(30, 10))
          and ring.read_range(29, 5) is None)
    ring.write(ramp(40, 150))  # past the wrap: the forgotten samples are overwritten anyway
    check("once the ring has wrapped past the forgotten samples it reads as usual",
          np.array_equal(ring.latest(100), ramp(90, 100))
          and np.array_equal(ring.read_range(90, 100), ramp(90, 100)))
    ring.forget()
    ring.reset()
    ring.write(ramp(0, 5))
    check("reset() clears what forget() set", np.array_equal(ring.latest(5), ramp(0, 5)))

    # With a writer thread: every 8th read forgets first. No read may then begin before
    # the forgotten mark, and none may be torn.
    ring = AnalysisRing(4096)
    state = {"calls": 0, "mark": 0}

    def read(ring):
        state["calls"] += 1
        if state["calls"] % 8 == 0:
            ring.forget()
            state["mark"] = ring._forgotten
        before = ring.total_written
        got = ring.latest(512)
        after = ring.total_written
        return None if got is None else (got, max(before - 512, state["mark"]), after - 512)

    reads, torn, refused = _hammer(ring, 256, _wrapped_ramp, read)
    check("under a writer thread, no read reaches back past forget() and none is torn",
          reads > 50 and torn == 0, f"{torn} bad of {reads} reads, {refused} refused")


def test_analysis_ring_ranges() -> None:
    print("AnalysisRing.read_range")
    ring = AnalysisRing(64)
    ring.write(ramp(0, 50))
    check("read_range() returns the exact absolute range",
          np.array_equal(ring.read_range(10, 20), ramp(10, 20)))
    check("read_range() of audio not written yet is None", ring.read_range(40, 20) is None)
    check("read_range() of zero or negative length is None",
          ring.read_range(0, 0) is None and ring.read_range(0, -4) is None)
    check("read_range() longer than the ring is None", ring.read_range(0, 65) is None)

    ring.write(ramp(50, 50))  # 100 written, the first 36 are gone
    check("read_range() of overwritten audio is None", ring.read_range(35, 10) is None)
    check("read_range() at the oldest surviving sample works",
          np.array_equal(ring.read_range(36, 10), ramp(36, 10)))
    check("read_range() across the wrap point is contiguous",
          np.array_equal(ring.read_range(60, 40), ramp(60, 40)))
    out = np.empty(40, dtype=np.float32)
    check("read_range() fills the caller's buffer", ring.read_range(60, 40, out) is out)


def test_analysis_ring_tear() -> None:
    print("AnalysisRing under a writer thread")
    ring = AnalysisRing(4096)
    stop = threading.Event()
    counter = {"n": 0}

    def writer() -> None:
        while not stop.is_set():
            n = counter["n"]
            # Values wrap at 65536 so they stay exact in float32 however long this runs.
            ring.write(ramp(n % 65536, 256))
            counter["n"] = n + 256

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    bad = 0
    reads = 0
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        got = ring.latest(1024)
        if got is None:
            continue
        reads += 1
        # Every sample is its own index (mod 65536), so a torn read shows as a step
        # that is neither +1 nor the wrap.
        steps = np.diff(got)
        if not np.all((steps == 1.0) | (steps == -65535.0)):
            bad += 1
    stop.set()
    thread.join(2.0)
    check("a read is never a mixture of two moments (ramp stays a ramp)",
          reads > 50 and bad == 0, f"{bad} torn of {reads} reads")


def _wrapped_ramp(start: int, count: int) -> np.ndarray:
    """stream[i] == i % 65536, exact in float32 however long a test runs."""
    return (np.arange(start, start + count) % 65536).astype(np.float32)


def _stereo(start: int, count: int) -> np.ndarray:
    r = _wrapped_ramp(start, count)
    return np.stack([r, -r], axis=1)


def _hammer(ring, block_size: int, make_block, read, seconds: float = 1.0) -> tuple[int, int, int]:
    """Write a counting ramp from a thread while this thread reads. Returns
    (reads, torn, refused). A refused read (None) is the guard working. A torn read is
    one whose ramp has a step that is neither +1 nor the wrap, or whose lap is wrong
    (a clean ramp of the wrong moment), or whose channel 1 is not -channel 0.

    `read(ring)` returns None (refused) or (got, first, last): the array, and the lowest
    and highest absolute index its first sample may have, so a lap error is caught too.
    The run lasts `seconds`, longer (up to 6 s) only until 50 reads have been checked, so
    a slow CI runner does not fail the bar for being slow."""
    stop = threading.Event()
    counter = {"n": 0}

    def writer() -> None:
        while not stop.is_set():
            n = counter["n"]
            ring.write(make_block(n, block_size))
            counter["n"] = n + block_size

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    reads = torn = refused = 0
    try:
        started = time.monotonic()
        while True:
            elapsed = time.monotonic() - started
            if elapsed > 6.0 or (elapsed > seconds and reads > 50):
                break
            result = read(ring)
            if result is None:
                refused += 1
                continue
            got, first, last = result
            reads += 1
            lead = got if got.ndim == 1 else got[:, 0]
            steps = np.diff(lead)
            bad = not np.all((steps == 1.0) | (steps == -65535.0))
            # Which lap: lead[0] must be some index in [first, last], mod 65536.
            offset = (int(lead[0]) - first) % 65536
            bad = bad or first + offset > last
            if got.ndim == 2:
                bad = bad or not np.array_equal(got[:, 1], -lead)
            torn += bad
    finally:
        stop.set()
        thread.join(2.0)
    return reads, torn, refused


def _oldest_range_reader(count: int):
    """Read the OLDEST range still in the ring: the one the writer is about to overwrite."""
    def read(ring):
        start = max(0, ring.total_written - ring.capacity)
        got = ring.read_range(start, count)
        return None if got is None else (got, start, start)
    return read


def _latest_reader(count: int):
    def read(ring):
        before = ring.total_written
        got = ring.latest(count)
        after = ring.total_written
        # latest() starts at (written - count) for some written in [before, after].
        return None if got is None else (got, before - count, after - count)
    return read


def test_read_range_tear() -> None:
    # read_range has the same lapped-mid-copy guard as latest(), and is what onset
    # detection reads. Blocks over ~500 elements matter (256 stereo frames is 512): NumPy
    # drops the GIL inside a copy that long, so the writer's copy can be half done while
    # a reader runs its check.
    print("read_range() and latest() under a writer thread")
    for label, ring, size, make, reader in (
        ("AnalysisRing.read_range(), block 256", AnalysisRing(4096), 256, _wrapped_ramp,
         _oldest_range_reader(1024)),
        ("AnalysisRing.read_range(), block 600, capacity 4000 (split path)", AnalysisRing(4000),
         600, _wrapped_ramp, _oldest_range_reader(1024)),
        ("HistoryRing.read_range(), block 256", HistoryRing(4096, 2), 256, _stereo,
         _oldest_range_reader(1024)),
        ("HistoryRing.read_range(), block 600, capacity 4000 (split path)", HistoryRing(4000, 2),
         600, _stereo, _oldest_range_reader(1024)),
        ("AnalysisRing.latest(capacity - 512)", AnalysisRing(16384), 1024, _wrapped_ramp,
         _latest_reader(16384 - 512)),
        ("AnalysisRing.latest(capacity)", AnalysisRing(16384), 1024, _wrapped_ramp,
         _latest_reader(16384)),
    ):
        reads, torn, refused = _hammer(ring, size, make, reader)
        check(f"{label} never returns a torn range",
              reads > 50 and torn == 0, f"{torn} torn of {reads} reads, {refused} refused")


class _ReachSpy:
    """Stands in for a ring's buffer and records `_reach` at every copy into it."""

    def __init__(self, ring) -> None:
        self.ring = ring
        self.seen: list[int] = []

    def __setitem__(self, key, value) -> None:
        self.seen.append(getattr(self.ring, "_reach", -1))


def test_reach_set_before_copy() -> None:
    # No threads: the order of the two statements is what makes the tear guard work. If
    # `_reach` were set after the copy, a reader whose copy overlapped the write would see
    # the old value and accept a torn range. So at EVERY copy into the buffer `_reach`
    # must already equal the end of the block being written.
    print("write() sets _reach before it copies")
    for name, make_ring, make_block in (
        ("AnalysisRing", lambda: AnalysisRing(16), lambda k: np.zeros(k, np.float32)),
        ("HistoryRing", lambda: HistoryRing(16, 2), lambda k: np.zeros((k, 2), np.float32)),
    ):
        for path, n in (("straight", 5), ("wrapping", 12), ("over-long", 40)):
            ring = make_ring()
            ring.write(make_block(5))  # so "wrapping" starts mid-ring
            spy = _ReachSpy(ring)
            ring._buffer = spy
            ring.write(make_block(n))
            check(f"{name} {path} write: _reach is already {5 + n} at each copy",
                  len(spy.seen) >= 1 and all(v == 5 + n for v in spy.seen), f"saw {spy.seen}")
            check(f"{name} {path} write: _reach equals written afterwards",
                  getattr(ring, "_reach", -1) == ring.total_written == 5 + n)


def test_history_ring() -> None:
    print("HistoryRing")
    ring = HistoryRing(50, 2)
    check("capacity and channels are as given", ring.capacity == 50 and ring.channels == 2)
    tiny = HistoryRing(0, 0)
    check("zero frames or channels are raised to one",
          tiny.capacity == 1 and tiny.channels == 1)

    def stereo(start: int, count: int) -> np.ndarray:
        left = ramp(start, count)
        return np.stack([left, -left], axis=1)

    ring.write(stereo(0, 30))
    got = ring.read_range(5, 10)
    check("read_range() returns both channels, exact",
          got is not None and np.array_equal(got, stereo(5, 10)))
    empty = ring.read_range(0, 0)
    check("a zero-length read is an empty (0, channels) array, not None",
          empty is not None and empty.shape == (0, 2))
    check("a read past what was written is None", ring.read_range(25, 10) is None)
    check("a read longer than the ring is None", ring.read_range(0, 51) is None)

    ring.write(np.zeros((10, 3), dtype=np.float32))
    check("a block with the wrong channel count is ignored", ring.total_written == 30)

    ring.write(stereo(30, 40))  # 70 written into 50
    check("a read across the wrap point is contiguous",
          np.array_equal(ring.read_range(20, 50), stereo(20, 50)))
    check("a read of overwritten frames is None", ring.read_range(19, 10) is None)

    mono = HistoryRing(16, 1)
    mono.write(ramp(0, 8))  # 1-D block into a one-channel ring
    check("a 1-D block is taken as one channel",
          mono.total_written == 8 and np.array_equal(mono.read_range(0, 8)[:, 0], ramp(0, 8)))

    big = HistoryRing(16, 1)
    big.write(ramp(0, 40))
    check("a block longer than the ring is counted in full", big.total_written == 40)
    got = big.read_range(24, 16)
    check("[F-RING-1] a block longer than the ring keeps its newest frames, in order",
          got is not None and np.array_equal(got[:, 0], ramp(24, 16)))
    big.write(ramp(40, 4))
    got = big.read_range(28, 16)
    check("[F-RING-1] a small block after an over-long one is read back in order",
          got is not None and np.array_equal(got[:, 0], ramp(28, 16)))

    src = stereo(0, 10)
    copy_ring = HistoryRing(32, 2)
    copy_ring.write(src)
    src[:] = 99.0
    check("the ring holds a copy, not a view of the caller's block",
          np.array_equal(copy_ring.read_range(0, 10), stereo(0, 10)))


class _WriteSpy:
    """Stands in for a ring's buffer and notes what the ring had published by each write."""

    def __init__(self, ring) -> None:
        self.ring = ring
        self.published: list[int] = []

    def __setitem__(self, key, value) -> None:
        self.published.append(self.ring.total_written)


def test_publish_after_data() -> None:
    print("the write counter is published after the data")
    ring = AnalysisRing(16)
    spy = _WriteSpy(ring)
    ring._buffer = spy
    ring.write(np.arange(40, dtype=np.float32))  # longer than the ring
    check("AnalysisRing: an oversize write fills the buffer before the counter moves",
          spy.published and all(p == 0 for p in spy.published) and ring.total_written == 40,
          f"{spy.published}")
    history = HistoryRing(16, 2)
    spy = _WriteSpy(history)
    history._buffer = spy
    history.write(np.zeros((40, 2), dtype=np.float32))
    check("HistoryRing: an oversize write fills the buffer before the counter moves",
          spy.published and all(p == 0 for p in spy.published) and history.total_written == 40,
          f"{spy.published}")


def test_block_queue() -> None:
    print("BlockQueue")
    queue = BlockQueue(max_blocks=3)
    check("an empty queue has depth 0 and returns None at once",
          queue.depth == 0 and queue.get_nowait() is None)
    started = time.monotonic()
    got = queue.get(timeout=0.05)
    waited = time.monotonic() - started
    check("get() waits for its timeout, then returns None",
          got is None and 0.03 <= waited < 1.0, f"{waited * 1000:.0f} ms")

    blocks = [np.full((10, 2), i, dtype=np.float32) for i in range(5)]
    accepted = [queue.put(block) for block in blocks]
    check("put() accepts up to the bound and refuses the rest",
          accepted == [True, True, True, False, False])
    check("dropped blocks and frames are counted",
          queue.dropped_blocks == 2 and queue.dropped_frames == 20)
    check("depth is the number waiting", queue.depth == 3)
    order = [int(queue.get_nowait()[0, 0]) for _ in range(3)]
    check("blocks come out first in, first out", order == [0, 1, 2])
    check("the block handed back is the object that was put",
          queue.put(blocks[0]) and queue.get_nowait() is blocks[0])

    queue.put(blocks[0])
    queue.reset()
    check("reset() empties the queue and clears the drop counts",
          queue.depth == 0 and queue.dropped_blocks == 0 and queue.dropped_frames == 0)


def main() -> int:
    test_analysis_ring()
    test_analysis_ring_forget()
    test_analysis_ring_ranges()
    test_analysis_ring_tear()
    test_read_range_tear()
    test_reach_set_before_copy()
    test_history_ring()
    test_publish_after_data()
    test_block_queue()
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
