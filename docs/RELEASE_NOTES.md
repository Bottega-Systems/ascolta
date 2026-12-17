# Ascolta 3.1 (draft): release notes

This is a draft for the next release. Nothing here is released yet; the notes for the
current release, 3.0.1, follow below.

## New: Ascolta shares what it hears with other programs

**The Ears wire.** While it listens, Ascolta publishes its analysis (the spectrum, key,
chord, tempo and notes) through a named block of shared memory, for visualisers, lights or
games on the same PC to read. Nothing is recorded, and nothing is sent off the computer.
It is on by default. To switch it off, open Settings and find **Other apps** on the Basics
tab. When Ascolta stops listening, the wire goes quiet within a second and readers see it
as off.

**The sound detail, and your microphone.** The wire also carries the spectrum and the last
1,024 samples of what Ascolta hears, once per new capture block: about 47 times a second at
the default block of 1,024 samples at 48 kHz, more with smaller blocks. At 1,024 samples or
fewer those windows overlap, so together they are the sound itself: a program on your PC
could record it. Even the spectrum alone, at that rate, can drive a rough, buzzy copy of
speech. So full detail is shared when Ascolta is listening to your PC's own playback
(system audio) or to a DAW channel through the plugin. That includes a microphone you route
through either of them, such as Windows' "Listen to this device". From a microphone or line
input that Ascolta opens directly, unless you tick **Share sound detail from microphones
and line inputs** in the same place, other programs get the key, chord, tempo, notes, a 12-note pitch
summary (chroma) and level at most 4 times a second, with the spectrum and the waveform all zeros, and a flag
saying the detail is withheld. Ticked means full detail, which could be turned back into
recognisable sound. Recovering damaged settings from a backup always leaves that box
unticked.

**What that does not cover.** The slow feed still says what you play and roughly how loud.
We measured the old default (31 band levels, about 190 a second at the 256-sample blocks
used in the test, from a microphone) driving a noise vocoder: the loudness envelope of its
output correlated 0.85 with the speech. The new default has no band levels to drive it,
but the level alone still shows when someone is talking and roughly how loud, at about
phrase resolution: rebuilt from the level at 4 a second (interpolated, lag corrected, the
best of several simple tries), the envelope correlated 0.60 with the speech. That is a
measure of loudness timing, not of intelligibility, which level alone already scores
high on, so it does not rank privacy; nobody has listened to either yet. If even key, notes and level matter to you, switch
sharing off.

Checked automatically: `test_ears_wire` (the layout, the seqlock across processes, which
sources share detail and how often, one writer at a time when capture stops and resumes, switching devices without leaking microphone audio, staleness,
and the analysis thread).

## Fixed in 3.1

- In the quick tour, Tubo no longer calls the key, tempo and chord readouts "VFD tubes"
  when they are an LCD, as they are in the Giorno look.

## Known limits in 3.1

- Tempo can lock on with no beat at all: white noise reads about 83 BPM.
- Drums at about 90 BPM can read at double time (about 180).
- Pink noise can be named a key at full confidence: the key readout's confidence does not
  mean there is music.
- Changing the tuning reference while music plays at 96 or 192 kHz can pause the wire for
  most of a second; readers may show it as off for that moment.
- The 3.0.1 limits below still apply.

---

# Ascolta 3.0.1: release notes (the previous release)

3.0.1 is the first public release. It is 3.0.0 plus the fixes from the first test wave:
888 new tests, and 43 bugs found by them and fixed. Among them: tempo no longer locks on
a steady tone or a held chord, and fades when the beat stops; the window no longer freezes
while the analyser rebuilds; buffer and Catch changes in Settings take effect; a damaged
or hand-edited settings file can no longer stop Ascolta starting or set the gain to its
loudest; the spectrum meter reads a full-scale sine at 0 dBFS.

## What it is

Ascolta records anything Windows can hear: physical inputs, and every output device as a
system-audio source through WASAPI loopback. While it listens it analyses the sound live:
spectrum, a tuning scope, key, tempo and chord.

## Get it

Download `Ascolta.exe` from the assets below and double-click it. That is the whole
install. Python, Qt and PortAudio are all inside the executable. It keeps its settings and
recordings index in an `Ascolta Data` folder next to the exe, so the whole thing runs from
a USB stick.

## Windows will warn you

**The exe is unsigned.** Windows SmartScreen warns on first run: choose More info, then
Run anyway. Some antivirus products flag one-file PyInstaller executables in general; that
is a known false-positive pattern, not something wrong with this build. Code signing fixes
both and costs money every year, which is why this release is unsigned.

## What it needs

- 64-bit Windows. It is built on Windows 11, and the automatic checks run on GitHub's
  Windows runners; other versions have not been tried.
- To run from source instead: Python 3.11, the version the automatic checks use.

## What was checked

Automatic checks on every change (`.github/workflows/tests.yml`, on a Windows runner with
no sound card):

- DSP against synthesised music (`test_dsp`)
- the tuning scope's maths (`test_scope`)
- the DAW bridge transport (`test_bridge`)
- Catch and its splice (`test_catch`)
- crash-safe WAVs and long takes (`test_writer_safe`)
- PRE and the clip guard (`test_preamp`)
- looks, rebuilds, the tour and settings (`test_looks`)
- the scope's octaves and layout (`test_octaves`)
- displays and the LCD pack (`test_displays`)
- the start-up screen (`test_splash`)
- the bundle check's own rules (`test_check_bundle`)
- the first test wave, 15 files (`tools/test_w1_*.py`)
- a full build of the exe, then `tools/check_bundle.py` on it

On real hardware, by hand:

Run on 15 Dec 2026 on one Windows 11 machine, on this release's code and exe:

- `tools/test_stability.py --profile both`: all targets met. On the dance profile the
  tempo read 127.93 BPM for a true 128, within 1 BPM on 100% of frames.
- `tools/smoke_core.py --tone`: OK. System audio captured, a 3 s take with a pause, no
  dropped frames, a valid 24-bit WAV.
- `tools/test_gui_flow.py`: all 25 checks passed (record, pause, resume, stop, the
  library, the Settings dialog, the LED readouts).
- `Ascolta.exe --selftest` on the built exe: 10 of 10 passed.

One machine is not every machine: other sound cards and other Windows versions are
untested.

A green automatic run is not evidence that capture works.

## Known limits

- The exe is unsigned (see above).
- Tempo is not promised on the ambient and solo test profiles of `test_stability.py`; it
  prints `SKIP` for those two lines.
- Under heavy CPU load the tempo readout can jump a pulse once. The main use case is
  running beside a DAW, which is heavy CPU load.
- The scope's tests check its pitch-to-angle fold on a different transform than the app
  uses, so nothing automatic covers where a note lands on the scope.
- White noise can still lock a tempo, at about 83 BPM: its random peaks look like a
  pulse. A steady tone or a held chord no longer locks one.
- In the Officina look, the scope page needs a window wider than many laptop screens.
- After switching FINE on or off, the scope's held peaks from the old setting fade over a
  few seconds instead of clearing at once.

## Support

Ascolta is provided as-is and voluntarily. Issues and pull requests are welcome and are
read, but there is no promise of a reply, a fix or a timeline. If something does not work
on your machine, run `Ascolta.exe --selftest` and attach the report it writes. The report lists
file paths, which can include your Windows user name: look it over before you post it.

If Ascolta is useful to you, you can support its maker on Ko-fi:
https://ko-fi.com/analogcoyote. Nothing in the program is locked behind it.

## Licence

MIT. `THIRD_PARTY_NOTICES.md` lists what is inside the exe and under which licences.

Created by Analog Coyote.
