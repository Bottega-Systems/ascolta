"""Tests for the Ears wire (ascolta/core/ears_wire.py): Ascolta's analysis, shared.

What is pinned down here, because other programs are built against it:

- the layout: every offset is read back with `struct` at the number the format
  documents, not through the module's own dtype, so a wrong dtype cannot hide behind a
  round trip that reads with the same mistake;
- the chord table: the wire's order matches `CHORD_TEMPLATES` in ascolta/dsp/chords.py;
- the seqlock: a reader that sees an odd or a moved sequence throws the copy away and
  tries again, and across a real process boundary no accepted copy is ever torn;
- staleness: a heartbeat older than 1,000 ms, or a producer that closed, reads as "off";
- a block left by a crashed producer is taken over, a live one is left alone;
- the analysis thread publishes, survives a publisher that throws, and lets go of the
  block when sharing is switched off or the thread stops.

Every block here has a test name of its own, so a running Ascolta is not disturbed.

Usage: python tools/test_ears_wire.py
"""

from __future__ import annotations

import dataclasses
import logging
import os
import struct
import subprocess
import sys
import threading
import time
from multiprocessing import shared_memory
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np

from ascolta import logging_setup
from ascolta.core import ears_wire
from ascolta.core import engine as capture_engine
from ascolta.core.backends import BackendKind, DeviceInfo
from ascolta.core.backends.base import CaptureBackend, CaptureStream
from ascolta.core.ringbuffer import (
    SOURCE_BRIDGE,
    SOURCE_INPUT,
    SOURCE_LOOPBACK,
    AnalysisRing,
)
from ascolta.dsp import chords
from ascolta.dsp.analyzer import AnalysisEngine, AnalysisSnapshot
from ascolta.dsp.key import KeyEstimate
from ascolta.dsp.tempo import TempoEstimate
from ascolta.dsp.tones import DetectedNote

RATE = 48000
PREFIX = f"AscoltaEarsTest{os.getpid()}"

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    if not ok:
        failures.append(label)
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{('  ' + detail) if detail else ''}")


def block_name(tag: str) -> str:
    return f"{PREFIX}{tag}"


# The record, as the format documents it: (offset, struct code, count). Written out by
# hand from the format, deliberately not derived from ears_wire.RECORD_DTYPE.
SPEC_RECORD = {
    "timestamp": (0, "d", 1),
    "frame": (8, "Q", 1),
    "sample_rate": (16, "I", 1),
    "flags": (20, "I", 1),
    "rms_db": (24, "f", 1),
    "tuning_cents": (28, "f", 1),
    "cpu_ms": (32, "f", 1),
    "n_bands": (36, "I", 1),
    "spectrum": (40, "f", 32),
    "spectrum_peaks": (168, "f", 32),
    "spectrum_db": (296, "f", 32),
    "band_centres": (424, "f", 32),
    "chroma": (552, "f", 12),
    "tempo_bpm": (600, "f", 1),
    "tempo_confidence": (604, "f", 1),
    "beat_phase": (608, "f", 1),
    "beat_period": (612, "f", 1),
    "key_tonic": (616, "i", 1),
    "key_correlation": (620, "f", 1),
    "key_confidence": (624, "f", 1),
    "chord_root": (632, "i", 1),
    "chord_bass": (636, "i", 1),
    "chord_template": (640, "i", 1),
    "chord_score": (644, "f", 1),
    "chord_confidence": (648, "f", 1),
    "n_notes": (656, "I", 1),
    "notes": (664, "ifff", 8),
    "wave_len": (792, "I", 1),
    "wave": (800, "f", 1024),
}
SPEC_PADDING = ((628, 632), (652, 656), (660, 664), (796, 800))

#: The chord table as the format documents it, written out by hand.
SPEC_CHORDS = [
    ("", (0, 4, 7)), ("m", (0, 3, 7)), ("5", (0, 7)), ("7", (0, 4, 7, 10)),
    ("m7", (0, 3, 7, 10)), ("maj7", (0, 4, 7, 11)), ("m(maj7)", (0, 3, 7, 11)),
    ("6", (0, 4, 7, 9)), ("m6", (0, 3, 7, 9)), ("sus2", (0, 2, 7)),
    ("sus4", (0, 5, 7)), ("7sus4", (0, 5, 7, 10)), ("dim", (0, 3, 6)),
    ("dim7", (0, 3, 6, 9)), ("m7b5", (0, 3, 6, 10)), ("aug", (0, 4, 8)),
    ("add9", (0, 2, 4, 7)), ("m(add9)", (0, 2, 3, 7)), ("9", (0, 2, 4, 7, 10)),
    ("m9", (0, 2, 3, 7, 10)), ("maj9", (0, 2, 4, 7, 11)), ("11", (0, 2, 4, 5, 7, 10)),
    ("13", (0, 2, 4, 7, 9, 10)),
]


def raw_field(raw: bytes, name: str):
    offset, code, count = SPEC_RECORD[name]
    if code == "ifff":
        return [struct.unpack_from("<ifff", raw, offset + 16 * i) for i in range(count)]
    values = struct.unpack_from(f"<{count}{code}", raw, offset)
    return values[0] if count == 1 else values


def known_snapshot() -> AnalysisSnapshot:
    """A snapshot where every field has a distinct, recognisable value."""
    bands = 31
    return AnalysisSnapshot(
        timestamp=12345.678901,
        sample_rate=44100,
        active=True,
        silent=False,
        rms_db=-17.25,
        spectrum=np.linspace(0.01, 0.31, bands).astype(np.float32),
        spectrum_peaks=np.linspace(0.02, 0.62, bands).astype(np.float32),
        spectrum_db=np.linspace(-70.0, -10.0, bands).astype(np.float32),
        band_centres=np.geomspace(25.0, 20000.0, bands).astype(np.float32),
        chroma=np.arange(1, 13, dtype=np.float32) / 78.0,
        notes=(
            DetectedNote(midi=57, frequency=220.5, cents=3.9, strength=0.5),
            DetectedNote(midi=69, frequency=440.0, cents=-1.5, strength=1.0),
            DetectedNote(midi=76, frequency=659.3, cents=0.25, strength=0.75),
        ),
        chord=chords.ChordEstimate(root=9, suffix="m7", bass=0, score=0.81,
                                   confidence=0.66, intervals=(0, 3, 7, 10)),
        key=KeyEstimate(tonic=9, is_minor=True, correlation=0.72, confidence=0.55),
        tempo=TempoEstimate(bpm=127.5, confidence=0.9, beat_phase=0.375,
                            beat_period=60.0 / 127.5, locked=True),
        tuning_cents=-4.5,
        cpu_ms=1.75,
        wave=(np.sin(np.arange(4096) * 0.01) * 0.5).astype(np.float32),
    )


# ------------------------------------------------------------------ layout and chords


def test_layout() -> None:
    print("\n[layout]")
    check("total is 4,960 bytes", ears_wire.TOTAL_SIZE == 4960, str(ears_wire.TOTAL_SIZE))
    check("record dtype is 4,896 bytes", ears_wire.RECORD_DTYPE.itemsize == 4896)
    fields = ears_wire.RECORD_DTYPE.fields
    wrong = [name for name, (offset, _c, _n) in SPEC_RECORD.items()
             if name not in fields or fields[name][1] != offset]
    check("every record field sits at its documented offset", not wrong, str(wrong))
    check("no undocumented record fields", set(fields) == set(SPEC_RECORD),
          str(set(fields) ^ set(SPEC_RECORD)))
    check("note slot is 16 bytes", ears_wire.NOTE_DTYPE.itemsize == 16)


def test_chord_table() -> None:
    print("\n[chord table]")
    detector = [(suffix, tuple(intervals)) for suffix, intervals, _p in chords.CHORD_TEMPLATES]
    wire = [(suffix, tuple(intervals)) for suffix, intervals in ears_wire.CHORD_TABLE]
    check("the wire's table is the documented one", wire == SPEC_CHORDS)
    check("the detector's templates match the wire, in order", detector == wire,
          "" if detector == wire else "CHORD_TEMPLATES changed: that is a new wire version")
    check("every suffix maps to its index",
          all(ears_wire.chord_template_index(s) == i for i, (s, _) in enumerate(wire)))
    check("an unknown suffix maps to -1", ears_wire.chord_template_index("zz") == -1)


# ----------------------------------------------------------------------- round trip


def test_round_trip() -> None:
    print("\n[round trip]")
    snap = known_snapshot()
    name = block_name("rt")
    publisher = ears_wire.EarsPublisher(name)
    raw_handle = shared_memory.SharedMemory(name=name)
    try:
        before = time.time() * 1000
        publisher.publish(snap)
        after = time.time() * 1000

        header = bytes(raw_handle.buf[:64])
        magic, version, hsize, rsize, seq, beat, pid, flags = struct.unpack_from(
            "<4sIIIQQII", header, 0)
        check("header: magic, version, sizes",
              (magic, version, hsize, rsize) == (b"ASE1", 1, 64, 4896))
        check("header: sequence even after a publish", seq % 2 == 0 and seq >= 2, str(seq))
        check("header: heartbeat is now", before - 1 <= beat <= after + 1)
        check("header: pid and running flag", pid == os.getpid() and flags & 1 == 1)
        check("header: reserved is zero", header[40:64] == bytes(24))

        raw = bytes(raw_handle.buf[64:64 + 4896])
        rf = lambda field: raw_field(raw, field)  # noqa: E731
        close = lambda a, b, tol=1e-5: bool(np.allclose(a, b, atol=tol))  # noqa: E731
        check("timestamp (f64)", rf("timestamp") == snap.timestamp)
        check("frame counts publishes", rf("frame") == 1)
        check("sample_rate", rf("sample_rate") == 44100)
        check("flags: active, not silent, tempo locked, key minor, wave shared",
              rf("flags") == (1 | 4 | 8 | 16), bin(rf("flags")))
        check("rms_db", close(rf("rms_db"), -17.25))
        check("tuning_cents", close(rf("tuning_cents"), -4.5))
        check("cpu_ms", close(rf("cpu_ms"), 1.75))
        check("n_bands", rf("n_bands") == 31)
        for field in ("spectrum", "spectrum_peaks", "spectrum_db", "band_centres"):
            values = rf(field)
            check(f"{field}: 31 bands, slot 31 zero",
                  close(values[:31], getattr(snap, field), 1e-3) and values[31] == 0.0)
        check("chroma", close(rf("chroma"), snap.chroma))
        check("tempo", close([rf("tempo_bpm"), rf("tempo_confidence"), rf("beat_phase"),
                              rf("beat_period")], [127.5, 0.9, 0.375, 60.0 / 127.5]))
        check("key", rf("key_tonic") == 9
              and close([rf("key_correlation"), rf("key_confidence")], [0.72, 0.55]))
        check("chord root, bass, template (m7 = 4)",
              (rf("chord_root"), rf("chord_bass"), rf("chord_template")) == (9, 0, 4))
        check("chord score, confidence",
              close([rf("chord_score"), rf("chord_confidence")], [0.81, 0.66]))
        check("n_notes", rf("n_notes") == 3)
        notes = rf("notes")
        check("notes in order, unused slots zero",
              [n[0] for n in notes[:3]] == [57, 69, 76]
              and close([n[1] for n in notes[:3]], [220.5, 440.0, 659.3], 1e-3)
              and close([n[2] for n in notes[:3]], [3.9, -1.5, 0.25])
              and close([n[3] for n in notes[:3]], [0.5, 1.0, 0.75])
              and all(n == (0, 0.0, 0.0, 0.0) for n in notes[3:]))
        check("wave_len 1024", rf("wave_len") == 1024)
        check("wave is the last 1,024 samples, oldest first",
              close(rf("wave"), snap.wave[-1024:]))
        check("padding is zero", all(raw[a:b] == bytes(b - a) for a, b in SPEC_PADDING))

        reader = ears_wire.EarsReader(name)
        frame = reader.read()
        check("reader returns a frame", frame is not None)
        if frame is not None:
            check("reader: scalars", frame.sample_rate == 44100 and frame.frame == 1
                  and frame.active and not frame.silent and frame.tempo_locked
                  and frame.key_is_minor and abs(frame.rms_db + 17.25) < 1e-5)
            check("reader: bands", frame.n_bands == 31
                  and close(frame.spectrum, snap.spectrum)
                  and close(frame.band_centres, snap.band_centres, 1e-3))
            check("reader: chord suffix decoded", frame.chord_suffix == "m7"
                  and frame.chord_root == 9 and frame.chord_bass == 0)
            check("reader: notes", [n.midi for n in frame.notes] == [57, 69, 76])
            check("reader: wave", close(frame.wave, snap.wave[-1024:]))
            check("reader: on while fresh", reader.on and not frame.is_stale())

        publisher.publish(AnalysisSnapshot(active=True, chord=chords.ChordEstimate()))
        raw = bytes(raw_handle.buf[64:64 + 4896])
        check("no wave: flag bit 4 clear and the wave all zeros",
              not raw_field(raw, "flags") & 16 and not any(raw_field(raw, "wave"))
              and raw_field(raw, "wave_len") == 1024)
        frame = reader.read()
        check("no chord, no key, no notes: -1 and zero", frame is not None
              and (frame.chord_root, frame.chord_bass, frame.chord_template) == (-1, -1, -1)
              and frame.key_tonic == -1 and frame.notes == () and frame.chord_suffix == "")
        check("a second publish counts up", frame is not None and frame.frame == 2)
        reader.close()
    finally:
        raw_handle.close()
        publisher.close()


# ------------------------------------------------------------ bands and notes


def test_bands_and_notes() -> None:
    print("\n[more than 32 bands, more than 8 notes]")
    bands = 48
    centres = np.geomspace(25.0, 20000.0, bands).astype(np.float32)
    db = np.linspace(-80.0, -5.0, bands).astype(np.float32)
    level = np.linspace(0.0, 1.0, bands).astype(np.float32)
    notes = tuple(
        DetectedNote(midi=40 + 3 * i, frequency=100.0 + i, cents=0.0, strength=s)
        for i, s in enumerate((0.2, 0.9, 0.1, 0.8, 0.7, 0.05, 0.6, 0.5, 0.4, 0.3))
    )
    snap = AnalysisSnapshot(active=True, spectrum=level, spectrum_peaks=level,
                            spectrum_db=db, band_centres=centres, notes=notes)
    name = block_name("bn")
    publisher = ears_wire.EarsPublisher(name)
    reader = ears_wire.EarsReader(name)
    try:
        publisher.publish(snap)
        frame = reader.read()
        check("48 bands arrive as 32", frame is not None and frame.n_bands == 32,
              str(frame.n_bands if frame else None))
        if frame is not None:
            check("the whole range, not the low end",
                  frame.band_centres[0] < 40 and frame.band_centres[-1] > 15000,
                  f"{frame.band_centres[0]:.0f}..{frame.band_centres[-1]:.0f} Hz")
            runs = np.array_split(np.arange(bands), 32)
            first = 10 * np.log10(np.power(10.0, db[runs[0]] / 10.0).sum())
            check("dB merged by summing power", abs(frame.spectrum_db[0] - first) < 1e-3,
                  f"{frame.spectrum_db[0]:.3f} vs {first:.3f}")
            check("levels merged by the loudest", frame.spectrum[-1] == 1.0
                  and abs(frame.spectrum[0] - level[runs[0]].max()) < 1e-6)
            check("the 8 strongest notes, by midi ascending",
                  [n.midi for n in frame.notes] == [40, 43, 49, 52, 58, 61, 64, 67],
                  str([n.midi for n in frame.notes]))
        publisher.publish(known_snapshot())
        frame = reader.read()
        check("31 bands pass through untouched", frame is not None and frame.n_bands == 31
              and np.allclose(frame.spectrum_db, known_snapshot().spectrum_db))
    finally:
        reader.close()
        publisher.close()


# ------------------------------------------------------------------------ seqlock


class _CountingReader(ears_wire.EarsReader):
    """Moves the sequence under the reader during its first `bumps` copies."""

    def __init__(self, name: str, bumps: int) -> None:
        super().__init__(name)
        self.bumps = bumps
        self.copies = 0

    def _copy_record(self, header_size: int, record_size: int) -> bytes:
        self.copies += 1
        raw = super()._copy_record(header_size, record_size)
        if self.copies <= self.bumps:
            sequence = struct.unpack_from("<Q", self._shm.buf, 16)[0]
            struct.pack_into("<Q", self._shm.buf, 16, sequence + 2)
        return raw


STRESS_PRODUCER = r"""
import sys, time
sys.path.insert(0, r"{root}")
import numpy as np
from ascolta.core import ears_wire

class Uniform(ears_wire.EarsPublisher):
    # Every float in the record carries the frame number, so a torn copy shows up as a
    # record that disagrees with itself.
    def _pack(self, snapshot):
        self._record["wave"][0, :] = float(self.frames)
        self._record["spectrum"][0, :] = float(self.frames)
        self._record["frame"][0] = self.frames

publisher = Uniform("{name}")
print("ready", flush=True)
end = time.perf_counter() + {seconds}
while time.perf_counter() < end:
    publisher.publish(None)
publisher.close()
"""


def _consistent(raw: bytes) -> bool:
    frame = struct.unpack_from("<Q", raw, 8)[0]
    wave = np.frombuffer(raw, dtype="<f4", count=1024, offset=800)
    spectrum = np.frombuffer(raw, dtype="<f4", count=32, offset=40)
    return bool(np.all(wave == wave[0]) and np.all(spectrum == wave[0])
                and float(frame) == float(wave[0]))


def test_seqlock() -> None:
    print("\n[seqlock]")
    name = block_name("sq")
    publisher = ears_wire.EarsPublisher(name)
    try:
        publisher.publish(known_snapshot())
        reader = ears_wire.EarsReader(name, tries=4)
        good = reader.read()
        check("a whole record reads first time", good is not None and reader.retries == 0)

        # The producer died mid-write: the sequence stays odd.
        sequence = struct.unpack_from("<Q", publisher._buf, 16)[0]
        struct.pack_into("<Q", publisher._buf, 16, sequence + 1)
        again = reader.read()
        check("an odd sequence is retried, every try", reader.retries == 4,
              f"{reader.retries} retries")
        check("then the last good copy is reused", again is good and reader.fallbacks == 1)
        struct.pack_into("<Q", publisher._buf, 16, sequence)
        reader.close()

        moved = _CountingReader(name, bumps=2)
        frame = moved.read()
        check("a sequence that moves during the copy is retried",
              moved.retries == 2 and moved.copies == 3, f"{moved.retries} retries")
        check("and the third copy is accepted", frame is not None and frame.frame == 1)
        moved.close()
    finally:
        publisher.close()

    # Across a real process boundary, a producer publishing flat out.
    name = block_name("st")
    seconds = 3.0
    producer = subprocess.Popen(
        [sys.executable, "-c", STRESS_PRODUCER.format(root=ROOT, name=name, seconds=seconds)],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        check("stress producer started", producer.stdout.readline().strip() == "ready")
        reader = ears_wire.EarsReader(name, tries=8)
        while not reader.open():
            time.sleep(0.01)
        accepted = torn_accepted = torn_unchecked = unchecked = 0
        frames_seen = set()
        end = time.perf_counter() + seconds - 0.5
        while time.perf_counter() < end:
            # The real read: every copy it accepts must be whole.
            raw = None
            for _ in range(reader.tries):
                s1 = reader._sequence()
                if s1 & 1:
                    continue
                copy = reader._copy_record(64, 4896)
                if reader._sequence() == s1:
                    raw = copy
                    break
            if raw is not None:
                accepted += 1
                frames_seen.add(struct.unpack_from("<Q", raw, 8)[0])
                if not _consistent(raw):
                    torn_accepted += 1
            # The same copy without the seqlock, to show this test can fail.
            unchecked += 1
            if not _consistent(reader._copy_record(64, 4896)):
                torn_unchecked += 1
        reader.close()
        check("many distinct frames were read", len(frames_seen) > 100,
              f"{len(frames_seen)} frames, {accepted} accepted copies")
        check("no accepted copy was torn", torn_accepted == 0,
              f"{torn_accepted} torn of {accepted}")
        # If this one fails the stress is too gentle to prove anything: the seqlock
        # check above would pass even if the seqlock were missing.
        check("without the seqlock, torn copies do happen", torn_unchecked > 0,
              f"{torn_unchecked} torn of {unchecked} unchecked copies")
    finally:
        producer.wait(timeout=seconds + 10)


# ---------------------------------------------------------------------- staleness


def test_staleness() -> None:
    print("\n[staleness]")
    name = block_name("sl")
    publisher = ears_wire.EarsPublisher(name)
    reader = ears_wire.EarsReader(name)
    try:
        publisher.publish(known_snapshot())
        frame = reader.read()
        check("fresh frame: on", frame is not None and reader.on and not frame.is_stale())
        time.sleep(1.1)
        frame = reader.read()
        check("no publish for 1.1 s: stale and off",
              frame is not None and frame.is_stale() and not reader.on,
              f"age {frame.age_ms() if frame else '?'} ms")
        check("an off reader lets go of the block", reader._shm is None)
        check("staleness is the documented 1,000 ms",
              not frame.is_stale(frame.heartbeat_ms + 1000)
              and frame.is_stale(frame.heartbeat_ms + 1001))
        time.sleep(ears_wire.EarsReader.REOPEN_SECONDS + 0.05)
        publisher.publish(known_snapshot())
        frame = reader.read()
        check("publishing again: on again", frame is not None and reader.on)
        sequence_before = frame.sequence if frame is not None else -1
        publisher.close()
        frame = reader.read()
        check("producer closed: off at once", frame is not None
              and not frame.producer_running and not reader.on)
        check("closing moves the sequence (an even step)", frame is not None
              and frame.sequence == sequence_before + 2, f"{sequence_before} -> "
              f"{frame.sequence if frame else '?'}")
    finally:
        reader.close()
        publisher.close()
    missing = ears_wire.EarsReader(block_name("none"))
    check("no block: nothing to read, off", missing.read() is None and not missing.on)


# ---------------------------------------------------------------- stale and busy


def _fake_block(name: str, pid: int) -> shared_memory.SharedMemory:
    shm = shared_memory.SharedMemory(name=name, create=True, size=ears_wire.TOTAL_SIZE)
    struct.pack_into("<4sIIIQQII", shm.buf, 0, b"ASE1", 1, 64, 4896, 41, 1, pid, 1)
    return shm


def test_takeover() -> None:
    print("\n[a block left behind]")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    name = block_name("tk")
    leftover = _fake_block(name, dead.pid)  # a crashed producer, still held by a reader
    struct.pack_into("<Q", leftover.buf, 24, int(time.time() * 1000))  # it beat just now
    try:
        publisher = ears_wire.EarsPublisher(name)
        try:
            early = ears_wire.EarsReader(name)
            frame = early.read()
            check("before its first publish, a new producer reads as off",
                  frame is not None and not early.on and frame.is_stale())
            early.close()
            publisher.publish(known_snapshot())
            magic, _v, _h, _r, seq, _b, pid, flags = struct.unpack_from(
                "<4sIIIQQII", leftover.buf, 0)
            check("a dead producer's block is taken over",
                  pid == os.getpid() and flags & 1 == 1, f"pid {pid}")
            check("its sequence keeps counting up, and is even", seq > 41 and seq % 2 == 0,
                  str(seq))
            reader = ears_wire.EarsReader(name)
            frame = reader.read()
            check("readers holding the old block see the new producer",
                  frame is not None and frame.producer_pid == os.getpid() and reader.on)
            reader.close()
        finally:
            publisher.close()
    finally:
        leftover.close()

    alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    name = block_name("bz")
    owned = _fake_block(name, alive.pid)
    struct.pack_into("<Q", owned.buf, 24, int(time.time() * 1000))  # beating now
    try:
        try:
            ears_wire.EarsPublisher(name).close()
            busy = False
        except ears_wire.EarsBusy:
            busy = True
        check("a live producer's block is left alone", busy)
        struct.pack_into("<I", owned.buf, 36, 0)
        try:
            ears_wire.EarsPublisher(name).close()
            taken = True
        except ears_wire.EarsBusy:
            taken = False
        check("one whose running flag is clear is taken over", taken)
    finally:
        owned.close()
        alive.kill()
        alive.wait()


# ---------------------------------------------------------- the analysis thread


def _tone(seconds: float) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    signal = sum(0.3 / k * np.sin(2 * np.pi * 440.0 * k * t) for k in (1, 2, 3, 4))
    return signal.astype(np.float32)


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def test_analysis_thread() -> None:
    print("\n[the analysis thread publishes]")
    logging_setup.setup(console=False)
    records = _Records()
    logging.getLogger("ascolta.analyzer").addHandler(records)

    name = block_name("an")
    ring = AnalysisRing(RATE * 12)
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring, bands=31, fft_size=4096)
    engine.ears_name = name
    engine.ears_enabled = True
    ring.set_source(SOURCE_LOOPBACK)
    engine.start()

    tone = _tone(6.0)
    stop_feed = threading.Event()

    def feed() -> None:
        started = time.perf_counter()
        position = 0
        block = 512
        while not stop_feed.is_set():
            chunk = tone[position % tone.size:][:block]
            if chunk.size < block:
                chunk = np.concatenate([chunk, tone[: block - chunk.size]])
            ring.write(chunk)
            position += block
            delay = started + position / RATE - time.perf_counter()
            if delay > 0:
                time.sleep(delay)

    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    reader = ears_wire.EarsReader(name)
    original_publish = ears_wire.EarsPublisher.publish
    try:
        time.sleep(2.5)
        first = reader.read()
        time.sleep(1.0)
        frame = reader.read()
        check("frames arrive", first is not None and frame is not None and reader.on)
        if first is not None and frame is not None:
            rate = (frame.frame - first.frame) / max(1e-3, frame.timestamp - first.timestamp)
            check("one publish per new block of audio (30+ a second at this feed's block size)", rate > 30,
                  f"{rate:.0f} a second")
            check("active, not silent, at the stream's rate",
                  frame.active and not frame.silent and frame.sample_rate == RATE)
            loudest = float(frame.band_centres[int(np.argmax(frame.spectrum_db))])
            check("the loudest band is around 440 Hz", 330 < loudest < 600,
                  f"{loudest:.0f} Hz")
            check("A4 is among the notes", 69 in [n.midi for n in frame.notes],
                  str([n.midi for n in frame.notes]))
            wave_rms = float(np.sqrt(np.mean(np.square(frame.wave))))
            check("the wave is 1,024 samples of the tone",
                  frame.wave.size == 1024 and 0.15 < wave_rms < 0.3,
                  f"rms {wave_rms:.3f}")
            check("rms_db agrees with the wave",
                  abs(frame.rms_db - 20 * np.log10(wave_rms)) < 1.5,
                  f"{frame.rms_db:.1f} dB vs {20 * np.log10(wave_rms):.1f} dB")

        print("[whose waveform is shared]")
        for kind, mic, expected in (
            (SOURCE_LOOPBACK, False, True),
            (SOURCE_BRIDGE, False, True),
            (SOURCE_INPUT, False, False),
            (SOURCE_INPUT, True, True),
            ("", True, False),
        ):
            engine.ears_share_mic_wave = mic
            ring.set_source(kind)
            # A withheld record waits up to 0.25 s after the last full-rate one, so wait
            # for a record that matches the new source rather than sleeping a fixed time.
            frame = None
            give_up = time.monotonic() + 2.0
            while time.monotonic() < give_up:
                time.sleep(0.02)
                frame = reader.read()
                if frame is not None and frame.detail_withheld == (not expected):
                    break
            shared = frame is not None and frame.wave_shared
            filled = frame is not None and bool(np.any(frame.wave))
            label = f"{kind or 'unknown source'}{' + mic setting' if mic else ''}"
            check(f"{label}: wave {'shared' if expected else 'withheld, all zeros'}",
                  shared == expected and filled == expected
                  and frame is not None and frame.wave.size == 1024
                  and frame.active and frame.n_bands == (31 if expected else 0),
                  f"bit 4 {shared}, samples {filled}")
        engine.ears_share_mic_wave = False

        # A switch that lands while the samples are being read: the engine restamps
        # the ring, and the analyser must not share samples it cannot vouch for.
        ring.set_source(SOURCE_LOOPBACK)
        original_latest = ring.latest

        def switching_latest(count, out=None):
            result = original_latest(count, out)
            ring.set_source(SOURCE_LOOPBACK)  # same kind, new epoch: a switch happened
            return result

        ring.latest = switching_latest
        time.sleep(0.25)
        mid_switch = engine.latest()
        ring.latest = original_latest
        check("a source switch during the read withholds the wave",
              mid_switch.active and mid_switch.wave.size == 0)
        time.sleep(0.25)
        check("and the next quiet read shares it again", engine.latest().wave.size == 1024)

        print("[sharing switched off]")
        engine.ears_enabled = False
        time.sleep(0.3)
        frame = reader.read()
        check("the block says its producer stopped", frame is not None and not reader.on)
        reader.close()

        print("[a publisher that throws]")
        calls = []

        def broken(self, snapshot):
            calls.append(1)
            raise RuntimeError("deliberate")

        ears_wire.EarsPublisher.publish = broken
        engine.ears_enabled = True
        before = engine.latest().timestamp
        time.sleep(0.6)
        after = engine.latest().timestamp
        check("the failure reached the publisher", bool(calls))
        check("analysis keeps running", after > before + 0.3, f"{after - before:.2f} s")
        logged = [m for m in records.messages if "Ears wire failed" in m]
        check("logged once", len(logged) == 1, f"{len(logged)} times")
        ears_wire.EarsPublisher.publish = original_publish
        time.sleep(engine_retry_seconds() + 0.5)
        reader = ears_wire.EarsReader(name)
        frame = reader.read()
        check("sharing recovers after the retry interval", frame is not None and reader.on)
    finally:
        ears_wire.EarsPublisher.publish = original_publish
        stop_feed.set()
        engine.stop()
        engine.join(timeout=3.0)
        feeder.join(timeout=2.0)
    frame = reader.read()
    check("stopping the thread closes the block", frame is None or not reader.on)
    check("the thread stopped", not engine.is_alive())
    reader.close()
    logging.getLogger("ascolta.analyzer").removeHandler(records)


def test_capture_engine_stamps() -> None:
    print("\n[the capture engine names the source]")

    def device(backend: BackendKind, loopback: bool) -> DeviceInfo:
        return DeviceInfo(backend=backend, key="k", name="n", host_api="h", channels=2,
                          default_sample_rate=48000.0, is_loopback=loopback)

    kind = capture_engine._source_kind
    check("loopback is playback", kind(device(BackendKind.LOOPBACK, True)) == SOURCE_LOOPBACK)
    check("the plugin is the DAW bridge",
          kind(device(BackendKind.BRIDGE, False)) == SOURCE_BRIDGE)
    check("a PortAudio input is an input (Stereo Mix included)",
          kind(device(BackendKind.PORTAUDIO, False)) == SOURCE_INPUT)
    from ascolta.core.devices import DeviceRegistry

    engine = capture_engine.CaptureEngine(DeviceRegistry(backends=[]))  # no hardware
    engine.analysis_ring.set_source(SOURCE_LOOPBACK)
    engine.stop_monitoring()
    check("stopping makes the source unknown", engine.analysis_ring.source[1] == "")



# ----------------------------------------------- stopped capture, floors, residue


def _feed_tone(ring: AnalysisRing, stop: threading.Event) -> None:
    tone = _tone(2.0)
    started = time.perf_counter()
    position = 0
    block = 512
    while not stop.is_set():
        chunk = tone[position % tone.size:][:block]
        if chunk.size < block:
            chunk = np.concatenate([chunk, tone[: block - chunk.size]])
        ring.write(chunk)
        position += block
        delay = started + position / RATE - time.perf_counter()
        if delay > 0:
            time.sleep(delay)


def test_capture_stops() -> None:
    print("\n[capture stops: the ears must not keep claiming a live stream]")
    name = block_name("st")
    ring = AnalysisRing(RATE * 12)
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring, bands=31, fft_size=4096)
    engine.ears_name = name
    engine.ears_enabled = True
    ring.set_source(SOURCE_LOOPBACK)
    engine.start()
    stop_feed = threading.Event()
    feeder = threading.Thread(target=_feed_tone, args=(ring, stop_feed), daemon=True)
    feeder.start()
    reader = ears_wire.EarsReader(name)
    try:
        time.sleep(1.5)
        frame = reader.read()
        check("while capturing: on", frame is not None and reader.on)
        # What stop_monitoring does: the source goes unknown, and no more samples arrive.
        stop_feed.set()
        feeder.join(timeout=2.0)
        ring.set_source("")
        time.sleep((ears_wire.STALE_MS + 600) / 1000.0)
        frame = reader.read()
        check("capture stopped: the ears read as off within STALE_MS plus a margin",
              not reader.on, f"on {reader.on}, age {frame.age_ms() if frame else '?'} ms")
        counted = frame.frame if frame is not None else -1
        reader = ears_wire.EarsReader(name)
        time.sleep(0.5)
        frame = reader.read()
        check("and no frames keep being published from the frozen samples",
              frame is None or frame.frame == counted or not reader.on,
              f"{counted} -> {frame.frame if frame else None}")
        # New audio brings it back.
        stop_feed.clear()
        feeder = threading.Thread(target=_feed_tone, args=(ring, stop_feed), daemon=True)
        feeder.start()
        time.sleep(ears_wire.EarsReader.REOPEN_SECONDS + 1.0)
        frame = reader.read()
        check("capture resumes: on again", frame is not None and reader.on)
    finally:
        stop_feed.set()
        engine.stop()
        engine.join(timeout=3.0)
        feeder.join(timeout=2.0)
        reader.close()


def test_rms_floor() -> None:
    print("\n[silence on the wire]")
    name = block_name("rf")
    publisher = ears_wire.EarsPublisher(name)
    reader = ears_wire.EarsReader(name)
    try:
        snapshot = known_snapshot()
        silent = dataclasses.replace(snapshot, rms_db=-240.0, silent=True)
        publisher.publish(silent)
        frame = reader.read()
        check("digital silence is -120 dB, as documented (not -240)",
              frame is not None and frame.silent and frame.rms_db == -120.0,
              f"{frame.rms_db if frame else '?'}")
        publisher.publish(known_snapshot())
        frame = reader.read()
        check("a normal level passes through", frame is not None and abs(frame.rms_db + 17.25) < 1e-3)
    finally:
        reader.close()
        publisher.close()


def test_close_clears_the_block() -> None:
    print("\n[closing leaves nothing behind]")
    name = block_name("cl")
    publisher = ears_wire.EarsPublisher(name)
    held = shared_memory.SharedMemory(name=name)  # a reader that keeps the mapping
    try:
        publisher.publish(known_snapshot())
        frame = ears_wire.decode_record(
            bytes(held.buf[ears_wire.HEADER_SIZE:ears_wire.TOTAL_SIZE]))
        check("before closing the wave is in the block",
              frame.wave_shared and bool(np.any(frame.wave)))
        publisher.close()
        raw = bytes(held.buf[ears_wire.HEADER_SIZE:ears_wire.TOTAL_SIZE])
        check("after closing the record is all zeros (no microphone samples remain)",
              not any(raw), f"{sum(1 for b in raw if b)} nonzero bytes")
        flags = struct.unpack_from("<I", held.buf, 36)[0]
        check("and the block says its producer is gone", flags & 1 == 0)
    finally:
        publisher.close()
        held.close()


def test_claim_and_abandon() -> None:
    print("\n[claiming the block, and abandoned blocks]")
    name = block_name("cb")
    publisher = ears_wire.EarsPublisher(name)
    held = shared_memory.SharedMemory(name=name)
    try:
        flags = struct.unpack_from("<I", held.buf, 36)[0]
        check("a new producer is marked running before its first publish", flags & 1 == 1)
        reader = ears_wire.EarsReader(name)
        frame = reader.read()
        check("and still reads as off until it publishes",
              frame is not None and not reader.on)
        reader.close()
    finally:
        publisher.close()
        held.close()

    alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    name = block_name("ab")
    owned = _fake_block(name, alive.pid)
    try:
        struct.pack_into("<Q", owned.buf, 24, int(time.time() * 1000))
        try:
            ears_wire.EarsPublisher(name).close()
            busy = False
        except ears_wire.EarsBusy:
            busy = True
        check("a block beating now, owned by a live pid, is left alone", busy)
        struct.pack_into("<Q", owned.buf, 24, int(time.time() * 1000) - 60_000)
        try:
            ears_wire.EarsPublisher(name).close()
            taken = True
        except ears_wire.EarsBusy:
            taken = False
        check("one silent for a minute is abandoned whatever its pid says (pid reuse)", taken)
    finally:
        owned.close()
        alive.kill()
        alive.wait()


def test_merge_cost() -> None:
    print("\n[merging 96 bands costs little on the analysis thread]")
    n = 96
    rng = np.random.default_rng(1)
    level = rng.random(n).astype(np.float32)
    peaks = rng.random(n).astype(np.float32)
    db = (-rng.random(n) * 80.0).astype(np.float32)
    centres = np.geomspace(25.0, 20000.0, n)
    # The definition, straight from the docstring, as the reference.
    runs = np.array_split(np.arange(n), ears_wire.BAND_SLOTS)
    power = np.power(10.0, db.astype(np.float64) / 10.0)
    want = (
        np.array([level[r].max() for r in runs], np.float32),
        np.array([peaks[r].max() for r in runs], np.float32),
        np.array([10.0 * np.log10(power[r].sum()) for r in runs], np.float32),
        np.array([float(np.exp(np.log(centres[r]).mean())) for r in runs], np.float32),
    )
    got = ears_wire.merge_bands(level, peaks, db, centres)
    check("the merged bands match the definition",
          all(np.allclose(a, b, rtol=1e-5, atol=1e-4) for a, b in zip(got, want)))
    best = 1e9
    for _ in range(5):
        started = time.perf_counter()
        for _ in range(200):
            ears_wire.merge_bands(level, peaks, db, centres)
        best = min(best, (time.perf_counter() - started) / 200)
    check("one merge takes under 0.15 ms (the loop version took about 0.5)",
          best < 0.00015, f"{best * 1000:.3f} ms")


def test_publish_only_new_audio() -> None:
    print("\n[one publish per new block of audio]")
    name = block_name("po")
    ring = AnalysisRing(RATE * 12)
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring, bands=31, fft_size=4096)
    engine.ears_name = name
    engine.ears_enabled = True
    ring.set_source(SOURCE_LOOPBACK)
    counts = []
    original = ears_wire.EarsPublisher.publish

    def counting(self, snapshot):
        counts.append(ring.total_written)
        return original(self, snapshot)

    ears_wire.EarsPublisher.publish = counting
    stop_feed = threading.Event()
    feeder = threading.Thread(target=_feed_tone, args=(ring, stop_feed), daemon=True)
    engine.start()
    feeder.start()
    try:
        time.sleep(2.0)
    finally:
        ears_wire.EarsPublisher.publish = original
        stop_feed.set()
        engine.stop()
        engine.join(timeout=3.0)
        feeder.join(timeout=2.0)
    repeats = len(counts) - len(set(counts))
    check("no two publishes carry the same audio", len(counts) > 30 and repeats == 0,
          f"{len(counts)} publishes, {repeats} repeats")


# ------------------------------------------------ a switch of device, end to end


class _Stream(CaptureStream):
    def __init__(self, config, mic: bool) -> None:
        self._config, self._mic, self._run = config, mic, threading.Event()
        self._thread = None

    def start(self) -> None:
        self._run.set()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        n, size = 0, 256
        while self._run.is_set():
            if self._mic:
                block = np.full((size, 1), MIC_LEVEL, np.float32)
            else:
                t = (np.arange(size) + n) / RATE
                block = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32).reshape(-1, 1)
            n += size
            self._config.on_block(block)
            time.sleep(size / RATE)

    def stop(self) -> None:
        self._run.clear()
        if self._mic and self._thread is not None:
            self._thread.join()  # PortAudio's stop waits for the callback

    def close(self) -> None:
        pass

    @property
    def actual_sample_rate(self) -> int:
        return RATE

    @property
    def actual_channels(self) -> int:
        return 1


class _Backend(CaptureBackend):
    def __init__(self, kind: BackendKind, mic: bool) -> None:
        self.kind, self._mic = kind, mic

    def available(self) -> bool:
        return True

    def enumerate(self) -> list:
        return []

    def open(self, config):
        return _Stream(config, self._mic)


#: Constant microphone audio. The other sources peak at 0.2, so any shared sample above
#: 0.25 is microphone audio.
MIC_LEVEL = 0.3456


def _switch_run(share_mic: bool, rounds: int) -> tuple[int, int]:
    """Switch mic, playback, mic, bridge through the real CaptureEngine while the
    analysis thread publishes. Returns (samples above 0.25 published, how many frames
    carried a wave at all)."""
    def device(kind, loopback, key):
        return DeviceInfo(backend=kind, key=key, name=key, host_api="h", channels=1,
                          default_sample_rate=RATE, is_loopback=loopback)

    mic = device(BackendKind.PORTAUDIO, False, "mic")
    playback = device(BackendKind.LOOPBACK, True, "playback")
    bridge = device(BackendKind.BRIDGE, False, "bridge")
    from ascolta.core.devices import DeviceRegistry

    registry = DeviceRegistry(backends=[
        _Backend(BackendKind.PORTAUDIO, True),
        _Backend(BackendKind.LOOPBACK, False),
        _Backend(BackendKind.BRIDGE, False),
    ])
    engine = capture_engine.CaptureEngine(registry)
    analysis = AnalysisEngine(engine.analysis_ring, bands=31, fft_size=4096)
    analysis.ears_name = block_name("sw" + ("t" if share_mic else "f"))
    analysis.ears_enabled = True
    analysis.ears_share_mic_wave = share_mic
    leaks = {"loud": 0, "waves": 0}
    original = ears_wire.EarsPublisher.publish

    def spy(self, snapshot):
        if snapshot.wave.size:
            leaks["waves"] += 1
            if float(snapshot.wave.max()) > 0.25:
                leaks["loud"] += 1
        return original(self, snapshot)

    ears_wire.EarsPublisher.publish = spy
    analysis.start()
    try:
        for i in range(rounds):
            for target in (mic, playback, mic, bridge):
                engine.start_monitoring(target, RATE, 1, block_size=256)
                time.sleep(0.05 + (i % 5) * 0.02)
        engine.stop_monitoring()
    finally:
        ears_wire.EarsPublisher.publish = original
        analysis.stop()
        analysis.join(timeout=3.0)
    return leaks["loud"], leaks["waves"]


def test_device_switch_privacy() -> None:
    print("\n[switching devices never lets microphone audio out]")
    loud, waves = _switch_run(share_mic=False, rounds=15)
    check("box unticked, 60 switches: no microphone sample was published",
          loud == 0 and waves > 0, f"{loud} leaked, {waves} frames with a wave")
    loud, waves = _switch_run(share_mic=True, rounds=8)
    check("box ticked (the control): microphone samples are published",
          loud > 0, f"{loud} frames")


# ---------------------------------- detail withheld from microphones and line inputs


def _loud_noise_feed(ring: AnalysisRing, stop: threading.Event) -> None:
    """Noisy, changing audio at 256-sample blocks in real time (4x the default block rate)."""
    rng = np.random.default_rng(7)
    started = time.perf_counter()
    position = 0
    while not stop.is_set():
        t = (np.arange(256) + position) / RATE
        block = 0.2 * np.sin(2 * np.pi * 440 * t) + 0.05 * rng.standard_normal(256)
        ring.write(block.astype(np.float32))
        position += 256
        delay = started + position / RATE - time.perf_counter()
        if delay > 0:
            time.sleep(delay)


def _privacy_run(kind: str, share_mic: bool, seconds: float = 3.0):
    """Run the analysis thread on one kind of source. Returns (publishes a second, the
    largest spectrum and wave value any reader saw, the flag, whether anything else
    (level, notes) was published, frames read)."""
    name = block_name("pv" + kind[:2] + ("t" if share_mic else "f"))
    ring = AnalysisRing(RATE * 12)
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring, bands=31, fft_size=4096)
    engine.ears_name = name
    engine.ears_enabled = True
    engine.ears_share_mic_wave = share_mic
    ring.set_source(kind)
    stamps: list[float] = []
    original = ears_wire.EarsPublisher.publish

    def counting(self, snapshot):
        stamps.append(time.monotonic())
        return original(self, snapshot)

    ears_wire.EarsPublisher.publish = counting
    stop_feed = threading.Event()
    feeder = threading.Thread(target=_loud_noise_feed, args=(ring, stop_feed), daemon=True)
    reader = ears_wire.EarsReader(name)
    seen = {"spectrum": 0.0, "db": 0.0, "peaks": 0.0, "wave": 0.0, "flag": None,
            "rms": None, "reads": 0}
    engine.start()
    feeder.start()
    try:
        end = time.monotonic() + seconds
        time.sleep(1.0)
        while time.monotonic() < end:
            frame = reader.read()
            if frame is not None and reader.on:
                seen["reads"] += 1
                seen["spectrum"] = max(seen["spectrum"], float(np.abs(frame.spectrum).max(initial=0.0)))
                seen["peaks"] = max(seen["peaks"], float(np.abs(frame.spectrum_peaks).max(initial=0.0)))
                seen["db"] = max(seen["db"], float(np.abs(frame.spectrum_db).max(initial=0.0)))
                seen["wave"] = max(seen["wave"], float(np.abs(frame.wave).max(initial=0.0)))
                seen["flag"] = frame.detail_withheld
                seen["rms"] = frame.rms_db
            time.sleep(0.01)
    finally:
        ears_wire.EarsPublisher.publish = original
        stop_feed.set()
        engine.stop()
        engine.join(timeout=3.0)
        feeder.join(timeout=2.0)
        reader.close()
    window = [s for s in stamps if s >= stamps[0] + 1.0] if stamps else []
    rate = (len(window) - 1) / (window[-1] - window[0]) if len(window) > 2 else 0.0
    return rate, seen


def test_detail_withheld() -> None:
    print("\n[microphones and line inputs: no spectrum, no wave, a few times a second]")
    rate, seen = _privacy_run(SOURCE_INPUT, share_mic=False)
    check("input, box unticked: the spectrum fields read zero",
          seen["reads"] > 3 and seen["spectrum"] == 0.0 and seen["peaks"] == 0.0
          and seen["db"] == 0.0, f"{seen}")
    check("input, box unticked: the wave reads zero", seen["wave"] == 0.0, f"{seen['wave']}")
    check("input, box unticked: the 'detail withheld' flag is set", seen["flag"] is True)
    check("input, box unticked: level still goes out (not the -120 floor)",
          seen["rms"] is not None and seen["rms"] > -100.0, f"{seen['rms']}")
    check("input, box unticked: at most 4 publishes a second (with slack)",
          0.5 < rate <= 4.6, f"{rate:.1f} a second")
    rate, seen = _privacy_run(SOURCE_INPUT, share_mic=True)
    check("input, box ticked: full detail, flag clear",
          seen["spectrum"] > 0.0 and seen["db"] > 0.0 and seen["wave"] > 0.0
          and seen["flag"] is False, f"{seen}")
    check("input, box ticked: the full rate (30+ a second)", rate > 30.0, f"{rate:.0f} a second")
    for kind in (SOURCE_LOOPBACK, SOURCE_BRIDGE):
        rate, seen = _privacy_run(kind, share_mic=False)
        check(f"{kind}, box unticked: unaffected (detail, wave, flag clear, full rate)",
              seen["spectrum"] > 0.0 and seen["wave"] > 0.0 and seen["flag"] is False
              and rate > 30.0, f"{seen} {rate:.0f} a second")



# ------------------------------- consent changes and switches between tick and share


def _manual_engine(tag: str, kind: str):
    """An analysis engine driven by hand (`_tick`, `_share`): no thread, no timing."""
    ring = AnalysisRing(RATE * 4)
    ring.sample_rate = float(RATE)
    ring.set_source(kind)
    engine = AnalysisEngine(ring, bands=31, fft_size=4096)
    engine.ears_name = block_name(tag)
    return ring, engine


def _tone_block(frequency: float, position: int, size: int = 1024) -> np.ndarray:
    t = (np.arange(size) + position) / RATE
    return (0.3 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)


def test_withheld_has_no_bands() -> None:
    print("\n[a withheld record has no bands, so a reader that ignores bit 5 sees none]")
    name = block_name("nb")
    publisher = ears_wire.EarsPublisher(name)
    reader = ears_wire.EarsReader(name)
    try:
        snap = dataclasses.replace(known_snapshot(), detail_withheld=True)
        publisher.publish(snap)
        frame = reader.read()
        check("withheld: n_bands is 0 and the band arrays are empty",
              frame is not None and frame.detail_withheld and frame.n_bands == 0
              and frame.spectrum.size == 0 and frame.band_centres.size == 0,
              str(None if frame is None else frame.n_bands))
        publisher.publish(known_snapshot())
        frame = reader.read()
        check("not withheld: the bands are back", frame is not None and frame.n_bands == 31)
    finally:
        reader.close()
        publisher.close()


def test_switch_leaves_no_spectrum_residue() -> None:
    print("\n[after a switch from a microphone, no microphone spectrum goes out]")
    ring, engine = _manual_engine("sr", SOURCE_INPUT)
    engine.ears_enabled = True
    reader = ears_wire.EarsReader(engine.ears_name)
    position = 0
    try:
        for _ in range(60):  # the microphone: 3 kHz, box unticked
            ring.write(_tone_block(3000, position)); position += 1024
            engine._tick(); engine._share()
        ring.forget()
        ring.set_source(SOURCE_LOOPBACK)  # what CaptureEngine does on a switch
        worst = 0.0
        full = 0
        last = -1
        for _ in range(30):
            ring.write(_tone_block(200, position)); position += 1024
            engine._tick(); engine._share()
            frame = reader.read()
            if frame is None or frame.frame == last or frame.detail_withheld:
                continue
            last = frame.frame
            full += 1
            k = int(np.argmin(np.abs(frame.band_centres - 3000)))
            worst = max(worst, float(frame.spectrum[k]), float(frame.spectrum_peaks[k]))
        check("the first full-detail records carry no 3 kHz from the microphone",
              full > 5 and worst < 0.05, f"{full} records, worst 3 kHz level {worst:.3f}")
    finally:
        reader.close()
        engine._close_ears()


def test_consent_between_tick_and_share() -> None:
    print("\n[consent changing between the analysis tick and the publish]")
    rng = np.random.default_rng(0)

    def noise() -> np.ndarray:
        return (0.1 * rng.standard_normal(1024)).astype(np.float32)

    # Sharing switched on after a microphone snapshot was made with it off.
    ring, engine = _manual_engine("ca", SOURCE_INPUT)
    reader = ears_wire.EarsReader(engine.ears_name)
    try:
        for _ in range(20):
            ring.write(noise()); engine._tick(); engine._share()
        ring.write(noise())
        engine._tick()  # sharing is still off
        engine.ears_enabled = True  # the UI thread, between _tick and _share
        engine._share()
        frame = reader.read()
        check("a snapshot made with sharing off goes out withheld, with no bands",
              frame is not None and frame.detail_withheld
              and not np.any(frame.spectrum) and not np.any(frame.spectrum_db),
              "no record" if frame is None else
              f"withheld {frame.detail_withheld}, spectrum max {float(np.abs(frame.spectrum).max(initial=0.0)):.2f}")
    finally:
        reader.close()
        engine._close_ears()

    # The microphone box unticked after a full-detail snapshot with samples was made.
    ring, engine = _manual_engine("cb", SOURCE_INPUT)
    engine.ears_enabled = True
    engine.ears_share_mic_wave = True
    reader = ears_wire.EarsReader(engine.ears_name)
    try:
        for _ in range(20):
            ring.write(noise()); engine._tick(); engine._share()
        before = reader.read()
        ring.write(noise())
        engine._tick()
        made = engine.latest()
        engine.ears_share_mic_wave = False  # the user unticks it
        engine._ears_last_publish = 0.0  # let a withheld record through the 4 a second limit
        engine._share()
        frame = reader.read()
        check("the snapshot really carried samples (the test is live)", made.wave.size == 1024)
        check("after the untick, that snapshot's samples and spectrum do not go out",
              frame is not None and before is not None and frame.frame > before.frame
              and frame.detail_withheld
              and not np.any(frame.wave) and not np.any(frame.spectrum),
              "no record" if frame is None else
              f"frame {frame.frame}, withheld {frame.detail_withheld}, wave max "
              f"{float(np.abs(frame.wave).max(initial=0.0)):.3f}")
    finally:
        reader.close()
        engine._close_ears()

# ------------------------------------------- two producers must never share one seqlock

_SECOND_PRODUCER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from ascolta.core import ears_wire
from ascolta.dsp.analyzer import AnalysisSnapshot
p = ears_wire.EarsPublisher(sys.argv[2])
print(os.getpid(), flush=True)  # a venv launcher has another pid than Popen.pid
s = AnalysisSnapshot(active=True)
end = time.monotonic() + float(sys.argv[3])
while time.monotonic() < end:
    p.publish(s)
    time.sleep(0.02)
p.close()
"""


def test_publish_checks_its_pid() -> None:
    print("\n[a publisher never writes into a block another process has claimed]")
    name = block_name("pp")
    publisher = ears_wire.EarsPublisher(name)
    held = shared_memory.SharedMemory(name=name)
    try:
        publisher.publish(known_snapshot())
        before = struct.unpack_from("<Q", held.buf, 16)[0]
        struct.pack_into("<I", held.buf, 32, os.getpid() + 1000)  # someone else's pid
        record_before = bytes(held.buf[64:128])
        publisher.publish(known_snapshot())
        after = struct.unpack_from("<Q", held.buf, 16)[0]
        check("the header's pid is not ours: nothing is written", before == after
              and bytes(held.buf[64:128]) == record_before, f"{before} -> {after}")
        check("and the publisher knows it lost the block", publisher.lost)
        publisher.close()  # must not zero the other producer's block either
        check("closing a lost publisher leaves the other's running flag alone",
              struct.unpack_from("<I", held.buf, 36)[0] & 1 == 1)
    finally:
        held.close()


def test_two_writers() -> None:
    print("\n[capture stopped past ABANDONED_MS, a second Ascolta claims, the first resumes]")
    name = block_name("tw")
    ring = AnalysisRing(RATE * 12)
    ring.sample_rate = float(RATE)
    engine = AnalysisEngine(ring, bands=31, fft_size=4096)
    engine.ears_name = name
    engine.ears_enabled = True
    ring.set_source(SOURCE_LOOPBACK)
    ours = {"after_claim": 0}
    claimed = threading.Event()
    original = ears_wire.EarsPublisher.publish

    def counting(self, snapshot):
        if claimed.is_set():
            ours["after_claim"] += 1
        return original(self, snapshot)

    ears_wire.EarsPublisher.publish = counting
    stop_feed = threading.Event()
    feeder = threading.Thread(target=_feed_tone, args=(ring, stop_feed), daemon=True)
    engine.start()
    feeder.start()
    watcher = ears_wire.EarsReader(name)  # holds the mapping, as a visualiser would
    second, second_pid = None, 0
    backwards, last, pids = 0, 0, set()
    shm = None

    def watch(seconds: float) -> None:
        nonlocal shm, backwards, last
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if shm is None:
                    shm = shared_memory.SharedMemory(name=name)
                seq = struct.unpack_from("<Q", shm.buf, 16)[0]
                if seq < last:
                    backwards += 1
                last = seq
                pid = struct.unpack_from("<I", shm.buf, 32)[0]
                if claimed.is_set():
                    pids.add(pid)
                elif second_pid and pid == second_pid:
                    claimed.set()
            except (FileNotFoundError, ValueError):
                pass
            time.sleep(0.001)

    try:
        watch(1.5)
        check("setup: the first producer is on", watcher.read() is not None and watcher.on)
        stop_feed.set()
        feeder.join(timeout=2.0)
        ring.set_source("")  # Stop pressed; the Ascolta stays open
        watch((ears_wire.ABANDONED_MS + 1000) / 1000.0)
        second = subprocess.Popen([sys.executable, "-c", _SECOND_PRODUCER, str(ROOT), name, "5"],
                                  stdout=subprocess.PIPE, text=True)
        second_pid = int(second.stdout.readline())  # printed once it holds the block
        for _ in range(100):  # until the second producer has claimed the block
            watch(0.1)
            if claimed.is_set():
                break
        check("setup: the second producer claimed the abandoned block", claimed.is_set())
        watch(1.0)
        stop_feed.clear()
        ring.set_source(SOURCE_LOOPBACK)  # capture resumes
        feeder = threading.Thread(target=_feed_tone, args=(ring, stop_feed), daemon=True)
        feeder.start()
        watch(3.0)
    finally:
        ears_wire.EarsPublisher.publish = original
        stop_feed.set()
        engine.stop()
        engine.join(timeout=3.0)
        feeder.join(timeout=2.0)
        if second is not None:
            second.wait(timeout=15)
        watcher.close()
        if shm is not None:
            shm.close()
    check("the sequence never went backwards", backwards == 0, f"{backwards} times")
    check("only the second producer's pid wrote after it claimed",
          bool(second_pid) and pids == {second_pid}, f"{pids} (second {second_pid})")
    check("the first producer wrote nothing after the claim", ours["after_claim"] == 0,
          f"{ours['after_claim']} publishes")


# ------------------------------------------------------ a recovery is not a consent


def test_settings_recovery() -> None:
    print("\n[a settings recovery never brings the microphone box back on]")
    import json
    import tempfile
    from ascolta.utils.settings import SettingsManager

    folder = Path(tempfile.mkdtemp())
    path = folder / "settings.json"
    manager = SettingsManager(path)
    manager.analysis.share_mic_wave = True
    manager.save()
    manager.analysis.share_mic_wave = False
    manager.save()
    backup = json.loads((folder / "settings.json.bak").read_text())
    check("setup: the backup still holds the ticked box",
          backup["settings"]["analysis"]["share_mic_wave"] is True)
    check("a healthy file keeps its answer", SettingsManager(path).analysis.share_mic_wave is False)
    manager.analysis.share_mic_wave = True
    manager.save()
    check("and a ticked box is kept on a normal load",
          SettingsManager(path).analysis.share_mic_wave is True)
    manager.analysis.share_mic_wave = False
    manager.save()
    path.write_text("{ damaged")
    check("damaged file, loaded from the backup: the box is off",
          SettingsManager(path).analysis.share_mic_wave is False)
    path.write_text(json.dumps({"settings": "not an object"}))
    check("a file of the wrong shape, set aside: the box is off",
          SettingsManager(path).analysis.share_mic_wave is False)

def engine_retry_seconds() -> float:
    from ascolta.dsp import analyzer
    return analyzer.EARS_RETRY_SECONDS


def main() -> int:
    test_layout()
    test_chord_table()
    test_round_trip()
    test_bands_and_notes()
    test_seqlock()
    test_staleness()
    test_takeover()
    test_capture_engine_stamps()
    test_rms_floor()
    test_close_clears_the_block()
    test_claim_and_abandon()
    test_merge_cost()
    test_settings_recovery()
    test_device_switch_privacy()
    test_detail_withheld()
    test_withheld_has_no_bands()
    test_switch_leaves_no_spectrum_residue()
    test_consent_between_tick_and_share()
    test_publish_checks_its_pid()
    test_two_writers()
    test_capture_stops()
    test_publish_only_new_audio()
    test_analysis_thread()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILURES'}")
    for label in failures:
        print(f"  - {label}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
