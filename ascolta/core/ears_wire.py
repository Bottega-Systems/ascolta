"""The Ears wire, version 1: Ascolta's live analysis, shared with other apps.

Ascolta is the ears. Once per analysis tick the DSP thread copies its latest
`AnalysisSnapshot` into one named block of shared memory, and any number of other
programs on the same machine (visualisers, lighting, games) read it from there. The
block holds the *latest* snapshot only, not a history: a reader that falls behind just
sees a newer one. Nothing leaves the machine. The only raw audio in it is the last 1,024
mono samples, for drawing an oscilloscope.

A record goes out once per new capture block: about 47 a second at the default 1,024-sample
block at 48 kHz, more with smaller blocks. The wave windows therefore overlap, and together
they are the whole sound, only for blocks of 1,024 samples or fewer; with a bigger block
the windows leave gaps. The band levels at that rate are audio too, in a coarser form, and
a noise vocoder driven by them from a microphone follows speech (a reviewer measured an
envelope correlation of 0.85 with the speech; the sound is a rough, buzzy copy, and how
understandable it is has not been measured).

So for the sources where the user has not agreed otherwise, detail is withheld. When the
source is a microphone or line input (anything that is not the PC's own playback or the DAW
bridge) and the user has not ticked "Share sound detail from microphones and line inputs",
the producer sets record flag bit 5 ("detail withheld for privacy"), writes n_bands as 0 and every per-band
field (spectrum, spectrum_peaks, spectrum_db, band_centres) and the wave as zeros, and
publishes at most 4 records a second. Key, chord, tempo, notes, chroma and level still go
out, a few times a second. A reader should treat bit 5 as "this is a slow, coarse feed"
and not as an error.

The layout is fixed. Little-endian throughout; floats are IEEE-754 f32 unless marked:

    header, offset 0, 64 bytes
    0    4 bytes  magic, ASCII 'ASE1'
    4    u32      version, 1
    8    u32      header size, 64 (a newer producer may grow it: the record starts here)
    12   u32      record size, 4896 (readers refuse a smaller one)
    16   u64      sequence: odd while the record is being written, even when whole
    24   u64      heartbeat, producer wall clock in Unix ms, written on every publish
    32   u32      producer pid
    36   u32      flags, bit 0: producer running
    40   24 bytes reserved, zero

    record, offset <header size>, 4896 bytes (offsets from the record's start)
    0    f64      timestamp (producer monotonic seconds)
    8    u64      frame, count of snapshots published by this producer
    16   u32      sample rate
    20   u32      flags: bit 0 active, 1 silent, 2 tempo locked, 3 key is minor,
                  4 wave_shared (the wave below holds real samples),
                  5 detail_withheld (a microphone or line input, not shared by the
                  user: n_bands is 0, spectrum, peaks, dB, band_centres and wave are
                  zero, and records come at most 4 a second)
    24   f32      rms_db (-120 when silent; never lower)
    28   f32      tuning_cents
    32   f32      cpu_ms
    36   u32      n_bands, valid slots, at most 32 (31 by default; 0 when detail is
                  withheld; a larger band
                  setting is merged down by summing neighbours' power, never cut)
    40   f32x32   spectrum, 0..1 display level with ballistics
    168  f32x32   spectrum_peaks
    296  f32x32   spectrum_db
    424  f32x32   band_centres, Hz
    552  f32x12   chroma, C first
    600  f32      tempo_bpm (0 when unknown)
    604  f32      tempo_confidence
    608  f32      beat_phase, 0..1 within the beat
    612  f32      beat_period, seconds
    616  i32      key_tonic, pitch class 0..11, -1 none
    620  f32      key_correlation
    624  f32      key_confidence
    632  i32      chord_root, -1 none
    636  i32      chord_bass, -1 none
    640  i32      chord_template, index into CHORD_TABLE below, -1 none
    644  f32      chord_score
    648  f32      chord_confidence
    656  u32      n_notes, 0..8 (the 8 strongest, ordered by midi ascending)
    664  8 x 16   notes: i32 midi, f32 frequency Hz, f32 cents, f32 strength 0..1
    792  u32      wave_len, 1024
    800  f32x1024 wave: the last 1,024 mono samples the analysis saw, after the
                  preamp, oldest first. Filled only for the PC's own playback
                  (loopback), the DAW bridge, or a microphone when the user switched
                  on "Share sound detail from microphones and line inputs"; otherwise
                  zeros, and flag bit 4 clear

Everything not listed is padding and stays zero. Changing any offset is a new version
('ASE2'), never an edit to this one.

Publishing is a seqlock, so the producer never waits for a reader. The producer makes
the sequence odd, writes the record, writes the heartbeat, and makes the sequence even.
A reader reads the sequence (odd: try again), copies the record, reads the sequence
again (changed: the copy may be torn, try again), and treats a heartbeat older than
1,000 ms, or a missing block, as the ears being off. (Rebuilding the analysis for a new
tuning reference can pause publishing for most of a second at 96 or 192 kHz.)

Memory ordering. A native reader should load the sequence with acquire semantics and
fence between the copy and the second load. CPython has no fences; the producer here
relies on x86-64 keeping stores in program order (TSO). An ARM build must revisit that.

The sequence, heartbeat and flags are stored through numpy views, one aligned 8- or
4-byte store each, never with `struct.pack_into`: that zeroes its target before writing
it, so a reader could see the sequence pass through 0, an even number, mid-write and
accept a torn copy. tools/test_ears_wire.py caught exactly that, 4 times in 700,000.

On Windows a named mapping lives for as long as anyone holds a handle to it, so a
reader can keep the block of a crashed Ascolta alive. A new producer therefore takes
over an existing block when its owner is gone (dead pid, or the running flag clear),
and leaves it alone while another live Ascolta owns it.

One writer at a time. A producer whose capture has stopped for about 1.5 s closes its
publisher (record zeroed, running flag cleared) and claims the block again when audio
resumes, so it never sits on a silent block that a second Ascolta may take after
ABANDONED_MS. And `publish` checks that the header's pid is still its own before every
write: if another process has claimed the block it stops, rather than write into it.
"""

from __future__ import annotations

import os
import struct
import sys
import time
from dataclasses import dataclass
from multiprocessing import shared_memory

import numpy as np

from ..logging_setup import get_logger

log = get_logger("ears")

BLOCK_NAME = "AscoltaEars"
MAGIC = b"ASE1"
VERSION = 1
HEADER_SIZE = 64
RECORD_SIZE = 4896
TOTAL_SIZE = HEADER_SIZE + RECORD_SIZE  # 4,960 bytes

#: A heartbeat older than this means the ears are off: draw from silence.
STALE_MS = 1000
#: A block whose heartbeat is older than this is abandoned, even if its pid lives.
ABANDONED_MS = 5000

BAND_SLOTS = 32
CHROMA_SLOTS = 12
NOTE_SLOTS = 8
WAVE_LEN = 1024

HEADER_FLAG_RUNNING = 1 << 0

FLAG_ACTIVE = 1 << 0
FLAG_SILENT = 1 << 1
FLAG_TEMPO_LOCKED = 1 << 2
FLAG_KEY_MINOR = 1 << 3
FLAG_WAVE_SHARED = 1 << 4
FLAG_DETAIL_WITHHELD = 1 << 5

# magic, version, header_size, record_size, sequence, heartbeat_ms, pid, flags
_HEADER = struct.Struct("<4sIIIQQII")
_SEQUENCE_OFFSET = 16
_HEARTBEAT_OFFSET = 24
_FLAGS_OFFSET = 36

#: The record, field by field, at the offsets above. The dtype *is* the layout.
NOTE_DTYPE = np.dtype(
    [("midi", "<i4"), ("frequency", "<f4"), ("cents", "<f4"), ("strength", "<f4")]
)
RECORD_DTYPE = np.dtype(
    {
        "names": [
            "timestamp", "frame", "sample_rate", "flags", "rms_db", "tuning_cents",
            "cpu_ms", "n_bands", "spectrum", "spectrum_peaks", "spectrum_db",
            "band_centres", "chroma", "tempo_bpm", "tempo_confidence", "beat_phase",
            "beat_period", "key_tonic", "key_correlation", "key_confidence",
            "chord_root", "chord_bass", "chord_template", "chord_score",
            "chord_confidence", "n_notes", "notes", "wave_len", "wave",
        ],
        "formats": [
            "<f8", "<u8", "<u4", "<u4", "<f4", "<f4",
            "<f4", "<u4", ("<f4", BAND_SLOTS), ("<f4", BAND_SLOTS), ("<f4", BAND_SLOTS),
            ("<f4", BAND_SLOTS), ("<f4", CHROMA_SLOTS), "<f4", "<f4", "<f4",
            "<f4", "<i4", "<f4", "<f4",
            "<i4", "<i4", "<i4", "<f4",
            "<f4", "<u4", (NOTE_DTYPE, NOTE_SLOTS), "<u4", ("<f4", WAVE_LEN),
        ],
        "offsets": [
            0, 8, 16, 20, 24, 28,
            32, 36, 40, 168, 296,
            424, 552, 600, 604, 608,
            612, 616, 620, 624,
            632, 636, 640, 644,
            648, 656, 664, 792, 800,
        ],
        "itemsize": RECORD_SIZE,
    }
)

#: The chord templates, in wire order: (suffix, intervals from the root). The order is
#: part of the format; `chord_template` indexes this table. It must match
#: `ascolta.dsp.chords.CHORD_TEMPLATES`, and tools/test_ears_wire.py checks that it does.
CHORD_TABLE: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("", (0, 4, 7)),
    ("m", (0, 3, 7)),
    ("5", (0, 7)),
    ("7", (0, 4, 7, 10)),
    ("m7", (0, 3, 7, 10)),
    ("maj7", (0, 4, 7, 11)),
    ("m(maj7)", (0, 3, 7, 11)),
    ("6", (0, 4, 7, 9)),
    ("m6", (0, 3, 7, 9)),
    ("sus2", (0, 2, 7)),
    ("sus4", (0, 5, 7)),
    ("7sus4", (0, 5, 7, 10)),
    ("dim", (0, 3, 6)),
    ("dim7", (0, 3, 6, 9)),
    ("m7b5", (0, 3, 6, 10)),
    ("aug", (0, 4, 8)),
    ("add9", (0, 2, 4, 7)),
    ("m(add9)", (0, 2, 3, 7)),
    ("9", (0, 2, 4, 7, 10)),
    ("m9", (0, 2, 3, 7, 10)),
    ("maj9", (0, 2, 4, 7, 11)),
    ("11", (0, 2, 4, 5, 7, 10)),
    ("13", (0, 2, 4, 7, 9, 10)),
)
_TEMPLATE_INDEX = {suffix: index for index, (suffix, _) in enumerate(CHORD_TABLE)}


def chord_template_index(suffix: str) -> int:
    """Wire index of a chord suffix, or -1 if the table has no such chord."""
    return _TEMPLATE_INDEX.get(suffix, -1)


_RUN_BOUNDS: dict[int, tuple[np.ndarray, np.ndarray]] = {}


def _run_bounds(n: int) -> tuple[np.ndarray, np.ndarray]:
    """Start index and size of each of the 32 runs for n bands, worked out once."""
    bounds = _RUN_BOUNDS.get(n)
    if bounds is None:
        sizes = np.array([len(r) for r in np.array_split(np.arange(n), BAND_SLOTS)])
        starts = np.concatenate(([0], np.cumsum(sizes)[:-1]))
        bounds = _RUN_BOUNDS[n] = (starts, sizes.astype(np.float64))
    return bounds


def merge_bands(level, peaks, db, centres):
    """Fit any number of bands into the wire's 32 slots, across the whole range.

    Up to 32 bands pass through. More are split into 32 runs of neighbours (sizes
    differ by at most one): dB by summing the run's power, the 0..1 levels and peak
    holds by the run's loudest, the centre as the geometric mean of the run's centres.
    """
    n = min(len(level), len(peaks), len(db), len(centres))
    level, peaks = np.asarray(level[:n], np.float32), np.asarray(peaks[:n], np.float32)
    db, centres = np.asarray(db[:n], np.float64), np.asarray(centres[:n], np.float64)
    if n <= BAND_SLOTS:
        return level, peaks, db.astype(np.float32), centres.astype(np.float32)
    starts, sizes = _run_bounds(n)
    power = np.power(10.0, db / 10.0)
    merged_db = 10.0 * np.log10(np.maximum(np.add.reduceat(power, starts), 1e-30))
    merged_centres = np.exp(
        np.add.reduceat(np.log(np.maximum(centres, 1e-9)), starts) / sizes)
    return (
        np.maximum.reduceat(level, starts),
        np.maximum.reduceat(peaks, starts),
        merged_db.astype(np.float32),
        merged_centres.astype(np.float32),
    )


def _now_ms() -> int:
    return int(time.time() * 1000.0)


def _pid_alive(pid: int) -> bool:
    """Whether a process with this id is running. Errs towards "alive"."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            # Access denied means it exists; anything else means it does not.
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _u64_view(buf, offset: int) -> np.ndarray:
    return np.ndarray((1,), dtype="<u8", buffer=buf, offset=offset)


class EarsBusy(RuntimeError):
    """Another live producer owns the block."""


# --------------------------------------------------------------------------- writer


class EarsPublisher:
    """Owns the block and publishes snapshots into it. One per process, one thread.

    `publish` is called from the analysis thread only; it never waits for a reader.
    Construction raises `EarsBusy` if another live Ascolta already publishes, and
    `OSError` if the block cannot be created at all.
    """

    def __init__(self, name: str = BLOCK_NAME) -> None:
        self.name = name
        self._shm = self._acquire(name)
        self._buf = self._shm.buf
        self._record = np.zeros(1, dtype=RECORD_DTYPE)
        self._bytes = self._record.view(np.uint8)
        self.frames = 0
        existing = struct.unpack_from("<Q", self._buf, _SEQUENCE_OFFSET)[0]
        # A taken-over block keeps counting up, so no reader sees the sequence repeat.
        self._sequence = existing + (existing & 1)
        # Heartbeat 0 until the first publish: until then a reader must not take
        # whatever record is in the block (a dead producer's last one, perhaps torn)
        # for a fresh frame. The running flag is set at once, so a second Ascolta
        # starting in the same moment finds the block claimed and gets EarsBusy.
        _HEADER.pack_into(
            self._buf, 0, MAGIC, VERSION, HEADER_SIZE, RECORD_SIZE,
            self._sequence, 0, os.getpid(), HEADER_FLAG_RUNNING,
        )
        self._buf[40:HEADER_SIZE] = bytes(HEADER_SIZE - 40)
        # Single-store views over the fields a reader polls (see the module notes).
        self._seq_view = _u64_view(self._buf, _SEQUENCE_OFFSET)
        self._beat_view = _u64_view(self._buf, _HEARTBEAT_OFFSET)
        self._flags_view = np.ndarray((1,), dtype="<u4", buffer=self._buf, offset=_FLAGS_OFFSET)

    @staticmethod
    def _acquire(name: str) -> shared_memory.SharedMemory:
        try:
            return shared_memory.SharedMemory(name=name, create=True, size=TOTAL_SIZE)
        except FileExistsError:
            pass
        # The block exists: either another Ascolta is publishing, or a reader is still
        # holding the block of one that crashed or quit.
        shm = shared_memory.SharedMemory(name=name)
        try:
            if shm.size < TOTAL_SIZE:
                raise OSError(f"{name} exists but is only {shm.size} bytes")
            magic, _v, _h, _r, _seq, beat, pid, flags = _HEADER.unpack_from(shm.buf, 0)
            # A producer that has published but stopped beating long ago is gone too,
            # whatever its pid says: Windows reuses pids, and a crashed Ascolta's pid
            # may now be some other program's. (Heartbeat 0 is a producer that has
            # claimed the block and not published yet: that one is live.)
            gone = beat != 0 and _now_ms() - beat > ABANDONED_MS
            owned = (
                magic == MAGIC
                and flags & HEADER_FLAG_RUNNING
                and pid != os.getpid()
                and not gone
                and _pid_alive(pid)
            )
            if owned:
                raise EarsBusy(f"{name} is published by process {pid}")
            log.info("Taking over the Ears block left by process %d", pid)
            return shm
        except BaseException:
            shm.close()
            raise

    #: True once another process has claimed the block under us: we write nothing more.
    lost = False

    def _still_ours(self) -> bool:
        if self.lost:
            return False
        if struct.unpack_from("<I", self._buf, 32)[0] != os.getpid():
            self.lost = True
            log.warning("Another process has taken the Ears block %s; not writing to it",
                        self.name)
            return False
        return True

    def publish(self, snapshot) -> None:
        """Write one `AnalysisSnapshot` into the block, under the seqlock.

        Writes nothing, and sets `lost`, if the header's pid is no longer ours: another
        producer owns the block now, and two writers on one seqlock tear every read.
        """
        if not self._still_ours():
            return
        self.frames += 1
        self._pack(snapshot)
        self._sequence += 1  # odd: mid-write
        self._seq_view[0] = self._sequence
        self._buf[HEADER_SIZE:TOTAL_SIZE] = self._bytes
        self._beat_view[0] = _now_ms()
        self._sequence += 1  # even: whole
        self._seq_view[0] = self._sequence

    def _pack(self, s) -> None:
        self._bytes[:] = 0
        r = self._record[0]  # a view: writing its fields writes the record
        r["timestamp"] = s.timestamp
        r["frame"] = self.frames
        r["sample_rate"] = max(0, int(s.sample_rate))
        withheld = bool(getattr(s, "detail_withheld", False))
        wave = None if withheld else getattr(s, "wave", None)
        wave_shared = wave is not None and len(wave) > 0
        r["flags"] = (
            (FLAG_ACTIVE if s.active else 0)
            | (FLAG_SILENT if s.silent else 0)
            | (FLAG_TEMPO_LOCKED if s.tempo.locked else 0)
            | (FLAG_KEY_MINOR if s.key.is_minor else 0)
            | (FLAG_WAVE_SHARED if wave_shared else 0)
            | (FLAG_DETAIL_WITHHELD if withheld else 0)
        )
        r["rms_db"] = max(-120.0, float(s.rms_db))  # digital silence is -240 upstream
        r["tuning_cents"] = s.tuning_cents
        r["cpu_ms"] = s.cpu_ms

        level, peaks, db, centres = merge_bands(
            s.spectrum, s.spectrum_peaks, s.spectrum_db, s.band_centres)
        n = len(db)
        if not withheld:  # withheld: no bands at all, n_bands 0 and every band field zero
            r["n_bands"] = n
            r["spectrum"][:n] = level
            r["spectrum_peaks"][:n] = peaks
            r["spectrum_db"][:n] = db
            r["band_centres"][:n] = centres
        chroma = np.asarray(s.chroma)
        if chroma.size == CHROMA_SLOTS:
            r["chroma"][:] = chroma

        r["tempo_bpm"] = s.tempo.bpm
        r["tempo_confidence"] = s.tempo.confidence
        r["beat_phase"] = s.tempo.beat_phase
        r["beat_period"] = s.tempo.beat_period

        r["key_tonic"] = s.key.tonic
        r["key_correlation"] = s.key.correlation
        r["key_confidence"] = s.key.confidence

        chord = s.chord
        r["chord_root"] = chord.root
        r["chord_bass"] = chord.bass
        r["chord_template"] = chord_template_index(chord.suffix) if chord.root >= 0 else -1
        r["chord_score"] = chord.score
        r["chord_confidence"] = chord.confidence

        notes = s.notes
        if len(notes) > NOTE_SLOTS:
            notes = sorted(notes, key=lambda note: note.strength, reverse=True)[:NOTE_SLOTS]
        notes = sorted(notes, key=lambda note: note.midi)
        r["n_notes"] = len(notes)
        for slot, note in enumerate(notes):
            r["notes"][slot] = (note.midi, note.frequency, note.cents, note.strength)

        if wave_shared:
            tail = np.asarray(wave, dtype=np.float32)[-WAVE_LEN:]
            r["wave"][WAVE_LEN - len(tail):] = tail
        r["wave_len"] = WAVE_LEN

    def close(self) -> None:
        """Mark the producer gone and let the block go. Safe to call twice."""
        shm, self._shm = self._shm, None
        if shm is None:
            return
        try:
            if not self._still_ours():
                raise OSError("the block is another producer's now")
            # Under the seqlock, so a reader that re-reads the header only when the
            # sequence moves still sees the producer go.
            self._sequence += 1
            self._seq_view[0] = self._sequence
            self._flags_view[0] = 0
            # Nothing of the last frame stays for a reader that keeps the mapping:
            # least of all microphone samples, if the user has just switched them off.
            self._buf[HEADER_SIZE:TOTAL_SIZE] = bytes(RECORD_SIZE)
            self._sequence += 1
            self._seq_view[0] = self._sequence
        except Exception:
            pass
        # The views export the buffer; they must go before the block can close.
        self._seq_view = self._beat_view = self._flags_view = None
        self._buf = None
        try:
            shm.close()
        except Exception:
            pass
        try:
            # A no-op on Windows (the mapping goes when its last handle closes); on
            # other systems it removes the name.
            shm.unlink()
        except Exception:
            pass


# --------------------------------------------------------------------------- reader


@dataclass(frozen=True)
class EarsNote:
    midi: int
    frequency: float
    cents: float
    strength: float


@dataclass(frozen=True)
class EarsFrame:
    """One whole record, as read from the wire."""

    sequence: int
    heartbeat_ms: int
    producer_pid: int
    producer_running: bool
    timestamp: float
    frame: int
    sample_rate: int
    active: bool
    silent: bool
    tempo_locked: bool
    key_is_minor: bool
    wave_shared: bool
    detail_withheld: bool
    rms_db: float
    tuning_cents: float
    cpu_ms: float
    n_bands: int
    spectrum: np.ndarray
    spectrum_peaks: np.ndarray
    spectrum_db: np.ndarray
    band_centres: np.ndarray
    chroma: np.ndarray
    tempo_bpm: float
    tempo_confidence: float
    beat_phase: float
    beat_period: float
    key_tonic: int
    key_correlation: float
    key_confidence: float
    chord_root: int
    chord_bass: int
    chord_template: int
    chord_score: float
    chord_confidence: float
    notes: tuple[EarsNote, ...]
    wave: np.ndarray

    @property
    def chord_suffix(self) -> str:
        if 0 <= self.chord_template < len(CHORD_TABLE):
            return CHORD_TABLE[self.chord_template][0]
        return ""

    def age_ms(self, now_ms: int | None = None) -> int:
        return (_now_ms() if now_ms is None else now_ms) - self.heartbeat_ms

    def is_stale(self, now_ms: int | None = None) -> bool:
        return self.age_ms(now_ms) > STALE_MS


def decode_record(raw: bytes | bytearray | memoryview, sequence: int = 0,
                  heartbeat_ms: int = 0, pid: int = 0, running: bool = True) -> EarsFrame:
    r = np.frombuffer(bytes(raw[:RECORD_SIZE]), dtype=RECORD_DTYPE, count=1)[0]
    flags = int(r["flags"])
    n_bands = min(int(r["n_bands"]), BAND_SLOTS)
    n_notes = min(int(r["n_notes"]), NOTE_SLOTS)
    wave_len = min(int(r["wave_len"]), WAVE_LEN)
    return EarsFrame(
        sequence=sequence,
        heartbeat_ms=heartbeat_ms,
        producer_pid=pid,
        producer_running=running,
        timestamp=float(r["timestamp"]),
        frame=int(r["frame"]),
        sample_rate=int(r["sample_rate"]),
        active=bool(flags & FLAG_ACTIVE),
        silent=bool(flags & FLAG_SILENT),
        tempo_locked=bool(flags & FLAG_TEMPO_LOCKED),
        key_is_minor=bool(flags & FLAG_KEY_MINOR),
        wave_shared=bool(flags & FLAG_WAVE_SHARED),
        detail_withheld=bool(flags & FLAG_DETAIL_WITHHELD),
        rms_db=float(r["rms_db"]),
        tuning_cents=float(r["tuning_cents"]),
        cpu_ms=float(r["cpu_ms"]),
        n_bands=n_bands,
        spectrum=np.array(r["spectrum"][:n_bands]),
        spectrum_peaks=np.array(r["spectrum_peaks"][:n_bands]),
        spectrum_db=np.array(r["spectrum_db"][:n_bands]),
        band_centres=np.array(r["band_centres"][:n_bands]),
        chroma=np.array(r["chroma"]),
        tempo_bpm=float(r["tempo_bpm"]),
        tempo_confidence=float(r["tempo_confidence"]),
        beat_phase=float(r["beat_phase"]),
        beat_period=float(r["beat_period"]),
        key_tonic=int(r["key_tonic"]),
        key_correlation=float(r["key_correlation"]),
        key_confidence=float(r["key_confidence"]),
        chord_root=int(r["chord_root"]),
        chord_bass=int(r["chord_bass"]),
        chord_template=int(r["chord_template"]),
        chord_score=float(r["chord_score"]),
        chord_confidence=float(r["chord_confidence"]),
        notes=tuple(
            EarsNote(int(n["midi"]), float(n["frequency"]), float(n["cents"]),
                     float(n["strength"]))
            for n in r["notes"][:n_notes]
        ),
        wave=np.array(r["wave"][WAVE_LEN - wave_len:] if wave_len else r["wave"][:0]),
    )


class EarsReader:
    """Reads the wire. For tests, tools and any Python listener.

    `read()` returns the newest whole frame, or the last good one if every try this
    call found the producer mid-write, or None when there is nothing to read. Check
    `on` (or `frame.is_stale()`) before drawing from it: a stale frame means silence.
    """

    #: How long to wait between attempts to (re)open a missing block.
    REOPEN_SECONDS = 0.5

    def __init__(self, name: str = BLOCK_NAME, tries: int = 4) -> None:
        self.name = name
        self.tries = max(1, int(tries))
        self._shm: shared_memory.SharedMemory | None = None
        self._seq_view: np.ndarray | None = None
        self._last_open_try = -1e9
        self.last_good: EarsFrame | None = None
        #: Copies thrown away because the sequence was odd or moved. For tests.
        self.retries = 0
        #: Calls that ran out of tries and fell back to the last good frame.
        self.fallbacks = 0

    # -- lifecycle

    def open(self) -> bool:
        if self._shm is not None:
            return True
        self._last_open_try = time.monotonic()
        try:
            shm = shared_memory.SharedMemory(name=self.name)
        except (FileNotFoundError, OSError):
            return False
        if shm.size < HEADER_SIZE or bytes(shm.buf[0:4]) != MAGIC:
            shm.close()
            return False
        self._shm = shm
        self._seq_view = _u64_view(shm.buf, _SEQUENCE_OFFSET)  # one 8-byte load
        return True

    def close(self) -> None:
        shm, self._shm = self._shm, None
        self._seq_view = None
        if shm is not None:
            try:
                shm.close()
            except Exception:
                pass

    # -- reading

    def _sequence(self) -> int:
        return int(self._seq_view[0])

    def _copy_record(self, header_size: int, record_size: int) -> bytes:
        return bytes(self._shm.buf[header_size:header_size + record_size])

    def read(self) -> EarsFrame | None:
        if self._shm is None:
            if time.monotonic() - self._last_open_try < self.REOPEN_SECONDS:
                return None
            if not self.open():
                return None
        try:
            frame = self._read_once()
        except (ValueError, TypeError, IndexError, struct.error):
            # The block went away under us (closed handle) or is malformed.
            self.close()
            return None
        if frame is not None and frame.is_stale():
            # Let go of a dead producer's block, so it can vanish; a restarted
            # Ascolta takes it over or makes a new one, and the next read finds it.
            self.close()
        return frame

    def _read_once(self) -> EarsFrame | None:
        buf = self._shm.buf
        magic, version, header_size, record_size, _s, _b, _p, _f = _HEADER.unpack_from(buf, 0)
        if magic != MAGIC or record_size < RECORD_SIZE:
            return None
        if header_size < HEADER_SIZE or header_size + RECORD_SIZE > self._shm.size:
            return None
        for _ in range(self.tries):
            s1 = self._sequence()
            if s1 & 1:
                self.retries += 1
                continue
            raw = self._copy_record(header_size, RECORD_SIZE)
            heartbeat = struct.unpack_from("<Q", buf, _HEARTBEAT_OFFSET)[0]
            pid, flags = struct.unpack_from("<II", buf, 32)
            s2 = self._sequence()
            if s1 != s2:
                self.retries += 1
                continue
            frame = decode_record(raw, s1, heartbeat, pid, bool(flags & HEADER_FLAG_RUNNING))
            self.last_good = frame
            return frame
        self.fallbacks += 1
        return self.last_good

    @property
    def on(self) -> bool:
        """The ears are on: a fresh frame was read and its producer is running."""
        frame = self.last_good
        return (
            self._shm is not None
            and frame is not None
            and frame.producer_running
            and not frame.is_stale()
        )
