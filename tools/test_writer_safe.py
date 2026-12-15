"""The writer survives a crash, and long WAV takes split into gapless parts.

1. Crash: a child process records for ~3 s and then dies with os._exit (no close,
   no cleanup -- what a crash or a killed process looks like). The file must read
   back with Python's own `wave` module (not libsndfile, which is forgiving) and
   hold all but the last second of what was written.
2. Parts: with the part limit shrunk to ~0.2 MB, a ramp written across several parts
   must come back sample-exact when the parts are joined: no gap, no repeat.
3. A take that dies underneath the engine (the drive fills, the source is unplugged)
   ends cleanly: the file is closed and kept, and the engine lets go of it, so the
   next take starts instead of being refused by an engine still "recording".
4. A part that opens and then fails on its first write leaves no empty file behind.

No sound card needed. Usage: python tools/test_writer_safe.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import soundfile as sf

from ascolta.core import writer as writer_module
from ascolta.core.engine import CaptureEngine, EngineState, EventType, RecordingSpec, SessionInfo
from ascolta.core.formats import AudioFormat
from ascolta.core.ringbuffer import BlockQueue

RATE = 48000
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def child(path: str) -> None:
    """Record ~3 s of noise, then die without closing anything."""
    queue = BlockQueue(max_blocks=4096)
    writer = writer_module.WriterThread(
        Path(path), RATE, 2, AudioFormat.WAV, 24, queue,
        on_finished=lambda result: None, on_error=lambda message: None,
    )
    writer.start()
    writer.wait_until_open()
    block = (np.random.default_rng(1).standard_normal((1024, 2)) * 0.1).astype(np.float32)
    start = time.monotonic()
    while time.monotonic() - start < 3.2:
        queue.put(block)
        time.sleep(1024 / RATE)
    time.sleep(0.3)
    print(writer.frames_written, flush=True)
    os._exit(1)


def crash_test(tmp: Path) -> None:
    print("crash mid-take")
    path = tmp / "crash.wav"
    out = subprocess.run([sys.executable, __file__, "--child", str(path)],
                         capture_output=True, text=True, timeout=60)
    written = int(out.stdout.strip().splitlines()[-1])
    riff = int.from_bytes(path.read_bytes()[4:8], "little")
    check("RIFF size was updated (not 8)", riff > 8, f"RIFF field {riff}")
    try:
        with wave.open(str(path)) as reader:
            frames = reader.getnframes()
        check("Python's wave module opens it", True)
    except Exception as exc:  # noqa: BLE001
        frames = 0
        check("Python's wave module opens it", False, str(exc))
    check("header holds all but the last second", written - frames <= RATE * 1.05,
          f"written {written}, header says {frames}")


def parts_test(tmp: Path) -> None:
    print("long take across parts")
    writer_module.WAV_PART_BYTES = 200_000  # ~33k frames of 24-bit stereo per part
    path = tmp / "long.wav"
    queue = BlockQueue(max_blocks=4096)
    results = []
    writer = writer_module.WriterThread(
        path, RATE, 2, AudioFormat.WAV, 24, queue,
        on_finished=results.append, on_error=lambda message: None,
    )
    writer.start()
    writer.wait_until_open()
    total = 100_000
    # A ramp that is exact in 24-bit: every sample distinct, so a gap or a repeat shows.
    ramp = (np.arange(total, dtype=np.float64) % 8_000_000) / 8_388_608.0
    signal = np.stack([ramp, -ramp], axis=1).astype(np.float32)
    for start in range(0, total, 1000):
        while not queue.put(signal[start:start + 1000]):
            time.sleep(0.001)
    time.sleep(0.3)
    writer.request_stop()
    writer.join(10)
    result = results[0]
    names = [p.name for p, _ in result.parts]
    check("split into parts", len(result.parts) >= 3, ", ".join(names))
    check("parts named in order", names[1:] == [f"long (part {i}).wav" for i in range(2, len(names) + 1)])
    joined = np.concatenate([sf.read(str(p), dtype="int32")[0] for p, _ in result.parts])
    check("frame count adds up", len(joined) == total and result.frames == total,
          f"{len(joined)} / {result.frames} / {total}")
    # Read back as integers: the ramp steps by exactly one 24-bit code (256 in int32)
    # every frame, so any dropped or repeated frame at a part boundary breaks the run.
    steps = np.diff(joined[:, 0].astype(np.int64))
    exact = len(joined) == total and joined[0, 0] == 0 and bool(np.all(steps == 256))
    bad = np.flatnonzero(steps != 256)[:5]
    check("joined parts are sample-exact", exact, "" if exact else f"breaks at {bad.tolist()}")
    limit = writer_module.WAV_PART_BYTES
    check("every part under the limit", all(p.stat().st_size <= limit for p, _ in result.parts))


class FailingSecondPart(writer_module.WriterThread):
    """The next part fails: on its first write (the drive went away just after the
    file opened), or inside the open itself, after the file was already created."""

    def __init__(self, *args, fail: str = "write", **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fail = fail
        self.opened = 0

    def _open(self, path: Path):
        self.opened += 1
        if self.opened == 2 and self.fail == "open":
            path.write_bytes(b"RIFF")   # what a half-created file looks like
            raise OSError(28, "No space left on device")
        handle = super()._open(path)
        if self.opened == 2:
            handle.write = _failing_write
        return handle


def empty_part_test(tmp: Path) -> None:
    writer_module.WAV_PART_BYTES = 200_000
    for fail, stem in (("write", "cut"), ("open", "cut_open")):
        print(f"a part whose first {fail} fails")
        path = tmp / f"{stem}.wav"
        queue = BlockQueue(max_blocks=4096)
        results = []
        writer = FailingSecondPart(
            path, RATE, 2, AudioFormat.WAV, 24, queue,
            on_finished=results.append, on_error=lambda message: None, fail=fail,
        )
        writer.start()
        writer.wait_until_open()
        block = np.zeros((1000, 2), dtype=np.float32)
        for _ in range(40):   # past the first part's ~33k frames
            queue.put(block)
        check("the writer stops on the failure", _wait(lambda: not writer.is_alive(), 10))
        result = results[0]
        check("the failure is reported", result.error is not None, str(result.error))
        on_disk = sorted(p.name for p in tmp.glob(f"{stem}*.wav"))
        check("no empty part is left on disk", on_disk == [f"{stem}.wav"], ", ".join(on_disk))
        check("the parts list names only audio that exists",
              [p.name for p, _ in result.parts] == [f"{stem}.wav"], str(result.parts))


def _engine() -> CaptureEngine:
    engine = CaptureEngine()
    engine._stream = object()   # "a source is open"
    engine._session = SessionInfo(sample_rate=RATE, channels=2)
    engine._state = EngineState.MONITORING
    return engine


def _wait(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _failing_write(_block) -> None:
    raise OSError(28, "No space left on device")


def dead_take_test(tmp: Path) -> None:
    """The writer fails (disk full, drive gone), or the backend reports the source
    lost. Neither goes through stop_recording, so the engine has to notice on its
    own, or it says RECORDING for ever and refuses every take after it."""
    print("a take that dies underneath the engine")
    block = np.zeros((1024, 2), dtype=np.float32)
    spec = lambda name: RecordingSpec(path=tmp / name, audio_format=AudioFormat.WAV, bit_depth=24)  # noqa: E731

    engine = _engine()
    check("take starts", engine.start_recording(spec("drive_full.wav")))
    writer = engine._writer
    writer._handle.write = _failing_write
    engine._on_block(block)
    check("the writer gives up", _wait(lambda: not writer.is_alive()))
    events = [event.type for event in engine.poll_events()]
    check("the failure is reported", EventType.ERROR in events and EventType.RECORDING_FINISHED in events,
          ", ".join(e.value for e in events))
    check("the engine lets go of the dead take",
          engine.state is EngineState.MONITORING and not engine.is_recording, engine.state.value)
    check("the next take starts", engine.start_recording(spec("next.wav")))
    engine._on_block(block)
    engine.stop_recording(wait=True)

    # Stop pressed in the same instant the writer fails: no deadlock, one final state.
    engine = _engine()
    engine.start_recording(spec("race.wav"))
    engine._writer._handle.write = _failing_write
    stopper = threading.Thread(target=engine.stop_recording, kwargs={"wait": True})
    began = time.monotonic()
    engine._on_block(block)
    stopper.start()
    stopper.join(timeout=20)
    took = time.monotonic() - began
    check("a stop during the failure returns promptly", not stopper.is_alive() and took < 5.0, f"{took:.1f} s")
    check("and the engine settles on one state",
          engine.state is EngineState.MONITORING and not engine.is_recording, engine.state.value)

    # The source unplugged mid-take: the file is closed and kept (ARCHITECTURE, 5).
    engine = _engine()
    engine.start_recording(spec("unplugged.wav"))
    writer = engine._writer
    for _ in range(20):
        engine._on_block(block)
    engine._on_stream_error("The device was removed.", engine._generation)   # what a backend does
    check("the writer closes the file", _wait(lambda: not writer.is_alive()))
    events = [event.type for event in engine.poll_events()]
    check("the loss is reported", EventType.DEVICE_LOST in events, ", ".join(e.value for e in events))
    check("the engine is no longer recording", not engine.is_recording, engine.state.value)
    check("the dead source no longer counts as open", not engine.is_streaming)
    try:
        with wave.open(str(tmp / "unplugged.wav")) as reader:
            frames = reader.getnframes()
    except Exception as exc:  # noqa: BLE001
        frames = -1
        print("   ", exc)
    check("the file is kept, with everything that arrived", frames == 20 * 1024, str(frames))

    # A backend thread can report the loss late, after the source was reopened and
    # a new take started on it: that report belongs to the old stream, not this one.
    stale = engine._generation
    engine._generation += 1   # what stop_monitoring and start_monitoring do on a reopen
    engine._stream, engine._stream_lost = object(), False
    engine._state = EngineState.MONITORING
    check("a take starts on the reopened source", engine.start_recording(spec("reconnected.wav")))
    engine._on_block(block)
    engine._on_stream_error("The device was removed.", stale)
    time.sleep(0.3)
    check("a late error from the old source leaves the new take alone",
          engine.is_recording and engine.state is EngineState.RECORDING and engine.is_streaming,
          engine.state.value)
    engine.pause_recording()
    engine._on_stream_error("The device was removed.", engine._generation)
    check("resume can't revive a take whose source is gone",
          not engine.resume_recording() and engine.state is not EngineState.RECORDING,
          engine.state.value)
    _wait(lambda: not engine._writer.is_alive())


def main() -> int:
    if "--child" in sys.argv:
        child(sys.argv[sys.argv.index("--child") + 1])
        return 0
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        crash_test(tmp)
        parts_test(tmp)
        dead_take_test(tmp)
        empty_part_test(tmp)
    print()
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
