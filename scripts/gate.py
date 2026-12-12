#!/usr/bin/env python3
"""The book's quality gate: what a machine can settle, and nothing else.

Seven checks, each of which has caught a real defect in a book of this shape:

  1  citations   every {Rn} in prose resolves to facts/refs.toml; every registered ref is
                 cited somewhere; a dataset ref carries an http(s) url; recheck_by is future
  2  numbers     every entry in facts/claims.toml still finds its `expect` string on its page
  3  charset     no ASCII quote/comma/colon/semicolon next to Chinese text (「」 and ，；：)
  4  filler      no banned padding phrases; they are what makes a chapter read as summary
  5  tables      every table row carries the same pipe count as its header
  6  links       SUMMARY targets exist, and an in-page link resolves from its own directory
  7  structure   a chapter claiming 已写 has one ### section per checkbox, a table inside, and
                 its stub marker gone — the checks a punctuation gate structurally cannot see
  8  orphans     every src/NN-slug/index.md appears in SUMMARY: mdBook builds the pages SUMMARY
                 names, so a chapter nobody listed sits on disk and stays off the site

`--selftest` builds a miniature book in a temp dir and proves each check can fire. A checker
that has quietly stopped being able to fail reports success for everything after it, which is
why verify.sh runs the selftest first.

Usage:  python3 scripts/gate.py [--quiet] [--selftest]
Exit:   0 clean, 1 defects found
"""

from __future__ import annotations

import datetime as dt
import re
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CJK = re.compile(r"[\u4e00-\u9fff]")
CITE = re.compile(r"\{(R\d+)\}")
CHAPTER_DIR = re.compile(r"^(\d{2})-")
STUB = "只有要点清单，没有成章正文"

ASCII_PUNCT = ",;:'\""
BANNED = [
    "非常重要",
    "值得注意的是",
    "众所周知",
    "不言而喻",
    "毋庸置疑",
    "总而言之",
    "在当今时代",
    "随着区块链技术的不断发展",
    "极大地",
    "大大提升",
    "赋能千行百业",
    "唯一可信",
]


def note(msg: str) -> None:
    print(msg)


# --------------------------------------------------------------------------- helpers


def md_files(root: Path) -> list[Path]:
    return sorted(p for p in (root / "src").rglob("*.md"))


def strip_code(md: str) -> str:
    """Drop fenced blocks and inline spans: code is measured by the labs, not by the gate."""
    out, in_fence = [], False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(re.sub(r"`[^`]*`", "", line))
    return "\n".join(out)


def parse_date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------- checks


def check_refs(root: Path) -> tuple[dict, list[str]]:
    path = root / "facts" / "refs.toml"
    if not path.exists():
        return {}, [f"{path.relative_to(root)}: missing"]
    refs = {r["id"]: r for r in tomllib.loads(path.read_text(encoding="utf-8")).get("ref", [])}
    problems = []
    today = dt.date.today()
    for rid, r in refs.items():
        kind = r.get("kind")
        if kind in {"dataset", "paper", "report"} and not str(r.get("url", "")).startswith("http"):
            problems.append(f"ref {rid}: kind={kind} needs an http(s) url")
        # A law is cited by article, not by link: require the article numbers instead, so the
        # registry says which clause a chapter leans on rather than pointing at a home page.
        if kind in {"law", "policy"} and not str(r.get("articles", "")).strip():
            problems.append(f"ref {rid}: kind={kind} needs the `articles` field")
        due = parse_date(r.get("recheck_by", ""))
        if due is None:
            problems.append(f"ref {rid}: needs recheck_by as YYYY-MM-DD")
        elif due < today:
            problems.append(f"ref {rid}: recheck_by {due} has passed — re-verify and restamp")
    return refs, problems


def check_pending(root: Path) -> list[str]:
    """Verified sources that no chapter cites yet live in facts/pending.toml.

    They cannot sit in refs.toml, because that registry's rule is bidirectional: a ref that
    nobody cites is a defect (it means the prose and the registry disagree). But research
    done now is still worth keeping, so it waits here — and citing one before promoting it
    is the error this check catches, because a {R} marker that resolves to a pending entry
    would silently pass every other check.
    """
    path = root / "facts" / "pending.toml"
    if not path.exists():
        return []
    pending = {r["id"] for r in tomllib.loads(path.read_text(encoding="utf-8")).get("ref", [])}
    problems = []
    for f in md_files(root):
        for rid in CITE.findall(strip_code(f.read_text(encoding="utf-8"))):
            if rid in pending:
                problems.append(
                    f"{f.relative_to(root)}: {{{rid}}} is still in facts/pending.toml — "
                    f"promote it to refs.toml in the same commit that cites it"
                )
    return problems


def check_citations(root: Path, refs: dict) -> list[str]:
    problems, cited = [], set()
    for f in md_files(root):
        md = strip_code(f.read_text(encoding="utf-8"))
        for rid in CITE.findall(md):
            cited.add(rid)
            if rid not in refs:
                problems.append(f"{f.relative_to(root)}: citation {{{rid}}} is not registered")
    for rid in refs:
        if rid not in cited:
            problems.append(f"ref {rid} is registered but never cited")
    return problems


def check_numbers(root: Path) -> list[str]:
    path = root / "facts" / "claims.toml"
    if not path.exists():
        return [f"{path.relative_to(root)}: missing"]
    problems = []
    for n in tomllib.loads(path.read_text(encoding="utf-8")).get("claim", []):
        page = root / n["page"]
        if not page.exists():
            problems.append(f"claim {n['id']}: page {n['page']} does not exist")
            continue
        # Raw text, not strip_code(): the numbers a claim pins usually live inside a fenced
        # arithmetic block, and stripping fences made every one of them unregisterable —
        # the registry then only guarded the easy half.
        text = page.read_text(encoding="utf-8")
        for expect in n.get("expect", []):
            if expect not in text:
                problems.append(
                    f"claim {n['id']}: {n['page']} expects {expect!r} and it is gone "
                    f"(either the page drifted or the registry is stale)"
                )
    return problems


def check_charset(root: Path) -> list[str]:
    problems = []
    for f in md_files(root):
        md = strip_code(f.read_text(encoding="utf-8"))
        for i, line in enumerate(md.splitlines(), 1):
            for j, ch in enumerate(line):
                if ch not in ASCII_PUNCT:
                    continue
                before = line[j - 1] if j else ""
                after = line[j + 1] if j + 1 < len(line) else ""
                if CJK.search(before) or CJK.search(after):
                    problems.append(
                        f"{f.relative_to(root)}:{i}: rule=ascii-punct-in-cjk "
                        f"{ch!r} next to Chinese text — use 「」，；：（全角）"
                    )
                    break
    return problems


def check_filler(root: Path) -> list[str]:
    problems = []
    for f in md_files(root):
        md = strip_code(f.read_text(encoding="utf-8"))
        for phrase in BANNED:
            if phrase in md:
                problems.append(f"{f.relative_to(root)}: banned phrase {phrase!r}")
    return problems


def check_tables(root: Path) -> list[str]:
    problems = []
    for f in md_files(root):
        header_pipes, in_fence = None, False
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if not line.strip().startswith("|"):
                header_pipes = None
                continue
            pipes = line.count("|")
            if header_pipes is None:
                header_pipes = pipes
            elif pipes != header_pipes:
                problems.append(
                    f"{f.relative_to(root)}:{i}: table row has {pipes} pipes, "
                    f"header has {header_pipes}"
                )
    return problems


def check_links(root: Path) -> list[str]:
    """A link that resolves from src/ does not necessarily resolve from the page it sits on."""
    problems, src = [], root / "src"
    summary = src / "SUMMARY.md"
    for _, target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", ""):  # pragma: no cover
        pass
    for _, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", summary.read_text(encoding="utf-8")):
        if not target.startswith(("http", "#")) and not (src / target).exists():
            problems.append(f"SUMMARY.md: link target missing: {target}")
    for f in md_files(root):
        if f.name == "SUMMARY.md":
            continue
        md = strip_code(f.read_text(encoding="utf-8"))
        for label, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", md):
            if target.startswith(("http", "#", "mailto")):
                continue
            t = target.split("#")[0]
            if not t:
                continue
            resolved = (f.parent / t)
            if t.endswith("/"):
                resolved = resolved / "index.md"
            if resolved.exists() or resolved.with_suffix(".md").exists():
                continue
            if (root / "src" / t).exists():
                problems.append(
                    f"{f.relative_to(root)}: link target {target!r} resolves from src/ but not "
                    f"from this page — write ../{t}"
                )
            else:
                problems.append(f"{f.relative_to(root)}: link target {target!r} resolves nowhere")
    return problems


def check_structure(root: Path) -> list[str]:
    """The defects a punctuation gate cannot see: a written chapter with no table, or with
    headings that drifted from its own checklist."""
    problems = []
    for d in sorted(p for p in (root / "src").iterdir() if p.is_dir() and CHAPTER_DIR.match(p.name)):
        f = d / "index.md"
        if not f.exists():
            problems.append(f"{d.name}: index.md missing")
            continue
        md = f.read_text(encoding="utf-8")
        status = re.search(r"\*\*状态\*\*:\s*([^—\n]+)", md)
        status = (status.group(1).strip() if status else "?")
        boxes = re.findall(r"^- \[ \] (.+)$", md, re.M)
        heads = re.findall(r"^### 要点 \d+ · (.+)$", md, re.M)
        tables = len(re.findall(r"^\|.*\|$", md, re.M))
        if status in {"已写", "已复核"}:
            if STUB in md:
                problems.append(f"{d.name}: claims {status} but the stub marker is still there")
            if tables < 3:
                problems.append(f"{d.name}: claims {status} with {tables} table rows — needs a table")
            if not heads:
                problems.append(f"{d.name}: claims {status} with no ### 要点 sections")
            missing = [b for b in boxes if not any(h.startswith(b[:12]) for h in heads)]
            if missing:
                problems.append(
                    f"{d.name}: {len(missing)} checklist item(s) with no matching ### section: "
                    + "; ".join(m[:24] for m in missing[:3])
                )
            extra = [h for h in heads if not any(b.startswith(h[:12]) for b in boxes)]
            if extra:
                problems.append(f"{d.name}: {len(extra)} ### section(s) not in the checklist")
        if status in {"已写", "已复核"} and not re.search(r"^## 自测$", md, re.M):
            problems.append(f"{d.name}: claims {status} without a 自测 section")
    return problems


def check_orphans(root: Path) -> list[str]:
    """A chapter file SUMMARY does not list is a chapter the reader never gets.

    mdBook builds the pages SUMMARY names. A chapter directory nobody linked stays on
    disk, passes every other check here (they all ask about pages that exist), and is
    absent from the site — three chapters of this book spent weeks in exactly that
    state while the gate reported clean.
    """
    src = root / "src"
    summary = (src / "SUMMARY.md").read_text(encoding="utf-8")
    listed = {t.split("#")[0] for _, t in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", summary)}
    problems = []
    for d in sorted(src.iterdir()):
        if not d.is_dir() or not CHAPTER_DIR.match(d.name):
            continue
        rel = f"{d.name}/index.md"
        if rel not in listed:
            problems.append(
                f"src/{rel}: chapter is not listed in SUMMARY.md — mdBook will not build it"
            )
    return problems


def check_all(root: Path) -> list[str]:
    refs, problems = check_refs(root)
    return (
        problems
        + check_citations(root, refs)
        + check_pending(root)
        + check_numbers(root)
        + check_charset(root)
        + check_filler(root)
        + check_tables(root)
        + check_links(root)
        + check_structure(root)
        + check_orphans(root)
    )


# -------------------------------------------------------------------------- selftest

CLEAN_REF = """
[[ref]]
id = "R1"
kind = "setting"
title = "本书的虚构设定（星海装备集团）"
url = ""
recheck_by = "2099-01-01"

[[ref]]
id = "R2"
kind = "law"
title = "保障中小企业款项支付条例（国令第 802 号）"
articles = "第 11 条"
recheck_by = "2099-01-01"
"""

CLEAN_CLAIM = """
[[claim]]
id = "C01"
page = "src/01-a/index.md"
expect = ["7,890 万元"]
"""

BODY_TAIL = """
### 要点 1 · 一笔货款要走哪七站

正文。

| a | b |
|---|---|
| c | d |

| a | b |
|---|---|
| c | d |
"""


def fixture(tmp: Path, refs: str = CLEAN_REF, claims: str = CLEAN_CLAIM,
            body: str | None = None, orphan: bool = False) -> Path:
    (tmp / "facts").mkdir(parents=True)
    (tmp / "facts" / "refs.toml").write_text(refs, encoding="utf-8")
    (tmp / "facts" / "claims.toml").write_text(claims, encoding="utf-8")
    (tmp / "src" / "01-a").mkdir(parents=True)
    page = body if body is not None else (
        "# 第 1 章 · 测试\n\n"
        "> - **状态**: 已写 — 正文完成\n\n"
        "## 这一章讲什么\n\n"
        "账期占用的资金成本是 7,890 万元{R1}，这是本书的设定；条例第 11 条{R2}同向。\n\n"
        "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n\n"
        + BODY_TAIL
        + "\n## 自测\n\n1. 问题。\n"
    )
    (tmp / "src" / "01-a" / "index.md").write_text(page, encoding="utf-8")
    (tmp / "src" / "SUMMARY.md").write_text("# Summary\n\n- [第 1 章](01-a/index.md)\n", encoding="utf-8")
    if orphan:
        (tmp / "src" / "02-b").mkdir(parents=True)
        (tmp / "src" / "02-b" / "index.md").write_text(
            "# 第 2 章 · 测试\n\n> - **状态**: 大纲 — 待写\n", encoding="utf-8"
        )
    return tmp


def selftest() -> int:
    cases = []

    def case(name: str, expect: str, **kw):
        cases.append((name, expect, kw))

    case("clean tree", "")
    case("dangling citation", "citation {R99} is not registered",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n## 这一章讲什么\n\n7,890 万元{R99}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("value drifted on the page", "expects '7,890 万元' and it is gone",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n## 这一章讲什么\n\n7,890 万元改成了 7,900 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n").replace("7,890 万元改成了 ", ""))
    case("registered but uncited", "R2 is registered but never cited",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n## 这一章讲什么\n\n7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("stale recheck_by", "recheck_by 2020-01-01 has passed",
         refs=CLEAN_REF.replace('recheck_by = "2099-01-01"\n\n[[ref]]\nid = "R2"', 'recheck_by = "2020-01-01"\n\n[[ref]]\nid = "R2"'))
    case("law ref without its articles", "needs the `articles` field",
         refs=CLEAN_REF.replace('articles = "第 11 条"', 'articles = ""'))
    case("ascii quote in chinese", "rule=ascii-punct-in-cjk",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n## 这一章讲什么\n\n把'账期'算成 7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("banned filler", "banned phrase",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n## 这一章讲什么\n\n非常重要的是 7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("table pipe mismatch", "table row has 4 pipes, header has 3",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n## 这一章讲什么\n\n7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n\n### 要点 1 · 一笔货款要走哪七站\n\n"
               "| a | b |\n|---|---|\n| 7,890 万元{R1} | x | y |\n\n| a | b |\n|---|---|\n| c | d |\n\n## 自测\n\n1. 问。\n"))
    case("summary link dangling", "link target missing",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n7,890 万元{R1}。\n"))
    case("link relative to the book root", "resolves from src/ but not from this page",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n见[下一章](01-a/index.md)，7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("written chapter with no table", "with 0 table rows",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n\n### 要点 1 · 一笔货款要走哪七站\n\n正文。\n\n## 自测\n\n1. 问。\n"))
    case("checklist item without its section", "no matching ### section",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 —\n\n7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n- [ ] 账期是谁替谁借钱\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("stub marker under a written status", "stub marker is still there",
         body=("# 第 1 章 · 测试\n\n> - **状态**: 已写 — 只有要点清单，没有成章正文\n\n7,890 万元{R1}。\n\n"
               "## 要点清单\n\n- [ ] 一笔货款要走哪七站\n" + BODY_TAIL + "\n## 自测\n\n1. 问。\n"))
    case("chapter file that SUMMARY never lists", "is not listed in SUMMARY.md", orphan=True)

    failures = 0
    for name, expect, kw in cases:
        with tempfile.TemporaryDirectory() as td:
            root = fixture(Path(td), **kw)
            if name == "summary link dangling":
                (root / "src" / "SUMMARY.md").write_text("# Summary\n\n- [x](01-b/index.md)\n", encoding="utf-8")
            problems = check_all(root)
            joined = "\n".join(problems)
            ok = (expect == "" and not problems) or (expect and expect in joined)
            print(f"  [{'ok' if ok else 'FAIL'}] {name}: {len(problems)} finding(s)")
            if not ok:
                failures += 1
                print(f"        expected {expect!r} in:\n        " + "\n        ".join(problems or ["<none>"]))
    print(f"  selftest: {len(cases) - failures}/{len(cases)} cases behaved as designed")
    return 1 if failures else 0


# ------------------------------------------------------------------------------ main


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()

    problems = check_all(ROOT)
    if "--quiet" not in argv:
        refs, _ = check_refs(ROOT)
        claims = tomllib.loads((ROOT / "facts" / "claims.toml").read_text(encoding="utf-8")).get("claim", [])
        kinds: dict[str, int] = {}
        for r in refs.values():
            kinds[r.get("kind", "?")] = kinds.get(r.get("kind", "?"), 0) + 1
        stamped = [r["recheck_by"] for r in refs.values() if r.get("recheck_by")]
        note("== quality gate ==")
        note(f"references   {len(refs)}  " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
        note(f"claims       {len(claims)}")
        note(f"recheck_by   earliest {min(stamped, default='—')}")

    if problems:
        print(f"\n{len(problems)} problem(s):")
        for p in problems:
            print("  " + p)
        return 1
    print("\nquality gate clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
