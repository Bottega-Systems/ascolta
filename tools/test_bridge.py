"""End-to-end test of the DAW bridge transport.

Runs a producer in a *separate process* — the point of the exercise, since the real
producer is a plugin living inside the DAW — and checks that the audio arrives intact
through shared memory, is discovered as a capture device, and drives the analyser to
the right answers.

The C++ plugin has to satisfy exactly the contract this test pins down: same header
layout, same publish-after-write ordering, same heartbeat.

Usage: python tools/test_bridge.py [--seconds 8]
"""

from __future__ import annotations

import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta import logging_setup
from ascolta.core import bridge_shm
from ascolta.core.backends import BackendKind, StreamConfig
from ascolta.core.backends.bridge import BridgeBackend
from ascolta.core.devices import DeviceRegistry

RATE = 48000
SLOT = 0
BLOCK = 256
TONE_MIDI = 69

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    if not ok:
        failures.append(label)
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{('  ' + detail) if detail else ''}")


PRODUCER = r"""
import sys, time
sys.path.insert(0, r"{root}")
import numpy as np
from ascolta.core import bridge_shm

slot, seconds, rate, block = {slot}, {seconds}, {rate}, {block}
writer = bridge_shm.BridgeWriter(slot, channels=2, sample_rate=rate)
freq = 440.0
phase = 0.0
started = time.perf_counter()
written = 0
try:
    while time.perf_counter() - started < seconds:
        t = (np.arange(block) + phase) / rate
        left = np.sin(2 * np.pi * freq * t).astype(np.float32) * 0.6
        # Right channel is a ramp of block indices, so the reader can prove the
        # stream is contiguous and correctly de-interleaved rather than merely loud.
        right = ((np.arange(block) + written) % 1000).astype(np.float32) / 1000.0
        writer.write(np.stack([left, right], axis=1))
        phase += block
        written += block
        target = started + written / rate
        delay = target - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
finally:
    writer.close()
"""


def grown_header_test() -> None:
    """The header carries its own size so a newer producer can grow it. The reader
    must then take the audio from where that producer put it, not from byte 48;
    and a size the float32 audio can't be aligned to is refused, not misread."""
    from multiprocessing import shared_memory

    slot, channels, capacity = SLOT + 1, 2, 1024
    name = bridge_shm.SLOT_NAME.format(slot)
    for header_bytes in (64, 50):
        shm = shared_memory.SharedMemory(
            name=name, create=True, size=header_bytes + capacity * channels * 4,
        )
        reader = bridge_shm.BridgeReader(slot)
        try:
            bridge_shm._HEADER.pack_into(
                shm.buf, 0, bridge_shm.MAGIC, bridge_shm.VERSION, header_bytes, capacity,
                channels, RATE, 0, bridge_shm._now_ms(), bridge_shm.FLAG_ACTIVE, 0,
            )
            if header_bytes == 50:
                check("a misaligned header size is refused", not reader.open())
                continue
            # Bytes 48..63 read as NaN if taken for audio.
            shm.buf[bridge_shm.HEADER_BYTES:header_bytes] = b"\xff" * (header_bytes - bridge_shm.HEADER_BYTES)
            check("a grown header is accepted", reader.open())
            frames = 256
            audio = np.ndarray((capacity * channels,), dtype=np.float32, buffer=shm.buf,
                               offset=header_bytes)
            audio[: frames * channels] = 1.0
            del audio
            struct.pack_into("<Q", shm.buf, 24, frames)
            struct.pack_into("<Q", shm.buf, 32, bridge_shm._now_ms())
            block = reader.read_new()
            got = np.asarray(block, dtype=np.float32).reshape(-1) if block is not None else np.zeros(0)
            check("audio is read from where the producer put it",
                  got.size == frames * channels and bool(np.all(got == 1.0)),
                  f"{got[:4]} ({got.size} samples)")
        finally:
            reader.close()
            shm.close()
            shm.unlink()


def main() -> int:
    seconds = 8.0
    if "--seconds" in sys.argv:
        seconds = float(sys.argv[sys.argv.index("--seconds") + 1])

    logging_setup.setup(console=False)
    root = str(Path(__file__).resolve().parent.parent)
    source = PRODUCER.format(
        root=root, slot=SLOT, seconds=seconds, rate=RATE, block=BLOCK
    )

    print("[producer in a separate process]")
    producer = subprocess.Popen(
        [sys.executable, "-c", source],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.time() + 5.0
        slots: list = []
        while time.time() < deadline and not slots:
            slots = bridge_shm.discover()
            if not slots:
                time.sleep(0.1)
        check("slot discovered from another process", bool(slots),
              f"{len(slots)} live")
        if not slots:
            outs, errs = producer.communicate(timeout=5)
            print(errs.decode(errors="replace")[:2000])
            return 1

        info = slots[0]
        check("header reports the right format", info.channels == 2
              and info.sample_rate == RATE, f"{info.channels}ch {info.sample_rate}Hz")
        check("heartbeat is fresh", info.live, f"{info.age * 1000:.0f} ms old")

        print("\n[device registry]")
        registry = DeviceRegistry()
        registry.refresh()
        bridged = [d for d in registry.devices if d.backend is BackendKind.BRIDGE]
        check("appears as a capture device", bool(bridged),
              bridged[0].display_name if bridged else "")
        check("listed first", bool(registry.devices)
              and registry.devices[0].backend is BackendKind.BRIDGE)

        print("\n[streaming]")
        received: list[np.ndarray] = []
        errors: list[str] = []
        backend = BridgeBackend()
        backend.rescan()
        device = backend.enumerate()[0]
        stream = backend.open(
            StreamConfig(
                device=device,
                sample_rate=RATE,
                channels=2,
                on_block=received.append,
                on_error=errors.append,
            )
        )
        stream.start()
        time.sleep(3.0)
        # Deliberately left running: the next section kills the producer underneath it.
        total = sum(b.shape[0] for b in received)
        check("audio arrived", total > RATE, f"{total} frames in {len(received)} blocks")
        check("no stream errors", not errors, "; ".join(errors))
        check("stereo preserved", all(b.shape[1] == 2 for b in received))

        if received:
            joined = np.concatenate(received, axis=0)
            # The ramp channel must be contiguous: every step +1 modulo 1000, with no
            # repeats or jumps. This is what proves nothing was torn or duplicated.
            ramp = np.rint(joined[:, 1] * 1000.0).astype(np.int64)
            steps = np.diff(ramp) % 1000
            check("stream is contiguous, no torn or repeated frames",
                  bool(np.all(steps == 1)),
                  f"{int(np.sum(steps != 1))} discontinuities in {ramp.size} frames")

            mono = joined[:, 0]
            peak = float(np.abs(mono).max())
            check("tone amplitude intact", 0.5 < peak < 0.7, f"peak {peak:.3f}")
            # Frequency, straight from the FFT of what came through.
            spectrum = np.abs(np.fft.rfft(mono[: 1 << 16] * np.hanning(1 << 16)))
            measured = float(np.argmax(spectrum)) * RATE / (1 << 16)
            check("tone frequency intact", abs(measured - 440.0) < 3.0,
                  f"{measured:.1f} Hz")

        print("\n[producer disappears]")
        # Killed, not asked politely: a DAW can unload a plugin without any destructor
        # we get to observe, and on Windows the mapping itself outlives the producer
        # for as long as anyone still holds a handle to it. So liveness cannot be
        # "does the block exist" -- it has to be the heartbeat going stale.
        producer.kill()
        producer.wait(timeout=5)
        check("still counted live before the timeout", bool(bridge_shm.discover()))

        errors.clear()
        deadline = time.time() + bridge_shm.STALE_SECONDS + 3.0
        while time.time() < deadline and not errors:
            time.sleep(0.1)
        check("an open stream notices the plugin has gone", bool(errors),
              errors[0][:60] if errors else "no error raised")
        check("dropped from the device list", not bridge_shm.discover())

        print("[a producer with a grown header]")
        grown_header_test()
        stream.close()

    finally:
        if producer.poll() is None:
            producer.kill()
        producer.wait(timeout=5)

    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILURES'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
