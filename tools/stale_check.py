"""Find dead words that still read as live in the docs a session reads at standup.

    python tools/stale_check.py            report
    python tools/stale_check.py --allow    write every current ERROR into the
                                           allow file as REVIEWED -- see below
    python tools/stale_check.py --selftest prove it can go red

## What this is for, and why it is a check rather than a proofread

Projects rename things: a product title, a character, a currency, a tool. A
fresh session that opens a doc at standup and reads the old name believes it,
and builds on it. **A once-over cannot guard that.** It passes on a Tuesday and
is wrong by Friday, and a month later nobody can tell *"I read it and it was
clean"* from *"I did not read it."* So this is a check, and `--selftest` proves
it goes red on demand.

## The hard part is not finding the words. It is the allowed contexts

One word can mean several things, and only one of them is stale; and a literal
path or a quoted decision may legitimately keep the old name. So there are three
escapes, in order of bluntness:

1. **`history` files in `stale_words.json`** are exempt whole. They are the
   record of the word dying and are supposed to contain it.
2. **`skip` severity** records a term somebody will eventually propose that is
   not actually stale, so the argument is only had once.
3. **`stale_allow.json` allows ONE LINE at a time, keyed by the exact text of
   that line.** Not by line number, which drifts silently. **Edit an allowed
   line and it re-flags**, which is the property that makes an allowance safe:
   it expires the moment the sentence around it changes.

A term in `stale_words.json` looks like:
    {"term": "OldName", "live": "NewName", "severity": "error",
     "why": "renamed 2026-01-01", "case_sensitive": true}
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORDS = ROOT / "tools" / "stale_words.json"
ALLOW = ROOT / "tools" / "stale_allow.json"

# What a fresh session actually reads: CLAUDE.md, the README a new collaborator
# starts from, and the top-level docs. The blast radius IS the scope.
SCAN = ("CLAUDE.md", "README.md", "docs/*.md")


def _load(p: pathlib.Path, default):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def _targets(cfg) -> list[pathlib.Path]:
    hist = tuple(cfg.get("history", ()))
    out: list[pathlib.Path] = []
    for pat in SCAN:
        for p in sorted(ROOT.glob(pat)):
            rel = p.relative_to(ROOT).as_posix()
            if any(rel == h or rel.startswith(h) for h in hist):
                continue
            out.append(p)
    return out


def scan(cfg, allow) -> list[dict]:
    """Every live hit, as dicts. Allowed lines are dropped here, not later."""
    hits: list[dict] = []
    terms = [t for t in cfg.get("terms", []) if t.get("severity") in ("error", "warn")]
    for path in _targets(cfg):
        rel = path.relative_to(ROOT).as_posix()
        allowed = set(allow.get(rel, {}).keys())
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped in allowed:
                continue
            for t in terms:
                flags = 0 if t.get("case_sensitive") else re.I
                if re.search(re.escape(t["term"]), line, flags):
                    hits.append({"file": rel, "line": n, "text": stripped,
                                 "term": t["term"], "live": t.get("live", ""),
                                 "severity": t["severity"], "why": t.get("why", "")})
                    break
    return hits


def report(hits) -> int:
    errors = [h for h in hits if h["severity"] == "error"]
    warns = [h for h in hits if h["severity"] == "warn"]
    print("stale_check")
    print("  %d error(s), %d warning(s)" % (len(errors), len(warns)))
    for label, group in (("STALE -- reads as live and is not", errors),
                         ("NEEDS EYES", warns)):
        if not group:
            continue
        print("\n%s\n%s" % (label, "-" * len(label)))
        for h in group:
            print("  %s:%d  %r" % (h["file"], h["line"], h["term"]))
            print("      %s" % h["text"][:120])
            print("      now: %s" % h["live"])
    if errors:
        print("\nFix the line, or allow it one line at a time:")
        print("  python tools/stale_check.py --allow   (then EDIT the reasons)")
    elif not warns:
        print("  nothing stale in the docs a session reads at standup")
    return 1 if errors else 0


def write_allow(hits, allow) -> int:
    """Bulk-add current errors. The reason field is deliberately left blank.

    An allowance with no reason is worse than no allowance, so this writes
    `REASON REQUIRED` and CI is not the place that notices -- a human
    reading the diff is. Bulk-allowing is a convenience, never an approval.
    """
    added = 0
    for h in hits:
        if h["severity"] != "error":
            continue
        allow.setdefault(h["file"], {})
        if h["text"] not in allow[h["file"]]:
            allow[h["file"]][h["text"]] = "REASON REQUIRED"
            added += 1
    ALLOW.write_text(json.dumps(allow, indent=2, ensure_ascii=False) + "\n",
                     encoding="utf-8")
    print("wrote %d allowance(s) to %s" % (added, ALLOW.relative_to(ROOT).as_posix()))
    print("EVERY ONE SAYS 'REASON REQUIRED'. Fill them in or delete them.")
    return 0


def selftest(cfg, allow) -> int:
    """Plant a dead word in a real live doc, confirm red, put it back.

    The cheapest way to trust a check is to break it on purpose once. This does
    it every run, against a REAL scanned file rather than a fixture, because a
    fixture proves the regex works and not that the file set is right. The
    planted word is synthetic, so the selftest works with an empty glossary.
    """
    targets = _targets(cfg)
    if not targets:
        print("selftest: no scanned docs at all; the scan set is wrong")
        return 1
    victim = targets[0]
    planted = "Stale-selftest-dead-word"
    cfg = dict(cfg)
    cfg["terms"] = list(cfg.get("terms", [])) + [{
        "term": planted, "live": "(nothing)", "severity": "error",
        "why": "selftest", "case_sensitive": True}]
    # BYTES, not text: reading with universal newlines and writing LF back
    # would silently rewrite every line ending in a file it promised to restore.
    original = victim.read_bytes()
    before = len([h for h in scan(cfg, allow) if h["severity"] == "error"])
    try:
        victim.write_bytes(original + b"\n" + planted.encode("utf-8") + b"\n")
        after = len([h for h in scan(cfg, allow) if h["severity"] == "error"])
    finally:
        victim.write_bytes(original)
    restored = len([h for h in scan(cfg, allow) if h["severity"] == "error"])
    ok = (after == before + 1 and restored == before
          and victim.read_bytes() == original)
    print("selftest (%s): %d error(s) clean, %d with a planted word, %d after restore"
          % (victim.relative_to(ROOT).as_posix(), before, after, restored))
    print("  %s" % ("PASS -- the check can go red" if ok else
                    "FAIL -- it did not react to a planted dead word"))
    if victim.read_bytes() != original:
        print("  FAIL -- %s was not restored" % victim.name)
        return 1
    return 0 if ok else 1


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--allow", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    cfg = _load(WORDS, {"terms": [], "history": []})
    allow = _load(ALLOW, {})
    if args.selftest:
        return selftest(cfg, allow)
    hits = scan(cfg, allow)
    if args.allow:
        return write_allow(hits, allow)
    return report(hits)


if __name__ == "__main__":
    sys.exit(main())
