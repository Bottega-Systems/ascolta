# Third-party notices

**Ascolta's own source code is MIT** (see `LICENSE`). The packaged
`Ascolta.exe` also contains other people's software, each under its own
licence. This file says what
ships, under what terms, and how the obligations are met.

*The licence names below were read from each package's own installed metadata
on 2026-09-22, at the versions pinned in `requirements-lock.txt`. If a pin
moves, re-check this file. This is a good-faith record, not legal advice.*

---

## Inside `Ascolta.exe`

| Component | Licence | Notes |
|---|---|---|
| **Qt** via **PySide6** / **shiboken6** 6.11.2 | **LGPL-3.0** *(offered as LGPL-3.0 OR GPL-2.0 OR GPL-3.0; used under LGPL-3.0)* | See *LGPL* below |
| **libsndfile** (bundled by `soundfile`) | **LGPL-2.1** | Licence text ships as `_soundfile_data/COPYING`. See *LGPL* below |
| **PortAudio** (bundled by `sounddevice`) | MIT-style (PortAudio licence) | **The non-ASIO build only** — see *ASIO* below |
| `numpy` 2.4.6 | BSD-3-Clause, with bundled parts under 0BSD, MIT, Zlib and CC0-1.0 | |
| `sounddevice` 0.5.6 | MIT | |
| `soundfile` 0.14.0 | BSD-3-Clause | |
| `SoundCard` 0.4.6 | BSD-3-Clause | |
| `cffi` 2.1.1 | MIT-0 | |
| `pycparser` 3.0 | BSD-3-Clause | |
| **CPython** 3.11 | PSF License | The interpreter is embedded in the executable |
| **PyInstaller** bootloader 6.22.3 | GPL-2.0-or-later **with the bootloader exception** | The exception expressly permits distributing the bundled program under any licence |

### LGPL — how the obligations are met

Qt and libsndfile are LGPL, which requires that a user can **replace the LGPL
library with their own build** and still run the program. A one-file executable
makes that awkward, so the route this project offers is the source:

**All of Ascolta is MIT source.** Anyone can run it from source against
their own Qt and libsndfile — `README.md` → *From source* — which is exactly the
replacement the LGPL protects. The LGPL licence texts ship with the packages
that carry them, and Qt's source is available from
<https://download.qt.io/official_releases/qt/>.

### ASIO — deliberately NOT shipped

`sounddevice` ships two PortAudio builds, one with Steinberg ASIO support. **As
of October 2025 the ASIO SDK is GPL-3.0**, and Ascolta never loads the ASIO
build — so **`Ascolta.spec` excludes it** rather than distributing a GPL-3.0
component that does nothing. *(The app's device ranking still lists `ASIO`,
harmlessly: it only matters to someone who opts in.)*

**If you want ASIO, run from source with `SD_ENABLE_ASIO=1` set.** That is your
build on your machine, and the GPL question is yours rather than ours to
redistribute.

---

## Fonts

**No font file is bundled.** Every readout is drawn from geometry by Ascolta's own code,
and interface text uses fonts that come with Windows.

---

## The VST3 bridge plugin (`plugin/`) — built separately

| Component | Licence | Notes |
|---|---|---|
| **Steinberg VST3 SDK** | **MIT**, from VST 3.8 (October 2025) | Not vendored. `plugin/README.md` pins **v3.8.1_build_84** so a build cannot pick up a pre-3.8 SDK, which was GPL-3.0-or-proprietary |

**A distributed `AscoltaBridge.vst3` must carry Steinberg's MIT copyright
notice**, which lives in the SDK's own `LICENSE.txt`. Ship it alongside.
