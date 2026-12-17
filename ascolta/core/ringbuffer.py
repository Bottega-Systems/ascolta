"""Single-producer / single-consumer ring buffers used to decouple the audio thread.

Two different guarantees are needed:

* :class:`AnalysisRing` is *best effort*. The DSP thread only ever wants the most recent
  window of audio; if it falls behind, old samples being overwritten is the correct
  behaviour. It is lock-free -- the writer never blocks and never allocates.

* :class:`BlockQueue` is *lossless until it isn't*. The disk writer must not silently skip
  audio, so it is a bounded FIFO; when the disk stalls long enough to fill it we drop
  blocks and count them so the UI can report an actual number instead of a mystery gap.
"""

from __future__ import annotations

import queue
import threading

import numpy as np


#: Source kinds for `AnalysisRing.source`.
SOURCE_LOOPBACK = "loopback"  # the PC's own playback (WASAPI loopback)
SOURCE_BRIDGE = "bridge"      # one DAW channel, from the plugin
SOURCE_INPUT = "input"        # a microphone or line input (PortAudio)


class AnalysisRing:
    """Lock-free mono ring buffer holding the most recent `capacity` samples.

    The writer publishes by incrementing a monotonically increasing sample counter
    (`_written`) after the data is in place. It also sets `_reach`, how far the write in
    progress may reach, BEFORE it copies. The reader snapshots `_written`, copies, then
    checks `_reach` (not `_written`) to see that the region it copied was not overwritten
    mid-copy (a "tear"). With one writer and one reader this needs no locks, so the audio
    callback never blocks on the DSP thread.

    Contract:
        model:          stream, every sample ever passed to write(), in order; forgotten,
                        how many samples at the start of stream forget() has put out of
                        reach
        convention:     capacity >= 1; 0 <= forgotten <= written; for every i in
                        [max(0, written - capacity), written):
                        _buffer[i % capacity] is stream[i] as float32 (NaN included)
        correspondence: the ring stands for
                        stream[max(forgotten, written - capacity) : written]
        The clauses on each method describe a call that no other call overlaps. A torn
        read is concurrency: it stays with the threaded tests.
    """

    def __init__(self, capacity: int) -> None:
        """Contract:
        requires capacity >= 1 (capacity 0 divides by zero on the first write; the
                 engine passes seconds x rate)
        ensures  stream is empty, written == 0, forgotten == 0, _buffer is all zeros,
                 sample_rate == 48000.0
        """
        self._capacity = int(capacity)
        self._buffer = np.zeros(self._capacity, dtype=np.float32)
        self._written = 0  # total samples ever written; int ops are atomic under the GIL
        #: How far a write in progress may reach. Set BEFORE the samples are copied, so a reader
        #: that checks it after its own copy sees a write that has started but not yet been
        #: published in `_written`. NumPy releases the GIL inside a copy of more than a few
        #: hundred elements (1-D or 2-D), so the writer's own copy can be half done while a
        #: reader runs its check. After any write that returned normally it equals `_written`.
        self._reach = 0
        #: Samples before this absolute index are out of reach: see forget(). Only ever
        #: set to a value `_written` has already had, in one store.
        self._forgotten = 0
        self.sample_rate = 48000.0
        #: What kind of source is writing, as (epoch, kind): kind is SOURCE_LOOPBACK,
        #: SOURCE_BRIDGE, SOURCE_INPUT or "" (unknown, or switching). Rebound whole, so
        #: a reader that sees the same tuple before and after reading samples knows no
        #: switch happened in between. The Ears wire shares raw samples only for some
        #: kinds (see AnalysisEngine.wave_allowed).
        self.source: tuple[int, str] = (0, "")

    def set_source(self, kind: str) -> None:
        self.source = (self.source[0] + 1, kind)

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def total_written(self) -> int:
        return self._written

    def reset(self) -> None:
        """Forget everything written, and start counting from zero again.

        Not for a ring that is in use: it wipes the buffer and moves the counters back
        in three steps, so a read at the same time can be handed the wiped samples as
        audio, and a write at the same time can put the old count back over a wiped
        buffer. To drop the past of a live ring (a change of source), use forget().

        Contract:
            requires no write or read runs at the same time
            updates  _buffer, written, forgotten, and _reach (the concurrency counter, see
                     `_reach` in __init__; after a call that returned normally it equals
                     written)
            ensures  stream is empty, written == 0, forgotten == 0, _buffer is all zeros
        """
        self._buffer[:] = 0.0
        self._written = 0
        self._reach = 0
        self._forgotten = 0

    def forget(self) -> None:
        """Put everything written so far out of reach of latest() and read_range().

        Safe while the writer and the reader are running, which reset() is not: it is one
        store of one counter. Nothing is wiped and `written` does not move, so a reader
        never sees its position in the stream go backwards and is never handed samples
        the stream did not hold. A read that began before the call may still return the
        old samples; every read that begins after it returns None until enough has been
        written since. A block the writer is in the middle of writing when this runs
        counts as written after it, and stays readable.

        Contract:
            updates  forgotten
            ensures  forgotten == written; stream, written and _buffer are unchanged
        """
        self._forgotten = self._written

    def write(self, samples: np.ndarray) -> None:
        """Append mono samples. Called from the audio thread; must not allocate.

        Contract:
            requires samples is 1-D (other dtypes are cast to float32 on store)
            updates  _buffer, written, and _reach (the concurrency counter, see `_reach` in
                     __init__; after a call that returned normally it equals written)
            ensures  stream = #stream + samples and the convention holds; an empty
                     samples changes nothing
        """
        n = samples.shape[0]
        if n == 0:
            return
        if n >= self._capacity:
            # Keep the newest `capacity` samples where a later read expects them:
            # absolute index i lives at i % capacity.
            total = self._written + n
            self._reach = total
            tail = samples[-self._capacity:]
            shift = total % self._capacity
            self._buffer[shift:] = tail[: self._capacity - shift]
            self._buffer[:shift] = tail[self._capacity - shift:]
            self._written = total  # published after the data, as the normal path does
            return

        self._reach = self._written + n
        pos = self._written % self._capacity
        end = pos + n
        if end <= self._capacity:
            self._buffer[pos:end] = samples
        else:
            split = self._capacity - pos
            self._buffer[pos:] = samples[:split]
            self._buffer[: n - split] = samples[split:]
        self._written += n

    def read_range(
        self, start: int, count: int, out: np.ndarray | None = None
    ) -> np.ndarray | None:
        """Read `count` samples beginning at absolute index `start`.

        Returns None if that range has already been overwritten or has not been written
        yet. Used to walk the stream in fixed hops for onset detection, where frames
        must be contiguous rather than merely recent.

        Contract:
            requires start >= 0 (a negative start on a ring that has not yet filled
                     returns unwritten zeros mixed with real samples, not None);
                     out is None or a 1-D float32 array
            updates  out, whenever the range is not refused up front
            ensures  None if count <= 0 or count > capacity, if start + count > written,
                     if start < written - capacity or if start < forgotten; otherwise
                     stream[start : start + count] as float32, in out itself when
                     out.shape[0] == count and in a new array when it is not

        Outside the contract: a writer running at the same time can make this return None
        (a torn read); tools/test_w1_core_ringbuffer.py checks that with threads.
        """
        count = int(count)
        start = int(start)
        if count <= 0 or count > self._capacity:
            return None

        end = start + count
        written = self._written
        if end > written or start < written - self._capacity or start < self._forgotten:
            return None

        if out is None or out.shape[0] != count:
            out = np.empty(count, dtype=np.float32)

        begin = start % self._capacity
        stop = begin + count
        if stop <= self._capacity:
            out[:] = self._buffer[begin:stop]
        else:
            split = self._capacity - begin
            out[:split] = self._buffer[begin:]
            out[split:] = self._buffer[: count - split]

        if self._reach - start > self._capacity:
            return None
        return out

    def latest(self, count: int, out: np.ndarray | None = None) -> np.ndarray | None:
        """Return the most recent `count` samples, or None if not enough data yet.

        Pass `out` to reuse a caller-owned buffer and avoid an allocation per frame.

        Contract:
            requires 0 <= count <= capacity (count > capacity raises ValueError; a
                     negative count fails inside numpy), out is None or a 1-D float32 array
            updates  out, whenever written - forgotten >= count
            ensures  None if written - forgotten < count, otherwise
                     stream[written - count : written], in out itself when
                     out.shape[0] == count and in a new array when it is not

        Outside the contract: a writer running at the same time can make this return None
        (a torn read); tools/test_w1_core_ringbuffer.py checks that with threads.
        """
        count = int(count)
        if count > self._capacity:
            raise ValueError("requested more samples than the ring holds")

        start_written = self._written
        if start_written - self._forgotten < count:
            return None

        if out is None or out.shape[0] != count:
            out = np.empty(count, dtype=np.float32)

        end = start_written % self._capacity
        begin = end - count
        if begin >= 0:
            out[:] = self._buffer[begin:end]
        else:
            split = -begin
            out[:split] = self._buffer[begin:]
            out[split:] = self._buffer[:end]

        # If the writer has lapped the region we just copied, the data is torn.
        if self._reach - start_written > self._capacity - count:
            return None
        return out


class HistoryRing:
    """The last few seconds of capture, every channel, for Catch.

    Same single-writer, single-reader, tear-checked design as :class:`AnalysisRing`,
    but it keeps all channels at full precision, because what it holds may become
    the first seconds of a recording. The capture thread writes every block into it
    whether or not anything is recording; the writer thread reads a range out of it
    once, when a Catch starts.

    Contract:
        model:          stream, every frame (one row of `channels` samples) accepted by
                        write(), in order
        convention:     capacity >= 1 and channels >= 1 (the constructor clamps both with
                        max(1, ...)); for every i in [max(0, written - capacity), written):
                        _buffer[i % capacity] is stream[i] as float32 (NaN included)
        correspondence: the ring stands for stream[max(0, written - capacity) : written],
                        every channel
        The clauses on each method describe a call that no other call overlaps. A torn
        read is concurrency: it stays with the threaded tests.
    """

    def __init__(self, frames: int, channels: int) -> None:
        self._capacity = max(1, int(frames))
        self._channels = max(1, int(channels))
        self._buffer = np.zeros((self._capacity, self._channels), dtype=np.float32)
        self._written = 0
        #: How far a write in progress may reach. Set BEFORE the samples are copied, so a reader
        #: that checks it after its own copy sees a write that has started but not yet been
        #: published in `_written`. NumPy releases the GIL inside a copy of more than a few
        #: hundred elements (1-D or 2-D), so the writer's own copy can be half done while a
        #: reader runs its check. After any write that returned normally it equals `_written`.
        self._reach = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def channels(self) -> int:
        return self._channels

    @property
    def total_written(self) -> int:
        return self._written

    def write(self, block: np.ndarray) -> None:
        """Append frames. Called from the audio thread: copies, never allocates.

        Contract:
            requires block is 1-D (one channel) or 2-D (frames x channels)
            updates  _buffer, written, and _reach (the concurrency counter, see `_reach` in
                     __init__; after a call that returned normally it equals written)
            ensures  a block with no frames, or whose channel count is not `channels`, is
                     ignored without an error (nothing changes, so a wrong-width block is
                     lost silently); otherwise stream = #stream + block (cast to float32)
                     and the convention holds
        """
        if block.ndim == 1:
            block = block.reshape(-1, 1)
        n = block.shape[0]
        if n == 0 or block.shape[1] != self._channels:
            return
        if n >= self._capacity:
            # Keep the newest `capacity` block where a later read expects them:
            # absolute index i lives at i % capacity.
            total = self._written + n
            self._reach = total
            tail = block[-self._capacity:]
            shift = total % self._capacity
            self._buffer[shift:] = tail[: self._capacity - shift]
            self._buffer[:shift] = tail[self._capacity - shift:]
            self._written = total  # published after the data, as the normal path does
            return
        self._reach = self._written + n
        pos = self._written % self._capacity
        end = pos + n
        if end <= self._capacity:
            self._buffer[pos:end] = block
        else:
            split = self._capacity - pos
            self._buffer[pos:] = block[:split]
            self._buffer[: n - split] = block[split:]
        self._written += n

    def read_range(self, start: int, count: int) -> np.ndarray | None:
        """Copy frames [start, start + count). None if any of it is gone or not yet
        written, or if it was overwritten while being copied.

        Contract:
            requires start >= 0 (a negative start on a ring that has not yet filled
                     returns unwritten zeros mixed with real frames, not None)
            ensures  an empty (0, channels) float32 array if count <= 0; None if
                     count > capacity, if start + count > written or if
                     start < written - capacity; otherwise a new (count, channels)
                     float32 array equal to stream[start : start + count]

        Outside the contract: a writer running at the same time can make this return None
        (a torn read); tools/test_w1_core_ringbuffer.py checks that with threads.
        """
        start, count = int(start), int(count)
        if count <= 0:
            return np.zeros((0, self._channels), dtype=np.float32)
        if count > self._capacity:
            return None
        written = self._written
        if start + count > written or start < written - self._capacity:
            return None
        out = np.empty((count, self._channels), dtype=np.float32)
        begin = start % self._capacity
        stop = begin + count
        if stop <= self._capacity:
            out[:] = self._buffer[begin:stop]
        else:
            split = self._capacity - begin
            out[:split] = self._buffer[begin:]
            out[split:] = self._buffer[: count - split]
        if self._reach - start > self._capacity:
            return None  # torn: the writer lapped us mid-copy
        return out


class BlockQueue:
    """Bounded FIFO of audio blocks with drop accounting.

    Contract:
        model:          pending, the blocks accepted and not yet taken, oldest first;
                        dropped_blocks and dropped_frames, what put() refused since the
                        last reset
        convention:     dropped_blocks >= 0 and dropped_frames >= 0; when max_blocks >= 1,
                        len(pending) <= max_blocks (max_blocks <= 0 makes the queue
                        unbounded, so it never drops)
        correspondence: depth == len(pending) while no other thread is putting or taking
        Every put() either appends its block to pending or adds one block and
        block.shape[0] frames to the drop counts; nothing else changes the counts.
    """

    def __init__(self, max_blocks: int = 256) -> None:
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=max_blocks)
        self._dropped_blocks = 0
        self._dropped_frames = 0
        self._lock = threading.Lock()

    @property
    def dropped_blocks(self) -> int:
        return self._dropped_blocks

    @property
    def dropped_frames(self) -> int:
        return self._dropped_frames

    @property
    def depth(self) -> int:
        return self._queue.qsize()

    def reset(self) -> None:
        """Empty the queue and zero the drop counts.

        Contract:
            requires no put() runs at the same time (the drain and the zeroing are
                     two steps)
            updates  pending, dropped_blocks, dropped_frames
            ensures  pending is empty, dropped_blocks == 0, dropped_frames == 0
        """
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        with self._lock:
            self._dropped_blocks = 0
            self._dropped_frames = 0

    def put(self, block: np.ndarray) -> bool:
        """Enqueue a block. Returns False if it had to be dropped.

        Contract:
            requires block has at least one dimension (a 0-d array raises IndexError,
                     and only when the block has to be dropped)
            updates  pending, dropped_blocks, dropped_frames
            ensures  if there is room: True, and block is the newest of pending;
                     otherwise: False, pending unchanged, dropped_blocks == #dropped_blocks + 1
                     and dropped_frames == #dropped_frames + block.shape[0]
        """
        try:
            self._queue.put_nowait(block)
            return True
        except queue.Full:
            with self._lock:
                self._dropped_blocks += 1
                self._dropped_frames += int(block.shape[0])
            return False

    def get(self, timeout: float = 0.1) -> np.ndarray | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def get_nowait(self) -> np.ndarray | None:
        try:
            return self._queue.get_nowait()
        except queue.Empty:
            return None
