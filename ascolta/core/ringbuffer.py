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

    The writer publishes by incrementing a monotonically increasing sample counter after
    the data is in place. The reader snapshots the counter, copies, then re-checks that
    the region it copied has not been overwritten mid-copy (a "tear"). With one writer
    and one reader this needs no locks, so the audio callback never blocks on the DSP
    thread.
    """

    def __init__(self, capacity: int) -> None:
        self._capacity = int(capacity)
        self._buffer = np.zeros(self._capacity, dtype=np.float32)
        self._written = 0  # total samples ever written; int ops are atomic under the GIL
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
        self._buffer[:] = 0.0
        self._written = 0

    def write(self, samples: np.ndarray) -> None:
        """Append mono samples. Called from the audio thread; must not allocate."""
        n = samples.shape[0]
        if n == 0:
            return
        if n >= self._capacity:
            # Keep the newest `capacity` samples where a later read expects them:
            # absolute index i lives at i % capacity.
            total = self._written + n
            tail = samples[-self._capacity:]
            shift = total % self._capacity
            self._buffer[shift:] = tail[: self._capacity - shift]
            self._buffer[:shift] = tail[self._capacity - shift:]
            self._written = total  # published after the data, as the normal path does
            return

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
        """
        count = int(count)
        start = int(start)
        if count <= 0 or count > self._capacity:
            return None

        end = start + count
        written = self._written
        if end > written or start < written - self._capacity:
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

        if self._written - start > self._capacity:
            return None
        return out

    def latest(self, count: int, out: np.ndarray | None = None) -> np.ndarray | None:
        """Return the most recent `count` samples, or None if not enough data yet.

        Pass `out` to reuse a caller-owned buffer and avoid an allocation per frame.
        """
        count = int(count)
        if count > self._capacity:
            raise ValueError("requested more samples than the ring holds")

        start_written = self._written
        if start_written < count:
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
        if self._written - start_written > self._capacity - count:
            return None
        return out


class HistoryRing:
    """The last few seconds of capture, every channel, for Catch.

    Same single-writer, single-reader, tear-checked design as :class:`AnalysisRing`,
    but it keeps all channels at full precision, because what it holds may become
    the first seconds of a recording. The capture thread writes every block into it
    whether or not anything is recording; the writer thread reads a range out of it
    once, when a Catch starts.
    """

    def __init__(self, frames: int, channels: int) -> None:
        self._capacity = max(1, int(frames))
        self._channels = max(1, int(channels))
        self._buffer = np.zeros((self._capacity, self._channels), dtype=np.float32)
        self._written = 0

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
        """Append frames. Called from the audio thread: copies, never allocates."""
        if block.ndim == 1:
            block = block.reshape(-1, 1)
        n = block.shape[0]
        if n == 0 or block.shape[1] != self._channels:
            return
        if n >= self._capacity:
            # Keep the newest `capacity` block where a later read expects them:
            # absolute index i lives at i % capacity.
            total = self._written + n
            tail = block[-self._capacity:]
            shift = total % self._capacity
            self._buffer[shift:] = tail[: self._capacity - shift]
            self._buffer[:shift] = tail[self._capacity - shift:]
            self._written = total  # published after the data, as the normal path does
            return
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
        written, or if it was overwritten while being copied."""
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
        if self._written - start > self._capacity:
            return None  # torn: the writer lapped us mid-copy
        return out


class BlockQueue:
    """Bounded FIFO of audio blocks with drop accounting."""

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
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        with self._lock:
            self._dropped_blocks = 0
            self._dropped_frames = 0

    def put(self, block: np.ndarray) -> bool:
        """Enqueue a block. Returns False if it had to be dropped."""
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
