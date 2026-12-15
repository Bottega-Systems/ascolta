"""The two checks that keep the docs honest. Both run on every pull request.

    python tools/doc_check.py --label       CLAUDE.md opens with the warning label
    python tools/doc_check.py --refs        nothing points at a file that is not there
    python tools/doc_check.py --selftest    prove both can go red

**--label.** The Bottega Tesseract warning label sits at the top of CLAUDE.md, so
every session reads it before anything else. This fails if the label is missing,
moved down, or lost one of its two versions, or if CLAUDE.md passes 300 lines
(it loads into every turn, so its length is a cost).

**--refs.** Every `docs/...`, `tools/...`, `plugin/...` or `.github/...` path cited
in CLAUDE.md, README.md or docs/*.md exists on disk, outside code blocks. A dead path reads as a good
pointer, and the reader concludes the file was deleted on purpose.

The two checks are the label check (`--label`, the CI job `stamp`) and the reference
check (`--refs`, the CI job `references`). The job names stay as they are because a
ruleset can require them by name.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CAP = 300

# What must open CLAUDE.md, in this order, within the first lines.
LABEL_HEAD = "## Bottega Tesseract warning label"
LABEL_PARTS = (
    "To believe it can be done, is to know it can be done, and vice-versa.",
    "Claude is AI and can make mistakes.",
)
LABEL_WITHIN = 40  # lines

# A cited repo path: starts at a top-level folder we own, ends in a file extension.
REF_RE = re.compile(
    r"(?<![\w/.-])((?:docs|tools|plugin|\.github)/[\w./-]*?\.(?:md|py|yml|json|txt|sh))\b"
)


def label_problems(text: str) -> list[str]:
    lines = text.splitlines()
    out: list[str] = []
    if len(lines) > CAP:
        out.append(f"CLAUDE.md is {len(lines)} lines; the cap is {CAP}")
    head = "\n".join(lines[:LABEL_WITHIN])
    if LABEL_HEAD not in head:
        out.append(f"'{LABEL_HEAD}' is not in the first {LABEL_WITHIN} lines")
    for part in LABEL_PARTS:
        if part not in head:
            out.append(f"the label has lost: {part!r}")
    return out


def ref_problems(files: list[pathlib.Path], root: pathlib.Path) -> list[str]:
    out: list[str] = []
    for f in files:
        fenced = False  # a path inside a code block is an example, not a pointer
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            for ref in REF_RE.findall(line):
                if "*" in ref or "<" in ref:
                    continue
                if not (root / ref).exists():
                    out.append(f"{f.relative_to(root).as_posix()}:{n} -> {ref}")
    return out


def sources(root: pathlib.Path) -> list[pathlib.Path]:
    found = [root / "CLAUDE.md", root / "README.md"] + sorted((root / "docs").glob("*.md"))
    return [p for p in found if p.exists()]


def report(name: str, problems: list[str]) -> int:
    print(name)
    for p in problems:
        print("  FAIL", p)
    print("  ok" if not problems else f"  {len(problems)} problem(s)")
    return 1 if problems else 0


def selftest() -> int:
    good = "# x\n\n" + LABEL_HEAD + "\n\n**" + LABEL_PARTS[0] + "**\n\n" + LABEL_PARTS[1] + "\n"
    cases = [
        ("a good label passes", label_problems(good) == []),
        ("a missing label fails", label_problems("# x\n") != []),
        ("a label pushed down fails", label_problems("\n" * LABEL_WITHIN + good) != []),
        ("a label missing a version fails", label_problems(good.replace(LABEL_PARTS[1], "")) != []),
        ("an overlong file fails", label_problems(good + "x\n" * CAP) != []),
    ]
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        r = pathlib.Path(d)
        (r / "docs").mkdir()
        (r / "docs" / "REAL.md").write_text("x", encoding="utf-8")
        doc = r / "README.md"
        doc.write_text("see docs/REAL.md\n", encoding="utf-8")
        cases.append(("a live path passes", ref_problems([doc], r) == []))
        doc.write_text("see docs/GONE.md\n", encoding="utf-8")
        cases.append(("a dead path fails", ref_problems([doc], r) != []))
        doc.write_text("```\n# docs/GONE.md\n```\nsee docs/REAL.md\n", encoding="utf-8")
        cases.append(("a path in a code block is an example", ref_problems([doc], r) == []))
    bad = [name for name, ok in cases if not ok]
    for name, ok in cases:
        print("  ok  " if ok else "  FAIL", name)
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--label", action="store_true")
    ap.add_argument("--refs", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not (a.label or a.refs):
        a.label = a.refs = True
    rc = 0
    if a.label:
        claude = ROOT / "CLAUDE.md"
        text = claude.read_text(encoding="utf-8") if claude.exists() else ""
        rc |= report("label", label_problems(text) if text else ["CLAUDE.md is missing"])
    if a.refs:
        rc |= report("references", ref_problems(sources(ROOT), ROOT))
    return rc


if __name__ == "__main__":
    sys.exit(main())
