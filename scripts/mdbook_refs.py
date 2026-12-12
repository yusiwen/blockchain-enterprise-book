#!/usr/bin/env python3
"""mdBook 预处理器：把正文里的 `{Rn}` 渲染成页脚注，定义从 `facts/refs.toml` 生成。

为什么是预处理器，而不是把 `[^R15]: …` 写进源文件：
  1. 源文件里 148 个 `{Rn}` 分布在 29 页。把定义写进源文件，等于把 `refs.toml`
     的标题与条文号复制 29 份，从此有两处真相。
  2. `probe.py` 的 `prose_chars()` 只排除 `-` `#` `>` `|` 和数字列表开头的行，
     `[^R15]: …` 这种行会被当成正文——单页最多 +870 字，第 10 章那类接近 5,100
     上界的章会被顶破带宽。呈现层的改动不该改变门禁的读数。
  3. 生成的位置只有一个：`refs.toml` 变了，下一次构建就跟着变，没有「忘了同步」。

渲染出来的脚注长这样（mdBook 0.5 的 footnote 语法）：

    <sup class="footnote-reference" id="fr-R15-1"><a href="#footnote-R15">1</a></sup>
    …
    <li id="footnote-R15"><p><strong>R15</strong> ·《中华人民共和国密码法》，第 27 条
      — 见<a href="../appendix/compliance.html#r15">附录 C</a> <a href="#fr-R15-1">↩</a></p></li>

编号是**页内序号**（1、2、3…），所以脚注正文以 `**R15**` 开头——否则读者在页面上
看到的只有「¹」，与附录 C 的编号对不上。

脚注文本只放「标题 + 条文号 + 指向附录 C 的链接」。`articles` 里的条文正文（R3 是九条
要点、约 250 字）留在附录 C，页脚要的是「这是哪一份文件」，不是全文。

另外两件事也在这里做，因为它们同样只能从 `refs.toml` 来：
  · 给附录 C 追加一节「来源编号索引」，每行带 `<a id="r15"></a>` 锚点——
    mdBook 不给表格行生成 id，没有锚点，`见附录 C` 只能跳到页首。
  · `--check` 模式：构建后核对每个脚注链接都落到存在的文件与锚点上。

用法（由 book.toml 的 [preprocessor.refs] 调起，不需要手动跑）：
    command = "python3 scripts/mdbook_refs.py"
    python3 scripts/mdbook_refs.py --check      # 构建后：链接是否都能落地
    python3 scripts/mdbook_refs.py --dump R15   # 调试：看这一条的脚注长什么样
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REFS_TOML = ROOT / "facts" / "refs.toml"
BUILD_DIR = ROOT / "book"

MARK = re.compile(r"\{R(\d+)\}")
FENCE = "```"
ARTICLE = re.compile(r"第\s*(\d+(?:\s*[、,，和及]\s*\d+)*)\s*条")
MAX_TITLE = 68
INDEX_ANCHOR_HEADING = "## 附 · 来源编号索引（正文的 `{Rn}` 指向这里）"


# --------------------------------------------------------------------- 数据
def load_refs() -> dict[str, dict]:
    try:
        data = tomllib.loads(REFS_TOML.read_text(encoding="utf-8"))
    except Exception as exc:  # 解析失败就让构建失败，而不是静默跳过脚注
        sys.exit(f"mdbook_refs: 无法解析 {REFS_TOML}：{exc}")
    return {r["id"]: r for r in data.get("ref", [])}


DOC_NO = re.compile(r"([\u4e00-\u9fa5]{0,6}第\s*\d+\s*号|[\u4e00-\u9fa5]{2,6}〔\d{4}〕\s*\d+\s*号)")


def short_title(title: str) -> str:
    """标题截短：切掉较长的括注，但把文号（国令第 802 号 / 银发〔2025〕77 号）留下。

    脚注要的是「这是哪一份文件」——文件名叫什么、哪个号发的，两者都不能丢；
    括注里的其余内容（生效日期、系列号）留在附录 C。
    """
    t = title.strip()
    doc_no = DOC_NO.search(t)
    cut = t.find("（")
    if 12 <= cut:
        t = t[:cut]
    if doc_no and doc_no.group(1) not in t:
        t = f"{t}（{doc_no.group(1)}）"
    if len(t) > MAX_TITLE:
        t = t[:MAX_TITLE].rstrip("，、；; ：:") + "…"
    return t


def article_nums(entry: dict) -> str:
    """从 articles 里抽出「第 9、11、16 条」这种短引用；最多列三个。"""
    arts = entry.get("articles") or ""
    nums: list[str] = []
    for grp in ARTICLE.findall(arts):
        for n in re.split(r"\s*[、,，和及]\s*", grp):
            if n and n not in nums:
                nums.append(n)
    if not nums:
        return ""
    shown = nums[:3]
    text = "第 " + "、".join(shown) + " 条"
    return text + ("等" if len(nums) > len(shown) else "")


def footnote_text(entry: dict, base: str) -> str:
    body = short_title(entry["title"])
    arts = article_nums(entry)
    if arts:
        body += f"，{arts}"
    target = f"{base}appendix/compliance.html#{entry['id'].lower()}"
    return f"**{entry['id']}** · {body} — 见[附录 C]({target})"


def index_line(entry: dict) -> str:
    body = short_title(entry["title"])
    arts = article_nums(entry)
    tail = f"，{arts}" if arts else ""
    return f'- <a id="{entry["id"].lower()}"></a>**{entry["id"]}** · {body}{tail}'


# --------------------------------------------------------------------- 转换
def transform(content: str, path: str, refs: dict[str, dict]) -> str:
    """把 {Rn} 换成 [^Rn]，并在本章末尾补上用到的那几条定义。"""
    lines = content.splitlines()
    used: list[str] = []
    in_fence = False
    for i, line in enumerate(lines):
        if line.strip().startswith(FENCE):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        def sub(m: re.Match) -> str:
            rid = f"R{m.group(1)}"
            if rid not in refs:      # 未登记的编号留给门禁去报，不静默吞掉
                return m.group(0)
            if rid not in used:
                used.append(rid)
            return f"[^{rid}]"

        lines[i] = MARK.sub(sub, line)

    out = "\n".join(lines)
    if used:
        depth = len(Path(path).parts) - 1
        base = "../" * depth
        defs = "\n".join(f"[^{rid}]: {footnote_text(refs[rid], base)}" for rid in used)
        out = out.rstrip() + "\n\n" + defs + "\n"
    return out


def add_index(content: str, refs: dict[str, dict]) -> str:
    """附录 C 末尾追加带锚点的编号索引；已经加过就不再加。"""
    if INDEX_ANCHOR_HEADING in content:
        return content
    body = "\n".join(index_line(r) for r in refs.values())
    return (content.rstrip() + "\n\n" + INDEX_ANCHOR_HEADING + "\n\n"
            + "正文的每个 `{Rn}` 都会渲染成页脚注，点脚注里的「见附录 C」落到下面这一行。"
              "条文正文与转述说明留在这里，脚注只给文件与条号。\n\n" + body + "\n")


def walk(items: list, refs: dict[str, dict]) -> None:
    for item in items:
        if "Chapter" not in item:
            continue
        chapter = item["Chapter"]
        path = chapter.get("path") or ""
        chapter["content"] = transform(chapter["content"], path, refs)
        if path.endswith("appendix/compliance.md"):
            chapter["content"] = add_index(chapter["content"], refs)
        walk(chapter.get("sub_items", []), refs)


# --------------------------------------------------------------------- 校验
def check_links() -> int:
    """构建后跑：每个脚注链接都要落到存在的文件，且锚点真的在那一页里。"""
    problems = []
    pages = sorted(p for p in BUILD_DIR.rglob("*.html") if p.name != "print.html")
    for page in pages:
        html = page.read_text(encoding="utf-8")
        for href in re.findall(r'href="([^"]*appendix/compliance\.html#(r\d+))"', html):
            target, anchor = href
            dest = (page.parent / target.split("#")[0]).resolve()
            if not dest.exists():
                problems.append(f"{page.relative_to(BUILD_DIR)}: 链接目标不存在 {target}")
                continue
            if f'id="{anchor}"' not in dest.read_text(encoding="utf-8"):
                problems.append(f"{page.relative_to(BUILD_DIR)}: 锚点缺失 #{anchor}")
    notes = sum(len(re.findall(r'class="footnote-reference"', p.read_text(encoding="utf-8")))
                for p in pages)
    index = BUILD_DIR / "appendix" / "compliance.html"
    anchors = len(re.findall(r'id="r\d+"', index.read_text(encoding="utf-8"))) if index.exists() else 0
    if problems:
        for p in problems[:10]:
            print(f"[FAIL] {p}")
        return 1
    print(f"footnote links: {notes} 处引用，{anchors} 个锚点，全部可达")
    return 0


def main(argv: list[str]) -> int:
    if "--check" in argv:
        return check_links()
    if "--dump" in argv:
        rid = argv[argv.index("--dump") + 1]
        print(footnote_text(load_refs()[rid], "../../"))
        return 0
    # mdBook 的握手：它先问一句 supports <renderer>，什么都不用回
    if len(argv) > 1 and argv[1] == "supports":
        return 0
    payload = json.load(sys.stdin)
    context, book = payload           # 输入是 [context, book] 两元组
    walk(book["items"], load_refs())  # 0.5 里条目叫 items（旧版叫 sections）
    json.dump(book, sys.stdout)       # 输出只回 book 本身
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
