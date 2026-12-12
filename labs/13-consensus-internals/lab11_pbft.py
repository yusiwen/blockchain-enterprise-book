#!/usr/bin/env python3
"""Lab 11 · PBFT-lite：把 O(n²) 数成数字，把 f < n/3 算成不等式。

本章要点：
  1. 安全性要「两个 quorum 的交集里至少有一个诚实节点」，活性要「诚实节点凑得够 quorum」，
     两条一起解，才得到 n ≥ 3f + 1
  2. 正常路径 O(n²)，视图切换 O(n³)——BFT 的复杂度不在快的时候
  3. 概率终结里，「六个确认」不是一个常数，它是「对手算力占比」的函数

只用标准库。无参数运行；`--selftest` 只跑断言；`--report` 写 report/metrics.json。

    python3 lab11_pbft.py
    python3 lab11_pbft.py --selftest
    python3 lab11_pbft.py --report
"""

from __future__ import annotations

import json
import sys
from math import exp, factorial
from pathlib import Path

REPORT_DIR = Path(__file__).resolve().parent / "report"
SIG_BYTES = 72          # 一条 Ed25519/SM2 签名连同编码的粗略体积
MSG_OVERHEAD = 100      # 序号、摘要、视图号等头部


# ------------------------------------------------------------ 一、quorum 不等式

def quorum_window(n: int, f: int) -> dict:
    """安全要 q > (n+f)/2，活性要 q ≤ n-f。两者有交集，n ≥ 3f+1 才成立。

    安全：两个 quorum 的签名集合大小各为 q，交集至少 2q - n 个节点；
          要保证交集里有一个诚实节点，必须 2q - n > f，即 q ≥ (n+f+1)/2 向上取整。
    活性：诚实节点只有 n - f 个，凑 quorum 不能超过它，即 q ≤ n - f。
    把 q 的上界代入安全下界：(n+f+1)/2 ≤ n-f  ⇒  n ≥ 3f+1。
    """
    q_min = -(-(n + f + 1) // 2)          # ceil((n+f+1)/2)
    q_max = n - f
    return {
        "n": n,
        "f": f,
        "quorum_min": q_min,
        "quorum_max": q_max,
        "feasible": q_min <= q_max,
        "intersection_at_min": 2 * q_min - n,
        "honest_needed": f + 1,
    }


def conflict_demo(n: int, f: int) -> dict:
    """两个冲突的 quorum 会不会同时形成？

    每个诚实节点对同一序号只投一次票，所以冲突要成立，交集必须全部是作恶节点。
    """
    q = -(-(n + f + 1) // 2)
    inter = 2 * q - n
    return {
        "n": n,
        "f": f,
        "quorum": q,
        "intersection": inter,
        "intersection_must_exceed_f": f,
        "double_commit_possible": inter <= f,
    }


# ------------------------------------------------------------ 二、消息量

def normal_path(n: int) -> dict:
    """一个请求走完 PBFT 正常路径的消息条数。"""
    pre_prepare = n - 1
    prepare = n * (n - 1)
    commit = n * (n - 1)
    total = pre_prepare + prepare + commit
    return {
        "n": n,
        "pre_prepare": pre_prepare,
        "prepare": prepare,
        "commit": commit,
        "total": total,
        "signatures": total,
        "bytes": total * (SIG_BYTES + MSG_OVERHEAD),
    }


def view_change(n: int, f: int) -> dict:
    """视图切换：每个节点广播自己手里的 prepared certificate。

    每个 certificate 含 2f+1 个 prepare 签名，而一个节点最多带 n 个 certificate，
    n 个节点一起广播，于是签名验证次数是 n × n × (2f+1) 的量级。
    """
    per_node = n * (2 * f + 1)
    total_sigs = n * per_node
    return {
        "n": n,
        "f": f,
        "sigs_per_node": per_node,
        "total_signature_checks": total_sigs,
        "bytes": total_sigs * (SIG_BYTES + MSG_OVERHEAD),
    }


# ------------------------------------------------------------ 三、概率终结

def catch_up(q: float, z: int) -> float:
    """比特币白皮书的追赶概率：攻击者占 q，落后 z 个块，最终追上的概率。"""
    p = 1 - q
    lam = z * q / p
    tail = 0.0
    for k in range(z + 1):
        tail += exp(-lam) * lam ** k / factorial(k) * (1 - (q / p) ** (z - k))
    return 1 - tail


def finality_table() -> list[dict]:
    out = []
    for q in (0.10, 0.20, 0.30, 0.40):
        for z in (3, 6, 12):
            out.append({"attacker_share": q, "confirmations": z, "catch_up": catch_up(q, z)})
    return out


# ------------------------------------------------------------ 入口

def selftest() -> int:
    # n ≥ 3f+1 才可行，边界上一格之差
    assert quorum_window(4, 1)["feasible"] is True
    assert quorum_window(7, 2)["feasible"] is True
    assert quorum_window(3, 1)["feasible"] is False, "n=3f 时活性与安全不可兼得"
    assert quorum_window(4, 2)["feasible"] is False, "n=4,f=2 没有可行 quorum"

    # 交集必须超过 f，否则双提交可能
    for n, f in ((4, 1), (7, 2), (10, 3)):
        assert conflict_demo(n, f)["double_commit_possible"] is False
    # 拿掉一个诚实节点：n=4,f=1 的交集只有 2 个节点，超过 f=1，仍安全；
    # 但若把 quorum 降到 2（几个节点就能确认），交集是 0，立刻不安全。
    assert 2 * 2 - 4 <= 1

    # 消息量是 O(n²)，视图切换是 O(n³) 的签名验证
    a, b = normal_path(4), normal_path(7)
    assert b["total"] > 2 * a["total"]
    assert view_change(10, 3)["total_signature_checks"] > normal_path(10)["total"]

    # 概率终结：对手越强，同样的确认数越不管用
    assert catch_up(0.10, 6) < 1e-3
    assert catch_up(0.30, 6) > 1e-2
    assert catch_up(0.40, 6) > 0.4

    print("selftest ok · 9 组断言通过")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()

    print("== 一、quorum 不等式：n ≥ 3f + 1 是解出来的，不是规定的 ==")
    print(f"  {'n':>3} {'f':>2} {'quorum 下界':>10} {'上界 n-f':>9} {'交集':>5} {'可行':>4}")
    for n, f in ((4, 1), (7, 2), (10, 3), (13, 4), (3, 1), (4, 2), (5, 2)):
        w = quorum_window(n, f)
        print(f"  {n:>3} {f:>2} {w['quorum_min']:>10} {w['quorum_max']:>9} "
              f"{w['intersection_at_min']:>5} {'是' if w['feasible'] else '否':>4}")

    print()
    print("== 二、消息量：正常路径 O(n²)，视图切换 O(n³) ==")
    print(f"  {'n':>3} {'正常路径':>8} {'字节':>10} {'视图切换签名':>12} {'字节':>12}")
    for n, f in ((4, 1), (7, 2), (10, 3), (13, 4)):
        np_, vc = normal_path(n), view_change(n, f)
        print(f"  {n:>3} {np_['total']:>8} {np_['bytes']:>10,} "
              f"{vc['total_signature_checks']:>12,} {vc['bytes']:>12,}")

    print()
    print("== 三、概率终结：六确认是一个函数，不是一个常数 ==")
    print(f"  {'攻击者算力':>10} {'3 确认':>10} {'6 确认':>10} {'12 确认':>10}")
    rows = finality_table()
    for q in (0.10, 0.20, 0.30, 0.40):
        vals = [r["catch_up"] for r in rows if r["attacker_share"] == q]
        print(f"  {q:>10.0%} {vals[0]:>10.4f} {vals[1]:>10.4f} {vals[2]:>10.6f}")

    ok = (
        quorum_window(4, 2)["feasible"] is False
        and quorum_window(7, 2)["feasible"] is True
        and view_change(13, 4)["total_signature_checks"] > normal_path(13)["total"]
        and catch_up(0.30, 6) > 0.1
        and catch_up(0.10, 6) < 0.001
    )

    if "--report" in argv:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORT_DIR / "metrics.json"
        payload = {
            "quorum": [quorum_window(n, f) for n, f in ((4, 1), (7, 2), (10, 3), (13, 4))],
            "conflict": [conflict_demo(n, f) for n, f in ((4, 1), (7, 2), (10, 3))],
            "normal_path": [normal_path(n) for n in (4, 7, 10, 13)],
            "view_change": [view_change(n, f) for n, f in ((4, 1), (7, 2), (10, 3), (13, 4))],
            "finality": finality_table(),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nreport written: {path}")

    print("\n结论：" + ("三条都按设计成立：不等式解得出 3f+1、切换比正常路径贵一个 n、六确认随对手算力塌下去。"
                     if ok else "有结论未成立，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
