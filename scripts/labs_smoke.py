#!/usr/bin/env python3
"""Run every Lab the book declares — and count the ones it declares, not the ones that exist.

Why the distinction matters: a runner that iterates `labs/*` reports "2/2 passed" on a book
promising eight, and green-by-absence is the quietest failure a gate can have. So the declared
set comes from the chapters' `**本章 Lab**` lines, and each declared Lab is either

    PASS      a program exists and exits 0
    PENDING   no program yet, and its chapter is still 大纲 (legal; the promise is not made)
    FAIL      no program, but its chapter claims 已写 / 已复核 (a broken promise)

Usage:  python3 scripts/labs_smoke.py [--quiet]
Exit:   0 when nothing is FAIL, 1 otherwise.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
LABS = ROOT / "labs"

CHAPTER_DIR = re.compile(r"^(\d{2})-")
LAB_REF = re.compile(r"Lab\s+(\d+)")


def declared() -> dict[int, tuple[str, str]]:
    """lab number -> (chapter dir, chapter status)."""
    out: dict[int, tuple[str, str]] = {}
    for d in sorted(p for p in SRC.iterdir() if p.is_dir() and CHAPTER_DIR.match(p.name)):
        f = d / "index.md"
        if not f.exists():
            continue
        md = f.read_text(encoding="utf-8")
        m = re.search(r"\*\*本章 Lab\*\*:\s*(.+)", md)
        if not m:
            continue
        ref = LAB_REF.search(m.group(1))
        if not ref:
            continue
        status = re.search(r"\*\*状态\*\*:\s*([^—\n]+)", md)
        out[int(ref.group(1))] = (d.name, status.group(1).strip() if status else "?")
    return out


def find_program(num: int) -> Path | None:
    """A Lab's directory is named after its CHAPTER, its file after the LAB.

    lab 4 lives in labs/12-life-of-a-voucher/lab4_voucher_flow.py — the directory carries the
    chapter number because that is how a reader navigates, and the file carries the lab number
    because that is how the book promises it. Globbing `{num}-*/` here matched nothing and
    reported every written Lab as PENDING, which is the failure this runner exists to prevent.
    """
    hits = sorted(LABS.glob(f"*/lab{num}_*.py"))
    return hits[0] if hits else None


def main(argv: list[str]) -> int:
    quiet = "--quiet" in argv
    decl = declared()
    if not decl:
        print("no Lab is declared by any chapter — nothing to run")
        return 0

    rows, failures = [], 0
    for num in sorted(decl):
        chapter, status = decl[num]
        prog = find_program(num)
        if prog is None:
            if status in {"已写", "已复核"}:
                rows.append((num, chapter, status, "FAIL", "declared and its chapter claims written"))
                failures += 1
            else:
                rows.append((num, chapter, status, "PENDING", "chapter still 大纲"))
            continue
        r = subprocess.run([sys.executable, str(prog)], capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            lines = [ln for ln in r.stdout.strip().splitlines()
                     if ln.strip() and set(ln.strip()) - set("=-")]
            tail = lines[-1] if lines else "(no output)"
            rows.append((num, chapter, status, "PASS", tail.strip()[:70]))
        else:
            rows.append((num, chapter, status, "FAIL", f"exit {r.returncode}: {r.stderr.strip()[:80]}"))
            failures += 1

    if not quiet:
        print(f"{'lab':>3}  {'chapter':<26} {'status':<6} {'result':<8} note")
        for num, chapter, status, result, note in rows:
            print(f"{num:>3}  {chapter:<26} {status:<6} {result:<8} {note}")
        passed = sum(1 for r in rows if r[3] == "PASS")
        pending = sum(1 for r in rows if r[3] == "PENDING")
        print(f"\ndeclared {len(rows)}  passed {passed}  pending {pending}  failed {failures}")
        if pending:
            print("[PENDING] labs whose chapters are still 大纲 — the promise is not yet made")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
