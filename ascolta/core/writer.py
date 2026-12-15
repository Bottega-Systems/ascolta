"""Disk writer thread.

Kept entirely separate from capture so that a stalled disk can never block the audio
callback, and a slow encoder can never stall the analyzer.
"""

from __future__ import annotations

import os
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from ..logging_setup import get_logger
from .formats import AudioFormat
from .ringbuffer import BlockQueue

log = get_logger("writer")

#: Stop writing this far from filling the disk, rather than dying at the last byte.
MIN_FREE_BYTES = 64 * 1024 * 1024

#: libsndfile's SFC_UPDATE_HEADER_NOW (sndfile.h, 0x1060). pysoundfile doesn't name it.
SFC_UPDATE_HEADER_NOW = 0x1060
#: Rewrite the WAV header's sizes this often, so a crash, a power cut or a killed
#: process leaves a file every player opens -- at worst missing the last second from
#: its header, never the audio. Without it the header says "empty" until close.
HEADER_EVERY_SECONDS = 1.0
#: Force the data to the disk itself (not just the OS cache) this often.
SYNC_EVERY_SECONDS = 10.0
#: A WAV's sizes are 32-bit, so no file may pass 4 GiB. Long takes continue,
#: gaplessly, in "name (part 2).wav" and so on, a little below the limit.
WAV_PART_BYTES = 4_000_000_000


@dataclass
class WriteResult:
    path: Path
    frames: int
    bytes_written: int
    dropped_frames: int
    error: str | None = None
    #: Every file the take was written to, with its frame count: one, unless the
    #: take ran past the WAV size limit and continued in parts.
    parts: list = None  # list[tuple[Path, int]]

    def __post_init__(self) -> None:
        if self.parts is None:
            self.parts = [(self.path, self.frames)] if self.frames else []

    @property
    def ok(self) -> bool:
        return self.error is None


class WriterThread(threading.Thread):
    def __init__(
        self,
        path: Path,
        sample_rate: int,
        channels: int,
        audio_format: AudioFormat,
        bit_depth: int,
        source: BlockQueue,
        on_finished: Callable[[WriteResult], None],
        on_error: Callable[[str], None],
        preroll: Callable[[], "np.ndarray | None"] | None = None,
    ) -> None:
        super().__init__(name="audio-writer", daemon=True)
        #: Catch: a callable returning the audio from *before* the take started. It
        #: is written first, ahead of anything in the queue, so the file is gapless.
        self._preroll = preroll
        self.preroll_frames = 0
        self.path = path
        self.sample_rate = sample_rate
        self.channels = channels
        self.audio_format = audio_format
        self.bit_depth = bit_depth
        self._source = source
        self._on_finished = on_finished
        self._on_error = on_error

        self._stop_event = threading.Event()
        self._opened = threading.Event()
        self._open_error: str | None = None
        self._frames_written = 0
        self._disk_checked_at = 0
        self._synced_at = 0
        self._error: str | None = None
        self._handle: sf.SoundFile | None = None
        self._part_path = path
        self._part_frames = 0
        self._parts: list[tuple[Path, int]] = []
        depth = {16: 2, 24: 3, 32: 4}.get(bit_depth, 3)
        self._part_limit = (
            (WAV_PART_BYTES - 4096) // (depth * max(1, channels))
            if audio_format is AudioFormat.WAV else None
        )

    @property
    def frames_written(self) -> int:
        return self._frames_written

    @property
    def duration(self) -> float:
        return self._frames_written / float(self.sample_rate or 1)

    def wait_until_open(self, timeout: float = 5.0) -> None:
        """Block until the file is open. Raises OSError if it could not be created."""
        if not self._opened.wait(timeout):
            raise OSError(f"Timed out creating {self.path}")
        if self._open_error:
            raise OSError(self._open_error)

    def request_stop(self) -> None:
        self._stop_event.set()

    def _open(self, path: Path) -> sf.SoundFile:
        return sf.SoundFile(
            str(path),
            mode="w",
            samplerate=self.sample_rate,
            channels=self.channels,
            subtype=self.audio_format.subtype(self.bit_depth),
            format=self.audio_format.container,
        )

    def run(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self._open(self.path)
        except Exception as exc:
            self._open_error = _friendly_open_error(exc, self.path)
            log.exception("Could not open %s for writing", self.path)
            self._opened.set()
            self._on_error(self._open_error)
            self._on_finished(
                WriteResult(self.path, 0, 0, 0, error=self._open_error)
            )
            return

        self._opened.set()
        log.info(
            "Writing %s (%d Hz, %d ch, %s %d-bit)",
            self.path.name,
            self.sample_rate,
            self.channels,
            self.audio_format.value,
            self.bit_depth,
        )

        try:
            try:
                if self._preroll is not None:
                    self._write_preroll()
                while not self._stop_event.is_set():
                    block = self._source.get(timeout=0.1)
                    if block is None:
                        continue
                    self._write(block)
                    if self._error:
                        break

                # Drain whatever the capture thread queued before the stop.
                while not self._error:
                    block = self._source.get_nowait()
                    if block is None:
                        break
                    self._write(block)
            finally:
                self._close_part()
        except Exception as exc:
            self._error = self._error or f"Write failed: {exc}"
            log.exception("Writer thread failed")
            self._on_error(self._error)

        # A part that opened and then failed on its first write is a header-only
        # file no index will ever name: remove it rather than leave it as clutter.
        for part, part_frames in self._parts[1:]:
            if part_frames == 0:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    log.warning("Could not remove the empty %s", part.name)

        size = 0
        for part, _frames in self._parts:
            try:
                size += part.stat().st_size
            except OSError:
                pass

        self._on_finished(
            WriteResult(
                path=self.path,
                frames=self._frames_written,
                bytes_written=size,
                dropped_frames=self._source.dropped_frames,
                error=self._error,
                parts=[(path, frames) for path, frames in self._parts if frames],
            )
        )

    # ------------------------------------------------------------ parts, headers

    def _close_part(self) -> None:
        if self._handle is None:
            return
        try:
            self._handle.close()
        finally:
            self._parts.append((self._part_path, self._part_frames))
            self._handle = None

    def _next_part(self) -> None:
        """Close this file and carry on, sample-exact, in the next part."""
        self._close_part()
        number = len(self._parts) + 1
        self._part_path = self.path.with_name(f"{self.path.stem} (part {number}){self.path.suffix}")
        self._part_frames = 0
        try:
            self._handle = self._open(self._part_path)
        except Exception:
            # The open may have created the file before it failed: list the part
            # with no frames, so the clean-up at the end of the take removes it.
            self._parts.append((self._part_path, 0))
            raise
        log.info("WAV size limit: continuing in %s", self._part_path.name)

    def _update_header(self, sync: bool) -> None:
        """Make the file on disk describe the audio written so far."""
        if self.audio_format is not AudioFormat.WAV or self._handle is None:
            return
        try:
            sf._snd.sf_command(self._handle._file, SFC_UPDATE_HEADER_NOW, sf._ffi.NULL, 0)
            if sync:
                self._handle.flush()
        except Exception:
            log.debug("Header update failed", exc_info=True)

    def _write_preroll(self) -> None:
        try:
            frames = self._preroll()
        except Exception:
            log.exception("Catch: could not read the pre-roll")
            frames = None
        if frames is None or len(frames) == 0:
            log.warning("Catch: no pre-roll available; recording from now")
            return
        # Live audio keeps arriving while the past is written, and the queue only
        # holds a few seconds of it. A flush that outlasts the queue (a long Catch
        # on a slow or busy drive) would drop live blocks right after the splice,
        # so they are moved here as the flush goes, and written, in order, after it.
        live: deque = deque()
        # A second at a time, so the free-space check still runs.
        step = max(1, int(self.sample_rate))
        for start in range(0, len(frames), step):
            self._write(frames[start:start + step])
            if self._error:
                return
            self._spill(live)
        self.preroll_frames = int(len(frames))
        log.info("Catch: wrote %.1f s from before the take", len(frames) / self.sample_rate)
        while live and not self._error:
            self._write(live.popleft())
            self._spill(live)

    def _spill(self, live: deque) -> None:
        """Move whatever the capture thread has queued into `live`, so the queue
        never fills behind a write that is taking its time."""
        while True:
            block = self._source.get_nowait()
            if block is None:
                return
            live.append(block)

    def _write(self, block) -> None:
        try:
            if self._part_limit is not None:
                room = self._part_limit - self._part_frames
                if block.shape[0] > room:
                    if room > 0:
                        self._handle.write(block[:room])
                        self._part_frames += room
                        self._frames_written += room
                        block = block[room:]
                    self._next_part()
            self._handle.write(block)
        except Exception as exc:
            self._error = f"Write failed: {exc}"
            log.exception("Write error")
            self._on_error(self._error)
            return

        self._frames_written += int(block.shape[0])
        self._part_frames += int(block.shape[0])

        # Keep the header honest and check free space about once a second.
        if self._frames_written - self._disk_checked_at >= self.sample_rate * HEADER_EVERY_SECONDS:
            self._disk_checked_at = self._frames_written
            sync = self._frames_written - self._synced_at >= self.sample_rate * SYNC_EVERY_SECONDS
            if sync:
                self._synced_at = self._frames_written
            self._update_header(sync)
            if not self._has_free_space():
                self._error = (
                    "Stopped: less than 64 MB free on the recording drive."
                )
                log.error(self._error)
                self._on_error(self._error)

    def _has_free_space(self) -> bool:
        try:
            usage = os.statvfs(self.path.parent)  # type: ignore[attr-defined]
            free = usage.f_bavail * usage.f_frsize
        except AttributeError:
            import shutil

            try:
                free = shutil.disk_usage(self.path.parent).free
            except OSError:
                return True
        except OSError:
            return True
        return free > MIN_FREE_BYTES


def _friendly_open_error(exc: Exception, path: Path) -> str:
    text = str(exc)
    lowered = text.lower()
    if "permission" in lowered or "access is denied" in lowered:
        return f"No permission to write to {path.parent}. Choose another folder."
    if "no such file" in lowered or "cannot find" in lowered:
        return f"The folder {path.parent} no longer exists."
    if "format not recognised" in lowered or "unsupported" in lowered:
        return f"That format/bit-depth combination is not supported: {text}"
    return f"Could not create {path.name}: {text}"
