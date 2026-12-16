"""The capture engine, with a fake backend standing in for the sound card.

The test thread plays the part of the capture thread: it calls the stream's
`on_block` with audio it made, so what reaches the meters, the analysis ring, Catch's
history and the file is known sample for sample.

No sound card needed. Usage: python tools/test_w1_core_engine.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

import logging
import tempfile
import threading
import time

import soundfile as sf

from ascolta.core.backends import (
    BackendError,
    BackendKind,
    CaptureBackend,
    CaptureStream,
    DeviceInfo,
    StreamConfig,
)
from ascolta.core.devices import DeviceRegistry
from ascolta.core.engine import (
    CATCH_MARGIN_SECONDS,
    CaptureEngine,
    EngineState,
    EventType,
    LevelSnapshot,
    RecordingSpec,
    SessionInfo,
)
from ascolta.core.formats import AudioFormat

RATE = 48000

# The engine logs the failures these tests provoke on purpose; keep the output to the
# PASS / FAIL lines.
logging.disable(logging.CRITICAL)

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


def finish() -> int:
    print()
    if known:
        print(f"{len(known)} known finding(s) still open: {', '.join(known)}")
    if failures:
        print(f"{len(failures)} FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


class FakeStream(CaptureStream):
    def __init__(self, config: StreamConfig, log: list) -> None:
        self.config = config
        self.log = log
        self.channels = max(1, min(config.channels, config.device.channels))

    def start(self) -> None:
        self.log.append("start")

    def stop(self) -> None:
        self.log.append("stop")

    def close(self) -> None:
        self.log.append("close")

    @property
    def actual_sample_rate(self) -> int:
        return self.config.sample_rate

    @property
    def actual_channels(self) -> int:
        return self.channels

    @property
    def latency(self) -> float:
        return 0.01


class FakeBackend(CaptureBackend):
    kind = BackendKind.PORTAUDIO

    def __init__(self) -> None:
        self.streams: list[FakeStream] = []
        self.log: list[str] = []
        self.fail: Exception | None = None

    def available(self) -> bool:
        return True

    def enumerate(self) -> list[DeviceInfo]:
        return [MIC, SPEAKERS]

    def open(self, config: StreamConfig) -> CaptureStream:
        if self.fail is not None:
            raise self.fail
        stream = FakeStream(config, self.log)
        self.streams.append(stream)
        return stream


MIC = DeviceInfo(BackendKind.PORTAUDIO, "1", "Test Microphone", "Windows WASAPI", 2, 48000.0)
SPEAKERS = DeviceInfo(BackendKind.PORTAUDIO, "2", "Test Speakers", "WASAPI Loopback", 2,
                      48000.0, is_loopback=True)
WIDE = DeviceInfo(BackendKind.PORTAUDIO, "3", "Test Interface", "ASIO", 8, 48000.0)


def make_engine() -> tuple[CaptureEngine, FakeBackend]:
    backend = FakeBackend()
    return CaptureEngine(DeviceRegistry([backend])), backend


def ramp_block(start: int, frames: int = 1024, channels: int = 2) -> np.ndarray:
    """Frame n holds n / 2^20 on the left and its negative on the right: exact in
    float32, so a gap, a repeat or a swapped channel is visible in the file."""
    left = np.arange(start, start + frames, dtype=np.float32) / np.float32(1 << 20)
    return np.stack([left if c % 2 == 0 else -left for c in range(channels)], axis=1)


def feed(backend: FakeBackend, start: int, blocks: int, frames: int = 1024) -> int:
    stream = backend.streams[-1]
    for _ in range(blocks):
        stream.config.on_block(ramp_block(start, frames, stream.channels))
        start += frames
    return start


def events_of(engine: CaptureEngine) -> list:
    return engine.poll_events()


def wait_for(condition, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return False


def test_monitoring() -> None:
    print("monitoring")
    engine, backend = make_engine()
    check("a new engine is idle, with no stream, no take and nothing to catch",
          engine.state is EngineState.IDLE and not engine.is_streaming
          and not engine.is_recording and not engine.is_paused
          and engine.catch_available() == 0.0 and engine.output_path is None
          and engine.recorded_frames == 0 and engine.recorded_duration == 0.0)

    engine.catch_seconds = 10.0
    ok = engine.start_monitoring(MIC, RATE, 2, block_size=256)
    events = events_of(engine)
    check("start_monitoring opens and starts the stream and reports MONITORING",
          ok and backend.log == ["start"] and engine.state is EngineState.MONITORING
          and engine.is_streaming)
    check("the state change is queued as an event for the UI to poll",
          [(e.type, e.payload) for e in events]
          == [(EventType.STATE_CHANGED, EngineState.MONITORING)])
    session = engine.session
    check("the session describes the stream that was actually opened",
          session.device is MIC and session.sample_rate == RATE and session.channels == 2
          and session.block_size == 256 and session.latency == 0.01)
    check("the analysis ring is told the stream's sample rate",
          engine.analysis_ring.sample_rate == float(RATE))
    check("Catch's history is sized to the setting plus its 15 s margin",
          engine._history.capacity == int(RATE * (10.0 + CATCH_MARGIN_SECONDS))
          and engine._history.channels == 2)
    check("the clip guard defaults to off for a hardware input",
          engine.preamp.guard_enabled is False and engine.preamp.is_loopback is False
          and engine.preamp.sample_rate == RATE)

    check("asking for the same source again is a no-op",
          engine.start_monitoring(MIC, RATE, 2, block_size=256) and len(backend.streams) == 1)

    engine.start_monitoring(MIC, RATE, 2, block_size=1024)
    check("[F-ENGINE-1] a new buffer size reopens the stream",
          len(backend.streams) == 2 and engine.session.block_size == 1024,
          f"{len(backend.streams)} streams, {engine.session.block_size} frames")
    opened = len(backend.streams)
    engine.catch_seconds = 60.0
    engine.start_monitoring(MIC, RATE, 2, block_size=1024)
    check("[F-ENGINE-1] a new Catch length resizes the history",
          engine._history.capacity == int(RATE * (60.0 + CATCH_MARGIN_SECONDS)),
          f"history holds {engine._history.capacity / RATE:.0f} s")
    check("[F-ENGINE-1] a new Catch length reopens the stream", len(backend.streams) == opened + 1)
    opened = len(backend.streams)
    engine.start_monitoring(MIC, RATE, 2, block_size=1024, exclusive=True)
    check("[F-ENGINE-1] switching exclusive mode reopens the stream",
          len(backend.streams) == opened + 1 and backend.streams[-1].config.exclusive)

    backend.log.clear()
    ok = engine.start_monitoring(SPEAKERS, 44100, 2)
    check("a different source closes the old stream before opening the new one",
          ok and backend.log == ["stop", "close", "start"]
          and engine.session.sample_rate == 44100 and engine.session.device is SPEAKERS)
    check("the clip guard defaults to on for system audio",
          engine.preamp.guard_enabled is True and engine.preamp.is_loopback is True)
    check("a new source asks the preamp for a clean guard", engine.preamp.reset_requested)

    streams_before = len(backend.streams)
    engine.start_monitoring(MIC, RATE, 2)
    ok = engine.start_monitoring(MIC, RATE, 1)
    check("asking for mono opens one channel", ok and engine.session.channels == 1)
    check("the same device with a different channel count reopens",
          len(backend.streams) == streams_before + 2)

    engine.catch_seconds = 120.0
    engine.start_monitoring(WIDE, RATE, 8)
    check("on 8 channels the history is capped at 16 million samples (about 27 s of Catch)",
          engine._history.capacity == 2_000_000 and engine._history.channels == 8)
    feed(backend, 0, 4)
    check("catch_available counts what has been captured so far",
          abs(engine.catch_available() - 4 * 1024 / RATE) < 1e-9)
    engine._history._written = 10_000_000  # as if it had been running for minutes
    engine._history._reach = 10_000_000  # the ring's convention: equal between calls
    check("... and tops out at the history less its margin",
          abs(engine.catch_available() - (2_000_000 - 15 * RATE) / RATE) < 1e-9,
          f"{engine.catch_available():.2f} s")

    engine.stop_monitoring()
    check("stop_monitoring closes the stream and returns to IDLE with zeroed meters",
          engine.state is EngineState.IDLE and not engine.is_streaming
          and backend.log[-2:] == ["stop", "close"] and engine.levels.peak_max == 0.0)
    engine.close()
    engine.close()
    check("close() is safe to call twice", engine.state is EngineState.IDLE)


def test_open_failures() -> None:
    print("open failures")
    engine, backend = make_engine()
    backend.fail = BackendError("The device is in use.")
    ok = engine.start_monitoring(MIC, RATE, 2)
    events = events_of(engine)
    check("a backend error is reported in its own words and the state is ERROR",
          not ok and engine.state is EngineState.ERROR and not engine.is_streaming
          and any(e.type is EventType.ERROR and e.message == "The device is in use."
                  for e in events))
    backend.fail = RuntimeError("boom")
    ok = engine.start_monitoring(MIC, RATE, 2)
    events = events_of(engine)
    check("an unexpected exception is caught and names the device",
          not ok and any(e.type is EventType.ERROR
                         and e.message == "Could not open Test Microphone: boom" for e in events))
    backend.fail = None
    check("the engine recovers on the next successful open",
          engine.start_monitoring(MIC, RATE, 2) and engine.state is EngineState.MONITORING)

    unknown = DeviceInfo(BackendKind.LOOPBACK, "9", "Nowhere", "WASAPI Loopback", 2, 48000.0)
    ok = engine.start_monitoring(unknown, RATE, 2)
    check("a device with no registered backend fails cleanly",
          not ok and engine.state is EngineState.ERROR)
    check("recording with no source open is refused with a message",
          not engine.start_recording(RecordingSpec(Path("never.wav")))
          and any(e.message == "No audio source is open." for e in events_of(engine)))


def test_levels() -> None:
    print("the capture callback")
    engine, backend = make_engine()
    engine.start_monitoring(MIC, RATE, 2)
    stream = backend.streams[-1]
    block = np.zeros((1000, 2), dtype=np.float32)
    block[:, 0] = 0.5
    block[:500, 1] = -0.25
    stream.config.on_block(block)
    levels = engine.levels
    check("peak and RMS are measured per channel",
          levels.peak == (0.5, 0.25)
          and abs(levels.rms[0] - 0.5) < 1e-6 and abs(levels.rms[1] - 0.25 / np.sqrt(2)) < 1e-6
          and levels.peak_max == 0.5 and not levels.clipping)
    mono = engine.analysis_ring.latest(1000)
    check("the analysis ring gets the mean of the channels",
          mono is not None and np.allclose(mono[:500], 0.125) and np.allclose(mono[500:], 0.25))
    strip = engine.take_waveform()
    check("the waveform strip gets one (peak, rms) pair per block, and is drained by reading",
          len(strip) == 1 and strip[0][0] == 0.5 and abs(strip[0][1] - 0.5) < 1e-6
          and engine.take_waveform() == [])

    hot = np.full((100, 2), 1.0, dtype=np.float32)
    stream.config.on_block(hot)
    stream.config.on_block(hot)
    check("a full-scale block sets clipping and counts",
          engine.levels.clipping and engine.clip_count == 2 and engine.levels.input_clipped)

    stream.config.on_block(np.full(64, 0.1, dtype=np.float32))  # 1-D, as a mono backend may send
    check("a 1-D block is metered as one channel",
          engine.levels.peak == (float(np.float32(0.1)),))

    engine.preamp.preamp_db = -6.0
    for _ in range(3):
        stream.config.on_block(np.full((1024, 2), 0.5, dtype=np.float32))
    check("the meters, the ring and the history all see the audio after the gain stage",
          abs(engine.levels.peak_max - 0.5 * 10 ** (-6 / 20)) < 1e-6
          and abs(float(engine.analysis_ring.latest(10)[0]) - 0.5 * 10 ** (-6 / 20)) < 1e-6
          and abs(float(engine._history.read_range(engine._history.total_written - 1, 1)[0, 0])
                  - 0.5 * 10 ** (-6 / 20)) < 1e-6)
    engine.preamp.preamp_db = 0.0

    bad = np.full((256, 2), 0.2, dtype=np.float32)
    bad[7, 0] = np.nan
    stream.config.on_block(bad)
    check("a NaN from a driver never reaches the meters or the analysis ring",
          np.isfinite(engine.levels.peak_max) and np.all(np.isfinite(engine.analysis_ring.latest(256))))

    stream.config.on_xrun("input overflow")
    stream.config.on_xrun("input overflow")
    check("xruns are counted", engine.xrun_count == 2)
    old_xrun = stream.config.on_xrun
    engine.start_monitoring(MIC, RATE, 2, block_size=2048)  # a new stream; the old one is stale
    before = engine.xrun_count
    old_xrun("a late overflow from the closed stream")
    check("an xrun from a stream already closed is not counted", engine.xrun_count == before,
          f"{before} -> {engine.xrun_count}")
    backend.streams[-1].config.on_xrun("an overflow on the live stream")
    check("... while one from the live stream still is", engine.xrun_count == before + 1)

    default = LevelSnapshot()
    check("an empty LevelSnapshot reads zero, and peak_max of no channels is 0",
          default.peak_max == 0.0 and LevelSnapshot(peak=()).peak_max == 0.0)
    check("state and event names are plain strings the UI can show",
          EngineState.RECORDING.value == "recording" and EventType.DEVICE_LOST.value == "device_lost"
          and isinstance(SessionInfo().started_at, float))
    engine.close()


def read_file(path: Path) -> np.ndarray:
    data, _rate = sf.read(str(path), dtype="float32", always_2d=True)
    return data


def test_recording(tmp: Path) -> None:
    print("recording")
    engine, backend = make_engine()
    engine.start_monitoring(MIC, RATE, 2)
    events_of(engine)
    position = feed(backend, 0, 10)  # before the take: must not be in the file

    path = tmp / "take.wav"
    ok = engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 32))
    check("start_recording opens the file and reports RECORDING",
          ok and engine.state is EngineState.RECORDING and engine.is_recording
          and engine.output_path == path and path.exists())
    check("a second start_recording, or a new source, is refused while recording",
          not engine.start_recording(RecordingSpec(tmp / "other.wav"))
          and not engine.start_monitoring(SPEAKERS, RATE, 2))
    check("resume is refused when not paused", not engine.resume_recording())

    first = position
    position = feed(backend, position, 20)
    check("pause_recording reports PAUSED", engine.pause_recording() and engine.is_paused
          and engine.is_recording)
    check("pausing twice is refused", not engine.pause_recording())
    skipped = position
    position = feed(backend, position, 5)  # while paused: must not be in the file
    check("resume_recording goes back to RECORDING",
          engine.resume_recording() and engine.state is EngineState.RECORDING)
    resumed = position
    position = feed(backend, position, 20)
    engine.stop_recording()
    events = events_of(engine)
    check("stop_recording finalises the file and returns to MONITORING",
          engine.state is EngineState.MONITORING and not engine.is_recording)

    data = read_file(path)
    expect = np.concatenate([ramp_block(first, skipped - first), ramp_block(resumed, position - resumed)])
    check("the file holds exactly the blocks sent while recording and not paused",
          data.shape == expect.shape and np.array_equal(data, expect),
          f"{data.shape[0]} frames, expected {expect.shape[0]}")
    finished = [e for e in events if e.type is EventType.RECORDING_FINISHED]
    check("RECORDING_FINISHED carries the path, the frame count and no error",
          len(finished) == 1 and finished[0].payload.frames == expect.shape[0]
          and finished[0].payload.ok and finished[0].message == str(path)
          and finished[0].payload.bytes_written == path.stat().st_size)
    check("recorded_frames and recorded_duration describe the finished take",
          engine.recorded_frames == expect.shape[0]
          and abs(engine.recorded_duration - expect.shape[0] / RATE) < 1e-9)
    check("the end of a take asks the preamp to clear its guard", engine.preamp.reset_requested)
    check("pause is refused when not recording", not engine.pause_recording())
    engine.stop_recording()
    check("stop_recording with nothing recording does nothing",
          engine.state is EngineState.MONITORING and events_of(engine) == [])

    engine.guard_reset = "keep"
    feed(backend, 0, 1)  # consumes the pending reset
    engine.start_recording(RecordingSpec(tmp / "keep.wav"))
    feed(backend, 0, 2)
    engine.stop_recording()
    check("with guard_reset = 'keep' the guard is left alone between takes",
          not engine.preamp.reset_requested)

    engine.start_recording(RecordingSpec(tmp / "closing.flac", AudioFormat.FLAC, 16))
    feed(backend, 0, 4)
    engine.stop_monitoring()
    check("stop_monitoring during a take finishes the file first",
          engine.state is EngineState.IDLE and sf.info(str(tmp / "closing.flac")).frames == 4096
          and sf.info(str(tmp / "closing.flac")).format == "FLAC")

    # A path whose parent is a file can never be created.
    blocker = tmp / "blocker"
    blocker.write_text("x")
    engine.start_monitoring(MIC, RATE, 2)
    events_of(engine)
    ok = engine.start_recording(RecordingSpec(blocker / "take.wav"))
    time.sleep(0.2)
    events = events_of(engine)
    errors = [e for e in events if e.type is EventType.ERROR]
    check("a file that cannot be created is refused, with a message, and the engine stays usable",
          not ok and engine.state is EngineState.MONITORING and len(errors) >= 1
          and engine.output_path is None)
    check("[F-ENGINE-3] ... and the failure is reported once, with no finished take",
          len(errors) == 1 and not any(e.type is EventType.RECORDING_FINISHED for e in events),
          f"{len(errors)} ERROR events, "
          f"{sum(e.type is EventType.RECORDING_FINISHED for e in events)} RECORDING_FINISHED")
    check("the next take after a refused one records normally",
          engine.start_recording(RecordingSpec(tmp / "after.wav")) and engine.is_recording)
    engine.close()


def test_catch(tmp: Path) -> None:
    print("Catch")
    engine, backend = make_engine()
    engine.catch_seconds = 5.0
    engine.start_monitoring(MIC, RATE, 2)
    position = feed(backend, 0, 141)  # 3.008 s of history
    path = tmp / "catch.wav"
    engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 32, catch_seconds=1.0))
    mark = position
    position = feed(backend, position, 30)
    engine.stop_recording()
    data = read_file(path)
    expect = ramp_block(mark - RATE, position - (mark - RATE))
    check("a 1 s Catch starts the file exactly one second before the take",
          data.shape[0] == expect.shape[0] and np.array_equal(data[0], expect[0]),
          f"{data.shape[0]} frames, first sample index {int(round(data[0, 0] * (1 << 20)))}")
    check("the pre-roll and the live audio meet with no gap and no repeat",
          data.shape == expect.shape and np.array_equal(data, expect))
    check("the writer reports how much of the file is pre-roll",
          engine._writer.preroll_frames == RATE)

    path = tmp / "short.wav"
    engine.start_monitoring(SPEAKERS, RATE, 2)  # new source: the history starts empty
    position = feed(backend, 0, 10)
    engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 32, catch_seconds=30.0))
    position = feed(backend, position, 10)
    engine.stop_recording()
    data = read_file(path)
    check("a Catch longer than what has been heard is shortened, never padded with silence",
          data.shape[0] == 20 * 1024 and np.array_equal(data, ramp_block(0, 20 * 1024)))

    path = tmp / "none.wav"
    engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 32, catch_seconds=0.0))
    start = position
    position = feed(backend, position, 5)
    engine.stop_recording()
    check("with Catch at 0 the file starts at the take",
          np.array_equal(read_file(path), ramp_block(start, 5 * 1024)))

    path = tmp / "paused.wav"
    engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 32, catch_seconds=0.5))
    time.sleep(0.05)
    engine.stop_recording()  # stopped before a single block arrived
    check("a Catch take stopped before any audio arrives ends cleanly and empty",
          engine.state is EngineState.MONITORING and sf.info(str(path)).frames == 0)
    engine.close()


def test_stream_loss(tmp: Path) -> None:
    print("losing the source")
    engine, backend = make_engine()
    engine.start_monitoring(MIC, RATE, 2)
    events_of(engine)
    backend.streams[-1].config.on_error("The device was unplugged.")
    events = events_of(engine)
    check("a dead stream while monitoring reports DEVICE_LOST and ERROR, and no longer counts as open",
          engine.state is EngineState.ERROR and not engine.is_streaming
          and any(e.type is EventType.DEVICE_LOST and e.message == "The device was unplugged."
                  for e in events))
    check("recording is refused on a lost source",
          not engine.start_recording(RecordingSpec(tmp / "lost.wav")))
    check("asking for the same source again reopens it instead of trusting the dead stream",
          engine.start_monitoring(MIC, RATE, 2) and len(backend.streams) == 2
          and engine.state is EngineState.MONITORING)

    old = backend.streams[0]
    old.config.on_error("late news from the old stream")
    check("an error from a stream that was already closed is ignored",
          engine.state is EngineState.MONITORING and engine.is_streaming)

    engine.stop_monitoring()
    events_of(engine)
    backend.streams[-1].config.on_error("late news after a stop")
    check("an error from a stream closed by stop_monitoring is ignored",
          engine.state is EngineState.IDLE
          and not any(e.type is EventType.DEVICE_LOST for e in events_of(engine)))

    engine.start_monitoring(MIC, RATE, 2)
    engine.start_monitoring(SPEAKERS, 44100, 2)
    before = (engine.analysis_ring.total_written, engine._history.total_written)
    backend.streams[1].config.on_block(np.full((512, 2), 0.9, dtype=np.float32))
    after = (engine.analysis_ring.total_written, engine._history.total_written)
    check("[F-ENGINE-2] a block from a stream that was already closed is ignored too",
          before == after and engine.levels.peak_max == 0.0)

    path = tmp / "unplugged.wav"
    engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 32))
    feed(backend, 0, 8)
    events_of(engine)
    backend.streams[-1].config.on_error("gone")
    ended = wait_for(lambda: not engine.is_recording)
    events = events_of(engine)
    check("losing the source mid-take ends the take on its own",
          ended and engine.state is EngineState.ERROR)
    check("... and the file is closed and kept, with everything that arrived",
          np.array_equal(read_file(path), ramp_block(0, 8 * 1024))
          and any(e.type is EventType.RECORDING_FINISHED for e in events))
    check("resume is refused on a take whose source is gone", not engine.resume_recording())
    engine.close()

    full, backend = make_engine()
    for index in range(300):
        full._emit(EventType.WARNING, str(index))
    kept = full.poll_events()
    check("the event queue keeps the newest 256 and is emptied by polling",
          len(kept) == 256 and kept[-1].message == "299" and full.poll_events() == [])


class ThreadedStream(FakeStream):
    """A stream with a capture thread of its own, as every real backend has: start()
    begins calling on_block, and stop() returns only once the last call is over. Every
    sample is non-zero and carries the device's sign (the microphone positive, the
    speakers negative), so a reader can tell whose audio it was handed, and a zero can
    only be something the stream never held."""

    def __init__(self, config: StreamConfig, log: list) -> None:
        super().__init__(config, log)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        sign = np.float32(-1.0 if self.config.device.is_loopback else 1.0)
        n = 0
        while not self._stop.is_set():
            ramp = (np.arange(n, n + 1024) % 1000 + 1).astype(np.float32) / np.float32(2000)
            self.config.on_block((sign * ramp).reshape(-1, self.channels))
            n += 1024
            time.sleep(0)  # let the other threads in on a machine with one core

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5.0)


class ThreadedBackend(FakeBackend):
    def open(self, config: StreamConfig) -> CaptureStream:
        stream = ThreadedStream(config, self.log)
        self.streams.append(stream)
        return stream


def test_switch_under_threads() -> None:
    # Switching source while the capture thread writes the analysis ring and an analysis
    # thread reads it. Three things a reader must never meet:
    #   - the ring's sample counter going backwards (the analyser keeps a position in it),
    #   - a zero, which no stream here ever wrote (a wiped or half-wiped buffer handed
    #     back as audio),
    #   - the last source's audio while the ring is stamped with the new source (the
    #     stamp is what decides whether sound detail may be shared).
    print("switching source while the ring is written and read")
    backend = ThreadedBackend()
    engine = CaptureEngine(DeviceRegistry([backend]))
    engine.guard_default_loopback = False  # keep the samples exactly as the stream made them
    ring = engine.analysis_ring
    sign_of = {"input": 1.0, "loopback": -1.0}
    stop = threading.Event()
    seen = {"reads": 0, "backwards": 0, "zeros": 0, "stale": 0, "errors": 0, "stamped": 0}

    def reader() -> None:
        last = 0
        while not stop.is_set():
            try:
                written = ring.total_written
                if written < last:
                    seen["backwards"] += 1
                last = written
                stamp = ring.source
                windows = (ring.latest(2048), ring.read_range(max(0, written - 8192), 2048))
                steady = ring.source is stamp and stamp[1] in sign_of
                for got in windows:
                    if got is None:
                        continue
                    seen["reads"] += 1
                    if not got.all():
                        seen["zeros"] += 1
                    if steady:
                        seen["stamped"] += 1
                        if not np.all(got * sign_of[stamp[1]] > 0):
                            seen["stale"] += 1
            except Exception:
                seen["errors"] += 1

    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)  # hand the threads over often, so the race is met
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    switches = 0
    try:
        started = time.monotonic()
        # Usually done in under 2 s; a slow or single-core runner gets up to 20 s, so the
        # check below fails for a bug and not for a slow machine.
        while time.monotonic() - started < 20.0 and (
            switches < 60 or seen["stamped"] < 50
        ):
            device = SPEAKERS if switches % 2 else MIC
            if not engine.start_monitoring(device, RATE, 1):
                break
            switches += 1
            time.sleep(0.02)
    finally:
        stop.set()
        thread.join(5.0)
        sys.setswitchinterval(interval)
        engine.close()
    detail = (f"{switches} switches, {seen['reads']} reads ({seen['stamped']} under a "
              f"steady stamp): {seen['backwards']} backwards, {seen['zeros']} with zeros, "
              f"{seen['stale']} stale, {seen['errors']} errors")
    check("the test met the race: 10 switches or more, and reads under a steady stamp",
          switches >= 10 and seen["stamped"] >= 50, detail)
    check("the ring's sample counter never goes backwards across a switch",
          seen["backwards"] == 0, detail)
    check("no read hands back a zero the stream never wrote", seen["zeros"] == 0, detail)
    check("no read under the new source's stamp holds the last source's audio",
          seen["stale"] == 0, detail)
    check("no read raises", seen["errors"] == 0, detail)


def test_forget_before_stamp() -> None:
    # The order the threaded test above can only catch sometimes: on every switch the
    # engine must forget the old audio after the new stream has started (so nothing the
    # old stream wrote is left in reach) and before the ring gets the new source's stamp
    # (so no reader can pair the new stamp with the old audio, which is what keeps a
    # microphone's detail off the Ears wire).
    print("forget() comes between the stream starting and the new stamp")
    backend = FakeBackend()
    engine = CaptureEngine(DeviceRegistry([backend]))
    ring = engine.analysis_ring
    calls: list[str] = []
    real_forget, real_set_source = ring.forget, ring.set_source

    def forget() -> None:
        calls.append("forget")
        real_forget()

    def set_source(kind: str) -> None:
        calls.append(f"stamp:{kind}")
        real_set_source(kind)

    ring.forget, ring.set_source = forget, set_source
    real_open = backend.open

    def open_and_note(config: StreamConfig) -> CaptureStream:
        stream = real_open(config)
        real_start = stream.start

        def start() -> None:
            calls.append("start")
            real_start()

        stream.start = start
        return stream

    backend.open = open_and_note
    orders = []
    try:
        for device in (MIC, SPEAKERS, MIC):
            calls.clear()
            ok = engine.start_monitoring(device, RATE, 1)
            named = [c for c in calls if c != "stamp:"]
            orders.append((ok, named))
    finally:
        engine.close()
    good = all(ok and named[-3:] == ["start", "forget", named[-1]]
               and named[-1].startswith("stamp:") and named.count("forget") == 1
               for ok, named in orders)
    check("each switch: the stream starts, then forget(), then the new stamp", good,
          str(orders))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ascolta-w1-") as folder:
        tmp = Path(folder)
        test_monitoring()
        test_open_failures()
        test_levels()
        test_recording(tmp)
        test_catch(tmp)
        test_stream_loss(tmp)
        test_switch_under_threads()
        test_forget_before_stamp()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
