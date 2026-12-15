"""Run the real analysis engine over an audio file and report what it heard.

The synthetic benches in test_stability.py measure the detectors against material whose
answers are known, which is the only way to tell an improvement from a coincidence --
but it is material I wrote, and a detector can be tuned to it without getting better at
anything else. This points the same engine at a real recording so the readouts can be
checked against a track whose key and tempo you already know.

    python tools/analyse_file.py "C:\\Music\\track.flac"
    python tools/analyse_file.py track.wav --from 30 --for 60 --interval 2

It runs faster than real time by default (the engine is fed as quickly as it will
accept audio); pass --realtime to reproduce exactly what the app does with a live
stream, including how long each detector takes to settle.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta import logging_setup
from ascolta.core.ringbuffer import AnalysisRing
from ascolta.dsp.analyzer import AnalysisEngine


def load(path: Path, start: float, duration: float) -> tuple[np.ndarray, int]:
    """Mono float32 audio, matching what the capture path hands the analyser."""
    try:
        import soundfile as sf
    except ImportError:  # pragma: no cover - dependency is in requirements.txt
        raise SystemExit("soundfile is required: pip install -r requirements.txt")

    with sf.SoundFile(str(path)) as handle:
        rate = handle.samplerate
        if start > 0:
            handle.seek(int(start * rate))
        frames = int(duration * rate) if duration > 0 else -1
        data = handle.read(frames, dtype="float32", always_2d=True)

    if data.size == 0:
        raise SystemExit(f"no audio read from {path} (past the end of the file?)")
    return data.mean(axis=1).astype(np.float32), rate


def analyse(
    audio: np.ndarray, rate: int, interval: float, realtime: bool
) -> list[tuple[float, object]]:
    ring = AnalysisRing(int(rate * 12))
    ring.sample_rate = float(rate)
    engine = AnalysisEngine(ring)
    engine.start()

    block = 1024
    started = time.perf_counter()
    position = 0
    samples: list[tuple[float, object]] = []
    next_sample = interval

    try:
        while position + block <= audio.size:
            ring.write(audio[position : position + block])
            position += block
            elapsed = position / rate

            if realtime:
                delay = started + elapsed - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
            else:
                # The analyser is a separate thread reading a ring: shovelling audio in
                # as fast as possible would just overwrite frames it never looked at.
                # This paces the feed to a few times real time, fast enough to be
                # useful and slow enough that nothing is skipped.
                time.sleep(block / rate / 8.0)

            if elapsed >= next_sample:
                next_sample += interval
                samples.append((elapsed, engine.latest()))
    finally:
        engine.stop()
        engine.join(timeout=2.0)
    return samples


def summarise(samples: list[tuple[float, object]]) -> None:
    settled = [s for _t, s in samples if s.active and not s.silent]
    if not settled:
        print("\nNothing to report: the file read as silence.")
        return

    # First few seconds are the detectors filling their windows, not their opinion.
    warm = [s for t, s in samples if t > 6.0 and s.active and not s.silent]
    warm = warm or settled

    bpms = [s.tempo.bpm for s in warm if s.tempo.bpm > 0]
    locked = [s.tempo.bpm for s in warm if s.tempo.locked]
    keys = Counter(s.key.name for s in warm if s.key.valid)
    chords = Counter(s.chord.short_name for s in warm if s.chord.valid)
    notes = Counter(n.name for s in warm for n in s.notes)
    counts = [len(s.notes) for s in warm]

    print("\n" + "=" * 62)
    print("  SUMMARY   (first 6 s excluded: detectors still filling their windows)")
    if bpms:
        steady = np.median(bpms)
        agree = 100.0 * sum(1 for b in bpms if abs(b / steady - 1) < 0.02) / len(bpms)
        print(f"\n  TEMPO    {steady:.2f} BPM")
        print(f"    {'held that reading':<30} {agree:.0f}% of frames")
        print(f"    {'reported a lock':<30} {100.0 * len(locked) / len(warm):.0f}%")
        print(f"    {'range seen':<30} {min(bpms):.1f} - {max(bpms):.1f}")
    if keys:
        top, count = keys.most_common(1)[0]
        print(f"\n  KEY      {top}   ({100.0 * count / sum(keys.values()):.0f}% of frames)")
        others = ", ".join(f"{k} {v}" for k, v in keys.most_common(4)[1:])
        if others:
            print(f"    {'also saw':<30} {others}")
    if chords:
        print("\n  CHORDS   most frequent")
        for name, count in chords.most_common(6):
            share = 100.0 * count / sum(chords.values())
            print(f"    {name:<30} {share:4.0f}%  {'#' * int(share / 2)}")
    if notes:
        print(f"\n  NOTES    {np.mean(counts):.1f} on screen at a time")
        print("    most frequent  " + "  ".join(
            f"{name}({100.0 * c / max(1, len(warm)):.0f}%)"
            for name, c in notes.most_common(8)
        ))
    print(f"\n  analysis cost {warm[-1].cpu_ms:.2f} ms/frame")
    print("=" * 62)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--from", dest="start", type=float, default=0.0,
                        help="skip this many seconds of the file")
    parser.add_argument("--for", dest="duration", type=float, default=60.0,
                        help="analyse this many seconds (0 = the whole file)")
    parser.add_argument("--interval", type=float, default=1.0,
                        help="seconds between printed readings")
    parser.add_argument("--realtime", action="store_true",
                        help="feed at 1x instead of as fast as the analyser allows")
    parser.add_argument("--quiet", action="store_true", help="summary only")
    args = parser.parse_args()

    if not args.path.exists():
        raise SystemExit(f"no such file: {args.path}")

    logging_setup.setup(console=False)
    audio, rate = load(args.path, args.start, args.duration)
    print(f"{args.path.name}: {audio.size / rate:.1f}s from {args.start:.0f}s, "
          f"{rate} Hz")

    samples = analyse(audio, rate, args.interval, args.realtime)

    if not args.quiet:
        print(f"\n{'time':>6} {'bpm':>7} {'lock':>5} {'key':>5} {'chord':>9}   notes")
        for elapsed, snap in samples:
            if not snap.active:
                continue
            print(
                f"{elapsed:6.1f} {snap.tempo.bpm:7.2f} "
                f"{'yes' if snap.tempo.locked else '  -':>5} "
                f"{snap.key.name:>5} {snap.chord.name[:9]:>9}   "
                + " ".join(n.name for n in snap.notes[:6])
            )

    summarise(samples)
    return 0


if __name__ == "__main__":
    sys.exit(main())
