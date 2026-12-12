#!/usr/bin/env python3
"""把 book/404.html 里的相对资源路径改成绝对路径。

为什么需要这一步：mdBook 写出的 404.html 用相对路径引用 css/js（`css/variables-x.css`）。
GitHub Pages 在每个缺失的深层路径上都回这一页，而浏览器是按**被请求的地址**解析相对
路径的，不是按这一页实际存放的位置——于是 `/book/29-governance/nope.html` 会去找
`/book/29-governance/css/variables-x.css`，404 页本身没有样式。

`site-url` 改不了这件事：mdBook 0.5.4 的 404 模板不读它。

用法：python3 scripts/fix404.py [--quiet]   （在 mdbook build 之后跑）
退出码：0 改完或无需改动；1 找不到 book/404.html 而 book.toml 里配了 site-url。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOK_TOML = ROOT / "book.toml"
NOT_FOUND = ROOT / "book" / "404.html"

# href="x" / src="x"，只要 x 是相对路径就前缀 site-url。
ATTR = re.compile(r'(?P<attr>\b(?:href|src)=")(?P<url>[^"]+)"')


def site_url() -> str:
    text = BOOK_TOML.read_text(encoding="utf-8")
    m = re.search(r'^\s*site-url\s*=\s*"([^"]*)"', text, re.MULTILINE)
    return m.group(1) if m else ""


def is_relative(url: str) -> bool:
    return not (
        url.startswith(("http://", "https://", "//", "/", "#", "mailto:", "data:"))
        or url == ""
    )


def main() -> int:
    quiet = "--quiet" in sys.argv[1:]
    base = site_url()
    if not base:
        if not quiet:
            print("404 路径：book.toml 没有 site-url，跳过")
        return 0
    if not NOT_FOUND.exists():
        print(f"404 路径：{NOT_FOUND} 不存在（先跑 mdbook build）", file=sys.stderr)
        return 1

    html = NOT_FOUND.read_text(encoding="utf-8")
    if not base.endswith("/"):
        base += "/"
    changed = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal changed
        url = m.group("url")
        if not is_relative(url):
            return m.group(0)
        changed += 1
        return f'{m.group("attr")}{base}{url}"'

    out = ATTR.sub(repl, html)
    if changed:
        NOT_FOUND.write_text(out, encoding="utf-8")
    if not quiet:
        print(f"404 路径：{changed} 处相对资源改为 {base}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
