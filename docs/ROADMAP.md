# Ascolta: roadmap

What Ascolta does today, then what comes next. Every item carries one of four stamps:

| Stamp | Means |
|---|---|
| **Shipped** | In Ascolta now. |
| **Planned** | Going in. We know how, and it is on the list. |
| **Sketched** | We have an idea how to do it, and it would be good. Not scheduled. |
| **Scratch pad** | An idea, written down so it isn't lost. It may never happen. |

**There are no hard deadlines** (the Owner, 2026-12-08). A planned item ships when it is
ready and its checks pass, not on a date.

## Shipped in 3.0.0 and 3.0.1

- **Shipped (3.0.1):** the first public release: 3.0.0 plus the first test wave's 888 tests
  and 43 fixes.
- **Shipped:** recording from any input, and from any output device as system audio
  (WASAPI loopback), to WAV, FLAC or OGG.
- **Shipped:** live analysis on its own thread, before and during recording: 31-band
  spectrum, key, tempo, chord with slash bass, and the notes, to the cent.
- **Shipped:** the tuning scope, a polar constant-Q view wrapped onto one octave.
- **Shipped:** CATCH (F8): a take that starts with the last 5 to 120 seconds you heard.
- **Shipped:** PRE gain ahead of everything, with an optional clip guard.
- **Shipped:** three looks (Notte, Giorno, Officina), readouts drawn from code, and Tubo's
  short tour.
- **Shipped:** a crash-safe WAV writer: a power cut or a killed process leaves a playable
  file.
- **Shipped:** one portable exe that keeps its settings next to itself, and a
  `--selftest` report for bug reports.
- **Shipped:** a VST3 bridge that brings one DAW channel in (built from `plugin/`, not in
  the exe).

## Coming soon

- **Planned, for 3.1:** the **Ears wire**: Ascolta shares its live analysis (spectrum,
  key, chord, tempo, notes) with other programs on the same PC through named shared memory
  (`ascolta/core/ears_wire.py`). On by default, with a switch in Settings. The raw
  spectrum and waveform go out for system audio and the DAW bridge, and from a microphone
  or line input only when "Share sound detail from microphones and line inputs" is ticked
  (off by default); unticked, those sources send key, chord, tempo, notes, level and a
  12-note pitch summary at most 4 a second, and no spectrum or waveform. That default is a conservative one, listed for the Owner to confirm.
- **Planned:** a wider test suite and the fixes it turns up, so every pull request checks
  more of the program.
- **Planned:** two real-time views beside the tuning scope: the **raw waveform**, and a
  **harmonics** view built on short windows of tens of milliseconds. The tuning scope
  needs about half a second of sound to tell low notes apart, which is physics, not a
  bug; these two follow the music with no felt delay.
- **Planned:** the tuning scope's maths built once and kept, so reopening the scope after
  a look change no longer waits one to three seconds.
- **Planned:** the crash box names the log file to send.

## Sketched

- **Sketched:** a note on the scope drawn faint while it settles and solid once it is sure,
  so the scope's delay reads as listening.
- **Sketched:** a compact Officina layout for the scope, so it fits a laptop screen.
- **Sketched:** the plug, both ways, with 응 (a companion program by the same maker that
  turns pictures into sound): Ascolta would send what it hears (key, tempo, chord) over a
  local socket, so 응 plays in the key it is listening to. The Owner's design; what
  travels, and how, is not decided.
- **Sketched:** integrated loudness (LUFS), true peak and clipping in
  `tools/analyse_file.py`.
- **Sketched:** code signing (SignPath Foundation signs open source for free), then an
  itch.io page.
- **Sketched:** moving the slowest analysis steps to native code (Rust or C), only where a
  profile shows NumPy is not fast enough.

## Scratch pad

- **Scratch pad:** a closed-by-default slide-out pointing at the maker's other work, link
  hidden until there is a public page to link to.
- **Scratch pad:** short demo videos.

## The five-year pledge

Analog Coyote will maintain Ascolta for five years from 3.0.0, until December 2031.
Maintenance means: it keeps building and running on supported 64-bit Windows, crashes and
wrong results that are reported and reproduced get fixed, and its dependencies are kept
patched. It does not mean new features on request, or a response time: support stays
as-is and voluntary.
