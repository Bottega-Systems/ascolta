"""Watch the Ears wire live: what Ascolta is sharing with other apps, as it hears it.

Start Ascolta, pick a source (system audio is easiest) and play some music, then run
this in a terminal. One line about ten times a second: level, the three loudest bands,
chord, key, tempo, whether the waveform is shared (playback and the DAW bridge yes, a
microphone only if allowed in Settings; "withheld" marks the slow, detail-free feed from
a microphone or line input) and notes. "off" means nothing is publishing (Ascolta closed, not
listening, or sharing switched off in Settings > Analysis > Other apps).

Usage: python tools/ears_listen.py [--rate 10] [--seconds 0]   (0 = until Ctrl+C)
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core.ears_wire import BLOCK_NAME, EarsFrame, EarsReader
from ascolta.dsp.notes import note_name, pitch_class_name


def describe(frame: EarsFrame) -> str:
    if frame.silent:
        return f"{frame.rms_db:6.1f} dB  (silence)"
    bands = ""
    if frame.n_bands:
        top = np.argsort(frame.spectrum_db)[::-1][:3]
        bands = " ".join(
            f"{_hz(frame.band_centres[i])}:{frame.spectrum_db[i]:4.0f}" for i in top
        )
    chord = "--"
    if frame.chord_root >= 0:
        chord = pitch_class_name(frame.chord_root) + frame.chord_suffix
        if frame.chord_bass >= 0 and frame.chord_bass != frame.chord_root:
            chord += "/" + pitch_class_name(frame.chord_bass)
    key = "--"
    if frame.key_tonic >= 0:
        key = pitch_class_name(frame.key_tonic) + ("m" if frame.key_is_minor else "")
    tempo = f"{frame.tempo_bpm:5.1f}{'*' if frame.tempo_locked else ' '}" if frame.tempo_bpm else "  -- "
    notes = " ".join(note_name(n.midi) for n in frame.notes) or "--"
    return (
        f"{frame.rms_db:6.1f} dB  bands {bands:<30}  chord {chord:<9} key {key:<4} "
        f"bpm {tempo}  wave {'yes' if frame.wave_shared else 'no '}"
        f"{'  withheld' if frame.detail_withheld else ''}  notes {notes}"
    )


def _hz(value: float) -> str:
    return f"{value / 1000:.1f}k" if value >= 1000 else f"{value:.0f}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rate", type=float, default=10.0, help="lines per second")
    parser.add_argument("--seconds", type=float, default=0.0, help="stop after this long")
    parser.add_argument("--name", default=BLOCK_NAME, help="block name (tests use their own)")
    args = parser.parse_args()

    reader = EarsReader(args.name)
    period = 1.0 / max(0.5, args.rate)
    end = time.monotonic() + args.seconds if args.seconds > 0 else None
    last_frame = -1
    try:
        while end is None or time.monotonic() < end:
            frame = reader.read()
            if frame is None or not reader.on:
                print("off", flush=True)
            else:
                rate = ""
                if last_frame >= 0:
                    rate = f"  (+{frame.frame - last_frame} frames)"
                last_frame = frame.frame
                print(describe(frame) + rate, flush=True)
            time.sleep(period)
    except KeyboardInterrupt:
        pass
    finally:
        reader.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
