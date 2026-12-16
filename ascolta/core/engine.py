"""Capture engine: one open stream, two independent consumers.

                 backend callback (RT thread)
                          |
             +------------+-------------+
             |                          |
        BlockQueue                 AnalysisRing
      (lossless FIFO)            (best-effort, mono)
             |                          |
       WriterThread                 DSP thread
             |                          |
          SoundFile              AnalysisSnapshot
                                        |
                                    UI timer

The engine keeps a stream open for monitoring whenever a device is selected, so meters
and analysis run before you ever press record. Recording just switches the writer on.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import numpy as np

from ..logging_setup import get_logger
from .backends import BackendError, BackendKind, CaptureStream, DeviceInfo, StreamConfig
from .devices import DeviceRegistry
from .formats import AudioFormat
from .preamp import Preamp
from .ringbuffer import (
    SOURCE_BRIDGE,
    SOURCE_INPUT,
    SOURCE_LOOPBACK,
    AnalysisRing,
    BlockQueue,
    HistoryRing,
)
from .writer import WriteResult, WriterThread

log = get_logger("engine")

#: ~10 s of mono audio at 96 kHz -- enough history for tempo analysis at any rate.
ANALYSIS_RING_SECONDS = 12.0

#: ~6 s of capture buffered before the writer starts dropping blocks.
WRITER_QUEUE_BLOCKS = 512

#: Catch: the longest stretch of the past a take can start with (the setting's range
#: is 5..120 s; the history is sized from the setting when the input opens).
CATCH_MAX_SECONDS = 120.0
#: Extra history beyond that, so the writer has time to copy the pre-roll before
#: the capture thread writes over it (it needs milliseconds; this allows seconds).
CATCH_MARGIN_SECONDS = 15.0
#: Upper bound on the history's size, in samples (64 MB of float32): at extreme
#: rates and channel counts the available Catch gets shorter instead of huge.
CATCH_MAX_SAMPLES = 16_000_000


class EngineState(str, Enum):
    IDLE = "idle"
    MONITORING = "monitoring"
    RECORDING = "recording"
    PAUSED = "paused"
    ERROR = "error"


class EventType(str, Enum):
    STATE_CHANGED = "state_changed"
    ERROR = "error"
    WARNING = "warning"
    XRUN = "xrun"
    RECORDING_FINISHED = "recording_finished"
    DEVICE_LOST = "device_lost"


@dataclass(frozen=True)
class EngineEvent:
    type: EventType
    message: str = ""
    payload: object = None


@dataclass(frozen=True)
class LevelSnapshot:
    """Per-channel levels, replaced wholesale so readers never see a torn update."""

    peak: tuple[float, ...] = (0.0, 0.0)
    rms: tuple[float, ...] = (0.0, 0.0)
    #: Post-gain peak >= 0.999.
    clipping: bool = False
    #: The preamp's auto guard has pulled gain down for this block.
    guarded: bool = False
    #: This block's pre-gain peak >= 0.999 on a non-loopback source: the hardware
    #: clipped before Ascolta ever saw the audio. Warn only -- nothing here fixed it.
    input_clipped: bool = False

    @property
    def peak_max(self) -> float:
        return max(self.peak) if self.peak else 0.0


@dataclass
class RecordingSpec:
    path: Path
    audio_format: AudioFormat = AudioFormat.WAV
    bit_depth: int = 24
    #: Catch: start the file this many seconds in the past (0 = from now).
    catch_seconds: float = 0.0


@dataclass
class SessionInfo:
    """Everything the UI needs to describe the live stream."""

    device: DeviceInfo | None = None
    sample_rate: int = 48000
    channels: int = 2
    block_size: int = 1024
    latency: float = 0.0
    started_at: float = field(default_factory=time.monotonic)


class CaptureEngine:
    def __init__(self, registry: DeviceRegistry | None = None) -> None:
        self.registry = registry or DeviceRegistry()

        self._lock = threading.RLock()
        self._state = EngineState.IDLE
        self._stream: CaptureStream | None = None
        self._session = SessionInfo()

        # Flags read by the audio callback. Plain attribute reads/writes are atomic
        # under the GIL, which is exactly the guarantee needed here.
        self._writing = False
        self._paused = False

        self._writer: WriterThread | None = None
        self._writer_queue = BlockQueue(max_blocks=WRITER_QUEUE_BLOCKS)
        self._spec: RecordingSpec | None = None
        #: stop_recording is in progress: it holds the lock while it joins the
        #: writer, so the writer thread must not wait for that lock meanwhile.
        self._stopping = False
        #: The backend reported the stream dead (device unplugged). The stream
        #: object is kept until stop_monitoring closes it, but it no longer counts
        #: as open, so the next start reopens the device instead of trusting it.
        self._stream_lost = False
        #: Counts every open and close. A backend thread can outlive its stream
        #: (a stuck loopback thread is abandoned after 6 s) and report an error
        #: late, so each stream's callbacks carry the generation they belong to.
        self._generation = 0
        self._opened_with: tuple = ()  # (block_size, exclusive, catch seconds) of the open stream

        #: The gain stage. Set directly by the UI (plain attributes, no locks -- see
        #: ascolta.core.preamp) and read directly here on the capture thread.
        self.preamp = Preamp()
        #: "take" (default) resets the guard when each recording ends, so the next one
        #: starts fresh; "keep" carries whatever ceiling it settled on. Never at the
        #: start: a Catch take begins in the past, and a reset there would put a level
        #: step at the splice between the pre-roll and the live audio.
        self.guard_reset = "take"

        self.analysis_ring = AnalysisRing(int(96000 * ANALYSIS_RING_SECONDS))

        # Catch. The history is sized per stream in start_monitoring. The mark is
        # the history position of the first block the take receives; the capture
        # thread sets it, so pre-roll and queue meet exactly, without gap or overlap.
        self._history: HistoryRing | None = None
        #: How much past to keep, set by the UI from settings before monitoring opens.
        self.catch_seconds = 30.0
        #: Guard defaults per source kind, set by the UI from settings; applied to
        #: `preamp.guard_enabled` whenever a stream opens (see start_monitoring).
        self.guard_default_loopback = True
        self.guard_default_inputs = False
        self._catch_pending = False
        self._catch_mark: int | None = None

        self._levels = LevelSnapshot()
        self._clip_count = 0
        self._xrun_count = 0
        self._last_xrun_log = 0.0
        self._events: deque[EngineEvent] = deque(maxlen=256)
        self._events_lock = threading.Lock()

        # Rolling peak history for the scrolling waveform strip.
        self._waveform: deque[tuple[float, float]] = deque(maxlen=2048)

    # ------------------------------------------------------------------ state

    @property
    def state(self) -> EngineState:
        return self._state

    @property
    def session(self) -> SessionInfo:
        return self._session

    @property
    def is_streaming(self) -> bool:
        return self._stream is not None and not self._stream_lost

    @property
    def is_recording(self) -> bool:
        return self._state in (EngineState.RECORDING, EngineState.PAUSED)

    @property
    def is_paused(self) -> bool:
        return self._state is EngineState.PAUSED

    @property
    def levels(self) -> LevelSnapshot:
        return self._levels

    @property
    def clip_count(self) -> int:
        return self._clip_count

    @property
    def xrun_count(self) -> int:
        return self._xrun_count

    @property
    def dropped_frames(self) -> int:
        return self._writer_queue.dropped_frames

    @property
    def recorded_frames(self) -> int:
        writer = self._writer
        return writer.frames_written if writer is not None else 0

    @property
    def recorded_duration(self) -> float:
        writer = self._writer
        return writer.duration if writer is not None else 0.0

    @property
    def output_path(self) -> Path | None:
        return self._spec.path if self._spec else None

    def take_waveform(self) -> list[tuple[float, float]]:
        """Drain the peak history accumulated since the last call."""
        out: list[tuple[float, float]] = []
        while True:
            try:
                out.append(self._waveform.popleft())
            except IndexError:
                break
        return out

    def poll_events(self) -> list[EngineEvent]:
        with self._events_lock:
            events = list(self._events)
            self._events.clear()
        return events

    def _emit(self, event_type: EventType, message: str = "", payload=None) -> None:
        with self._events_lock:
            self._events.append(EngineEvent(event_type, message, payload))

    def _set_state(self, state: EngineState) -> None:
        if self._state is state:
            return
        log.info("State %s -> %s", self._state.value, state.value)
        self._state = state
        self._emit(EventType.STATE_CHANGED, state.value, state)

    # ---------------------------------------------------------------- monitor

    def start_monitoring(
        self,
        device: DeviceInfo,
        sample_rate: int,
        channels: int,
        block_size: int = 1024,
        exclusive: bool = False,
    ) -> bool:
        """Open a capture stream for metering and analysis. Idempotent per config."""
        with self._lock:
            if self.is_recording:
                return False

            keep = max(1.0, min(float(self.catch_seconds), CATCH_MAX_SECONDS))
            same = (
                self._stream is not None
                and not self._stream_lost
                and self._session.device is not None
                and self._session.device.uid == device.uid
                and self._session.sample_rate == sample_rate
                and self._session.channels == channels
                and self._opened_with == (block_size, bool(exclusive), keep)
            )
            if same:
                return True

            # Unknown until the new stream is open and the ring holds only its audio.
            self.analysis_ring.set_source("")
            self.stop_monitoring()

            self._generation += 1
            generation = self._generation
            config = StreamConfig(
                device=device,
                sample_rate=sample_rate,
                channels=channels,
                block_size=block_size,
                exclusive=exclusive,
                on_block=lambda block: self._on_stream_block(block, generation),
                on_error=lambda message: self._on_stream_error(message, generation),
                on_xrun=lambda message: self._on_xrun(message, generation),
            )
            try:
                backend = self.registry.backend_for(device)
                stream = backend.open(config)
                stream.start()
            except BackendError as exc:
                log.error("Monitor open failed: %s", exc)
                self._emit(EventType.ERROR, str(exc))
                self._set_state(EngineState.ERROR)
                return False
            except Exception as exc:
                log.exception("Unexpected monitor failure")
                self._emit(EventType.ERROR, f"Could not open {device.name}: {exc}")
                self._set_state(EngineState.ERROR)
                return False

            self._stream = stream
            self._session = SessionInfo(
                device=device,
                sample_rate=stream.actual_sample_rate,
                channels=stream.actual_channels,
                block_size=block_size,
                latency=stream.latency,
            )
            self._opened_with = (block_size, bool(exclusive), keep)
            # The new stream's thread is already writing the ring and the analysis thread
            # is reading it, so the old source's audio is put out of reach with forget(),
            # which is safe beside both; reset() is not. The old stream has stopped, so
            # whatever is readable once the stamp below is set is the new source's alone.
            self.analysis_ring.forget()
            self.analysis_ring.sample_rate = float(stream.actual_sample_rate)
            self.analysis_ring.set_source(_source_kind(device))
            channels_now = max(1, int(stream.actual_channels))
            frames = int(stream.actual_sample_rate * (keep + CATCH_MARGIN_SECONDS))
            frames = min(frames, CATCH_MAX_SAMPLES // channels_now)
            self._history = HistoryRing(frames, channels_now)
            self.preamp.sample_rate = int(stream.actual_sample_rate)
            self.preamp.is_loopback = device.is_loopback
            self.preamp.guard_enabled = (
                self.guard_default_loopback if device.is_loopback else self.guard_default_inputs
            )
            self.preamp.reset_requested = True  # a new source starts with a clear guard
            self._clip_count = 0
            self._xrun_count = 0
            self._levels = LevelSnapshot()
            self._set_state(EngineState.MONITORING)
            log.info(
                "Monitoring %s at %d Hz / %d ch (latency %.1f ms)",
                device.name,
                self._session.sample_rate,
                self._session.channels,
                self._session.latency * 1000,
            )
            return True

    def stop_monitoring(self) -> None:
        with self._lock:
            if self.is_recording:
                self.stop_recording(wait=True)
            stream = self._stream
            self._stream = None
            self._stream_lost = False
            self.analysis_ring.set_source("")
            self._generation += 1  # anything the old stream still reports is stale
            if stream is not None:
                try:
                    stream.stop()
                finally:
                    stream.close()
            self._levels = LevelSnapshot()
            if self._state is not EngineState.ERROR:
                self._set_state(EngineState.IDLE)

    # -------------------------------------------------------------- recording

    def start_recording(self, spec: RecordingSpec) -> bool:
        with self._lock:
            if self.is_recording:
                return False
            if not self.is_streaming:
                self._emit(EventType.ERROR, "No audio source is open.")
                return False

            self._writer_queue.reset()
            self._spec = spec
            catching = spec.catch_seconds > 0 and self._history is not None
            self._catch_mark = None
            self._catch_pending = catching
            writer = WriterThread(
                path=spec.path,
                sample_rate=self._session.sample_rate,
                channels=self._session.channels,
                audio_format=spec.audio_format,
                bit_depth=spec.bit_depth,
                source=self._writer_queue,
                on_finished=self._on_write_finished,
                on_error=self._on_write_error,
                preroll=(lambda s=spec.catch_seconds: self._read_preroll(s)) if catching else None,
            )
            self._writer = writer
            writer.start()
            try:
                writer.wait_until_open()
            except OSError as exc:
                self._writer = None
                self._spec = None
                self._catch_pending = False
                self._emit(EventType.ERROR, str(exc))
                return False

            self._paused = False
            self._writing = True
            self._clip_count = 0
            self._set_state(EngineState.RECORDING)
            return True

    def pause_recording(self) -> bool:
        with self._lock:
            if self._state is not EngineState.RECORDING:
                return False
            self._paused = True
            self._set_state(EngineState.PAUSED)
            return True

    def resume_recording(self) -> bool:
        with self._lock:
            if self._state is not EngineState.PAUSED or not self.is_streaming:
                return False  # a take whose source is gone is ending, not resuming
            self._paused = False
            self._set_state(EngineState.RECORDING)
            return True

    def stop_recording(self, wait: bool = True, timeout: float = 15.0) -> None:
        """Stop writing and finalise the file.

        The writer is joined before the state leaves RECORDING, so a caller that
        immediately starts a new recording cannot race the previous file's flush.
        """
        with self._lock:
            if not self.is_recording:
                return
            self._stopping = True
            try:
                self._end_take()
                writer = self._writer
                if writer is not None:
                    writer.request_stop()
                    if wait:
                        writer.join(timeout=timeout)
                        if writer.is_alive():
                            log.error("Writer did not finish within %.0fs", timeout)
                            self._emit(
                                EventType.WARNING,
                                "The file is taking an unusually long time to flush.",
                            )
                self._set_state(self._resting_state())
            finally:
                self._stopping = False

    def _end_take(self) -> None:
        """The flags the capture thread reads, cleared in the order they must be."""
        self._writing = False
        self._paused = False
        self._catch_pending = False
        if self.guard_reset == "take":
            # Only after _writing is cleared: the capture thread runs the preamp
            # before it checks _writing, so no block of this take sees the reset.
            self.preamp.reset_requested = True

    def _resting_state(self) -> EngineState:
        """Where the engine sits between takes, given what it knows of the stream."""
        if self._stream is None:
            return EngineState.IDLE
        return EngineState.ERROR if self._stream_lost else EngineState.MONITORING

    def _release_dead_take(self) -> None:
        """Writer thread: the take ended on its own, because a write failed or the
        source vanished, not through stop_recording. Do stop_recording's bookkeeping
        for it, or the engine says RECORDING for ever and refuses the next take.

        stop_recording holds the lock while it joins this very thread, so never
        block on the lock: while a stop is in progress it finishes the job itself.
        """
        writer = threading.current_thread()
        while not self._lock.acquire(timeout=0.05):
            if self._stopping:
                return
        try:
            if self._stopping or self._writer is not writer or not self.is_recording:
                return
            self._end_take()
            log.warning("The take ended on its own; the engine lets go of it")
            self._set_state(self._resting_state())
        finally:
            self._lock.release()

    def close(self) -> None:
        """Shut everything down in the right order. Safe to call twice."""
        with self._lock:
            if self.is_recording:
                self.stop_recording(wait=True)
            self.stop_monitoring()

    # ---------------------------------------------------------- audio thread

    def _on_stream_block(self, block: np.ndarray, generation: int) -> None:
        """Capture thread: a block from one particular stream. A thread that outlives
        its stream (an abandoned loopback or bridge poll) must not feed the new one."""
        if generation == self._generation:
            self._on_block(block)

    def _on_block(self, block: np.ndarray) -> None:
        """Called on the capture thread. No locks, no I/O, no UI."""
        if block.ndim == 1:
            block = block.reshape(-1, 1)

        # The gain stage runs first, ahead of everything else, so the meters, the
        # analyser, Catch's history and the file all see the same, post-gain audio.
        block = self.preamp.process(block)

        history = self._history
        if self._writing and not self._paused:
            if self._catch_pending:
                # Everything in the history so far is "before the take".
                self._catch_mark = history.total_written if history is not None else 0
                self._catch_pending = False
            self._writer_queue.put(block)
        if history is not None:
            try:
                history.write(block)
            except Exception:  # never let Catch bookkeeping kill the capture thread
                pass

        try:
            peaks = np.abs(block).max(axis=0)
            rms = np.sqrt(np.mean(np.square(block), axis=0))
            peak_tuple = tuple(float(v) for v in peaks)
            self._levels = LevelSnapshot(
                peak=peak_tuple,
                rms=tuple(float(v) for v in rms),
                clipping=bool(peaks.max() >= 0.999),
                guarded=self.preamp.guarded,
                input_clipped=self.preamp.input_clipped,
            )
            if peaks.max() >= 0.999:
                self._clip_count += 1

            self._waveform.append((float(peaks.max()), float(rms.max())))

            mono = block[:, 0] if block.shape[1] == 1 else block.mean(axis=1)
            self.analysis_ring.write(np.ascontiguousarray(mono, dtype=np.float32))
        except Exception:  # never let an analysis hiccup kill the capture thread
            pass

    def catch_available(self) -> float:
        """Seconds of the past a Catch could include right now."""
        history = self._history
        if history is None:
            return 0.0
        rate = float(self._session.sample_rate or 1)
        usable = history.capacity - int(CATCH_MARGIN_SECONDS * rate)
        return max(0.0, min(history.total_written, usable) / rate)

    def _read_preroll(self, seconds: float, timeout: float = 3.0) -> np.ndarray | None:
        """Writer thread: wait for the capture thread's mark, then copy the past."""
        deadline = time.monotonic() + timeout
        # The writer can get here before start_recording has set _writing, so wait on
        # the mark itself, and give up only if the take is cancelled or no audio comes.
        while self._catch_mark is None:
            if not self._catch_pending or time.monotonic() > deadline:
                return None
            time.sleep(0.002)
        history = self._history
        if history is None:
            return None
        mark = self._catch_mark
        rate = float(self._session.sample_rate or 1)
        usable = history.capacity - int(CATCH_MARGIN_SECONDS * rate)
        count = int(min(seconds * rate, mark, max(0, usable)))
        return history.read_range(mark - count, count)

    def _on_xrun(self, message: str, generation: int | None = None) -> None:
        if generation is not None and generation != self._generation:
            return  # a source already closed: its late xruns are not this stream's
        self._xrun_count += 1
        now = time.monotonic()
        if now - self._last_xrun_log > 5.0:
            self._last_xrun_log = now
            log.warning("Stream xrun: %s", message)

    def _on_stream_error(self, message: str, generation: int) -> None:
        """Backend thread: the source is gone. Any take ends here, its file closed
        and kept: the writer drains what arrived and finalises the file, then
        _release_dead_take frees the engine. Never wait on the lock from here: the
        UI thread may hold it while it closes this very stream."""
        if generation != self._generation:
            log.info("Ignoring an error from a source already closed: %s", message)
            return
        log.error("Stream error: %s", message)
        self._stream_lost = True
        writer = self._writer
        if self.is_recording and writer is not None:
            self._writing = False
            writer.request_stop()
        else:
            self._set_state(EngineState.ERROR)
        self._emit(EventType.DEVICE_LOST, message)

    # --------------------------------------------------------- writer thread

    @staticmethod
    def _failed_to_open() -> bool:
        """True when called from a writer thread whose file could not be created.
        start_recording reports that failure itself, so the callbacks stay quiet."""
        writer = threading.current_thread()
        return isinstance(writer, WriterThread) and writer._open_error is not None

    def _on_write_error(self, message: str) -> None:
        if self._failed_to_open():
            return
        self._emit(EventType.ERROR, message)
        # Take the recording down cleanly rather than filling a broken file.
        self._writing = False

    def _on_write_finished(self, result: WriteResult) -> None:
        if self._failed_to_open():
            return
        if result.dropped_frames:
            self._emit(
                EventType.WARNING,
                f"{result.dropped_frames} frames were dropped because the disk could "
                "not keep up.",
            )
        self._emit(EventType.RECORDING_FINISHED, str(result.path), result)
        self._release_dead_take()


def _source_kind(device: DeviceInfo) -> str:
    """The analysis ring's source kind for a device (see AnalysisRing.source)."""
    if device.backend is BackendKind.BRIDGE:
        return SOURCE_BRIDGE
    if device.is_loopback:
        return SOURCE_LOOPBACK
    return SOURCE_INPUT
