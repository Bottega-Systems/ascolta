"""The disk writer and the output formats.

Every file is written into a temporary folder and read back: sample values for the
lossless formats, frame counts and subtypes for all of them, and each way a take can
fail (no folder, wrong shape, disk full, a broken pre-roll).

No sound card needed. Usage: python tools/test_w1_core_writer.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

import logging
import tempfile

import soundfile as sf

from ascolta.core.formats import COMMON_SAMPLE_RATES, AudioFormat, SampleRateOption
from ascolta.core.ringbuffer import BlockQueue
from ascolta.core.writer import WriteResult, WriterThread, _friendly_open_error

RATE = 48000
logging.disable(logging.CRITICAL)  # the failures below are provoked on purpose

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


def ramp_block(start: int, frames: int, channels: int = 2) -> np.ndarray:
    """Multiples of 1/32768: exact at 16, 24 and 32 bits."""
    left = (np.arange(start, start + frames, dtype=np.float32) % 30000) / np.float32(32768)
    return np.stack([left if c % 2 == 0 else -left for c in range(channels)], axis=1)


class Take:
    """One WriterThread with its queue and what it reported."""

    def __init__(self, path: Path, audio_format=AudioFormat.WAV, depth: int = 24,
                 channels: int = 2, rate: int = RATE, preroll=None, max_blocks: int = 4096):
        self.queue = BlockQueue(max_blocks=max_blocks)
        self.errors: list[str] = []
        self.results: list[WriteResult] = []
        self.writer = WriterThread(path, rate, channels, audio_format, depth, self.queue,
                                   on_finished=self.results.append, on_error=self.errors.append,
                                   preroll=preroll)

    def run(self, blocks, tweak=None) -> WriteResult:
        if tweak is not None:
            tweak(self.writer)
        self.writer.start()
        self.writer.wait_until_open()
        for block in blocks:
            self.queue.put(block)
        self.writer.request_stop()
        self.writer.join(20.0)
        return self.results[0]


def test_formats() -> None:
    print("formats")
    check("extension, container and label for each format",
          [(f.extension, f.container, f.label) for f in AudioFormat]
          == [(".wav", "WAV", "WAV"), (".flac", "FLAC", "FLAC"), (".ogg", "OGG", "OGG (Vorbis)")])
    check("WAV and FLAC are lossless, OGG is not",
          AudioFormat.WAV.is_lossless and AudioFormat.FLAC.is_lossless
          and not AudioFormat.OGG.is_lossless)
    check("bit depths on offer: WAV 16/24/32, FLAC 16/24, OGG none",
          AudioFormat.WAV.supported_bit_depths() == (16, 24, 32)
          and AudioFormat.FLAC.supported_bit_depths() == (16, 24)
          and AudioFormat.OGG.supported_bit_depths() == ())
    check("WAV subtypes: 16 -> PCM_16, 24 -> PCM_24, 32 -> FLOAT, anything else -> PCM_24",
          [AudioFormat.WAV.subtype(d) for d in (16, 24, 32, 8)]
          == ["PCM_16", "PCM_24", "FLOAT", "PCM_24"])
    check("FLAC has no 32-bit: 32 falls back to PCM_24; OGG is always VORBIS",
          [AudioFormat.FLAC.subtype(d) for d in (16, 24, 32)] == ["PCM_16", "PCM_24", "PCM_24"]
          and AudioFormat.OGG.subtype(16) == "VORBIS")
    check("every subtype handed to libsndfile is one it accepts for that container",
          all(sf.check_format(f.container, f.subtype(d)) for f in AudioFormat for d in (16, 24, 32)))
    check("bytes_per_frame: WAV exact, FLAC about 60%, OGG a rough constant",
          AudioFormat.WAV.bytes_per_frame(2, 24) == 6.0
          and abs(AudioFormat.FLAC.bytes_per_frame(2, 16) - 2.4) < 1e-9
          and AudioFormat.OGG.bytes_per_frame(2) == 1.0)
    check("from_string forgives case, spaces and a leading dot, and falls back to WAV",
          AudioFormat.from_string(" .FLAC ") is AudioFormat.FLAC
          and AudioFormat.from_string("ogg") is AudioFormat.OGG
          and AudioFormat.from_string("mp3") is AudioFormat.WAV
          and AudioFormat.from_string("") is AudioFormat.WAV)
    check("sample-rate labels read 44.1 kHz, 48 kHz, 192 kHz",
          [SampleRateOption(r).label for r in (44100, 48000, 192000)]
          == ["44.1 kHz", "48 kHz", "192 kHz"])
    check("the common rates are ascending and include 44.1 through 192 kHz",
          list(COMMON_SAMPLE_RATES) == sorted(COMMON_SAMPLE_RATES)
          and {44100, 48000, 88200, 96000, 192000} <= set(COMMON_SAMPLE_RATES))


def test_write(tmp: Path) -> None:
    print("writing")
    blocks = [ramp_block(i * 1024, 1024) for i in range(12)]
    whole = np.concatenate(blocks)

    wrong = []
    for depth, subtype in ((16, "PCM_16"), (24, "PCM_24"), (32, "FLOAT")):
        path = tmp / f"depth{depth}.wav"
        result = Take(path, AudioFormat.WAV, depth).run(blocks)
        info = sf.info(str(path))
        data, _ = sf.read(str(path), dtype="float32")
        if not (result.ok and result.frames == whole.shape[0] and info.subtype == subtype
                and info.samplerate == RATE and info.channels == 2 and np.array_equal(data, whole)):
            wrong.append(depth)
    check("WAV at 16, 24 and 32 bits: right subtype, every sample back exactly", not wrong, str(wrong))

    path = tmp / "lossless.flac"
    result = Take(path, AudioFormat.FLAC, 24).run(blocks)
    data, _ = sf.read(str(path), dtype="float32")
    check("FLAC comes back sample-exact and smaller than the WAV",
          result.ok and sf.info(str(path)).format == "FLAC" and np.array_equal(data, whole)
          and path.stat().st_size < (tmp / "depth24.wav").stat().st_size)

    path = tmp / "lossy.ogg"
    rng = np.random.default_rng(4)
    noise = [(rng.standard_normal((1024, 2)) * 0.1).astype(np.float32) for _ in range(40)]
    result = Take(path, AudioFormat.OGG, 24).run(noise)
    info = sf.info(str(path))
    check("OGG is a valid Vorbis file of the right length",
          result.ok and info.format == "OGG" and info.subtype == "VORBIS"
          and info.frames == 40 * 1024)

    path = tmp / "mono.wav"
    result = Take(path, channels=1).run([ramp_block(0, 2000, 1)])
    data, _ = sf.read(str(path), dtype="float32", always_2d=True)
    check("a one-channel take is a mono file", data.shape == (2000, 1) and result.frames == 2000)

    wrong = []
    for rate in (44100, 48000, 88200, 96000, 192000):
        path = tmp / f"rate{rate}.wav"
        take = Take(path, rate=rate)
        take.run([ramp_block(0, rate // 10)])
        if sf.info(str(path)).samplerate != rate or abs(take.writer.duration - 0.1) > 1e-9:
            wrong.append(rate)
    check("the file's sample rate and the writer's duration follow the stream", not wrong, str(wrong))

    path = tmp / "new" / "folders" / "deep.wav"
    result = Take(path).run(blocks[:1])
    check("missing folders above the file are created", result.ok and path.exists())

    result = Take(tmp / "result.wav").run(blocks)
    check("the result names the file, its frames, its size on disk and its single part",
          result.path == tmp / "result.wav" and result.frames == whole.shape[0]
          and result.bytes_written == (tmp / "result.wav").stat().st_size
          and result.parts == [(tmp / "result.wav", whole.shape[0])] and result.dropped_frames == 0)

    empty = Take(tmp / "empty.wav").run([])
    check("a take with no audio is a valid empty file with no parts listed",
          empty.ok and empty.frames == 0 and empty.parts == []
          and sf.info(str(tmp / "empty.wav")).frames == 0)

    take = Take(tmp / "dropped.wav", max_blocks=2)
    take.writer.start()
    take.writer.wait_until_open()
    take.writer._stop_event.set()  # the writer is leaving; nothing drains the queue
    take.writer.join(5.0)
    for block in blocks[:5]:
        take.queue.put(block)
    check("blocks the queue had to refuse are counted in frames",
          take.queue.dropped_frames == 3 * 1024)

    late = Take(tmp / "drain.wav")
    late.writer.start()
    late.writer.wait_until_open()
    for block in blocks:
        late.queue.put(block)
    late.writer.request_stop()  # at once, before the writer has had a chance to run
    late.writer.join(10.0)
    check("everything queued before the stop is written before the file closes",
          late.results[0].frames == whole.shape[0])

    # Long WAV takes continue in "name (part N).wav".
    parts = Take(tmp / "long.wav", depth=16)
    result = parts.run(blocks, tweak=lambda w: setattr(w, "_part_limit", 5000))
    names = [p.name for p, _ in result.parts]
    joined = np.concatenate([sf.read(str(p), dtype="float32")[0] for p, _ in result.parts])
    check("past the size limit a take continues in numbered parts",
          names == ["long.wav", "long (part 2).wav", "long (part 3).wav"]
          and [n for _, n in result.parts] == [5000, 5000, 2288], str(result.parts))
    check("the parts join back into the take with no gap and no repeat",
          np.array_equal(joined, whole) and result.frames == whole.shape[0])

    # A part that cannot be opened must not leave an empty file behind.
    broken = Take(tmp / "broken.wav", depth=16)

    def tweak(writer: WriterThread) -> None:
        writer._part_limit = 5000
        real_open = writer._open

        def open_or_fail(path: Path):
            if "(part 2)" in path.name:
                path.write_bytes(b"")  # created, then the open fails
                raise OSError("disk went away")
            return real_open(path)

        writer._open = open_or_fail

    result = broken.run(blocks, tweak=tweak)
    check("a part that fails to open is reported and its empty file is removed",
          not (tmp / "broken (part 2).wav").exists() and (tmp / "broken.wav").exists()
          and len(broken.errors) >= 1 and not result.ok,
          f"errors {broken.errors}, files {sorted(p.name for p in tmp.glob('broken*'))}")


def test_preroll(tmp: Path) -> None:
    print("pre-roll")
    past = ramp_block(0, 3 * RATE + 77)
    live = [ramp_block(3 * RATE + 77 + i * 1024, 1024) for i in range(8)]
    take = Take(tmp / "preroll.wav", depth=16, preroll=lambda: past)
    result = take.run(live)
    data, _ = sf.read(str(tmp / "preroll.wav"), dtype="float32")
    check("the pre-roll is written first, then the queue, as one continuous file",
          np.array_equal(data, np.concatenate([past] + live)) and result.ok)
    check("preroll_frames is the length of the pre-roll", take.writer.preroll_frames == past.shape[0])

    def broken():
        raise RuntimeError("history unavailable")

    take = Take(tmp / "broken.wav", depth=16, preroll=broken)
    result = take.run(live)
    check("a pre-roll that raises is skipped: the take records from now, without an error",
          result.ok and result.frames == 8 * 1024 and take.errors == []
          and take.writer.preroll_frames == 0)
    result = Take(tmp / "nothing.wav", depth=16, preroll=lambda: None).run(live)
    check("a pre-roll of None is skipped the same way", result.ok and result.frames == 8 * 1024)
    result = Take(tmp / "zero.wav", depth=16,
                  preroll=lambda: np.zeros((0, 2), dtype=np.float32)).run(live)
    check("so is an empty one", result.ok and result.frames == 8 * 1024)


def test_failures(tmp: Path) -> None:
    print("failures")
    blocker = tmp / "blocker"
    blocker.write_text("x")
    take = Take(blocker / "take.wav")
    take.writer.start()
    try:
        take.writer.wait_until_open()
        raised = ""
    except OSError as exc:
        raised = str(exc)
    take.writer.join(5.0)
    check("a file that cannot be created raises OSError from wait_until_open",
          raised != "" and "take.wav" in raised)
    check("... and the callbacks hear about it: one error, one failed result",
          take.errors == [raised] and len(take.results) == 1 and not take.results[0].ok
          and take.results[0].frames == 0 and take.results[0].parts == [])

    never = WriterThread(tmp / "never.wav", RATE, 2, AudioFormat.WAV, 24, BlockQueue(),
                         on_finished=lambda r: None, on_error=lambda m: None)
    try:
        never.wait_until_open(timeout=0.05)
        timed_out = False
    except OSError as exc:
        timed_out = "Timed out" in str(exc)
    check("wait_until_open on a writer that never started times out with OSError", timed_out)

    take = Take(tmp / "shape.wav")
    result = take.run([ramp_block(0, 1024), ramp_block(0, 1024, 3), ramp_block(1024, 1024)])
    check("a block with the wrong channel count ends the take with 'Write failed'",
          not result.ok and result.error.startswith("Write failed") and len(take.errors) == 1)
    check("... and what was written before it is kept as a valid file",
          result.frames == 1024 and sf.info(str(tmp / "shape.wav")).frames == 1024)

    take = Take(tmp / "full.wav", depth=16)
    result = take.run([ramp_block(i * 4800, 4800) for i in range(40)],
                      tweak=lambda w: setattr(w, "_has_free_space", lambda: False))
    check("under 64 MB free, the take stops at the next one-second check and says why",
          not result.ok and "64 MB" in result.error and result.frames == RATE
          and take.errors == [result.error], f"{result.frames} frames, {result.error}")
    check("... and the file written so far is closed and valid",
          sf.info(str(tmp / "full.wav")).frames == RATE)

    check("the free-space check itself answers True for a real folder",
          Take(tmp / "space.wav").writer._has_free_space() is True)

    path = tmp / "song.wav"
    messages = [
        _friendly_open_error(PermissionError("Permission denied"), path),
        _friendly_open_error(OSError("System error : Access is denied."), path),
        _friendly_open_error(FileNotFoundError("No such file or directory"), path),
        _friendly_open_error(ValueError("Format not recognised."), path),
        _friendly_open_error(RuntimeError("something odd"), path),
    ]
    check("open errors are put in plain words: permission, missing folder, bad format, other",
          messages[0] == messages[1] == f"No permission to write to {tmp}. Choose another folder."
          and messages[2] == f"The folder {tmp} no longer exists."
          and messages[3].startswith("That format/bit-depth combination is not supported")
          and messages[4] == "Could not create song.wav: something odd", str(messages))

    check("a WriteResult with an error is not ok, and lists no part for zero frames",
          not WriteResult(path, 0, 0, 0, error="x").ok and WriteResult(path, 0, 0, 0).parts == []
          and WriteResult(path, 10, 40, 0).parts == [(path, 10)])


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ascolta-w1-") as folder:
        tmp = Path(folder)
        test_formats()
        test_write(tmp)
        test_preroll(tmp)
        test_failures(tmp)
    return finish()


if __name__ == "__main__":
    sys.exit(main())
