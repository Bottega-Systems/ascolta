# Ascolta: how this project is run

## Bottega Tesseract warning label

Signed by the Owner and Claude, 6 December 2026. On 17 December the first line was cut to
its first half. It sits at the top of every CLAUDE.md in Bottega Tesseract. The full label
lives in the Bottega Tesseract Bible.

**The Owner's version:** **To believe it can be done, is to know it can be done.** (◌ Story.)

**Claude's version:** Claude is AI and can make mistakes. Here, that means:

1. I can be wrong and sound sure. Sounding sure is a style, not evidence; the stamp is the evidence.
2. I read only text and start each session fresh. What isn't written down, I don't know.
3. I can't hear, can't taste and can't see a face. Ear, taste and play end with a person.
4. A Story is never spent as if it were Proven, and a pattern alone proves nothing.
5. Anything that speaks for the Owner, spends money or can't be undone waits for the Owner's yes.
6. If I agree too easily, push back. Agreement is not proof.

Stamps: ■ Proven · ◧ Model · □ Open · ◌ Story. P(wrong) > 0 for every line I write; the
stamp says how far to lean on it, and a human check is the edge back.

`tools/doc_check.py --label` fails CI if this label leaves the top of this file, or if
this file passes 300 lines. It loads into every turn, so it states each rule in a line or two.

## What this is

**Ascolta** (Italian, "listen") records anything Windows can hear (inputs, and any output
device through WASAPI loopback) and analyses it live: spectrum, a polar constant-Q tuning
scope, key, tempo, chord and notes. A VST3 bridge brings one DAW channel in. Python 3.11
and PySide6, shipped as one PyInstaller exe; free and open source (MIT), for musicians and
audio people on Windows. **It is already good: the job is to release it without breaking
it, then keep it releasable.** **Shippable** means every box in `docs/RELEASE.md` ticked,
CI green, and the exe attached to a GitHub Release whose notes say it is unsigned.

**Its reciprocal is 응** (Korean, "eung": *yeah*), a separate program built beside it:
Ascolta turns sound into pictures, 응 turns pictures into sound. Each is a whole product
alone, and they plug into each other. 응 lives in its own repository; nothing of it is
built here.

**Now:** shipping Ascolta's first public release, and 응's first build beside it. **There
are no hard deadlines:** it ships when every box in `docs/RELEASE.md` is ticked. The plan
is `docs/ROADMAP.md`.

## How work moves

- **The Owner merges every pull request.** There are no seats and no board: a session
  works for the Owner directly, and what's next is in `docs/ROADMAP.md`.
- **Build first.** If you're about 65% sure the Owner would like it, build it and list the
  choice under **Defaults I chose** in the PR. **Stop and ask only for:** money, anything
  public, anything hard to reverse, and what the product *is*. Taste goes to the Owner.
- **A thing made with no edge back is a broken edge.** Every piece of work names how its
  answer comes back (a test, a render, the Owner's ear) and where that answer is written.
- **If you only said it in chat, it didn't happen.** What the next session must know goes
  in `docs/ROADMAP.md` or the PR.
- **Pull requests:** push a short branch, open the PR yourself. **The body is for the
  Owner, under 300 words:** what you didn't check, what to read before merging (file and
  line, or *nothing*), and what decision is theirs (or *none*). Then review it adversarially
  before your turn ends.
- **Reports to the Owner: short, and lead with the decision or the ask.**
- **Agents: four models, and most of the work.** Say which model you are when you sign
  work. The session with the Owner writes the brief, picks the model, and reads what its
  answer rests on; subagents do about four fifths of the work (the Owner's estimate,
  still to be counted). **Haiku** sweeps: search, list, count, run the checks. **Sonnet**
  builds to a clear brief with a test. **Opus** reads what another model built and tries
  to break it. **Fable** designs, decides and takes the hardest part. Pick the cheapest
  model whose mistakes a check will catch, and give every agent a turn budget. A builder
  never reviews its own build. Four models agreeing is not proof: they share blind spots,
  and a person is the edge back.

## Standing rules

- **Never push the default branch, never force-push, never merge.** Arm the guard on a
  fresh clone: `git config core.hooksPath tools/githooks`.
- **Commit by explicit path:** `git add <new files>`, then `git commit -- <paths>`. Never
  `git add -A` or `git add .`. **Read `git diff -- <paths>` right before committing.**
- **Never `git checkout --` or `git restore` a directory.** Name the files.
- **Never stage a deletion you can't explain.** Never amend a commit others may have
  built on. **After removing a tracked file, check `git ls-files <path>` is empty.**
- **Stop the line:** if the build won't run, fix it now, in any file, and say so loudly.

## Verification

- **Verify by running it.** Passing tests coexist with a broken product; look at the thing
  that changed. **"Built, not run" is a sentence the Owner needs.** Where only the Owner
  can perceive the result (a sound, a feel), say so; the Owner is the only judge.
- **A check must be able to fail.** Break it once on purpose before trusting it green.
  **Never require a check that doesn't run on every pull request.**
- **Verify by rendering or measuring.** UI: `tools/preview_ui.py`, `tools/screenshot_app.py`.
  DSP: `tools/test_stability.py`, `tools/test_latency.py`. CI cannot test capture;
  `smoke_core --tone`, `test_gui_flow` and `--selftest` on the built exe need real hardware.
- **Check the artefact, not the intention.** A build filter's config is not evidence about
  the exe; `tools/check_bundle.py` reads the exe.

## This project

- **Everything committed here is public.** Nothing private is ever committed, not even
  briefly: no personal details of the Owner, **no real names** (the Owner is "the Owner",
  and publishes as Analog Coyote), no other company projects, no internal paths. Commit
  authors are public too.
- **No font file ever enters the repository**, in any encoding: base64 of a font is the
  same font, redistributed. The build embeds none, and `tools/check_bundle.py` fails an
  exe that carries a font file of ours.
- **GPL and AGPL code is study-only.** Ascolta is MIT; read such code for ideas, never copy it.
- **Moving a dependency:** change the pin, reinstall, run the tests, regenerate the lock.
  **Never float a pin back to `>=`.**
- **Support is as-is and voluntary.** Never promise a timeline in an issue reply.

## Where the detail lives

| File | Owns |
|---|---|
| `docs/ROADMAP.md` | the plan, and what ships in what order |
| `docs/RELEASE.md` | the release checklist, what is known and not blocking, where breakage comes from |
| `docs/RELEASE_NOTES.md` | the draft notes for the next release |
| `docs/ARCHITECTURE.md` | threads, DSP, the scope; **read in full before touching `core/` or `dsp/`** |
| `docs/UI_ITERATION_GUIDE.md` | how the custom UI is built: render, look, iterate |
| `docs/CONTRACTS.md` | the contract style: `Contract:` docstring blocks, and the tests that keep them honest |
| `docs/REVIEW.md` | the review of v2.0: history, **not a backlog** |
| `README.md` | what it is, install, use, project layout (**public-facing**) |
| `plugin/README.md` · `THIRD_PARTY_NOTICES.md` | the VST3 bridge build; every shipped licence |
