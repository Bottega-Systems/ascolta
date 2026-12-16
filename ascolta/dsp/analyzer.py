"""The analysis thread: one audio ring in, one immutable snapshot out.

Three cadences run inside a single thread, because they need very different windows:

| stage            | window   | rate    | why                                          |
|------------------|----------|---------|----------------------------------------------|
| spectrum         | 4096     | ~60 Hz  | must feel instant                            |
| CQT / notes/chord| 32768    | ~14 Hz  | needs 0.7 s to resolve a bass note           |
| onset flux       | 2048/512 | ~94 Hz  | contiguous frames, drives tempo              |
| tempo            | 12 s     | ~2 Hz   | autocorrelation over a long envelope         |

The UI never touches any of this; it reads `latest()`, which returns a frozen snapshot
that is swapped in atomically.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from ..core import ears_wire
from ..core.ringbuffer import SOURCE_BRIDGE, SOURCE_INPUT, SOURCE_LOOPBACK, AnalysisRing
from ..logging_setup import get_logger
from .chords import ChordDetector, ChordEstimate
from .cqt import ConstantQ, build_chroma_matrix, estimate_tuning
from .key import KeyAnalyzer, KeyEstimate
from .scope import ScopeAnalyzer, ScopeFrame
from .spectrum import SpectrumAnalyzer
from .tempo import OnsetTracker, TempoAnalyzer, TempoEstimate
from .tones import DetectedNote, NoteTracker, ToneDetector

log = get_logger("analyzer")

#: Below this RMS the input is treated as silence and detectors are allowed to idle.
SILENCE_RMS = 2.5e-4

#: Samples kept on each snapshot for the Ears wire's oscilloscope window.
WAVE_SAMPLES = 1024

#: How often to try again to open the Ears block after it could not be opened.
EARS_RETRY_SECONDS = 5.0
#: Withheld-detail snapshots go on the wire at most this often (4 a second), so neither
#: the level nor the note strengths can carry a speech-rate envelope.
EARS_WITHHELD_SECONDS = 0.25
#: No new audio for this long: the capture is stopped. Let go of the block.
EARS_STALL_SECONDS = 1.5

_NO_WAVE = np.zeros(0, dtype=np.float32)


@dataclass(frozen=True)
class AnalysisSnapshot:
    timestamp: float = 0.0
    sample_rate: int = 48000
    active: bool = False
    silent: bool = True
    rms_db: float = -120.0

    spectrum: np.ndarray = field(default_factory=lambda: np.zeros(31, dtype=np.float32))
    spectrum_peaks: np.ndarray = field(default_factory=lambda: np.zeros(31, dtype=np.float32))
    spectrum_db: np.ndarray = field(default_factory=lambda: np.zeros(31, dtype=np.float32))
    band_centres: np.ndarray = field(default_factory=lambda: np.zeros(31, dtype=np.float32))

    chroma: np.ndarray = field(default_factory=lambda: np.zeros(12, dtype=np.float32))
    notes: tuple[DetectedNote, ...] = ()
    chord: ChordEstimate = field(default_factory=ChordEstimate)
    key: KeyEstimate = field(default_factory=KeyEstimate)
    tempo: TempoEstimate = field(default_factory=TempoEstimate)
    tuning_cents: float = 0.0
    cpu_ms: float = 0.0

    #: High-resolution constant-Q for the tuning scope. Only produced while the scope
    #: is the visible analyser view, so the cost is not paid when nothing shows it.
    scope: ScopeFrame = field(default_factory=ScopeFrame)
    #: True while `scope` is the previous frame, kept on show because the kernel for
    #: the one now wanted (FINE switched on, say) is still being built.
    scope_building: bool = False

    #: The last WAVE_SAMPLES mono samples this snapshot was analysed from (after the
    #: preamp), oldest first, for the Ears wire's oscilloscope window. Empty unless
    #: sharing is on and the source may share raw samples (see `wave_allowed`).
    wave: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    #: This snapshot came from a source whose detail may not go on the Ears wire (a
    #: microphone or line input with the box unticked, or a source mid-switch). The wire
    #: carries it with every per-band field and the wave zeroed, at a few a second.
    detail_withheld: bool = False
    #: The ring's source stamp this snapshot was analysed under (a tuple, compared by
    #: identity: the capture engine restamps the ring on every switch). The publisher
    #: checks it again just before the wire, so consent withdrawn or a source changed
    #: since the tick cannot let full detail out.
    source_stamp: object = None


class AnalysisEngine(threading.Thread):
    def __init__(
        self,
        ring: AnalysisRing,
        bands: int = 31,
        fft_size: int = 4096,
        reference: float = 440.0,
        chord_sensitivity: float = 0.5,
        tempo_range: tuple[int, int] = (60, 200),
        floor_db: float = -78.0,
        spectrum_range: tuple[float, float] = (25.0, 20000.0),
    ) -> None:
        super().__init__(name="dsp-analysis", daemon=True)
        self.ring = ring
        self.bands = int(bands)
        self.fft_size = int(fft_size)
        self.reference = float(reference)
        self.chord_sensitivity = float(chord_sensitivity)
        self.tempo_range = tempo_range
        self.floor_db = float(floor_db)
        #: Display range for the band meter only. The CQT, the tone detector and the
        #: tempo tracker always see the full spectrum: narrowing what is drawn must
        #: never narrow what is measured, or a note whose harmonics fall outside the
        #: chosen range stops being recognised as a note at all.
        self.spectrum_range = spectrum_range

        self._running = threading.Event()
        self._snapshot = AnalysisSnapshot()
        self._sample_rate = 0
        #: Guards the analysers and the snapshot, and is held for one frame at a time.
        #: The slow part of a rebuild (the constant-Q kernels) is done *outside* it, so a
        #: call from the UI thread never waits on a kernel build.
        self._rebuild_lock = threading.Lock()
        #: Bumped by a change of settings that needs a full rebuild, so a build that was
        #: under way with the old settings is dropped instead of installed.
        self._epoch = 0
        self._spectrum_stale = False
        self._tempo_stale = False
        self._scope_rate = 0

        # Built lazily once the stream's sample rate is known.
        self._spectrum: SpectrumAnalyzer | None = None
        self._cqt: ConstantQ | None = None
        self._chroma_matrix: np.ndarray | None = None
        self._tones: ToneDetector | None = None
        self._onsets: OnsetTracker | None = None
        self._tempo: TempoAnalyzer | None = None
        self.chords = ChordDetector(stability=3)
        self.keys = KeyAnalyzer()
        self.notes = NoteTracker()
        self.scope = ScopeAnalyzer()
        self._chroma_average: np.ndarray | None = None

        #: Set by the UI: the scope only costs anything while it is on screen.
        self.scope_enabled = False
        self.scope_fine = False

        self._cursor = 0
        self._spectrum_buffer: np.ndarray | None = None
        self._cqt_buffer: np.ndarray | None = None
        self._onset_buffer: np.ndarray | None = None
        self._cqt_window: np.ndarray | None = None

        self._last_spectrum = 0.0
        self._last_cqt = 0.0
        self._last_tempo = 0.0
        self._last_key = 0.0
        self._last_scope = 0.0
        self._cost_ms = 0.0

        #: Share each snapshot with other apps on the Ears wire (ascolta.core.ears_wire).
        #: Set by the UI from settings; the block itself is opened, written and closed
        #: on this thread only, so the UI never touches it.
        self.ears_enabled = False
        #: Share full detail (spectrum and raw samples) from a microphone or line input
        #: too. Off by default: those sources then publish key, chord, tempo, notes and
        #: level a few times a second, and no spectrum or wave.
        self.ears_share_mic_wave = False
        self.ears_name = ears_wire.BLOCK_NAME
        self._ears: ears_wire.EarsPublisher | None = None
        self._ears_published: AnalysisSnapshot | None = None
        #: ring.total_written at the last publish: no new audio, no new publish.
        self._ears_written = -1
        #: The last total_written seen, and when it last changed (monotonic seconds).
        self._ears_seen = -1
        self._ears_moved = 0.0
        self._ears_last_publish = 0.0
        self._spectrum_source: object = None
        self._ears_next_try = 0.0
        #: What has been logged already, so a persistent problem is logged once.
        self._ears_logged: set[str] = set()

    # ------------------------------------------------------------------ public

    def latest(self) -> AnalysisSnapshot:
        return self._snapshot

    def wave_allowed(self, source_kind: str) -> bool:
        """Whether raw samples from this kind of source may go on the Ears wire.

        The PC's own playback and a DAW channel, yes; a microphone or line input only
        when the user has said so; an unknown source (mid-switch) never.
        """
        if source_kind in (SOURCE_LOOPBACK, SOURCE_BRIDGE):
            return True
        return source_kind == SOURCE_INPUT and bool(self.ears_share_mic_wave)

    def scope_window_seconds(self, sample_rate: int, fine: bool) -> float:
        """Length of the scope's analysis window at this rate, as the scope will use it."""
        rate = int(sample_rate) if sample_rate and sample_rate > 0 else 48000
        n_fft = ScopeAnalyzer.window_size(rate, fine, _cqt_size(rate))
        return n_fft / float(rate)

    def stop(self) -> None:
        self._running.clear()

    def reset(self) -> None:
        """Forget musical context (used when the source changes)."""
        with self._rebuild_lock:
            self.chords.reset()
            self.keys.reset()
            self.notes.reset()
            self._chroma_average = None
            if self._tempo:
                self._tempo.reset()
            if self._onsets:
                self._onsets.reset()
            if self._spectrum:
                self._spectrum.reset()
            self._cursor = self.ring.total_written
            self._snapshot = AnalysisSnapshot()

    def set_spectrum_range(self, low: float, high: float) -> None:
        """Retune the band meter without disturbing anything else.

        Deliberately not routed through `configure`, which invalidates the sample rate
        and so rebuilds the constant-Q kernels and resets the key, chord and note
        state. That is the right response to a change of tuning reference; it is an
        absurd response to someone clicking BASS, who would watch the key readout blank
        and spend the next ten seconds working itself out again.
        """
        with self._rebuild_lock:
            self.spectrum_range = (float(low), float(high))
            if self._spectrum is None or self._sample_rate <= 0:
                return
            self._build_spectrum()

    def configure(
        self,
        bands: int | None = None,
        fft_size: int | None = None,
        reference: float | None = None,
        chord_sensitivity: float | None = None,
        tempo_range: tuple[int, int] | None = None,
        floor_db: float | None = None,
        spectrum_range: tuple[float, float] | None = None,
    ) -> None:
        """Apply settings, disturbing only what each one touches.

        The Settings dialog passes every value on every save. Only a changed tuning
        reference needs the whole analyser rebuilt (and the key, chord and note state
        forgotten); the meter's own settings rebuild the meter, the tempo range
        rebuilds the tempo tracker, and chord sensitivity is a number on the detector.
        """
        with self._rebuild_lock:
            if bands is not None and int(bands) != self.bands:
                self.bands = int(bands)
                self._spectrum_stale = True
            if fft_size is not None and int(fft_size) != self.fft_size:
                self.fft_size = int(fft_size)
                self._spectrum_stale = True
            if floor_db is not None and float(floor_db) != self.floor_db:
                self.floor_db = float(floor_db)
                self._spectrum_stale = True
            if spectrum_range is not None and tuple(spectrum_range) != tuple(self.spectrum_range):
                self.spectrum_range = spectrum_range
                self._spectrum_stale = True
            if tempo_range is not None and tuple(tempo_range) != tuple(self.tempo_range):
                self.tempo_range = tempo_range
                self._tempo_stale = True
            if chord_sensitivity is not None:
                self.chord_sensitivity = float(chord_sensitivity)
                if self._tones:
                    self._tones.sensitivity = self.chord_sensitivity
            if reference is not None and float(reference) != self.reference:
                self.reference = float(reference)
                self._epoch += 1
                self._sample_rate = 0  # force a full rebuild on the next frame

    # ------------------------------------------------------------------- setup

    def _build_spectrum(self) -> None:
        """(Re)make the band meter alone. Caller holds the lock."""
        self._spectrum = SpectrumAnalyzer(
            self._sample_rate,
            n_fft=self.fft_size,
            bands=self.bands,
            f_low=self.spectrum_range[0],
            f_high=self.spectrum_range[1],
            floor_db=self.floor_db,
        )
        self._spectrum_buffer = np.empty(self.fft_size, dtype=np.float32)
        self._spectrum_stale = False

    def _make_tempo(self, onsets: OnsetTracker) -> TempoAnalyzer:
        return TempoAnalyzer(
            onsets.frame_rate, min_bpm=self.tempo_range[0], max_bpm=self.tempo_range[1]
        )

    def _rebuild(self, sample_rate: int) -> None:
        """Build every analyser for this rate, then swap them in.

        The constant-Q kernels take 150 ms at 48 kHz and over half a second at 96 kHz,
        so they are made without the lock. The settings are read once up front and
        the build is dropped if a change of reference arrives meanwhile.
        """
        started = time.perf_counter()
        epoch = self._epoch
        bands, fft_size, spectrum_range = self.bands, self.fft_size, self.spectrum_range
        floor_db, reference = self.floor_db, self.reference
        sensitivity = self.chord_sensitivity

        spectrum = SpectrumAnalyzer(
            sample_rate,
            n_fft=fft_size,
            bands=bands,
            f_low=spectrum_range[0],
            f_high=spectrum_range[1],
            floor_db=floor_db,
        )
        cqt = ConstantQ(sample_rate, n_fft=_cqt_size(sample_rate), align="right")
        chroma_matrix = build_chroma_matrix(cqt, reference=reference)
        tones = ToneDetector(cqt, sensitivity=sensitivity, reference=reference)
        onsets = OnsetTracker(sample_rate, window=2048, hop=512)

        with self._rebuild_lock:
            if epoch != self._epoch:
                return  # settings moved while this was building: the next frame redoes it
            self._spectrum = spectrum
            self._cqt = cqt
            self._chroma_matrix = chroma_matrix
            self._tones = tones
            self._tones.sensitivity = self.chord_sensitivity
            self._onsets = onsets
            self._tempo = self._make_tempo(onsets)
            # None, not a Hanning: the kernels are right-aligned so the newest audio sits
            # under what would be the taper. Each atom carries its own window already.
            self._cqt_window = None
            self._spectrum_buffer = np.empty(fft_size, dtype=np.float32)
            self._cqt_buffer = np.empty(cqt.n_fft, dtype=np.float32)
            self._onset_buffer = np.empty(onsets.window_size, dtype=np.float32)

            self._sample_rate = sample_rate
            self._spectrum_stale = (bands, fft_size, floor_db, spectrum_range) != (
                self.bands, self.fft_size, self.floor_db, self.spectrum_range
            )
            self._tempo_stale = False
            self._cursor = self.ring.total_written
            self.chords.reset()
            self.keys.reset()
            self.notes.reset()
            self._chroma_average = None
            if self._scope_rate != sample_rate:
                self.scope.reset()  # kernels are rate-specific
                self._scope_rate = sample_rate
            log.info(
                "Analyzer built for %d Hz: %d bands, CQT %d bins / %d-point (%.0f ms)",
                sample_rate,
                bands,
                cqt.n_bins,
                cqt.n_fft,
                (time.perf_counter() - started) * 1000,
            )

    # -------------------------------------------------------------------- loop

    def run(self) -> None:
        self._running.set()
        log.info("Analysis thread started")
        try:
            while self._running.is_set():
                try:
                    self._tick()
                except Exception:
                    log.exception("Analysis frame failed")
                    time.sleep(0.2)
                self._share()
                time.sleep(0.004)
        finally:
            self._close_ears()
        log.info("Analysis thread stopped")

    # ---------------------------------------------------------------- ears wire

    def _share(self) -> None:
        """Publish the newest snapshot on the Ears wire, if sharing is on.

        Never raises and never waits: whatever goes wrong with the shared block is
        logged once, and analysis carries on as if sharing were off.
        """
        try:
            if not self.ears_enabled:
                if self._ears is not None:
                    self._close_ears()
                self._ears_next_try = 0.0  # switched back on: start at once
                return
            now = time.monotonic()
            written = self.ring.total_written
            if written != self._ears_seen:
                self._ears_seen = written
                self._ears_moved = now
            if now - self._ears_moved > EARS_STALL_SECONDS:
                # Capture stopped (a source of "" with no audio is this too, one tick later
                # than the stamp: the stamp can also be briefly "" while a switch is still
                # draining audio, which must not flap the block). Holding a silent
                # block lets a second Ascolta take it after ABANDONED_MS, and then both
                # would write when capture resumes:
                # let go now, claim it again when audio comes back.
                if self._ears is not None:
                    self._close_ears()
                return
            snapshot = self._snapshot
            if snapshot is self._ears_published or not snapshot.active:
                return  # nothing new; and an idle Ascolta does not hold the block
            original = snapshot
            if not snapshot.detail_withheld and not self._source_still_allowed(snapshot):
                # Consent was withdrawn, or the source changed, since the tick.
                snapshot = dataclasses.replace(snapshot, detail_withheld=True, wave=_NO_WAVE)
            if snapshot.detail_withheld and now - self._ears_last_publish < EARS_WITHHELD_SECONDS:
                return
            if written == self._ears_written:
                # The samples have not moved: capture stopped (or has not started), and
                # the snapshot is only the last audio again. Publishing it would keep
                # the heartbeat fresh and tell readers a dead stream is live. Stay
                # quiet, and the heartbeat goes stale: the ears read as off.
                return
            if self._ears is None:
                if time.monotonic() < self._ears_next_try:
                    return
                try:
                    self._ears = ears_wire.EarsPublisher(self.ears_name)
                except ears_wire.EarsBusy as exc:
                    # Another Ascolta is the ears; look again later, in case it quits.
                    self._ears_next_try = time.monotonic() + EARS_RETRY_SECONDS
                    if "busy" not in self._ears_logged:
                        self._ears_logged.add("busy")
                        log.warning("Not sharing analysis: %s", exc)
                    return
                log.info("Sharing analysis on the Ears wire (%s)", self.ears_name)
            if self._ears.lost:
                # Another process owns the block; do not write, look again later.
                self._close_ears()
                self._ears_next_try = time.monotonic() + EARS_RETRY_SECONDS
                return
            self._ears.publish(snapshot)
            if self._ears.lost:
                self._close_ears()
                self._ears_next_try = time.monotonic() + EARS_RETRY_SECONDS
                return
            self._ears_published = original
            self._ears_written = written
            self._ears_last_publish = now
        except Exception:
            if "error" not in self._ears_logged:
                self._ears_logged.add("error")
                log.exception("Ears wire failed; analysis carries on without it")
            self._close_ears()
            self._ears_next_try = time.monotonic() + EARS_RETRY_SECONDS

    def _source_still_allowed(self, snapshot: AnalysisSnapshot) -> bool:
        stamp = snapshot.source_stamp
        return (
            isinstance(stamp, tuple)
            and len(stamp) > 1
            and self.wave_allowed(stamp[1])
            and self.ring.source is stamp
        )

    def _close_ears(self) -> None:
        publisher, self._ears = self._ears, None
        self._ears_written = -1
        if publisher is not None:
            try:
                publisher.close()
            except Exception:
                pass
            log.info("Stopped sharing analysis on the Ears wire")

    def _tick(self) -> None:
        rate = int(self.ring.sample_rate)
        if rate <= 0:
            time.sleep(0.05)
            return

        if rate != self._sample_rate:
            self._rebuild(rate)
            if rate != self._sample_rate:
                return  # dropped because the settings moved; the next frame builds again

        with self._rebuild_lock:
            if self._sample_rate <= 0 or self._spectrum is None:
                return  # a change of reference landed between the build and this frame
            if self._spectrum_stale:
                self._build_spectrum()
            if self._tempo_stale and self._onsets is not None:
                self._tempo = self._make_tempo(self._onsets)
                self._tempo_stale = False

            assert self._spectrum and self._cqt and self._tones and self._onsets
            assert self._tempo is not None

            now = time.monotonic()
            started = time.perf_counter()
            previous = self._snapshot

            # ---- onset envelope: contiguous, hop-aligned, catch up if behind
            self._advance_onsets()

            # ---- spectrum: newest window, as often as we can afford
            spectrum_dt = now - (self._last_spectrum or now - 0.016)
            source = self.ring.source  # read before the samples: see below
            samples = self.ring.latest(self.fft_size, self._spectrum_buffer)
            if samples is None:
                return
            self._last_spectrum = now
            if source is not self._spectrum_source:
                # A new source (the engine restamps the ring on every switch): the
                # display ballistics and peak holds still carry the last source's
                # spectrum, and must not be published as the new one's.
                self._spectrum_source = source
                self._spectrum.reset()

            rms = float(np.sqrt(np.mean(np.square(samples))))
            silent = rms < SILENCE_RMS
            rms_db = 20.0 * np.log10(max(rms, 1e-12))
            # The newest samples, already read for the spectrum: no extra work for the
            # capture thread, and a copy because the buffer is reused next tick. Only
            # when the source may share them, and only if the source did not change
            # while they were read (the engine restamps the ring on every switch).
            wave = _NO_WAVE
            allowed = (
                self.ears_enabled
                and self.wave_allowed(source[1])
                and self.ring.source is source
            )
            if allowed:
                wave = samples[-WAVE_SAMPLES:].copy()

            values = self._spectrum.analyse(samples, dt=max(1e-3, spectrum_dt))

            chroma = previous.chroma
            notes = previous.notes
            chord = previous.chord
            key = previous.key
            tuning = previous.tuning_cents
            tempo = previous.tempo

            # ---- harmonic analysis at a slower cadence
            if now - self._last_cqt >= 0.07:
                self._last_cqt = now
                window = self.ring.latest(self._cqt.n_fft, self._cqt_buffer)
                if window is not None and not silent:
                    magnitudes = self._cqt.transform(window, self._cqt_window)
                    # One noise-floor subtraction feeds everything harmonic: the same
                    # cleaned spectrum decides the notes, the chord and the key, so
                    # they cannot disagree about what is actually sounding.
                    cleaned = self._tones.clean(magnitudes)
                    tuning = 0.85 * tuning + 0.15 * estimate_tuning(
                        self._cqt, cleaned, self.reference
                    )
                    # Deliberately *not* log-compressed. Compressed chroma (CENS and
                    # friends) is the textbook choice and it measurably loses here:
                    # once the noise floor has been subtracted, what is left is mostly
                    # partials, and compression lifts the small residue back up into
                    # the profile. Measured across both profiles it cost 2-8 points of
                    # key accuracy and up to 18 of chord accuracy, worsening all the
                    # way up the range, so the linear fold stays.
                    raw_chroma = (self._chroma_matrix @ cleaned).astype(np.float32)
                    total = float(raw_chroma.sum())
                    chroma = raw_chroma / total if total > 0 else raw_chroma

                    # Average chroma over roughly a third of a second before matching.
                    # A single frame catches passing tones and the moment of a strum;
                    # a chord is by definition the thing that persists through those.
                    #
                    # The averaging adapts: when the incoming chroma stops resembling
                    # the running average the harmony has actually moved, and holding
                    # onto the old one just delays the new chord by a beat. So the
                    # smoothing is heavy while the harmony is steady and nearly absent
                    # at the moment it changes.
                    if self._chroma_average is None:
                        self._chroma_average = chroma.copy()
                    else:
                        settled = self._chroma_average
                        denominator = float(
                            np.linalg.norm(settled) * np.linalg.norm(chroma)
                        )
                        similarity = (
                            float(np.dot(settled, chroma)) / denominator
                            if denominator > 1e-9
                            else 1.0
                        )
                        alpha = float(np.clip(0.34 + 2.2 * (1.0 - similarity), 0.34, 0.92))
                        self._chroma_average = (
                            (1.0 - alpha) * settled + alpha * chroma
                        ).astype(np.float32)

                    detected = self._tones.detect(
                        cleaned, tuning_cents=tuning, denoise=False
                    )
                    tracked = self.notes.update(detected, now)
                    notes = tuple(tracked)
                    bass = -1
                    if tracked:
                        bass = min(tracked, key=lambda note: note.midi).pitch_class
                    chord = self.chords.detect(self._chroma_average, bass)
                    key = self.keys.push(chroma, dt=now - (self._last_key or now))
                    self._last_key = now
                elif silent:
                    notes = tuple(self.notes.update([], now))
                    self._chroma_average = None
                    chord = self.chords.detect(np.zeros(12, dtype=np.float32))

            # ---- tempo, over the whole envelope
            if now - self._last_tempo >= 0.5:
                self._last_tempo = now
                tempo = self._tempo.analyse(self._onsets.array())

            # ---- tuning scope, only while it is the visible view
            scope = previous.scope
            scope_building = previous.scope_building
            if self.scope_enabled:
                base = _cqt_size(rate)
                n_fft = self.scope.window_size(rate, self.scope_fine, base)
                interval = 0.14 if self.scope_fine else 0.09
                if now - self._last_scope >= interval:
                    self._last_scope = now
                    produced = self.scope.analyse(
                        self.ring, rate, n_fft, self.scope_fine
                    )
                    if produced is not None:
                        scope_building = produced.building
                        if not (produced.building and scope.valid):
                            # While a new kernel builds, the trace already on screen
                            # stays, and the snapshot says it is waiting.
                            scope = produced
            else:
                scope_building = False
                if scope.valid:
                    scope = ScopeFrame()

            self._cost_ms = 0.85 * self._cost_ms + 0.15 * (
                (time.perf_counter() - started) * 1000.0
            )

            self._snapshot = AnalysisSnapshot(
                timestamp=now,
                sample_rate=rate,
                active=True,
                silent=silent,
                rms_db=float(rms_db),
                spectrum=values.copy(),
                spectrum_peaks=self._spectrum.peaks.copy(),
                spectrum_db=self._spectrum.db.copy(),
                band_centres=self._spectrum.centres.astype(np.float32),
                chroma=chroma,
                notes=notes,
                chord=chord,
                key=key,
                tempo=tempo,
                tuning_cents=tuning,
                cpu_ms=self._cost_ms,
                scope=scope,
                scope_building=scope_building,
                wave=wave,
                # Judged on the source alone, not on whether sharing is on now: sharing
                # may be switched on before this snapshot is published.
                detail_withheld=not (
                    self.wave_allowed(source[1]) and self.ring.source is source
                ),
                source_stamp=source,
            )

    def _advance_onsets(self) -> None:
        assert self._onsets is not None
        tracker = self._onsets
        window = tracker.window_size
        hop = tracker.hop
        total = self.ring.total_written

        if self._cursor < total - self.ring.capacity + window:
            # Fell too far behind (paused UI, heavy load): skip ahead and restart the
            # envelope rather than analysing a gap as if it were music.
            self._cursor = max(0, total - window)
            tracker.reset()

        processed = 0
        while total - self._cursor >= hop and processed < 64:
            self._cursor += hop
            start = self._cursor - window
            if start < 0:
                continue
            frame = self.ring.read_range(start, window, self._onset_buffer)
            if frame is None:
                self._cursor = max(0, total - window)
                tracker.reset()
                break
            tracker.push(frame)
            processed += 1


def _cqt_size(sample_rate: int) -> int:
    """Analysis window for the CQT: the power of two nearest 0.7 s.

    Long enough to resolve a bass note, short enough that a chord change shows up
    within a beat at any sensible tempo.
    """
    target = max(8192.0, sample_rate * 0.7)
    size = 1 << int(round(np.log2(target)))
    return int(min(max(size, 8192), 65536))
