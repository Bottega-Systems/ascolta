"""Command-line recorder. A thin front end over the same engine the GUI uses."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

from . import __version__, logging_setup
from .core.devices import DeviceRegistry
from .core.engine import CaptureEngine, EventType, RecordingSpec
from .core.formats import COMMON_SAMPLE_RATES, AudioFormat
from .utils import naming
from .utils.settings import SettingsManager


def list_devices(registry: DeviceRegistry, show_all: bool) -> int:
    registry.show_all_apis = show_all
    devices = registry.refresh()
    if not devices:
        print("No capture sources found.")
        return 1

    print(f"\n{len(devices)} capture sources\n")
    width = max(len(device.uid) for device in devices)
    for device in devices:
        tags = []
        if device.is_loopback:
            tags.append("system audio")
        if device.is_default:
            tags.append("default")
        suffix = f"  ({', '.join(tags)})" if tags else ""
        print(f"  {device.uid:<{width}}  {device.name}{suffix}")
        print(f"  {'':<{width}}  {device.host_api}, {device.channels} ch, "
              f"{device.default_sample_rate / 1000:g} kHz native")
    print("\nRecord with:  ascolta-cli -d <id> -o take.wav\n")
    return 0


def record(args: argparse.Namespace) -> int:
    registry = DeviceRegistry()
    registry.show_all_apis = True
    registry.refresh()

    device = registry.get(args.device) or registry.find_by_name(args.device)
    if device is None:
        print(f"No such capture source: {args.device}")
        print("Run with --list to see the available ids.")
        return 1

    audio_format = AudioFormat.from_string(args.format or Path(args.output).suffix or "wav")
    output = Path(args.output)
    if not output.suffix:
        output = output.with_suffix(audio_format.extension)
    elif output.suffix.lower() != audio_format.extension:
        # The name must say what the file holds: a known extension is swapped for the
        # format's own, an unknown one (take.mp3) is kept and the right one appended.
        known = {f.extension for f in AudioFormat}
        if output.suffix.lower() in known:
            output = output.with_suffix(audio_format.extension)
        else:
            output = output.with_name(output.name + audio_format.extension)
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not args.overwrite:
        output = naming.unique_path(output.parent, output.stem, output.suffix)

    engine = CaptureEngine(registry)
    if not engine.start_monitoring(device, args.rate, args.channels):
        for event in engine.poll_events():
            print(f"error: {event.message}")
        return 1

    session = engine.session
    print(f"\nSource : {device.display_name}")
    depth = {"PCM_16": " 16-bit", "PCM_24": " 24-bit", "FLOAT": " 32-bit float"}.get(
        audio_format.subtype(args.depth), "")
    print(f"Format : {audio_format.label}{depth}, "
          f"{session.sample_rate / 1000:g} kHz, "
          f"{'stereo' if session.channels > 1 else 'mono'}")
    print(f"Output : {output}")

    spec = RecordingSpec(path=output, audio_format=audio_format, bit_depth=args.depth)
    if not engine.start_recording(spec):
        for event in engine.poll_events():
            print(f"error: {event.message}")
        engine.close()
        return 1

    stopping = {"now": False}

    def handle_signal(_signum, _frame) -> None:
        stopping["now"] = True

    signal.signal(signal.SIGINT, handle_signal)
    if args.duration:
        print(f"Recording for {args.duration:g}s. Ctrl+C stops early.\n")
    else:
        print("Recording. Ctrl+C to stop.\n")

    started = time.monotonic()
    try:
        while not stopping["now"]:
            if args.duration and engine.recorded_duration >= args.duration:
                break
            time.sleep(0.1)
            _print_progress(engine)
            for event in engine.poll_events():
                if event.type in (EventType.ERROR, EventType.DEVICE_LOST):
                    print(f"\nerror: {event.message}")
                    stopping["now"] = True
                elif event.type is EventType.WARNING:
                    print(f"\nwarning: {event.message}")
    finally:
        engine.stop_recording(wait=True)
        result = None
        for event in engine.poll_events():
            if event.type is EventType.RECORDING_FINISHED:
                result = event.payload
        engine.close()

    print("\n")
    if result is None or result.frames == 0:
        print("Nothing was recorded.")
        return 1

    duration = result.frames / max(1, session.sample_rate)
    print(f"Saved  : {result.path}")
    print(f"Length : {duration:.2f}s")
    print(f"Size   : {result.bytes_written / 1024 / 1024:.2f} MB")
    if engine.xrun_count:
        print(f"Note   : {engine.xrun_count} buffer glitches")
    if result.dropped_frames:
        print(f"Note   : {result.dropped_frames} frames dropped (disk too slow)")
    del started
    return 0


def _print_progress(engine: CaptureEngine) -> None:
    seconds = engine.recorded_duration
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    peak = engine.levels.peak_max
    filled = int(min(1.0, peak) * 24)
    meter = "#" * filled + "-" * (24 - filled)
    sys.stdout.write(f"\r  {hours:02d}:{minutes:02d}:{secs:02d}  [{meter}]  ")
    sys.stdout.flush()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ascolta-cli",
        description="Record audio from any source Windows exposes, including system audio.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  ascolta-cli --list
  ascolta-cli -d loopback:{0.0.0...}  -o desktop.flac -f flac
  ascolta-cli -d portaudio:24 -o take.wav -r 48000 -t 30
""",
    )
    parser.add_argument("--list", "-l", action="store_true", help="list capture sources")
    parser.add_argument("--all", action="store_true", help="list every host API separately")
    parser.add_argument("--device", "-d", help="source id (see --list) or part of its name")
    parser.add_argument("--output", "-o", default="recording.wav", help="output file")
    parser.add_argument("--rate", "-r", type=int, default=48000,
                        choices=COMMON_SAMPLE_RATES, help="sample rate (default 48000)")
    parser.add_argument("--channels", "-c", type=int, default=2, choices=(1, 2),
                        help="channel count (default 2)")
    parser.add_argument("--format", "-f", choices=("wav", "flac", "ogg"),
                        help="output format (default: from the file extension)")
    parser.add_argument("--depth", type=int, default=24, choices=(16, 24, 32),
                        help="bit depth for WAV/FLAC (default 24)")
    parser.add_argument("--duration", "-t", type=float,
                        help="stop after this many seconds")
    parser.add_argument("--overwrite", action="store_true",
                        help="overwrite instead of picking a free filename")
    parser.add_argument("--version", "-v", action="version",
                        version=f"Ascolta CLI {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging_setup.setup(console=False)
    SettingsManager()  # ensures the data folder exists

    print(f"Ascolta CLI {__version__}")
    if args.list or not args.device:
        code = list_devices(DeviceRegistry(), args.all)
        if not args.device and not args.list:
            print("Specify a source with -d.")
            return 1
        return code
    return record(args)


if __name__ == "__main__":
    sys.exit(main())
