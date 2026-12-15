"""The command-line recorder and the self-test, without hardware.

`ascolta-cli` is run in-process against a fake capture source that produces a ramp,
so the file it saves can be checked sample for sample. The self-test is run against a
stand-in window with no input open, which is the report a user with a broken setup
would send. Everything is written under a temporary folder.

No sound card needed. Usage: python tools/test_w1_core_cli.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

import contextlib
import io
import logging
import signal
import tempfile
import threading
import time

import soundfile as sf

from ascolta import __version__, cli, paths, selftest
from ascolta.core.backends import (
    BackendKind,
    CaptureBackend,
    CaptureStream,
    DeviceInfo,
    StreamConfig,
)
from ascolta.core.devices import DeviceRegistry
from ascolta.core.engine import CaptureEngine, EngineState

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


class PumpStream(CaptureStream):
    """Delivers a ramp, 1024 frames every couple of milliseconds, from its own thread."""

    def __init__(self, config: StreamConfig) -> None:
        self.config = config
        self.channels = max(1, min(config.channels, config.device.channels))
        self._running = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._running.set()
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        position = 0
        while self._running.is_set():
            left = (np.arange(position, position + 1024, dtype=np.float32) % 30000) / np.float32(32768)
            block = np.stack([left if c % 2 == 0 else -left for c in range(self.channels)], axis=1)
            self.config.on_block(block)
            position += 1024
            time.sleep(0.002)

    def stop(self) -> None:
        self._running.clear()
        if self._thread is not None:
            self._thread.join(2.0)

    def close(self) -> None:
        self.stop()

    @property
    def actual_sample_rate(self) -> int:
        return self.config.sample_rate

    @property
    def actual_channels(self) -> int:
        return self.channels


class PumpBackend(CaptureBackend):
    kind = BackendKind.PORTAUDIO

    def __init__(self, devices: list[DeviceInfo]) -> None:
        self._devices = devices

    def available(self) -> bool:
        return True

    def enumerate(self) -> list[DeviceInfo]:
        return list(self._devices)

    def open(self, config: StreamConfig) -> CaptureStream:
        return PumpStream(config)


MIC = DeviceInfo(BackendKind.PORTAUDIO, "4", "Bench Microphone", "Windows WASAPI", 2, 48000.0,
                 is_default=True)
OUT = DeviceInfo(BackendKind.PORTAUDIO, "9", "Bench Speakers", "WASAPI Loopback", 2, 44100.0,
                 is_loopback=True)


def fake_registry(devices=(MIC, OUT)) -> DeviceRegistry:
    return DeviceRegistry([PumpBackend(list(devices))])


def run_cli(function, *args) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = function(*args)
    return code, out.getvalue()


def test_parser() -> None:
    print("argument parser")
    parser = cli.build_parser()
    args = parser.parse_args([])
    check("the defaults are 48 kHz, stereo, 24-bit, recording.wav, no device",
          (args.rate, args.channels, args.depth, args.output, args.device, args.format,
           args.duration, args.overwrite, args.list, args.all)
          == (48000, 2, 24, "recording.wav", None, None, None, False, False, False))
    args = parser.parse_args(["-d", "portaudio:4", "-o", "x.flac", "-r", "96000", "-c", "1",
                              "-f", "flac", "--depth", "16", "-t", "2.5", "--overwrite"])
    check("every option is read",
          (args.device, args.output, args.rate, args.channels, args.format, args.depth,
           args.duration, args.overwrite) == ("portaudio:4", "x.flac", 96000, 1, "flac", 16, 2.5, True))
    refused = 0
    for bad in (["-r", "12345"], ["-c", "3"], ["--depth", "8"], ["-f", "mp3"]):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                parser.parse_args(bad)
        except SystemExit:
            refused += 1
    check("an unsupported rate, channel count, depth or format is refused by the parser",
          refused == 4)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            parser.parse_args(["--version"])
        shown = ""
    except SystemExit:
        shown = out.getvalue()
    check("--version prints the package version", shown.strip() == f"Ascolta CLI {__version__}")


def test_listing() -> None:
    print("--list")
    code, text = run_cli(cli.list_devices, fake_registry(), False)
    check("the listing returns 0 and names every source with its id",
          code == 0 and "2 capture sources" in text and "portaudio:4" in text
          and "Bench Microphone  (default)" in text and "Bench Speakers  (system audio)" in text)
    check("each source shows its API, channels and native rate",
          "Windows WASAPI, 2 ch, 48 kHz native" in text and "44.1 kHz native" in text)
    code, text = run_cli(cli.list_devices, fake_registry(()), False)
    check("with no sources the listing says so and returns 1",
          code == 1 and "No capture sources found." in text)

    registry_made = []
    original = (cli.DeviceRegistry, cli.logging_setup.setup, cli.SettingsManager)
    cli.DeviceRegistry = lambda: registry_made.append(1) or fake_registry()
    cli.logging_setup.setup = lambda console=False: None
    cli.SettingsManager = lambda: None
    try:
        code, text = run_cli(cli.main, ["--list"])
        check("main(['--list']) prints the version and the listing and returns 0",
              code == 0 and text.startswith(f"Ascolta CLI {__version__}") and "portaudio:9" in text)
        code, text = run_cli(cli.main, [])
        check("main() with no device lists the sources, asks for -d and returns 1",
              code == 1 and "Specify a source with -d." in text and "portaudio:4" in text)
        code, text = run_cli(cli.main, ["-d", "no such thing", "-o", "x.wav"])
        check("an unknown device is refused with a pointer to --list",
              code == 1 and "No such capture source: no such thing" in text and "--list" in text)
    finally:
        cli.DeviceRegistry, cli.logging_setup.setup, cli.SettingsManager = original


def record(tmp: Path, *options: str) -> tuple[int, str]:
    args = cli.build_parser().parse_args(list(options))
    original = cli.DeviceRegistry
    handler = signal.getsignal(signal.SIGINT)
    cli.DeviceRegistry = fake_registry
    try:
        return run_cli(cli.record, args)
    finally:
        cli.DeviceRegistry = original
        signal.signal(signal.SIGINT, handler)


def test_record(tmp: Path) -> None:
    print("recording")
    path = tmp / "take.wav"
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(path), "-t", "0.5")
    info = sf.info(str(path))
    check("a timed take returns 0 and saves a 48 kHz stereo 24-bit WAV",
          code == 0 and info.samplerate == 48000 and info.channels == 2
          and info.subtype == "PCM_24" and info.format == "WAV")
    check("it runs for at least the time asked, and stops soon after",
          0.5 <= info.duration < 2.0, f"{info.duration:.2f} s")
    data, _ = sf.read(str(path), dtype="float32")
    steps = np.diff(data[:, 0]) * 32768
    check("the file is one unbroken run of the source's audio",
          np.all(np.isclose(steps, 1.0, atol=1e-3) | np.isclose(steps, -29999.0, atol=1e-3))
          and np.array_equal(data[:, 1], -data[:, 0]))
    check("the summary names the source, the format, the file and its length",
          "Bench Microphone  [Windows WASAPI]" in text and "WAV 24-bit, 48 kHz, stereo" in text
          and f"Saved  : {path}" in text and "Length :" in text and "Size   :" in text)

    code, text = record(tmp, "-d", "portaudio:4", "-o", str(path), "-t", "0.2")
    check("an existing file is not overwritten: the take goes to take_2.wav",
          code == 0 and (tmp / "take_2.wav").exists() and sf.info(str(path)).frames == info.frames
          and f"Saved  : {tmp / 'take_2.wav'}" in text)
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(path), "-t", "0.2", "-r", "44100",
                        "--overwrite")
    check("--overwrite replaces it",
          code == 0 and sf.info(str(path)).samplerate == 44100 and not (tmp / "take_3.wav").exists())

    code, text = record(tmp, "-d", "bench speak", "-o", str(tmp / "by_name.flac"), "-t", "0.2",
                        "-r", "44100", "-c", "1", "--depth", "16")
    info = sf.info(str(tmp / "by_name.flac"))
    check("a source can be chosen by part of its name; the format follows the extension",
          code == 0 and info.format == "FLAC" and info.subtype == "PCM_16"
          and info.samplerate == 44100 and info.channels == 1 and "mono" in text)
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(tmp / "bare"), "-f", "ogg", "-t", "0.2")
    check("an output name with no extension gets the format's own",
          code == 0 and sf.info(str(tmp / "bare.ogg")).format == "OGG")
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(tmp / "sub" / "dir" / "deep.wav"),
                        "-t", "0.2")
    check("missing folders in the output path are created",
          code == 0 and (tmp / "sub" / "dir" / "deep.wav").exists())

    mismatch = tmp / "named.wav"
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(mismatch), "-f", "flac", "-t", "0.2")
    written = sorted(p.name for p in tmp.glob("named.*"))
    check("[F-CLI-1] -f flac with a .wav name does not save FLAC data under a .wav name",
          all(sf.info(str(tmp / name)).format.lower() == Path(name).suffix[1:] for name in written)
          and written == ["named.flac"], f"{written}")
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(tmp / "odd.mp3"), "-t", "0.2")
    written = sorted(p.name for p in tmp.glob("odd.*"))
    check("[FX-2] an extension that is not a format (.mp3) is not left on WAV data",
          written == ["odd.mp3.wav"] and sf.info(str(tmp / written[0])).format == "WAV", f"{written}")
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(tmp / "deep.flac"), "--depth", "32",
                        "-t", "0.2")
    check("[F-CLI-1] FLAC at --depth 32 says 24-bit, which is what it writes",
          "FLAC 24-bit" in text and "32-bit" not in text, text.splitlines()[1] if text else "")
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(tmp / "f32.wav"), "--depth", "32",
                        "-t", "0.2")
    check("a 32-bit WAV is printed as what it is, 32-bit float, from the subtype written",
          "WAV 32-bit float" in text and sf.info(str(tmp / "f32.wav")).subtype == "FLOAT",
          text.splitlines()[1] if text else "")
    code, text = record(tmp, "-d", "portaudio:4", "-o", str(tmp / "v.ogg"), "-t", "0.2")
    check("[F-CLI-1] OGG prints no bit depth", "-bit" not in text, text)

    out = io.StringIO()
    engine = CaptureEngine(fake_registry())
    with contextlib.redirect_stdout(out):
        cli._print_progress(engine)
    check("the progress line shows elapsed time and a 24-step meter",
          out.getvalue() == "\r  00:00:00  [" + "-" * 24 + "]  ")
    check("the engine the CLI builds on is idle when nothing was started",
          engine.state is EngineState.IDLE)


class FakeApplication:
    def __init__(self) -> None:
        self.pumped = 0

    def processEvents(self) -> None:
        self.pumped += 1


class FakeWindow:
    """A window with sources listed but no input open and no analysis running."""

    class _Analysis:
        @staticmethod
        def is_alive() -> bool:
            return False

        @staticmethod
        def latest():
            from ascolta.dsp.analyzer import AnalysisSnapshot
            return AnalysisSnapshot()

    def __init__(self) -> None:
        self.registry = fake_registry()
        self.registry.refresh(rescan=False)
        self.engine = CaptureEngine(self.registry)
        self.analysis = self._Analysis()
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_selftest(tmp: Path) -> None:
    print("self-test")
    paths._data_dir = tmp  # the report goes beside the data folder: keep it in the sandbox
    report = selftest._write_report(
        [("first thing", True, "fine"), ("second thing", False, "")], 1, 2)
    lines = report.read_text(encoding="utf-8").splitlines()
    check("the report is selftest.txt in the data folder, headed by the version",
          report == tmp / "selftest.txt" and lines[0] == f"Ascolta {__version__} self-test")
    check("each check is one PASS or FAIL line, with its detail, and a total at the end",
          "[PASS] first thing  -- fine" in lines and "[FAIL] second thing" in lines
          and lines[-1] == "1/2 checks passed")
    check("a readout that cannot be drawn counts as not drawing, without raising",
          selftest._readout_draws(object()) is False)

    application, window = FakeApplication(), FakeWindow()
    started = time.monotonic()
    code = selftest.run_selftest(application, window, quiet=True)
    took = time.monotonic() - started
    lines = (tmp / "selftest.txt").read_text(encoding="utf-8").splitlines()
    check("with no input open the self-test fails (exit 1) rather than hanging or raising",
          code == 1 and window.closed and application.pumped > 50 and took < 10.0, f"{took:.1f} s")
    check("the report says which stages passed and which failed",
          "[PASS] capture sources found  -- 2 sources" in lines
          and "[PASS] system-audio loopback available  -- 1 endpoints" in lines
          and "[FAIL] input stream open  -- idle" in lines
          and "[FAIL] analysis thread running" in lines
          and any(line.startswith("[FAIL] analysis produced frames") for line in lines)
          and lines[-1] == "2/6 checks passed", lines[-1])
    check("the recording stages are skipped, not failed, when there is no input",
          not any("recording started" in line or "file written" in line for line in lines))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ascolta-w1-") as folder:
        # The program prints resolved paths; a runner's temp dir can be an alias (8.3 name, junction).
        tmp = Path(folder).resolve()
        for section, args in ((test_parser, ()), (test_listing, ()),
                              (test_record, (tmp,)), (test_selftest, (tmp,))):
            try:
                section(*args)
            except Exception as exc:  # one broken section must not hide the others
                check(f"{section.__name__} ran to the end", False, f"{type(exc).__name__}: {exc}")
    return finish()


if __name__ == "__main__":
    sys.exit(main())
