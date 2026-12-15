"""The contracts in ascolta/core/ringbuffer.py, checked on seeded random calls.

Each ring is compared with a plain model: `stream`, every sample or frame ever written,
in order. After every write the convention must hold (what sits in the buffer is what the
stream says), and every read must give what its `ensures` says. NaN is compared as NaN.
Block sizes straddle the capacity on purpose: 0, 1, a few, exactly the capacity, more.

Single-threaded: tears, timing and the audio thread are not reached by a contract.
Seeded, so a failure replays exactly. No sound card needed.
Usage: python tools/test_contract_ringbuffer.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core.ringbuffer import AnalysisRing, BlockQueue, HistoryRing

failures: list[str] = []
known: list[str] = []
SEEDS = range(6)
CASES = 150


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    """Asserts the behaviour a contract's `requires` rules out. Never counts toward the
    exit code: it says KNOWN-FAIL while the code behaves as the contract warns."""
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


def same(a, b) -> bool:
    return (a is not None and b is not None and a.shape == b.shape
            and bool(np.array_equal(a, b, equal_nan=True)))


def noisy(rng: np.random.Generator, shape: tuple[int, ...]) -> np.ndarray:
    """Normal noise, with the odd NaN and infinity in it."""
    x = rng.standard_normal(shape)
    flat = x.reshape(-1)
    if flat.size and rng.random() < 0.3:
        flat[int(rng.integers(0, flat.size))] = np.nan
    if flat.size and rng.random() < 0.1:
        flat[int(rng.integers(0, flat.size))] = np.inf
    return x.astype(rng.choice([np.float32, np.float64]))


def block_len(rng: np.random.Generator, cap: int) -> int:
    return int(rng.choice([0, 1, int(rng.integers(1, cap + 1)), cap,
                           cap + int(rng.integers(1, 3 * cap + 1))]))


def convention_holds(ring, stream: np.ndarray) -> bool:
    cap, written = ring.capacity, ring.total_written
    if cap < 1 or written != stream.shape[0]:
        return False
    idx = np.arange(max(0, written - cap), written)
    return same(ring._buffer[idx % cap], stream[idx])


def want_range(stream: np.ndarray, cap: int, start: int, count: int):
    """The ensures of read_range, for start >= 0, on a ring nothing else touches."""
    written = stream.shape[0]
    if count <= 0 or count > cap or start + count > written or start < written - cap:
        return None
    return stream[start:start + count]


def test_analysis_ring() -> None:
    print("AnalysisRing")
    bad: list[str] = []
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        for case in range(CASES):
            cap = int(rng.integers(1, 64))
            ring = AnalysisRing(cap)
            stream = np.zeros(0, dtype=np.float32)
            tag = f"seed {seed} case {case} cap {cap}"
            for _ in range(int(rng.integers(1, 12))):
                n = block_len(rng, cap)
                block = noisy(rng, (n,))
                ring.write(block)
                stream = np.concatenate([stream, block.astype(np.float32)])
                if not convention_holds(ring, stream):
                    bad.append(f"{tag}: convention broken after a {n}-sample write")
                    break
                written = stream.shape[0]
                count = int(rng.integers(0, cap + 1))  # requires 0 <= count <= capacity
                got = ring.latest(count)
                want = None if written < count else stream[written - count:]
                if not ((got is None and want is None) or same(got, want)):
                    bad.append(f"{tag}: latest({count}) broke its ensures")
                    break
                start = int(rng.integers(0, written + 4))  # requires start >= 0
                count = int(rng.integers(-1, cap + 3))
                got = ring.read_range(start, count)
                want = want_range(stream, cap, start, count)
                if not ((got is None and want is None) or same(got, want)):
                    bad.append(f"{tag}: read_range({start}, {count}) broke its ensures")
                    break
    check("convention holds after every write; latest() and read_range() give their ensures",
          not bad, bad[0] if bad else f"{len(SEEDS)} seeds x {CASES} cases")

    ring = AnalysisRing(8)
    ring.write(np.arange(8, dtype=np.float32))
    try:
        ring.latest(9)
        raised = False
    except ValueError:
        raised = True
    check("latest(count > capacity) raises ValueError", raised)

    out = np.full(4, 7.0, dtype=np.float32)
    got = ring.latest(4, out)
    check("latest() fills the caller's out when the size matches", got is out and out[0] == 4.0)
    got = ring.read_range(2, 4, out)
    check("read_range() fills the caller's out when the size matches",
          got is out and np.array_equal(out, np.arange(2, 6, dtype=np.float32)))
    small = np.zeros(3, dtype=np.float32)
    got = ring.latest(4, small)
    check("latest() with an out of the wrong size returns a new array",
          got is not small and got.shape == (4,))
    ring.reset()
    check("reset() empties the stream, the counter and the buffer",
          ring.total_written == 0 and not ring._buffer.any() and ring.latest(1) is None)

    ring = AnalysisRing(1)
    ring.write(np.array([1.0, 2.0, 3.0], dtype=np.float32))
    check("capacity 1 keeps the newest sample", ring.latest(1)[0] == 3.0)

    ring = AnalysisRing(10)
    ring.write(np.arange(1, 6, dtype=np.float32))
    got = ring.read_range(-3, 4)
    check_known("read_range with a negative start on a ring that has not filled is None",
                got is None, "negative-start",
                "it returns the wrong samples (zeros), so the contract says requires start >= 0")


def test_history_ring() -> None:
    print("HistoryRing")
    bad: list[str] = []
    for seed in SEEDS:
        rng = np.random.default_rng(100 + seed)
        for case in range(CASES):
            cap = int(rng.integers(1, 64))
            ch = int(rng.integers(1, 5))
            ring = HistoryRing(cap, ch)
            stream = np.zeros((0, ch), dtype=np.float32)
            tag = f"seed {seed} case {case} cap {cap} ch {ch}"
            for _ in range(int(rng.integers(1, 12))):
                n = block_len(rng, cap)
                wrong = rng.random() < 0.15
                width = ch + 1 if wrong else ch
                block = noisy(rng, (n, width))
                if width == 1 and rng.random() < 0.5:
                    block = block.reshape(-1)  # a 1-D block is one channel
                ring.write(block)
                if not wrong:
                    stream = np.concatenate([stream, block.reshape(n, ch).astype(np.float32)])
                if not convention_holds(ring, stream):
                    bad.append(f"{tag}: convention broken after a {n}-frame write "
                               f"({'wrong width' if wrong else 'right width'})")
                    break
                written = stream.shape[0]
                start = int(rng.integers(0, written + 4))  # requires start >= 0
                count = int(rng.integers(-1, cap + 3))
                got = ring.read_range(start, count)
                if count <= 0:
                    ok = got is not None and got.shape == (0, ch) and got.dtype == np.float32
                else:
                    want = want_range(stream, cap, start, count)
                    ok = (got is None and want is None) or (
                        want is not None and same(got, want) and got.dtype == np.float32)
                if not ok:
                    bad.append(f"{tag}: read_range({start}, {count}) broke its ensures")
                    break
    check("convention holds after every write (wrong-width blocks ignored); read_range gives "
          "its ensures", not bad, bad[0] if bad else f"{len(SEEDS)} seeds x {CASES} cases")

    tiny = HistoryRing(0, 0)
    check("the constructor clamps capacity and channels to at least 1",
          tiny.capacity == 1 and tiny.channels == 1)
    ring = HistoryRing(8, 2)
    ring.write(np.ones((3, 3), dtype=np.float32))
    ring.write(np.ones((0, 2), dtype=np.float32))
    check("a wrong-width or empty block changes nothing and does not raise",
          ring.total_written == 0 and not ring._buffer.any())

    ring = HistoryRing(10, 1)
    ring.write(np.arange(1, 6, dtype=np.float32))
    got = ring.read_range(-3, 4)
    check_known("read_range with a negative start on a ring that has not filled is None",
                got is None, "negative-start",
                "it returns the wrong frames (zeros), so the contract says requires start >= 0")


def test_block_queue() -> None:
    print("BlockQueue")
    bad: list[str] = []
    for seed in SEEDS:
        rng = np.random.default_rng(200 + seed)
        for case in range(CASES):
            cap = int(rng.integers(1, 9))
            q = BlockQueue(cap)
            pending: list[np.ndarray] = []
            d_blocks = d_frames = 0
            tag = f"seed {seed} case {case} max {cap}"
            for step in range(int(rng.integers(1, 40))):
                op = rng.choice(["put", "put", "put", "get", "reset"])
                if op == "put":
                    block = np.zeros((int(rng.integers(0, 50)), 2), dtype=np.float32)
                    room = len(pending) < cap
                    ok = q.put(block)
                    if ok != room:
                        bad.append(f"{tag} step {step}: put returned {ok} with room {room}")
                        break
                    if room:
                        pending.append(block)
                    else:
                        d_blocks += 1
                        d_frames += block.shape[0]
                elif op == "get":
                    got = q.get_nowait()
                    want = pending.pop(0) if pending else None
                    if got is not want:
                        bad.append(f"{tag} step {step}: get_nowait is not the oldest block")
                        break
                else:
                    q.reset()
                    pending, d_blocks, d_frames = [], 0, 0
                if (q.depth != len(pending) or q.depth > cap or q.dropped_blocks != d_blocks
                        or q.dropped_frames != d_frames):
                    bad.append(f"{tag} step {step} after {op}: depth {q.depth}/{len(pending)}, "
                               f"dropped {q.dropped_blocks}/{d_blocks} blocks "
                               f"{q.dropped_frames}/{d_frames} frames")
                    break
    check("every put enqueues or counts its block and frames as dropped; get is FIFO; "
          "reset zeroes", not bad, bad[0] if bad else f"{len(SEEDS)} seeds x {CASES} cases")

    q = BlockQueue(0)
    for _ in range(300):
        q.put(np.zeros((4, 2), dtype=np.float32))
    check("max_blocks <= 0 makes the queue unbounded: it never drops",
          q.depth == 300 and q.dropped_blocks == 0)


if __name__ == "__main__":
    test_analysis_ring()
    test_history_ring()
    test_block_queue()
    print()
    for k in known:
        print("  KNOWN ", k)
    for f in failures:
        print("  FAIL  ", f)
    print(f"{'FAIL' if failures else 'PASS'}: ring buffer contracts"
          f" ({len(failures)} failed, {len(known)} known)")
    sys.exit(1 if failures else 0)
