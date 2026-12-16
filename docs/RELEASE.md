# Releasing Ascolta

**CI proves the maths and the bundle. It cannot prove capture**, because a hosted
runner has no sound card. So a release is CI plus a short list of things a person
does on real hardware — and **a green CI run is never, on its own, a release.**

---

## Before the repository goes public: do these once

- [x] **No font file is in the repository, and the build embeds none** *(2026-12-08)*.
      `tools/check_bundle.py` fails an exe that carries a font file under `ascolta/`, or
      the old segment font anywhere.
- [x] *(2026-12-15: a fresh clone showed one commit, db82e24, authored and committed as Analog Coyote; tests passed; scan clean)* **The public repository starts from one commit:** a fresh repository holding the
      tree of `main` and none of the old history. The old repository stays private as the
      archive. **The one commit is authored and committed as `Analog Coyote`**, with an
      address that is not a personal one. Ticked when a fresh clone of the new repository
      shows exactly one commit, `git log --format='%an %ae %cn %ce'` shows only that name
      and address, the tests pass, and the privacy scan is clean.
- [x] *(2026-12-15: clean, 131 files of the published tree)* **The privacy scan** reads every file of the tree that is about to be published and
      fails on a personal name, an email address, a path on somebody's machine, a private
      link, or the name of unpublished work. Its word list is kept outside the repository,
      because it is a list of the very words that must not be published. Whoever runs it
      on the fresh repository writes the date and the result here. *The change that
      prepared this was scanned on 2026-12-08: clean, 130 files.*
- [ ] *(2026-12-15: pull requests only and no force-push are on; the three checks are not yet required, the Owner's setting in the organisation's ruleset)* **`main` is protected on the new repository** before it goes public: pull requests
      only, no force-push, and the checks `test`, `stamp` and `references` required.
- [x] **The copyright line** reads `Analog Coyote` *(the Owner, 2026-12-08)*.
- [x] *(2026-12-15: public; the first CI run on `main` went green)* Make the repository public, and **watch the first CI run on `main` go green.**

## Every release

**Automatic, on the pull request:** every test in `.github/workflows/tests.yml`, a full
build, and `check_bundle`.

**By hand, in this order:**

- [x] *(3.0.1, 2026-12-15: all targets met)* **On an idle machine**, `python tools/test_stability.py --profile both`.
      **Idle matters**: it runs the engine in real time, and under CPU load the tempo
      readout can jump a pulse and fail the deviation check. *Measured 2026-09-22:
      0.01 BPM deviation idle, twice; 4.95 BPM with a build running alongside it.*
- [x] *(3.0.1, 2026-12-15: OK)* **On real hardware**, `python tools/smoke_core.py --tone` — the capture path,
      end to end.
- [x] *(3.0.1, 2026-12-15: all 25 passed)* **On real hardware**, `python tools/test_gui_flow.py` — record, pause, stop,
      library, settings.
- [x] *(3.0.1, 2026-12-15: ALL PASS)* Build the exe, then `python tools/check_bundle.py dist/Ascolta.exe`. It fails if a
      font file of ours (anything under `ascolta/`) or the old segment font is inside, if
      there is a second PortAudio build or an ASIO build, or if libsndfile's licence text
      is missing.
- [x] *(3.0.1, 2026-12-15: 10 of 10)* **Run that exe** — not the source — with `--selftest`, and read the report.
- [ ] **The Ears wire, on real hardware** (CI covers only synthetic rings). With a
      microphone selected and the box unticked, `python tools/ears_listen.py` shows
      `wave no`; with system audio, `wave yes`; tick **Share sound detail from microphones and
      line inputs** and the microphone shows `wave yes`. With a microphone and the box
      unticked, it also shows `withheld`, no bands, and frames advancing about 4 a second.
      With two Ascoltas open, Stop on the first lets the second take the block, and Start
      on the first does not tear it.
- [ ] **A second Windows machine if you can get one.** Twenty clean uses on one PC
      is real evidence about that PC. Audio drivers are where Windows machines differ
      most.
- [x] *(3.0.1)* Bump `__version__` in `ascolta/__init__.py` **and** `version_info.txt`.
- [x] *(3.0.1: the plugin did not change)* **The plugin, if it changed:** build against the pinned SDK tag; the build's
      own validator run (47 tests) must pass; ship Steinberg's `LICENSE.txt` beside
      the `.vst3`.

---

## Known, and not blocking

- **The executable is unsigned.** Windows SmartScreen warns on first run, and some
  antivirus products flag one-file PyInstaller executables generally — a known
  false-positive pattern, not something wrong with this build. Code signing fixes
  both and costs money every year. **Say so in the release notes** rather than let
  a user discover it.
- **Tempo is not promised on two of the three test profiles.** On the ambient and
  solo profiles `test_stability.py` makes no promise about tempo deviation or about
  landing within 1 BPM, and it prints `SKIP` for those two lines, never `PASS`. The
  figures are still printed above the checks, so they can be read.
- **Tempo can lock on with no beat at all.** White noise reads about 83 BPM.
- **Drums at about 90 BPM can read at double time** (about 180).
- **Pink noise can be named a key at full confidence.** The key readout's confidence does
  not mean there is music.
- **Under heavy CPU load the tempo readout can jump a pulse once.** That is the
  flake above, seen from the user's side instead of the test's — and the main use
  case is running beside a DAW, which is heavy CPU load. Not a bug; worth knowing.
- **`test_scope.py` checks the scope's pitch-to-angle fold on a different transform than the
  app uses.** Its fold tests build `ConstantQ` with the default `align="centre"` and a
  Hanning window; the app's scope uses `align="right"` and no outer window. The one test
  that runs the real `ScopeAnalyzer` checks bin count, resolution and cost, not where a
  note lands. Nothing automatic covers right-aligned peak position.
- **The old knockout drawing code in `ascolta/ui/widgets/segment.py` is dead.**
  `procedural()` always returns true, so that code never runs. It is left in place for a
  later clean-up.

---

## Keeping it releasable: where breakage will come from

Most likely first:

1. **Windows audio.** WASAPI behaviour changes with Windows updates and differs between
   drivers. That is why `--selftest` exists, and why its report is the first thing to ask
   for in any bug.
2. **`SoundCard`**, the loopback library. It is small and maintained by few people.
   **If it goes quiet, loopback capture needs a replacement**, and that is the single
   biggest dependency risk in the project. Know it before it happens.
3. **PySide6 majors.** Qt moves. Pin, test, move deliberately.
