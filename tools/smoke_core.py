"""Core smoke test: enumerate, monitor, record 3 s, verify the file.

Usage:  python tools/smoke_core.py [--device UID] [--seconds 3]
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import soundfile as sf

from ascolta import logging_setup
from ascolta.core.devices import DeviceRegistry
from ascolta.core.engine import CaptureEngine, RecordingSpec
from ascolta.core.formats import AudioFormat
from ascolta.utils import naming


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", default=None, help="device uid, default = first loopback")
    parser.add_argument("--seconds", type=float, default=3.0)
    parser.add_argument("--rate", type=int, default=48000)
    parser.add_argument(
        "--tone",
        action="store_true",
        help="play a test chord out the default speaker so loopback has real signal",
    )
    args = parser.parse_args()

    logging_setup.setup(console=True)

    registry = DeviceRegistry()
    devices = registry.refresh()
    print(f"\n{len(devices)} capture sources:")
    for device in devices:
        flag = "LOOP" if device.is_loopback else "    "
        star = "*" if device.is_default else " "
        print(f"  {flag}{star} {device.uid:<28} {device.display_name}")

    if not devices:
        print("No devices found.")
        return 1

    if args.device:
        target = registry.get(args.device)
    else:
        loopbacks = [d for d in devices if d.is_loopback]
        target = loopbacks[0] if loopbacks else registry.recommended()
    if target is None:
        print("Device not found")
        return 1

    print(f"\nRates for {target.name}: {registry.supported_sample_rates(target)}")

    stop_tone = threading.Event()
    if args.tone:
        threading.Thread(
            target=_play_chord, args=(stop_tone, args.seconds + 3), daemon=True
        ).start()
        time.sleep(0.4)

    engine = CaptureEngine(registry)
    print(f"\nMonitoring {target.display_name} ...")
    if not engine.start_monitoring(target, args.rate, 2):
        for event in engine.poll_events():
            print(f"  ! {event.type.value}: {event.message}")
        return 1

    time.sleep(0.6)
    levels = engine.levels
    print(f"  levels peak={levels.peak} rms={levels.rms}")
    print(f"  analysis ring holds {engine.analysis_ring.total_written} samples")

    out_dir = Path(__file__).resolve().parent.parent / "_smoke"
    out_dir.mkdir(exist_ok=True)
    stem = naming.render_template("{date}_{time}_{name}", name="smoke test")
    path = naming.unique_path(out_dir, stem, ".wav")

    print(f"\nRecording {args.seconds}s -> {path.name}")
    if not engine.start_recording(RecordingSpec(path, AudioFormat.WAV, 24)):
        for event in engine.poll_events():
            print(f"  ! {event.type.value}: {event.message}")
        engine.close()
        return 1

    deadline = time.monotonic() + args.seconds
    while time.monotonic() < deadline:
        time.sleep(0.25)
        print(
            f"  t={engine.recorded_duration:5.2f}s  peak={engine.levels.peak_max:.3f}  "
            f"xruns={engine.xrun_count}  dropped={engine.dropped_frames}",
            end="\r",
        )

    # Exercise pause/resume too.
    engine.pause_recording()
    time.sleep(0.4)
    engine.resume_recording()
    time.sleep(0.4)
    engine.stop_recording()
    print("\n")

    for event in engine.poll_events():
        print(f"  event {event.type.value}: {event.message}")

    engine.close()
    stop_tone.set()

    if not path.exists():
        print("FAIL: no file written")
        return 1

    data, rate = sf.read(str(path), dtype="float32")
    info = sf.info(str(path))
    print(f"\nFile: {path}")
    print(f"  {info.samplerate} Hz, {info.channels} ch, {info.subtype}")
    print(f"  duration {info.duration:.2f}s, {path.stat().st_size / 1024:.0f} KB")
    print(f"  peak {np.abs(data).max():.4f}, rms {np.sqrt(np.mean(data ** 2)):.5f}")

    expected = args.seconds
    if abs(info.duration - expected) > expected * 0.4 + 0.5:
        print(f"  WARNING: duration {info.duration:.2f}s differs from {expected}s")
    print("\nOK")
    return 0


def _play_chord(stop: threading.Event, seconds: float) -> None:
    """Play an A minor 7 chord out the default speaker (for loopback testing)."""
    import ctypes

    import soundcard as sc

    ctypes.windll.ole32.CoInitializeEx(None, 0)
    rate = 48000
    freqs = (220.0, 261.63, 329.63, 392.0)  # A3 C4 E4 G4  -> Am7
    t = np.arange(int(rate * 0.5)) / rate
    chunk = np.zeros_like(t)
    for freq in freqs:
        chunk += np.sin(2 * np.pi * freq * t) / len(freqs)
    chunk = (chunk * 0.25).astype(np.float32)
    stereo = np.column_stack([chunk, chunk])

    speaker = sc.default_speaker()
    with speaker.player(samplerate=rate, channels=2, blocksize=1024) as player:
        deadline = time.monotonic() + seconds
        while not stop.is_set() and time.monotonic() < deadline:
            player.play(stereo)


if __name__ == "__main__":
    sys.exit(main())
