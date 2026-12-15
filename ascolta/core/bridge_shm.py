"""Shared-memory transport between a DAW plugin and Ascolta.

A tiny VST3 dropped on a mixer channel copies that channel's audio into a named block
of shared memory; Ascolta opens the same block and reads it as if it were a capture
device. That gets per-channel analysis inside a DAW without porting a single line of DSP
to C++, and it is the same shape as the two capture backends that already exist.

The layout is a fixed header followed by a circular float32 buffer:

    offset  bytes  field
    0       4      magic, 'AFB1'
    4       4      protocol version
    8       4      header size (so a newer producer can grow it)
    12      4      capacity in frames
    16      4      channels
    20      4      sample rate
    24      8      frames written, ever (the publish counter)
    32      8      producer heartbeat, milliseconds
    40      4      flags
    44      4      reserved
    48      ...    audio, interleaved float32, circular

Synchronisation is the same single-writer/single-reader discipline as `AnalysisRing`,
for the same reason: a plugin's audio callback runs on the host's real-time thread and
must never wait for us. The producer writes samples and *then* publishes by advancing
the frame counter; the reader snapshots the counter, copies, and re-checks that what it
copied was not overwritten mid-copy. No locks, and the worst case is a dropped frame
rather than a stalled DAW.

Cross-language notes for the plugin side: the counter is a 64-bit little-endian integer
and must be published with a release store after the audio is in place, or the reader
can observe a counter that promises samples the CPU has not committed yet. On Windows
the block is created with `CreateFileMapping(INVALID_HANDLE_VALUE, ...)` under the same
name Python passes to `SharedMemory`.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from multiprocessing import shared_memory

import numpy as np

from ..logging_setup import get_logger

log = get_logger("bridge")

MAGIC = 0x31424641  # 'AFB1' little-endian
VERSION = 1
HEADER_BYTES = 48
#: A producer may grow the header (the header carries its size); this far at most.
MAX_HEADER_BYTES = 4096
_HEADER = struct.Struct("<IIIIIIQQII")

#: Name of slot `n`. Several plugin instances can publish at once, one per slot, so a
#: channel strip and the master bus can both be available without fighting.
SLOT_NAME = "AscoltaBridge{}"
MAX_SLOTS = 8

#: A producer that has not touched its heartbeat for this long is treated as gone. The
#: DAW may have unloaded the plugin without running any destructor we get to see.
STALE_SECONDS = 2.0

FLAG_ACTIVE = 1 << 0


@dataclass(frozen=True)
class BridgeInfo:
    slot: int
    channels: int
    sample_rate: int
    capacity: int
    frames_written: int
    age: float

    @property
    def live(self) -> bool:
        return self.age <= STALE_SECONDS


def _now_ms() -> int:
    return int(time.time() * 1000.0)


class BridgeReader:
    """Reads one slot. Opening never creates the block -- only a producer does that."""

    def __init__(self, slot: int) -> None:
        self.slot = int(slot)
        self._shm: shared_memory.SharedMemory | None = None
        self._audio: np.ndarray | None = None
        self._channels = 0
        self._capacity = 0
        self._sample_rate = 0
        self._cursor = 0

    # ------------------------------------------------------------------ lifetime

    def open(self) -> bool:
        if self._shm is not None:
            return True
        try:
            shm = shared_memory.SharedMemory(name=SLOT_NAME.format(self.slot))
        except FileNotFoundError:
            return False
        except Exception:
            log.exception("Bridge slot %d could not be opened", self.slot)
            return False

        try:
            header = self._parse(shm.buf)
        except ValueError as exc:
            # A zero magic is the normal startup race, not a fault: the producer
            # creates the mapping and writes the magic last, precisely so that a
            # reader arriving in between declines the block instead of trusting a
            # half-built header. Anything else genuinely is a mismatch worth seeing.
            if "magic 0x0" in str(exc):
                log.debug("Bridge slot %d still initialising", self.slot)
            else:
                log.warning("Bridge slot %d rejected: %s", self.slot, exc)
            shm.close()
            return False

        self._channels, self._sample_rate, self._capacity, header_bytes = header
        needed = header_bytes + self._capacity * self._channels * 4
        if shm.size < needed:
            log.warning(
                "Bridge slot %d is %d bytes, header describes %d", self.slot,
                shm.size, needed,
            )
            shm.close()
            return False

        self._shm = shm
        self._audio = np.ndarray(
            (self._capacity * self._channels,),
            dtype=np.float32,
            buffer=shm.buf,
            offset=header_bytes,  # where this producer put the audio, not where v1 did
        )
        self._cursor = self.frames_written
        return True

    def close(self) -> None:
        self._audio = None
        if self._shm is not None:
            try:
                self._shm.close()
            except Exception:
                pass
            self._shm = None

    @staticmethod
    def _parse(buf) -> tuple[int, int, int, int]:
        """(channels, sample rate, capacity, header size), or ValueError."""
        magic, version, header_bytes, capacity, channels, rate, _w, _h, _f, _r = (
            _HEADER.unpack_from(bytes(buf[:HEADER_BYTES]))
        )
        if magic != MAGIC:
            raise ValueError(f"bad magic {magic:#x}")
        if version != VERSION:
            raise ValueError(f"protocol version {version}, expected {VERSION}")
        # The audio is float32, so a grown header must keep it 4-byte aligned.
        if not HEADER_BYTES <= header_bytes <= MAX_HEADER_BYTES or header_bytes % 4:
            raise ValueError(f"header size {header_bytes}")
        if not 1 <= channels <= 8:
            raise ValueError(f"{channels} channels")
        if not 8000 <= rate <= 384000:
            raise ValueError(f"{rate} Hz")
        if not 128 <= capacity <= 1 << 22:
            raise ValueError(f"capacity {capacity}")
        return channels, rate, capacity, header_bytes

    # -------------------------------------------------------------------- state

    @property
    def is_open(self) -> bool:
        return self._shm is not None

    @property
    def channels(self) -> int:
        return self._channels

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    def _field(self, offset: int, fmt: str):
        assert self._shm is not None
        size = struct.calcsize(fmt)
        return struct.unpack_from(fmt, bytes(self._shm.buf[offset : offset + size]))[0]

    @property
    def frames_written(self) -> int:
        if self._shm is None:
            return 0
        return int(self._field(24, "<Q"))

    @property
    def heartbeat_age(self) -> float:
        if self._shm is None:
            return float("inf")
        beat = int(self._field(32, "<Q"))
        if beat <= 0:
            return float("inf")
        return max(0.0, (_now_ms() - beat) / 1000.0)

    def info(self) -> BridgeInfo | None:
        if self._shm is None:
            return None
        return BridgeInfo(
            slot=self.slot,
            channels=self._channels,
            sample_rate=self._sample_rate,
            capacity=self._capacity,
            frames_written=self.frames_written,
            age=self.heartbeat_age,
        )

    # --------------------------------------------------------------------- read

    def read_new(self, limit: int = 1 << 16) -> np.ndarray | None:
        """Everything published since the last call, as (frames, channels).

        Returns None when nothing new has arrived. If the producer has outrun us the
        cursor jumps to the oldest surviving frame: a gap in the middle of a recording
        would be worse than a gap at the join, and the analyser resynchronises anyway.
        """
        if self._shm is None or self._audio is None:
            return None
        published = self.frames_written
        available = published - self._cursor
        if available <= 0:
            return None

        if available > self._capacity:
            log.debug("Bridge slot %d overran by %d frames", self.slot,
                      available - self._capacity)
            self._cursor = published - self._capacity
            available = self._capacity
        count = min(available, limit)

        start = self._cursor % self._capacity
        end = start + count
        if end <= self._capacity:
            flat = self._audio[start * self._channels : end * self._channels]
            block = np.array(flat, dtype=np.float32, copy=True)
        else:
            split = self._capacity - start
            block = np.empty(count * self._channels, dtype=np.float32)
            block[: split * self._channels] = self._audio[start * self._channels :]
            block[split * self._channels :] = self._audio[
                : (count - split) * self._channels
            ]

        # Tear check: if the producer wrapped past the region while we were copying,
        # the bytes we hold are a mixture of two moments. Drop them.
        if self.frames_written - self._cursor > self._capacity:
            self._cursor = self.frames_written
            return None

        self._cursor += count
        return block.reshape(count, self._channels)


class BridgeWriter:
    """Producer side. Used by the test harness, and the reference for the plugin.

    The real producer is the C++ plugin; this exists so the protocol can be exercised
    end to end, across a genuine process boundary, without a DAW in the loop.
    """

    def __init__(
        self, slot: int, channels: int = 2, sample_rate: int = 48000,
        capacity: int = 1 << 16,
    ) -> None:
        self.slot = int(slot)
        self.channels = int(channels)
        self.sample_rate = int(sample_rate)
        self.capacity = int(capacity)
        size = HEADER_BYTES + self.capacity * self.channels * 4
        name = SLOT_NAME.format(self.slot)
        try:
            self._shm = shared_memory.SharedMemory(name=name, create=True, size=size)
        except FileExistsError:
            existing = shared_memory.SharedMemory(name=name)
            existing.close()
            existing.unlink()
            self._shm = shared_memory.SharedMemory(name=name, create=True, size=size)

        self._audio = np.ndarray(
            (self.capacity * self.channels,),
            dtype=np.float32,
            buffer=self._shm.buf,
            offset=HEADER_BYTES,
        )
        self._written = 0
        self._write_header()

    def _write_header(self) -> None:
        _HEADER.pack_into(
            self._shm.buf, 0,
            MAGIC, VERSION, HEADER_BYTES, self.capacity, self.channels,
            self.sample_rate, self._written, _now_ms(), FLAG_ACTIVE, 0,
        )

    def write(self, block: np.ndarray) -> None:
        """Publish one block, shaped (frames, channels)."""
        if block.ndim == 1:
            block = block.reshape(-1, 1)
        frames = block.shape[0]
        if frames == 0:
            return
        flat = np.ascontiguousarray(block, dtype=np.float32).reshape(-1)

        start = self._written % self.capacity
        end = start + frames
        if end <= self.capacity:
            self._audio[start * self.channels : end * self.channels] = flat
        else:
            split = self.capacity - start
            self._audio[start * self.channels :] = flat[: split * self.channels]
            self._audio[: (frames - split) * self.channels] = flat[
                split * self.channels :
            ]

        # Publish only after the audio is in place.
        self._written += frames
        struct.pack_into("<Q", self._shm.buf, 24, self._written)
        struct.pack_into("<Q", self._shm.buf, 32, _now_ms())

    def heartbeat(self) -> None:
        struct.pack_into("<Q", self._shm.buf, 32, _now_ms())

    def close(self) -> None:
        try:
            struct.pack_into("<I", self._shm.buf, 40, 0)
        except Exception:
            pass
        self._audio = None
        try:
            self._shm.close()
            self._shm.unlink()
        except Exception:
            pass


def discover() -> list[BridgeInfo]:
    """Every slot a live producer is publishing to."""
    found: list[BridgeInfo] = []
    for slot in range(MAX_SLOTS):
        reader = BridgeReader(slot)
        if not reader.open():
            continue
        info = reader.info()
        if info is not None and info.live:
            found.append(info)
        reader.close()
    return found
