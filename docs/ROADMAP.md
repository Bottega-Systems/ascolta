# Ascolta: roadmap

## Now: the first public release

**Goal:** Ascolta's first public GitHub Release, and 응's first build beside it. Ascolta
ships **as it is**: no new features before the release. The two programs already meet
without any change here: 응 plays through Windows, and Ascolta hears it over loopback.

**There are no hard deadlines** (the Owner, 2026-12-08). The order below is the plan, and
a step that slips moves the next one. It still ships: every box gets ticked.

**Done means:** every box in `docs/RELEASE.md` ticked, including the hardware half and
`check_bundle.py` on the real release build; the exe attached to a GitHub Release whose
notes say it is unsigned; the repository public.

### Decided on 2026-12-08

- **The font leaves the build.** The build embeds none, the app looks for none, and
  `tools/check_bundle.py` fails an exe that carries one. Done.
- **The public repository is a fresh one** with none of the old history, pull requests or
  branches. The old repository stays private as the archive.
- **Credited "Created by Analog Coyote".** The licence carries that name. Done.
- **The app's FINE wording and readout are fixed.** The scope's resolution readout is the
  real half-power width of a bin. Done.

### What is left, in order

1. **(The Owner)** Choose the public repository's name and the GitHub account that
   publishes it.
2. **(Prepared for the Owner, who says go)** The fresh repository: one commit holding
   exactly the tree of `main`, authored as Analog Coyote. A fresh clone must show one
   commit, pass the tests and pass the privacy scan in `docs/RELEASE.md`. It starts
   private, and `main` is protected before it goes public.
3. **(The Owner, on real hardware, on an idle machine)** `python tools/test_stability.py
   --profile both`, `python tools/smoke_core.py --tone`, `python tools/test_gui_flow.py`.
4. Build the exe, `python tools/check_bundle.py dist/Ascolta.exe`, then
   `Ascolta.exe --selftest` on the built exe, and a second Windows machine if one can be
   had.
5. **(The Owner)** Make the repository public and watch the first CI run on `main` go
   green.
6. **The Release:** tag `v3.0.0`, the exe, and the notes from `docs/RELEASE_NOTES.md`.

응 is built in its own repository, on its own plan.

## Later

*Decided, but not next.*

- **The plug, both ways.** That the two programs plug into each other is the Owner's
  design. What travels, and how, is a proposal and not decided: Ascolta would send what it
  hears (key, tempo, chord) to 응 over a local socket, so 응 plays in the key it is
  listening to. After the first release.
- **Integrated loudness (LUFS), true peak and clipping** in `tools/analyse_file.py`.
- **Code signing** (SignPath Foundation signs open source for free), then an **itch.io
  page**. The Owner's calls.
- **A five-year maintenance pledge**, written down with its scope before launch, if wanted.
- **A closed-by-default slide-out** pointing at the maker's other work, link hidden until
  there is a public page to link to.
- **Short demo videos**, and Reddit only carefully: most audio subreddits restrict
  self-promotion.
