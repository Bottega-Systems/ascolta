"""The bundle check's rules, proved without building an exe.

Feeds tools/check_bundle.evaluate() a clean list of archive names (must pass) and
lists with one thing wrong each (every one must fail). Opens no audio device.
Usage: python tools/test_check_bundle.py   (exit 1 on any failure)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_bundle import evaluate  # noqa: E402

CLEAN = [
    "ascolta/resources/ascolta.ico",
    "ascolta/resources/ascolta.png",
    "_sounddevice_data/portaudio-binaries/libportaudio64bit.dll",
    "_soundfile_data/libsndfile_64bit.dll",
    "_soundfile_data/COPYING",
    "PySide6/Qt6Core.dll",
]

failures: list[str] = []


def passes(names: list[str]) -> bool:
    return all(ok for ok, _, _ in evaluate(names))


def expect(name: str, names: list[str], should_pass: bool) -> None:
    ok = passes(names) == should_pass
    print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        failures.append(name)


expect("a clean bundle passes", CLEAN, True)
expect("a Qt font outside our resources is not ours to fail",
       CLEAN + ["PySide6/lib/qt/fonts/DejaVuSans.ttf"], True)
expect("a .ttf under ascolta/ui/fonts fails",
       CLEAN + ["ascolta/ui/fonts/Readout.ttf"], False)
expect("the segment font with spaces fails",
       CLEAN + ["fonts/14 Segment LED.ttf"], False)
expect("the segment font with dashes fails",
       CLEAN + ["x/14-segment-led.otf"], False)
expect("a missing libsndfile DLL fails",
       [n for n in CLEAN if "libsndfile" not in n], False)
expect("a missing PortAudio DLL fails",
       [n for n in CLEAN if "libportaudio" not in n], False)
expect("a .ttf under ascolta/resources fails",
       CLEAN + ["ascolta/resources/fonts/Other.ttf"], False)
expect("a .woff2 under ascolta/resources fails",
       CLEAN + ["ascolta/resources/x.WOFF2"], False)
expect("the segment font by name fails, anywhere",
       CLEAN + ["somewhere/else/14SegmentLED.ttf"], False)
expect("the segment font name fails in any case or extension",
       CLEAN + ["data/14segmentled.dat"], False)
expect("two PortAudio builds fail",
       CLEAN + ["_sounddevice_data/portaudio-binaries/libportaudio32bit.dll"], False)
expect("an ASIO build fails",
       CLEAN + ["_sounddevice_data/portaudio-binaries/libportaudio64bit-asio.dll"], False)
expect("a missing libsndfile licence fails",
       [n for n in CLEAN if not n.endswith("COPYING")], False)

print("\nALL PASS" if not failures else f"\n{len(failures)} FAILURE(S)")
sys.exit(1 if failures else 0)
