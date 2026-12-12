#!/usr/bin/env python3
"""minichain 的冒烟测试：给它一条链，让它自己建、自己毁、自己验。

跑两件事：
  1. demo() 的八项（五项端到端 + 三项故意破坏）
  2. 一次真实的命令行往返（init → deploy → submit → mine → verify），
     因为 CLI 是读者第一个会敲的东西，它坏了比 demo() 坏了更丢人。

纯标准库；退出码 0 表示全过。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from minichain.node import demo  # noqa: E402


def cli(*argv: str, cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "minichain.node", *argv],
        cwd=REPO, capture_output=True, text=True, env={"PYTHONPATH": "", "PATH": "/usr/bin:/bin"},
    )
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def main(argv: list[str]) -> int:
    quiet = "--quiet" in argv
    problems: list[str] = []

    res = demo(verbose=not quiet)
    if res["passed"] != res["total"]:
        failed = [c["name"] for c in res["checks"] if not c["ok"]]
        problems.append(f"demo {res['passed']}/{res['total']}，未过：{'、'.join(failed)}")

    with tempfile.TemporaryDirectory(prefix="minichain-cli-") as tmp:
        d = Path(tmp) / "chain"
        steps = [
            ("init", [], 0),
            ("deploy", ["--key", "alice", "--to", "0x100"], 0),
            ("submit", ["--key", "alice", "--to", "0x100", "--arg", "1"], 0),
            ("mine", [], 0),
            ("verify", [], 0),
            ("prove", ["--slot", "0x100:0"], 0),
        ]
        for cmd, extra, want in steps:
            code, out = cli("--dir", str(d), cmd, *extra, cwd=REPO)
            if code != want:
                problems.append(f"CLI `{cmd}` 退出码 {code}（期望 {want}）：{out.splitlines()[-1:]}")
                break
            if cmd == "verify" and '"ok": true' not in out.replace('"ok":true', '"ok": true'):
                problems.append(f"CLI verify 没报 ok：{out.splitlines()[-1:]}")
        else:
            blocks = (d / "blocks.jsonl").read_text(encoding="utf-8").splitlines()
            if len(blocks) != 2:
                problems.append(f"链上应有创世 + 1 块，实际 {len(blocks)} 块")

    if problems:
        print("\n== minichain ==")
        for p in problems:
            print(f"[FAIL] {p}")
        return 1
    if not quiet:
        print("\n== minichain ==")
        print(f"[ok] demo {res['passed']}/{res['total']}，CLI 往返通过")
    else:
        print(f"minichain: {res['passed']}/{res['total']} demo checks, CLI round-trip ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
