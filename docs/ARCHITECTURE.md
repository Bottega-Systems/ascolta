# Ascolta 3.0 — Architecture

Companion to [REVIEW.md](REVIEW.md), which explains what was wrong with 2.0. This
describes what replaced it and why.

---

## 1. Threads

Five threads, with a strict rule: **only the Qt main thread touches a widget**, and
**only the capture thread touches the audio callback path**.

```
 ┌──────────────────────┐
 │  capture thread      │  PortAudio callback, the loopback pull loop, or the bridge poll.
 │  (owned by backend)  │  Copies the block, writes its buffers, returns.
 └──────────┬───────────┘  No locks, no allocation beyond the copy, no I/O.
            │
     ┌──────┴───────┐
     ▼              ▼
 BlockQueue     AnalysisRing
 bounded FIFO   lock-free, overwrite-oldest
     │              │
     ▼              ▼
 ┌────────┐   ┌──────────────┐
 │ writer │   │ DSP analysis │  Produces an immutable AnalysisSnapshot,
 │ thread │   │ thread       │  published by a single atomic rebind.
 └───┬────┘   └──────┬───────┘
     │               │
  SoundFile          │
                     ▼
              ┌─────────────┐
              │ Qt main     │  Two timers: 60 Hz for meters, 7 Hz for readouts.
              │ thread      │  Reads snapshots and an event deque. Never blocks.
              └─────────────┘
```

The capture thread also writes every block into a third buffer, `HistoryRing`, which only
the writer thread reads, once, when a take starts with a Catch (see *Catch* below).

The fifth thread is Qt's own. Nothing crosses these boundaries except:

- three buffers, each with one producer and one consumer: two rings and one bounded queue,
- one `AnalysisSnapshot` reference, rebound atomically under the GIL,
- two plain attributes the UI sets for the Ears wire (share, and share full detail from
  microphones and line inputs), which the DSP thread reads,
- one `collections.deque` of engine events, guarded by a short-lived lock.

One thing leaves the process: when sharing is on, the DSP thread copies each new snapshot
into the `AscoltaEars` shared-memory block (`core/ears_wire.py`, the Ears wire) for other
programs to read. Only the DSP thread opens, writes and closes it; the UI sets two flags (share, and share
full detail from microphones and line inputs). Ascolta's own reader never writes to it, and nothing Ascolta does
depends on what is in it (any program of the same user can map it read-write, so it is
not a trust boundary). The DSP thread publishes once per new capture block, so a
stopped capture goes quiet and the heartbeat goes stale; after about 1.5 s without new
audio it closes the block, and claims it again when audio resumes, so a second Ascolta
never meets a silent block that is still held. `publish` also checks the header's pid is
its own before each write. From a microphone or line input with the box unticked, the
snapshot carries `detail_withheld` (judged from the source alone, and checked again
against the ring's current stamp and the settings just before publishing, so a switch or an
untick between the tick and the publish cannot let detail out): the packer sets `n_bands` to
0, zeroes every per-band field and the wave, sets record flag bit 5, and the thread
publishes at most 4 a second. The spectrum analyser is reset whenever the source stamp
changes, so no earlier source's spectrum is published as the new one's; on screen, that
reset also clears the bars' fall and peak holds at each switch. Withholding is done in
the packer, so Ascolta's own display still gets the full snapshot. The writer never waits for readers: a sequence counter (a
seqlock) lets a reader tell a torn copy from a whole one. A failure there is logged once
and analysis carries on.

There is deliberately no cross-thread signal/slot wiring. The UI *polls*. That makes the
worst case a stale frame rather than a queued callback executing against a half-destroyed
widget — the failure mode that made 2.0 crash.

### Why two different buffer types

| | `AnalysisRing` | `BlockQueue` |
|---|---|---|
| Guarantee | best effort | lossless until full |
| On overrun | overwrite oldest | drop and **count** |
| Locking | none (write counter + tear check) | `queue.Queue` |
| Consumer | DSP thread | writer thread |

Analysis genuinely does not care about old audio — it only ever wants the newest window.
The recording very much does, so its queue is bounded and its drops are surfaced in the
Stream Health panel instead of vanishing.

On a change of source the engine does not wipe the `AnalysisRing`: the new stream's thread
is already writing it and the DSP thread is reading it. It calls `forget()`, one store of
one counter, which puts everything written so far out of reach of both read methods. The
sample counter never goes backwards, and once the ring carries the new source's stamp,
what can be read from it is the new source's audio alone.

### Catch

The capture thread also writes every block, after the gain stage, into a third buffer,
`HistoryRing` (`core/ringbuffer.py`): all channels, float32, whether or not anything is
recording. Its size is fixed when the input opens: the Catch setting (default 30 s, range
5 to 120 s) plus a 15 s margin so the writer can copy before the capture thread laps it,
capped at 16 million samples across all channels. The cap can leave less reach than the
setting: on an 8-channel device at 48 kHz, about 27 s. When a take starts with a Catch,
the capture thread records the ring position just before the take's first block (the
mark). The writer thread reads the pre-roll that ends at that mark, writes it, then the
live queue, so there is no gap or overlap. If less than the requested time has been
buffered, the take is shortened, not padded.

---

## 2. Capture backends

`CaptureBackend` is a five-method interface (`available`, `enumerate`, `open`, `rescan`,
`supported_sample_rates`). Three implementations:

**PortAudio** (`sounddevice`) — microphones, line-in, Stereo Mix. Callback-driven.
`rescan()` calls `sd._terminate()` / `sd._initialize()`, without which PortAudio serves
the device list it cached at process start and hot-plugged hardware never appears.

**WASAPI loopback** (`soundcard`) — every *output* endpoint, captured as an input. The
PortAudio build shipped with sounddevice has no loopback support (its DLL does not export
`PaWasapi_IsLoopback`), so this goes direct to WASAPI. Its recorder is a blocking pull
API, so the stream owns a thread that pulls fixed blocks and calls the same callback the
PortAudio backend uses. Above `backends/`, nothing knows the difference. Loopback offers
the common sample rates up to 96 kHz. Windows resamples to whichever is chosen, so only
the mixer's own rate is bit-exact.

**Bridge** — one DAW channel, sent by the VST3 plugin through shared memory. There is no
OS device: a slot is listed only while a plugin instance is publishing to it. Nobody calls
back, so the stream owns a thread that polls the shared ring every 2 ms.

Two hard-won details live in `loopback.py`:

- The endpoint is resolved **on the capture thread**, because WASAPI objects belong to
  the COM apartment that created them.
- That thread initialises COM and never uninitialises it. Tearing the apartment down
  while soundcard's objects are still alive faults inside the COM layer, and the
  resulting access violation surfaces in an unrelated thread minutes later.

Device de-duplication happens above the backends: the same microphone appears under MME,
DirectSound, WDM-KS and WASAPI, and MME truncates names to 31 characters, so the registry
groups on `name.lower()[:31]` and keeps the best-ranked host API (more channels breaks a
tie). Loopback and non-loopback devices never merge.

---

## 3. The analysis pipeline

One thread, three cadences, because the features need incompatible window lengths:

| Stage | Window | Rate | Why that window |
|---|---|---|---|
| Spectrum | 4096 (85 ms) | ~60 Hz | must feel instant |
| Onset flux | 2048, hop 512 → 96 log bands | ~94 Hz | contiguous frames feed the tempo estimator |
| CQT → notes, chord, chroma | 32768 (0.68 s) | ~14 Hz | E2 and F2 are 4.9 Hz apart |
| Tempo | 12 s envelope | ~2 Hz | autocorrelation needs many bars |

### Constant-Q transform

A linear FFT is the wrong tool for pitch: at 48 kHz a 4096-point FFT has 11.7 Hz bins,
which cannot separate adjacent low notes, while wasting resolution above 5 kHz where a
semitone is hundreds of hertz wide.

The CQT gives every bin the same *relative* bandwidth. Kernels are built once at startup
(~200 ms), thresholded to their significant frequency range, and stored as narrow slices —
7% of a dense matrix. A frame is then one `rfft` plus a gathered dot product: **1.2 ms**.

**Where the atoms sit in the buffer matters as much as their length.** Each bin's atom is
`Q·fs/f` samples long, so at 96 bins/octave a bin at C6 is resolved from 0.13 s of audio
while one at C2 needs nearly two seconds. Centring them all — the conventional choice — 
means the short ones ignore the newest half of the buffer, and a treble partial gets
reported from audio half a window old although the time needed to resolve it had long
since passed. Right-aligning them costs nothing and lets every bin read the most recent
audio it can justify. Measured end to end with `tools/test_latency.py`:

| readout | centred | right-aligned |
|---|---|---|
| bars | 11 ms | 11 ms |
| scope | 278 ms | **54 ms** |
| scope, FINE | 695 ms | **139 ms** |
| notes | 438 ms | **118 ms** |
| chord | 277 ms | **192 ms** |

Detector accuracy is unchanged across all three stability profiles. The bass end is still
slow, because down there the time genuinely is required — you cannot know a frequency to
ten cents from a tenth of a second, and no amount of arranging changes that.

Right-aligned kernels must be transformed *without* an outer window across the buffer:
its taper falls exactly where the atoms now sit. Nothing is lost by dropping it, since
every atom already carries its own Hanning.

Two deliberate compromises:

- Kernels longer than the analysis window are clamped to it. Rather than failing on the
  bottom octave, low bins degrade to whatever resolution the window supports (1.46 Hz
  between FFT points at 32768/48 kHz; a clamped bin is about 2.1 Hz wide at -3 dB, a
  little over a semitone at C1).
- 24 bins per octave, not 36. Sub-bin parabolic interpolation recovers the cents, and the
  shorter kernels keep chord changes from smearing.

Because the CQT is logarithmic, a harmonic series lands at **fixed bin offsets** — the
octave is always `+bins_per_octave`, the fifth always `+bins_per_octave·log₂3`. Harmonic
summation is therefore a handful of shifted adds.

### Display range versus analysis range

The band meter's frequency span is adjustable, and it is worth being explicit that this
is a *display* control, because the obvious implementation of it is a bug.

Narrowing the drawn range is free resolution: 31 log-spaced bands over 4.3 octaves
instead of 9.6 halves the width of each band, from 3.7 semitones to 1.7. Narrowing what
the *detectors* see would be actively harmful. Note acceptance below C3 requires at least
two of harmonics 2–5 to be present — the rule that separates a bass note from a kick drum
— and harmonic-sum salience locates a fundamental *by* its series. Band-limit the input to
"bass only" and both mechanisms lose the evidence they run on, so the detector rejects
exactly the notes the user narrowed the range to see.

So `spectrum_range` reaches `SpectrumAnalyzer` and nothing else. It also gets its own
`set_spectrum_range` rather than going through `configure`, which invalidates the sample
rate and therefore rebuilds the constant-Q kernels and resets the key, chord and note
state. That is right for a change of tuning reference and absurd for someone clicking
BASS; the dedicated path costs 0.34 ms and disturbs nothing.

For the same reason it is not offered as a noise filter. A band-pass removes nothing from
inside its own passband, and broadband noise sitting on top of the music is entirely
inside it. That is what the median floor subtraction below is for.

### Separating music from noise

Two median filters do most of the work of telling signal from noise, and they are worth
describing before the detectors that depend on them (`dsp/filters.py`).

The observation is that music is structured in a way noise is not. A played note is
**narrow in frequency and long in time**. A drum hit is **wide in frequency and short in
time**. Hiss, room tone, cymbal wash and reverb tail are **wide and long**. Nothing at all
is narrow *and* short. So smoothing a spectrogram along time estimates the harmonic part,
smoothing it along frequency estimates the percussive part, and comparing the two splits
any frame into both (Fitzgerald 2010).

Medians rather than means throughout, deliberately. A mean over a window containing a peak
is raised *by* that peak, so subtracting a local mean subtracts part of the signal you are
trying to measure. A median ignores it.

Two consumers, with different needs:

* **Notes, chords, key** get the CQT with a frequency-direction median subtracted — a
  running median over roughly a minor third, removed entirely. What survives is narrow
  spectral features, which is to say partials. This alone took the note list from 83% to
  90% frame-to-frame stability and cut the number of names on screen from 6.0 to 4.8
  without losing any real ones.
* **Tempo** gets the percussive half only, via a soft Wiener mask built from both medians.
  A pad swelling under the drums contributes energy that spreads across a bar rather than
  landing on a beat, and letting it into the onset envelope makes the tracker follow the
  arrangement instead of the rhythm.

The time window for the harmonic estimate is the parameter that matters, and it is easy to
get wrong in a way that looks reasonable. At 0.12 s the splitter classified a kick drum
with a 0.4 s decay as *sustained*, filed the loudest thing in the rhythm section under
"harmonic", and threw it away. At 0.33 s the same material gives a beat autocorrelation of
0.55 where the unsplit envelope gives 0.12 — a four-fold improvement in the evidence the
tempo estimator has to work with.

### Turning peaks into notes

Harmonic summation alone reports phantom notes an octave *below* what is playing, because
a fundamental at C2 also explains partials at C3 and C4. Three filters fix it:

1. **Magnitude gate** — a candidate must have real energy at its own frequency, not only
   at its harmonics.
2. **Harmonic support** — below C3, a candidate must show at least two of harmonics 2-5.
   A kick drum is a decaying sine sweep with no harmonic series; a bass note has one.
3. **Bass adjacency** — below C3, a weaker candidate within a semitone of a stronger one
   is one smeared transient, not a cluster.

### Tempo

Percussive-only spectral flux over ~96 log bands → autocorrelation via FFT → running
average of the *autocorrelation itself* → every lag in range scored by how well it
explains the whole metrical hierarchy → comb-filter contrast and a log-normal prior
around 120 BPM → hold the standing answer unless a rival clearly beats it.

Each step exists because of a specific failure mode measured on real-shaped material:

* **Log bands, percussive half only.** See the section above. Folding 1025 linear bins
  onto ~96 log-spaced ones stops the top octave (all cymbal wash) outvoting the octave
  that carries the kick simply by owning more bins.
* **SuperFlux differencing.** The difference is taken against the *maximum* over
  neighbouring bands of the previous frame, not against the previous frame directly. A
  vibrato or a slow detune drifts a partial from one band into the next, which looks
  exactly like an onset in the band it arrives in.
* **Averaging the evidence, not the answer.** The autocorrelation is accumulated with an
  EMA and the peak is taken from the accumulator. Averaging a series of independent
  guesses instead — which is what a median of recent BPMs does — leaves the readout free
  to hop between neighbours. This single change took the standard deviation from 19.6
  BPM to 0.01.
* **Score every lag, and score the hierarchy.** A beat is not an isolated periodicity, it
  is one level of a hierarchy, and the levels above it are the half-bar and the bar. Each
  candidate lag is scored by summing the autocorrelation at *integer multiples* of
  itself. This is what defeats a dotted-eighth delay — a 3-against-4 pattern producers use
  constantly, and which the previous version locked onto at exactly 4/3 of the true tempo.
  The dotted pulse's own peak can be taller than the beat's, but its multiples land at 1.5
  and 2.25 beats, and nothing whatsoever repeats every 2.25 beats.
* **Biased autocorrelation.** The unbiased estimator scales lag L by n/(n−L), reaching
  1.4× at the far end of the range. Harmless when reading one lag; not harmless in a
  scorer that sums four multiples of each candidate, because the slower candidates get
  their whole family inflated and win comparisons they should lose.
* **Comb contrast, not comb mean.** Scoring the mean onset strength at beat positions
  rewards any period that lands on loud frames, so half time wins by matching fewer but
  louder events. Subtracting the off-beat mean measures what actually distinguishes a
  beat: energy *here* and not *halfway between*.
* **Hold rather than average.** When two metrical levels are within a few per cent, the
  readout keeps the answer it already gave unless a rival beats it by 25%, and a change of
  level clears the history instead of being averaged into it. Blending a half-time reading
  into a beat-level one produces a BPM that is not a pulse in the recording at all: 68 and
  103 average to 85, and 85 is simply not in the music.

**What it cannot do.** Choosing *which* pulse is the beat is a judgement about metre, not
a measurement. On material where the drums sit well under a wall of sustained harmony, the
half-time and the dotted-quarter are genuinely almost as well supported as the beat, and
the tracker can settle on one of those. What the design guarantees is weaker and more
useful: the number on screen is always a real pulse in the recording, it does not
oscillate, and the readout dims when the evidence is a near-tie. Confidence therefore
blends three things — how much periodicity exists at all, how settled the history is, and
**how decisively the winner beat the runner-up**. The third term is the one that matters:
a tracker that picks the same wrong level every time is perfectly self-consistent, and
reporting a lock on that basis is how a readout ends up confidently wrong.

Measured on 40 s of 128 BPM drums-and-chords: mean 127.94 BPM, standard deviation 0.01,
within ±1 BPM on 100% of frames, locked on 94%, never changing pulse. On the ambient
profile: on a real pulse 100% of frames, changing its mind 3 times in 36 s.
* **When the pulse stops.** With no onset tall enough to time, the standing answer fades:
  confidence drops on every call, the readout unlocks, and the BPM clears once confidence
  is near zero, so a steady tone or a held chord never keeps an old tempo locked.

### Key and chords

Chroma is folded from the **denoised** CQT with a triangular weighting, restricted to
C2–C7 (below C2 a kick drum injects its own pitch class into every chord). One noise-floor
subtraction feeds notes, chord and key alike, so the three readouts cannot disagree about
what is actually sounding. Key correlates a decaying
chroma average against the 24 rotations of the Krumhansl-Kessler profiles. Chords score
23 templates by cosine similarity — dividing by the template's *norm* rather than its
size, which is what lets a genuine 7th win without every triad being reported as some
extended chord — plus a bass bonus for the slash name, and three-frame hysteresis so
passing tones do not flicker the readout.

Two smoothing stages sit in front of the matcher:

* **Adaptive chroma averaging.** Chroma is averaged over roughly a third of a second, but
  the coefficient adapts: when the incoming chroma stops resembling the running average
  the harmony has genuinely moved, and holding the old one just delays the new chord by a
  beat. Heavy smoothing while steady, almost none at the moment of a change.
* **Note tracking.** A note must survive two consecutive frames before it appears and is
  held for 0.28 s after it stops being detected. Frame-by-frame detection flickers on
  anything near the threshold and a cymbal crash briefly manufactures pitches; tracking
  took frame-to-frame agreement from 60% to 83%, and the noise floor subtraction took it
  to 90%.

The chroma fold is deliberately **not** log-compressed. Compressed chroma (CENS and
relatives) is the textbook choice and it measurably loses here: once the noise floor has
been subtracted, what remains is mostly partials, and compression lifts the small residue
back into the profile. Swept from γ=3 to γ=100 it got worse the whole way, costing 2–8
points of key accuracy and up to 18 of chord accuracy, so the linear fold stayed.

Chords settle to the right name on 89% of frames away from bar edges, and change 20 times
where the music changes 21. The remaining gap on *all* frames is window latency — a 0.68 s
window still holds the previous chord for the first beat of a new bar — and no amount of
tuning removes it. The monophonic bench measures the note readout on its own: with one
note playing, the correct name is on screen on **100%** of frames with 0.2 spurious names
alongside it, when each frame is compared with the note playing **about 0.3 s earlier**.
That offset is not the analysis window. The note kernels are right-aligned, so an A4 is
read from the newest 0.08 s and a new name appears within about 0.2 s; the offset is set
mostly by the 0.28 s a name is held after it stops being detected. The bass reads from
longer atoms (an E2 atom is 0.41 s), which is the price of resolving E2 from F2 at all.

Total analysis cost: **0.3–2 ms per frame**, so it runs continuously whether or not
anything is being recorded.

### The tuning scope

The scope wraps the spectrum onto a single octave, so angle is pitch in cents and radius
is level. It runs its own constant-Q at **96 bins/octave** rather than reusing the 24 the
detectors use, for a reason worth recording: the first version at 48 looked blobby, and
that was not a resolution limit but *under-sampling* -- the drawing spline was rounding
off peaks the transform had already resolved.

Raising bins/octave turns out to be nearly free, because a higher Q means a longer atom,
which is narrower in frequency, so each kernel occupies fewer FFT bins. Total work is
roughly constant:

| bins/octave | window | kernel | transform |
|---|---|---|---|
| 48 | 0.68 s | 1.9 MB | 1.17 ms |
| 96 | 0.68 s | 1.9 MB | 1.02 ms |
| 96 | 1.37 s | 3.8 MB | 2.35 ms (FINE) |

What the FINE window buys is genuine resolving power, but only in the low bins. An atom is
`Q * fs / f` samples long (Q = 138 at 96 bins/octave), so above about 202 Hz at 48 kHz it
already fits inside the 0.68 s window: those kernels are the same in both modes, and a bin
at C4 is 18 cents wide at -3 dB either way. Below that FINE relaxes the clamp, and a bin at
C2 narrows from about 56 cents to 28, paid for in temporal smear. The status readout
(`ScopeFrame.resolution_at`) is this width: it calls `bin_width_cents` in
`ascolta/dsp/scope.py`, which takes the length of the atom the transform really uses at that
pitch (clamped to the window) and returns the half-power width in cents. It reads 18 cents
at C4, with or without FINE.

Two details that are not obvious from the maths:

* **Kernels are built on a throwaway thread.** A 96-bin set takes the best part of a
  second, which would stall analysis; the scope shows its previous frame until the new
  kernel is adopted, and both window sizes stay cached so toggling FINE is instant.
* **The trace floor is a percentile of the frame, not a constant.** A fixed dynamic range
  works for a clean chord and fails completely on a real mix, where a kick drum and seven
  harmonics per note sit above any floor you would pick and the trace fills the tube. The
  40th percentile of the ring *is* an estimate of the between-the-notes level, which is
  exactly what should read as a trough.

The transform only runs while the tube is the visible view.

---

## 4. The LED display

Every readout is drawn from geometry, not from a font, in every look and every build.
`SegmentDisplay` (`ui/widgets/segment.py`) hands its text to `lcd.draw_readout`, which
draws 14- or 16-segment glyphs from `ui/widgets/vfd.py` (an LCD style restyles them), or
5 x 8 dots from `ui/widgets/lcd.py` in the dot-matrix style. The ghost layer is every
segment in the unlit colour; the lit layer is only the segments the text lights. Owning
the glyph table is what lets a readout show a lowercase `m` (minor) and `b` (flat).

The ghost layer is cached until the widget resizes or the text changes; the lit layer
until the text or the dim level changes. Bloom is a downsample/upsample of the lit layer
composited with `Plus` — cheaper than a real blur and, on a phosphor display,
indistinguishable.

The meters take the opposite approach: no caching, but every frame is grouped into three
or four `drawRects` calls by colour, so 31 bands × 26 segments costs one digit of a
millisecond.

---

## 5. Failure handling

| Failure | Behaviour |
|---|---|
| Device unplugged mid-recording | Backend reports it; engine emits `DEVICE_LOST`; file is closed and kept |
| Disk stalls | Blocks are dropped and counted; the count is shown, not hidden |
| Disk nearly full | Writer stops at 64 MB free with an explicit message |
| Rate/format unsupported | Checked before opening; PortAudio errors are translated into English |
| Settings or library file corrupted | `.bak` generation is tried, then defaults; nothing crashes |
| Unhandled exception | Logged with a traceback, shown in a dialog naming the log file |
| Window position off-screen | Validated against connected screens at startup |
| Bad filename template | Rejected in the dialog with an example of what it produces |

Every write to `settings.json` and `library.json` goes through a temp file plus
`os.replace`, so an interrupted write cannot truncate either.

---

## 6. Where the frame time goes

Sporadic stutter turned out to have nothing to do with the numerical work, and measuring
rather than guessing changed the answer completely. Profiled with every custom
`paintEvent` instrumented, 12 s per view, against live audio:

| | before | after |
|---|---|---|
| BARS view | 46.4 fps, 9.7% of frames below 30 | **60.6 fps, 0.8%** |
| SCOPE view | 19.6 fps, 43% of frames below 30 | **61.2 fps, 0.7%** |
| total paint | 87.2 ms/frame | **4.8 ms/frame** |
| `Panel` alone | 47.7 ms/frame | 0.09 ms/frame |
| `TuningScope` | 33.8 ms/frame | 2.05 ms/frame |
| DSP thread | 11.39 ms/frame | 0.49 ms/frame |

Three causes, none of them arithmetic:

1. **`Panel` repainted its brushed-metal background 60 times a second.** The grain is
   hundreds of hairlines, and because the children on top are transparent, *any* child
   repaint forces the parent to redraw. Nothing in it changes except on resize. Caching
   it into a pixmap took it from the single most expensive thing in the window to a
   rounding error.
2. **The scope rebuilt ~2,900 Bézier segments per paint** — a 288-point Catmull-Rom path
   for the live trace, the max-hold, and every persistence frame, all reconstructed from
   scratch — and repainted at 60 Hz although its data only changes at 11 Hz. Caching the
   static layers, caching one path per history frame, halving the point count and
   repainting only on new data fixed it.
3. **Dimming an LED readout threw away its ghost layer.** `setDim` invalidated every
   cache including one that does not depend on dim, so the 140 ms readout tick was
   rebuilding a pixmap that could not have changed.

The DSP thread number is the interesting one: it was never slow. It reported 11.39 ms
per frame because it was measured in wall-clock and spent most of that descheduled,
waiting for the GIL while the UI thread ran Python paint code. Fixing the painting fixed
the DSP thread too, without touching a line of it.

**This is why the answer to "should we rewrite the hot paths in C++" is no.** The heavy
maths is already compiled — NumPy's FFTs are C, and they release the GIL while running.
The bottleneck was Python-level Qt calls issued far more often than necessary. Native
code would have optimised the 0.5 ms and left the 87 ms untouched.

---

## 7. Packaging

One-file PyInstaller build, ~62 MB: Python 3.11, Qt 6.11 (Core/Gui/Widgets only — 40-odd
unused Qt modules are excluded), NumPy, PortAudio, libsndfile, and soundcard. No font is embedded.
A splash screen covers the ~4 s unpack.

`Ascolta.exe --selftest` runs ten checks against the real hardware — enumeration,
loopback availability, a readout that draws, stream open, record, file validity, drop
count, analysis throughput — and writes `selftest.txt` into the data folder (below).
That is the first thing to ask for when someone reports a problem.

Data lives in `Ascolta Data\` beside the executable when that is writable (so the whole
thing runs from a USB stick), falling back to `%LOCALAPPDATA%\Ascolta`.
