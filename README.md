# Ascolta

*(formerly AudioForge)*

Multi-source audio capture for Windows with real-time musical analysis, built as a
rack-mount instrument panel around a 14-segment LED display.

By **Analog Coyote**. Free and open source. If it is useful to you, you can
[support it on Ko-fi](https://ko-fi.com/analogcoyote).

![version](https://img.shields.io/badge/version-3.0.1-c9544d.svg)
![python](https://img.shields.io/badge/python-3.11-4a9b6e.svg)
![licence](https://img.shields.io/badge/licence-MIT-4f7ec9.svg)

![Ascolta's tuning scope in the dark notte look: a glowing star of notes on a circle of pitch classes, with the key, tempo, chord and notes in green LED digits](docs/screenshots/scope-notte.png)

![The spectrum bars in the light giorno look: amber dot-matrix bars from 25 Hz to 20 kHz, with the key, tempo, chord and notes below](docs/screenshots/bars-giorno.png)

*The tuning scope in the dark* notte *look, and the spectrum bars in the light* giorno *look. Takes and audio in these shots are made up.*

---

## What it does

**Records anything the OS can hear.** Physical inputs (microphones, line-in, Stereo Mix)
go through PortAudio; every *output* device also appears as a **system-audio** source via
WASAPI loopback, so you can capture exactly what is playing through your DAC, speakers or
headset without a cable or Stereo Mix.

**Analyses while it listens.** A separate DSP thread runs continuously — before you press
record, and whether or not you ever do:

| Readout | How it works |
|---|---|
| **Spectrum** | 31 log-spaced bands with hardware ballistics, peak hold and a selectable range |
| **Tuning scope** | polar constant-Q at 96 bins/octave wrapped onto one octave |
| **Key** | Constant-Q chroma correlated against Krumhansl-Kessler key profiles |
| **Tempo** | Percussive-only onset flux → averaged autocorrelation → metrical scoring |
| **Chord** | 23 chord templates matched against chroma, with slash-bass detection |
| **Notes** | Harmonic-sum salience over a constant-Q transform, to the cent |

Everything harmonic is measured on a **denoised** spectrum. Two median filters — one
along time, one along frequency — separate the recording into the part that is narrow and
sustained (notes), the part that is broadband and brief (drums), and the part that is
broadband and constant (hiss, room, reverb tail, cymbal wash). The note detectors see only
the first, the tempo detector only the second, and neither sees the third.

**Catches what you just heard.** While Ascolta listens it keeps the last 30 seconds in
memory (5 to 120 seconds, in Settings; less on a device with many channels or a very high
sample rate, where a memory limit cuts it short). **CATCH** (F8) starts a recording that
begins with that audio and carries on live, so a take can start before you pressed
anything. It only reaches back to when listening began, and it saves a normal recording
file in the usual place.

**Stays out of trouble.** The audio callback copies to a ring buffer and returns; a writer
thread owns the file; the analyser reads a second ring. A stalled disk cannot glitch the
analysis, a slow analyser cannot corrupt a recording, and nothing touches the UI thread.

**Sets the level first.** PRE is a gain control, from -24 to +12 dB, ahead of the meters,
the analysis and the file. An optional clip guard lowers it to keep peaks under -0.3 dBFS
(on by default for system audio, off for inputs).

**Comes in three looks.** Settings offers Notte (dark), Giorno (light) and Officina (the
rack-mount look). The readouts are drawn from code, not a font. On first launch Tubo, a
little vacuum tube, offers a short tour; the ? button or F1 replays it. The start-up
screen can be turned off in Settings.

---

## Quick start

### Just run it — no code, no GitHub

**Get `Ascolta.exe` from the [Releases page](../../releases/latest)** and double-click
it. That is the whole install: Python, Qt and PortAudio are all inside the executable.
It keeps its settings and recordings index in an `Ascolta Data` folder next to the exe,
so the whole thing runs from a USB stick.

- **It needs 64-bit Windows.**
- **The exe is not code-signed**, so Windows SmartScreen warns the first time you run it:
  choose **More info**, then **Run anyway**. Some antivirus products flag one-file
  PyInstaller programs in general; that is a known false alarm.
- **It starts listening as soon as it opens**, so the meters move. It records only when
  you press RECORD or Catch. To turn listening-on-open off, tick **Show advanced
  settings**, then untick it under Settings → Audio (Catch needs it on).

### From source

```powershell
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

**The readouts look the same as in the official `Ascolta.exe`.** They are drawn from
geometry (segments or dots), not from a font, so a build from source needs nothing extra.

The CLI recorder uses the same engine:

```powershell
.venv\Scripts\python ascolta_cli.py --list
.venv\Scripts\python ascolta_cli.py -d "FiiO" -o take.flac -f flac -t 30
```

---

## Using it

1. **Pick a source.** Loopback devices are listed first and marked `[system audio]`.
   Turn on *All host APIs* to see the same physical device under MME, DirectSound and
   WDM-KS separately; it is off by default because that turns four devices into fourteen.
2. **Set the format.** WAV (16/24/32-bit float), FLAC (16/24-bit) or OGG Vorbis.
3. **Watch the meters.** They run as soon as a source is open — check your levels before
   committing.
4. **Press RECORD** (or F9). F10 pauses, F11 stops.

Recordings land in `%USERPROFILE%\Music\Ascolta`, in dated sub-folders, named from a
template you can change in Settings → Basics → Takes.

| Key | Action |
|---|---|
| F1 | Replay the quick tour |
| F8 | Catch: start a recording that begins with the last seconds already heard |
| F9 | Start / stop recording |
| F10 | Pause / resume |
| F11 | Stop |

---

## The spectrum range

The buttons beside **BARS** spread the same 31 bands across a narrower slice of the
spectrum, which is a straight resolution gain over whatever you are actually looking at.

| | range | per band | vs FULL |
|---|---|---|---|
| **FULL** | 25 Hz – 20 kHz | 3.7 semitones | — |
| **MUSIC** | 40 Hz – 5 kHz | 2.7 semitones | 1.4× |
| **BASS** | 25 Hz – 500 Hz | 1.7 semitones | 2.2× |
| **MID** | 250 Hz – 5 kHz | 1.7 semitones | 2.2× |
| **HIGH** | 2 kHz – 20 kHz | 1.3 semitones | 2.9× |

Exact values live in Settings → Analysis if none of the presets is the slice you want.

**This changes the display only.** Notes, chords, key and tempo always analyse the whole
spectrum, and they have to: below C3 a candidate is only accepted as a note if it shows
at least two of harmonics 2–5, which is what stops every kick drum reading as a bass
note. Band-limiting the *input* would strip those harmonics and make the detector reject
the very notes you narrowed the range to look at. So the range filters what is drawn,
never what is measured.

It is also not a noise filter, and would be a poor one: a band-pass does nothing about
noise inside its own passband, which is where the noise that actually causes misreadings
lives. That is the noise-floor subtraction's job, and it works across the whole range.

The buttons only appear in BARS. In SCOPE the equivalent control is OCTAVE, on the scope
itself.

---

## The tuning scope

Switch the Analyser panel from **BARS** to **SCOPE** for a round tube where the angle is
pitch *within* an octave, continuous in cents, and the radius is level.

- A note played in tune peaks on its label. A track tuned to A=432 rotates every peak
  about 32 cents anticlockwise, and a dashed second grid appears showing the track's own
  note positions.
- Troughs are the space between semitones. Energy sitting there is inharmonic (drums,
  noise) or genuinely out of tune.
- The hub shows the selected octave and the measured tuning offset in cents.

**OCTAVE** steps through `ALL` and `C1`-`C8`. `ALL` folds every octave together, which
pools the most energy and is the most reliable view of a track's tuning; a single octave
isolates one register.

**FINE** doubles the analysis window from 0.68 s to 1.37 s, and that only sharpens the
bass. The scope has 96 steps to the octave, called bins. At 48 kHz every bin above about
200 Hz already gets all the audio it needs from the standard window, so from there up FINE
sharpens nothing (the scope just refreshes a little less often). Below it a bin narrows
(about 56 cents to 28 at C2) and listens to up to 1.4 s of audio, so the low end of the trace is
slower to follow a change. Worth turning on for a sustained bass or pad, less so for fast
material.

Each bin is about 18 cents wide from 200 Hz upward, in either mode (measured where its
response has fallen to half power). Below that the standard window sets the width (with
FINE, only below about 100 Hz): a fixed window resolves a fixed number of *hertz*, which
is more *cents* the lower the pitch, so at 0.68 s a bin is about 28 cents wide at C3 and 56 at
C2. The bass octaves are genuinely softer no matter how finely the dial is sampled.

The scope's resolution readout is the real width of a bin at half power: 18 cents at C4,
with or without FINE.

The scope's transform only runs while the tube is on screen, so leaving the app in BARS
costs nothing.

---

## Reading the analysis

- **KEY** dims when confidence is low — treat a dim reading as a guess. It follows a
  modulation within about ten seconds.
- **TEMPO BPM** dims until the beat tracker locks, and a dim reading means the evidence
  is close between two metrical levels — usually the beat and its half. The BEAT lamp on
  the top bar flashes on the downbeat once it has locked. The reading will not drift or
  oscillate: it holds whatever pulse it chose unless a clearly better one turns up.
- **CHORD** shows the root, quality and (after a slash) the bass note when it differs.
  It waits for a chord to hold for three frames before changing, so passing tones do not
  make it flicker.
- **DETECTED NOTES** lists the six strongest notes in fixed columns, so a sharp appearing
  in one slot does not shove the rest along. Notes below E1 are ignored, and low notes
  must show a harmonic series — otherwise every kick drum reads as a bass note.
- **Tuning**: if the source is not at A=440, the status bar shows the offset in cents.
  Set the reference in Settings → Analysis to make the note readouts follow it.

Analysis costs about 0.5 ms per frame, so leaving it running is free.

Measured by `tools/test_stability.py` on 40 s of each of three synthetic profiles, all
with drums and noise:

| | four-on-the-floor | ambient pads | single melodic line |
|---|---|---|---|
| tempo within ±1 BPM | 100% | — | — |
| tempo on a real pulse | 100% | 100% | 100% |
| times it changed pulse | 0 | 3 | 2 |
| key correct | 95% | 91% | 97% |
| chord correct (settled) | 89% | 93% | n/a |
| note list stability | 90% | 92% | 89% |
| notes on screen | 4.8 | 4.7 | 1.3 |

The monophonic profile is the one that says whether the note readout means anything: with
a single line playing, the correct name is listed on **100%** of frames with 0.2 spurious
names beside it, when each frame is compared with the note playing about 0.3 s earlier
(a name lingers briefly after its note ends; a new note's name appears sooner, see the
table below).

Reaction times, measured from the first sample of a note arriving:

| bars | scope | scope (FINE) | notes | chord |
|---|---|---|---|---|
| 11 ms | 54 ms | 139 ms | 118 ms | 192 ms |

The bass end of the scope is still the slowest thing on screen, and always will be: you
cannot know a frequency to ten cents from a tenth of a second of audio. FINE buys
resolution and pays for it in time.

On the ambient profile the tempo settles on a real pulse in the recording but not always
the one a listener would count as the beat; where the drums sit under a wall of sustained
harmony, the half-time is genuinely almost as well supported. The readout dims when that
happens rather than presenting a coin toss as a fact.

The interface holds 60 fps in both analyser views.

---

## Recording system audio

Select any device marked `[system audio]` — these are your *output* devices captured via
WASAPI loopback. Nothing else to configure. At the mixer's own rate the audio is a
bit-exact copy of the mixer output; at any other rate Windows resamples it.

Two caveats worth knowing:

- Loopback captures the endpoint, so it includes everything mixed into it: your music,
  Discord, notification sounds. Mute what you do not want.
- If another application has taken the device in *exclusive* mode, loopback fails with a
  message saying so.

For a bit-exact capture of a physical input instead, choose the WASAPI entry for that
device and enable exclusive mode in Settings → Audio.

---

## Analysing one DAW channel

Loopback captures whatever the mixer is playing, which is the whole project. To analyse
a *single* channel, build and install the VST3 in [`plugin/`](plugin/README.md), drop it
on that channel, and it appears at the top of the source list as
**DAW bridge 1 [plugin]**.

It changes nothing about the audio — it passes it through and copies it into shared
memory, where Ascolta reads it as an ordinary capture device. Place it pre or post
effects depending on what you want to see.

---

## Sharing the analysis with other apps

While Ascolta listens, it shares what it hears with other programs on the same computer
(a visualiser, lights, a game): the spectrum, key, chord, tempo, notes and the last 1,024
samples for an oscilloscope, once per new capture block (about 47 times a second at the
default block of 1,024 samples at 48 kHz, more with smaller blocks). It goes through a
named block of shared memory, `AscoltaEars`, in a fixed format called the **Ears wire**;
the layout is written out at the top of
[`ascolta/core/ears_wire.py`](ascolta/core/ears_wire.py). Nothing is recorded or sent off
the computer. Switch it off under **Settings > Analysis > Other apps** (shown with the
advanced settings).

Full detail (the spectrum and the samples) is shared for your PC's own playback and a DAW
channel (a microphone you route through either of them included). From a microphone or
line input that Ascolta opens directly, unless you tick **Share sound detail from
microphones and line inputs** there, other programs get the key, chord, tempo, notes, a 12-note pitch
summary (chroma) and level a few times a second (at most 4), and no spectrum and no waveform. Ticked means
full detail, which could be turned back into recognisable sound. Switch sharing off
altogether if that matters to you.

To watch it, play some music with Ascolta listening and run
`python tools/ears_listen.py` in a terminal.

---

## Project layout

```
ascolta/
├── app.py                  entry point, crash handler, dark title bar
├── paths.py                portable-vs-installed data locations
├── logging_setup.py        rotating log + crash dialog
├── core/
│   ├── engine.py           capture state machine, event queue
│   ├── ringbuffer.py       lock-free analysis ring, Catch history ring, bounded writer FIFO
│   ├── bridge_shm.py       shared-memory protocol for the DAW plugin
│   ├── ears_wire.py        the Ears wire: live analysis shared with other apps
│   ├── writer.py           disk writer thread, disk-space guard
│   ├── devices.py          unified device registry, host-API de-duplication
│   ├── formats.py          container/subtype/bit-depth mapping
│   └── backends/
│       ├── portaudio.py    microphones, line-in, Stereo Mix
│       ├── loopback.py     WASAPI loopback via soundcard
│       └── bridge.py       audio pushed in from the DAW plugin
├── dsp/
│   ├── analyzer.py         the analysis thread and its snapshot
│   ├── cqt.py              constant-Q transform, sparse kernels
│   ├── filters.py          log filterbank, median filters, harmonic/percussive split
│   ├── spectrum.py         log-spaced bands with ballistics
│   ├── tempo.py            onset envelope, autocorrelation, beat phase
│   ├── key.py              Krumhansl-Kessler key profiles
│   ├── scope.py            high-resolution CQT for the tuning scope
│   ├── tones.py            harmonic salience, note extraction
│   ├── chords.py           chord templates and naming
│   └── notes.py            pitch/name/cents helpers
├── ui/
│   ├── main_window.py      the front panel
│   ├── theme.py            palette, metals, fonts
│   ├── settings_dialog.py
│   └── widgets/            LED display, meters, chassis, transport, scope
└── utils/
    ├── settings.py         versioned, atomically written
    ├── library.py          recording index
    ├── jsonstore.py        atomic JSON with backup
    └── naming.py           filename templates, Windows-safe

plugin/                     the VST3 bridge (C++), see plugin/README.md
tools/                      dev scripts (tests, previews, asset generation)
docs/RELEASE.md             the release checklist, what is known, where breakage comes from
docs/RELEASE_NOTES.md       the notes for the next release
docs/REVIEW.md              code review of the 2.0 codebase
legacy/                     the original 2019-era scripts, kept for reference
```

---

## Development

**CI runs everything that needs no sound card** — `test_dsp`, `test_scope`,
`test_bridge`, `test_ears_wire`, a full build and `check_bundle` — on every pull request. **Capture
cannot be tested there, and neither can `test_stability`**, which runs the engine in
real time and fails under CPU load. Those are run by hand before a release;
[`docs/RELEASE.md`](docs/RELEASE.md) is the checklist.

```powershell
.venv\Scripts\python tools\test_dsp.py         # DSP accuracy against synthesised music
.venv\Scripts\python tools\test_stability.py   # accuracy AND steadiness, 3 profiles
.venv\Scripts\python tools\test_scope.py       # tuning scope maths and rendering
.venv\Scripts\python tools\test_gui_flow.py    # record/pause/stop/library/settings
.venv\Scripts\python tools\smoke_core.py --tone    # capture path end to end
.venv\Scripts\python tools\profile_ui.py       # frame times broken down per widget
.venv\Scripts\python tools\test_latency.py     # how fast each readout reacts
.venv\Scripts\python tools\analyse_file.py track.flac   # run the analyser on real audio
.venv\Scripts\python tools\screenshot_app.py shot.png
.venv\Scripts\python tools\make_assets.py      # regenerate icon and splash
.venv\Scripts\python -m PyInstaller Ascolta.spec --noconfirm
.venv\Scripts\python tools\check_bundle.py dist\Ascolta.exe   # what the exe ships
```

`analyse_file.py` is the one to reach for when a readout looks wrong on a real track:
it runs the same engine over a file and prints a timeline plus a summary, so you can
check a recording whose key and tempo you already know.

```bash
python tools/analyse_file.py "track.flac" --from 30 --for 60 --interval 2
```

Logs and settings live in `Ascolta Data\` beside the executable (or
`%LOCALAPPDATA%\Ascolta` if that location is read-only).

**Contributing from a fresh clone?** Arm the push guard once; it refuses a direct push to
`main`, which takes pull requests only:

```bash
git config core.hooksPath tools/githooks
```

How the project is run is in [`CLAUDE.md`](CLAUDE.md), and what's next in
[`docs/ROADMAP.md`](docs/ROADMAP.md).

---

## Troubleshooting

**A device is missing.** Press *Rescan* — it re-initialises PortAudio, which otherwise
caches the device list from launch. For hidden inputs, enable *Show Disabled Devices* in
the Windows sound control panel.

**"Device is in use by another application."** Something holds it in exclusive mode.
Close that application, or turn off exclusive mode in Settings → Audio.

**Frames dropped.** The Stream Health panel counts them. It means the disk could not keep
up — record to a local SSD rather than a network share, or use WAV instead of FLAC (FLAC
encoding costs CPU on the writer thread).

**Buffer glitches.** Raise the buffer size in Settings → Audio.

**The recording is silent.** Check the SIGNAL lamp. For loopback, something must actually
be playing; for a microphone, check the Windows privacy setting for microphone access.

**Known limits.** White noise can lock a tempo of about 83 BPM; the Officina look's
scope page needs a wide window; after toggling FINE, old peaks fade over a few seconds.
The full list is in [the release notes](docs/RELEASE_NOTES.md#known-limits).

---

## Support

**Ascolta is provided as-is, by one person, for free.** Issues and pull requests are
welcome and are read, but **there is no promise of a reply, a fix or a timeline.** If
something does not work on your machine, run `Ascolta.exe --selftest` and attach the
report it writes — it says which stage failed, which is most of what anyone would ask.
The self-test makes a short test recording (it stays in your takes; delete it if you
like), and its report lists file paths, which can include your Windows user name: look
the report over before you post it.

**If Ascolta is useful to you**, you can support its maker on
[Ko-fi](https://ko-fi.com/analogcoyote). Nothing in the program is locked behind it.

---

## Licence

**The source code is MIT** — see [`LICENSE`](LICENSE).

**The executable contains other people's software under their own licences**, including
Qt and libsndfile under the LGPL. [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) lists
every component, its licence, and how the obligations are met.

**No font is bundled.** The readouts are drawn by Ascolta's own code, so a build from
source looks the same as the official executable.

Created by Analog Coyote.
