"""Catch on real hardware: open the default output's loopback, wait, then record
with a Catch and check the file is (wait-limited catch + live) seconds long.

Needs a sound card; nothing has to be playing (silence is still audio).
Usage: python tools/smoke_catch.py [--catch 5] [--live 3]
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import soundfile as sf

from ascolta.core.devices import DeviceRegistry
from ascolta.core.engine import CaptureEngine, RecordingSpec
from ascolta.core.formats import AudioFormat


def main() -> int:
    catch = float(sys.argv[sys.argv.index("--catch") + 1]) if "--catch" in sys.argv else 5.0
    live = float(sys.argv[sys.argv.index("--live") + 1]) if "--live" in sys.argv else 3.0
    registry = DeviceRegistry()
    devices = registry.refresh()
    loop = [d for d in devices if d.is_loopback]
    device = next((d for d in loop if d.is_default), loop[0] if loop else None)
    if device is None:
        print("no loopback device")
        return 2
    engine = CaptureEngine(registry)
    rate = int(device.default_sample_rate)
    if not engine.start_monitoring(device, rate, 2):
        print("could not open", device.name, [e.message for e in engine.poll_events()])
        return 2
    print(f"monitoring {device.name} at {engine.session.sample_rate} Hz")
    time.sleep(catch + 1.5)
    available = engine.catch_available()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "smoke_catch.wav"
        spec = RecordingSpec(path=path, audio_format=AudioFormat.WAV, bit_depth=24,
                             catch_seconds=min(catch, available))
        started = time.monotonic()
        assert engine.start_recording(spec)
        time.sleep(live)
        engine.stop_recording(wait=True)
        wall = time.monotonic() - started
        engine.close()
        info = sf.info(str(path))
        expected = spec.catch_seconds + wall
        print(f"catch asked {catch:.1f} s (available {available:.1f}), live {wall:.2f} s")
        print(f"file: {info.duration:.2f} s, expected ~ {expected:.2f} s")
        ok = abs(info.duration - expected) < 0.25
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
