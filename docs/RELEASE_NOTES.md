# Ascolta 3.0.0: release notes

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
- a full build of the exe, then `tools/check_bundle.py` on it

On real hardware, by hand:

- `tools/test_stability.py --profile both`: not run for this release
- `tools/smoke_core.py --tone`: not run for this release
- `tools/test_gui_flow.py`: not run for this release
- `Ascolta.exe --selftest` on the built exe: not run for this release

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
