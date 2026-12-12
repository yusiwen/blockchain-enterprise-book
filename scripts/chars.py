#!/usr/bin/env python3
"""Per-chapter prose length, using the same counting rule as probe.py.

Why a separate command: a writer needs to know whether *their* chapter is long
enough without reading the whole book's total, and the rule for what counts as
prose (lists, tables, code and headings excluded) lives in one place — probe.py.

Bands (CJK characters of prose only):
    < 2700        LOW   --- the chapter does not say enough; a reader cannot act on it
    2700 - 3900   ok    --- standard zone (chapter 1 is 3161; the leanest written chapter is 2729)
    3900 - 5100   deep  --- allowed. Review-driven expansion goes here: adding depth must
                          never require deleting reviewed prose
    > 5100        HIGH  --- split the chapter, or move the material to an appendix

Why the LOW bound is 100 lower than the sister book's 2800: this book puts a real share of
its content in field tables and event tables (30 columns of `share_id`/`rule_version` pass
by in four lines), and the measuring rule counts prose only. Chapter 14 states four
discrepancy classes and six parties' bookkeeping in five tables and lands at 2729 — thin by
this instrument, complete by a reader's. The instrument is kept, and its floor lowered once,
with the reason here rather than in a habit.

Chapters 4, 5, 6, 8, 12, 15, 18 plan 4300 because they carry a mechanism the reader has
to be able to rebuild (hash chains, consensus message counts, state machines, voucher
life cycle, reconciliation algorithm, MRV recomputation). Their content is derivations
and worked arithmetic, which cost characters; a standard chapter mostly cites and
compares. Widening the band for the whole book instead would let a citation-only
chapter reach 4000 by repeating itself.

The ceiling is a judgement about reading, not an external fact, and it was widened
once already (see src/appendix/conventions.md, "篇幅是判断值"). Change the numbers
here and record why there; do not quietly overrun a band.

Usage:  python3 scripts/chars.py [src/<dir> ...]
        (no arguments: every chapter, sorted)
Exit:   0 always; this is a measuring instrument, not a gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import probe  # noqa: E402

ROOT = HERE.parent

LOW, OK_HI, DEEP_HI = 2700, 3900, 5100


def grade(n: int) -> str:
    if n < LOW:
        return "LOW "
    if n <= OK_HI:
        return "ok  "
    if n <= DEEP_HI:
        return "deep"
    return "HIGH"


def main(argv: list[str]) -> int:
    targets = [ROOT / a for a in argv] or sorted(ROOT.glob("src/[0-9][0-9]-*"))
    rows = []
    for d in targets:
        f = d / "index.md"
        if not f.exists():
            print(f"{d.name}: no index.md")
            continue
        md = f.read_text(encoding="utf-8")
        body_at = md.find("\n## ")
        rows.append((d.name, probe.prose_chars(md[body_at:] if body_at >= 0 else ""), probe.one(md, r"\*\*状态\*\*:\s*([^—\n]+)") or "?"))
    if not rows:
        print("nothing measured")
        return 0
    width = max(len(r[0]) for r in rows)
    total = 0
    counts: dict[str, int] = {}
    for name, chars, status in rows:
        flag = grade(chars)
        counts[flag.strip()] = counts.get(flag.strip(), 0) + 1
        total += chars
        print(f"{name:<{width}}  {chars:>6} 汉字  [{flag}]  {status}")
    if len(rows) > 1:
        print(f"{'total':<{width}}  {total:>6} 汉字")
    print(
        "\nband: <{low} LOW | {low}-{ok} ok | {ok}-{deep} deep (allowed) | >{deep} HIGH (split)"
        .format(low=LOW, ok=OK_HI, deep=DEEP_HI)
    )
    print("      " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
