"""命令行：跑十步业务流，打印一页纸。

    python3 -m scenario.run                 # 全部十步
    python3 -m scenario.run --upto 6        # 只跑到链上证明
    python3 -m scenario.run --json          # 机器可读（给门禁与 CI）
    python3 -m scenario.run --keep /tmp/x   # 把链留在指定目录，看得见 blocks.jsonl

退出码是唯一判据：十步的断言全过才是 0。`--quiet` 只打印一行结论，供 verify.sh 用。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:                                  # 允许 `python3 -m scenario.run` 与直接执行
    from .story import FACE, TERM_DAYS, VOUCHER_NO, Story, yuan
except ImportError:                   # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scenario.story import FACE, TERM_DAYS, VOUCHER_NO, Story, yuan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scenario", description="一条连续的业务流（十步）")
    ap.add_argument("--upto", type=int, default=10, help="只跑到第 N 步")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--quiet", action="store_true", help="只打印结论行")
    ap.add_argument("--keep", default=None, help="把链的目录留在这里，便于查看")
    args = ap.parse_args(argv)

    story = Story(Path(args.keep) if args.keep else None)
    try:
        steps = story.run(upto=args.upto)
        passed = sum(1 for s in steps if s.ok)
        total = len(steps)

        if args.json:
            print(json.dumps({
                "steps": [{"n": s.n, "title": s.title, "ok": s.ok,
                           "lines": s.lines, "data": s.data} for s in steps],
                "passed": passed, "total": total,
                "chain_dir": str(story.chain_dir) if args.keep else None,
            }, ensure_ascii=False, indent=2))
        elif args.quiet:
            bad = [s for s in steps if not s.ok]
            if bad:
                print(f"scenario: {passed}/{total} 步通过，未过：" +
                      "、".join(f"第 {s.n} 步 {s.title}" for s in bad))
            else:
                print(f"scenario: {passed}/{total} 步通过（凭证 {VOUCHER_NO}，"
                      f"{FACE // 100:,} 元，{TERM_DAYS} 天）")
        else:
            for s in steps:
                mark = "ok  " if s.ok else "FAIL"
                print(f"\n[{mark}] 第 {s.n} 步 · {s.title}")
                for line in s.lines:
                    print(f"       {line}")
            print(f"\n{passed}/{total} 步通过")
            if args.keep:
                print(f"链目录：{story.chain_dir}（blocks.jsonl 里能看到每一步的锚定）")
        return 0 if passed == total else 1
    finally:
        story.close()


if __name__ == "__main__":
    raise SystemExit(main())
