"""Check what a built Ascolta.exe actually ships.

    python tools/check_bundle.py [dist/Ascolta.exe]

Every build gets the same checks. (`--release` is still accepted so old command
lines work; it changes nothing.)

**No font file ships.** The Owner dropped the segment font on 2026-12-08: every
readout is drawn from geometry, so the exe must hold no entry ending in .ttf, .otf,
.ttc, .woff or .woff2 under ascolta/ (any depth), and no entry anywhere whose name
matches 14.?segment.?led (any case). Font files outside ascolta/ (Qt's own) are
tolerated: the Qt runtime is not ours to police by extension.

**A licence is a claim about the bundle, so it gets checked against the bundle.**
THIRD_PARTY_NOTICES.md says the executable carries exactly one PortAudio -- the plain
64-bit build -- and no ASIO. The spec enforces that with a filter, and this proves
the filter worked on the thing a user downloads rather than on the list the spec
built.

Why it exists: the first version of that filter ran on the wrong list and passed while
shipping every build. `sounddevice` is a single module, so PyInstaller's
`collect_*("sounddevice")` collect nothing and the DLLs arrive through a hook instead.
A check on intentions cannot see that. A check on the archive can.

The decisions live in evaluate(), a pure function of the entry names, so
tools/test_check_bundle.py can prove each rule can fail without building an exe.

Exit 1 on any failure.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

EXPECT_PORTAUDIO = "libportaudio64bit.dll"
FONT_EXTENSIONS = (".ttf", ".otf", ".ttc", ".woff", ".woff2")
OWN_PREFIX = "ascolta/"
FONT_NAME_RE = re.compile(r"14.?segment.?led", re.IGNORECASE)


def evaluate(names: list[str]) -> list[tuple[bool, str, str]]:
    """Every check as (passed, label, detail), for a list of archive entry names."""
    names = [n.replace("\\", "/") for n in names]
    results: list[tuple[bool, str, str]] = []

    def check(ok: bool, label: str, detail: str = "") -> None:
        results.append((ok, label, detail))

    portaudio = sorted(Path(n).name for n in names
                       if Path(n).name.lower().startswith("libportaudio"))
    check(portaudio == [EXPECT_PORTAUDIO], "exactly one PortAudio, the plain 64-bit build",
          ", ".join(portaudio) or "none")
    check(not any("asio" in p.lower() for p in portaudio), "no ASIO build (GPL-3.0)")

    check(any(Path(n).name.lower().startswith("libsndfile") for n in names),
          "libsndfile present")
    check("_soundfile_data/COPYING" in names, "libsndfile's LGPL text ships with it")

    fonts = sorted({n for n in names
                    if (n.lower().startswith(OWN_PREFIX)
                        and n.lower().endswith(FONT_EXTENSIONS))
                    or FONT_NAME_RE.search(n)})
    check(not fonts, "no font file under ascolta/ (.ttf .otf .ttc .woff .woff2), and no entry named like 14 segment LED", ", ".join(fonts))
    return results


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    exe = Path(args[0] if args else "dist/Ascolta.exe")
    if not exe.exists():
        print(f"FAIL  no executable at {exe}")
        return 1

    from PyInstaller.archive.readers import CArchiveReader

    names = [n.replace("\\", "/") for n in CArchiveReader(str(exe)).toc]
    print(f"bundle check: {exe}  ({len(names)} entries)")
    if "--release" in sys.argv[1:]:
        print("  note: --release changes nothing; every build gets the same checks")

    results = evaluate(names)
    for ok, label, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  {detail}" if detail else ""))
    failures = [label for ok, label, _ in results if not ok]

    print("\nALL PASS" if not failures else f"\n{len(failures)} FAILURE(S)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
