#!/usr/bin/env python3
"""Lab 4 · 一条凭证的一生：确权、拆分、贴现、清算、违约，以及两种追索条款。

本章要点里的数字都从这里出：
  5. 确认 1000 万凭证、B 拿走 500 万、C 拿走 300 万、D 拿走 200 万
  6. 贴现率 7%（年化）、90 天，D 实收多少
  7. 到期不付时，有追索与无追索下各方的净损失

金额一律用「分」的整数。浮点在分摊与守恒检查里会咬人，而这份 Lab 的核心断言就是守恒。

    python3 lab4_voucher_flow.py
    python3 lab4_voucher_flow.py --selftest
    python3 lab4_voucher_flow.py --report
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

FACE = 10_000_000_00          # 1000 万元，单位：分
SHARES = {"B": 5_000_000_00, "C": 3_000_000_00, "D": 2_000_000_00}
DISCOUNT_BP = 700             # 年化 7%
DAYS = 90
YEAR = 360                    # 票据与保理惯例用 360 天年基；用 365 会让答案差几十元，说明清楚即可


def discount_interest(face: int, bp: int, days: int) -> int:
    """贴息 = 面值 × 年化 × 天数 / 年基。整数运算，向下取整到分。"""
    return face * bp * days // (10_000 * YEAR)


def selftest() -> int:
    # 守恒：份额之和必须等于面值
    assert sum(SHARES.values()) == FACE, "份额之和必须等于凭证面值"

    interest = discount_interest(SHARES["D"], DISCOUNT_BP, DAYS)
    # 200 万 × 7% × 90/360 = 35,000 元 = 3,500,000 分（单位是分，不是元）
    assert interest == 3_500_000, f"expected 3,500,000 分, got {interest}"

    # 无追索：资金方自担；D 已贴现出表，损失落在资金方
    nr = default_no_recourse(interest)
    assert nr["bank"] == -(SHARES["D"] - interest), "无追索下资金方损失的是放款本金"
    # 有追索：每一手承担自己转出的份额，资金方收回
    wr = default_with_recourse(interest)
    assert wr["bank"] == 0, "有追索下资金方本金全额收回"
    assert wr["B"] == -SHARES["B"] and wr["C"] == -SHARES["C"] and wr["D"] == -SHARES["D"]
    print("selftest ok")
    return 0


def default_no_recourse(interest: int) -> dict[str, int]:
    """A 到期不付。无追索：持有人自认损失，D 已出表，损失停在资金方与 B、C。"""
    return {
        "A": 0,
        "B": -SHARES["B"],
        "C": -SHARES["C"],
        "D": 0,                                    # 已贴现出表，不再承担
        "bank": -(SHARES["D"] - interest),         # 放款 200 万−贴息，到期收 0
    }


def default_with_recourse(interest: int) -> dict[str, int]:
    """A 到期不付。有追索：资金方向 D 回购，D 再向 C 追索，逐级回到各自的转出份额。"""
    return {
        "A": 0,
        "B": -SHARES["B"],
        "C": -SHARES["C"],
        "D": -SHARES["D"],
        "bank": 0,                                 # 本金与利息全额收回
    }


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()

    interest = discount_interest(SHARES["D"], DISCOUNT_BP, DAYS)
    print(f"凭证面值 {FACE / 100:,.0f} 元，到期 {DAYS} 天后\n")
    print("份额（确权后拆分）：")
    for who, amt in SHARES.items():
        print(f"  {who}: {amt / 100:>14,.0f} 元   ({amt * 100 / FACE:5.1f}%)")
    assert sum(SHARES.values()) == FACE
    print(f"  合计: {sum(SHARES.values()) / 100:>12,.0f} 元   守恒检查通过\n")

    print(f"D 持 200 万份额贴现，年化 {DISCOUNT_BP / 100:.1f}%、{DAYS} 天：")
    print(f"  贴息 {interest / 100:>10,.2f} 元")
    print(f"  D 实收 {SHARES['D'] / 100 - interest / 100:>8,.2f} 元\n")

    print("到期 A 按份额分配（正常情形）：")
    for who, amt in SHARES.items():
        paid = amt if who != "D" else amt          # D 的份额归资金方
        print(f"  {who}: 收 {paid / 100:>14,.0f} 元" + ("（已转让给资金方）" if who == "D" else ""))

    print("\n到期 A 完全不付（违约情形），两种追索条款的净损失：")
    nr, wr = default_no_recourse(interest), default_with_recourse(interest)
    print(f"{'主体':<6}{'无追索':>16}{'有追索':>16}")
    for who in ["A", "B", "C", "D", "bank"]:
        print(f"{who:<6}{nr[who] / 100:>16,.0f}{wr[who] / 100:>16,.0f}")
    print(f"\n无追索：损失 {sum(abs(v) for v in nr.values()) / 100:,.0f} 元，"
          f"其中资金方承担的 {abs(nr['bank']) / 100:,.0f} 元是 D 已出表转出去的那一段")
    print(f"有追索：损失同样 {sum(abs(v) for v in wr.values()) / 100:,.0f} 元，"
          f"但资金方为 0 —— 风险逐级回到每一手转让人")
    print("\n这就是第 19 章那次整改的核心：监管要求恢复对前手的追索权，"
          "等于把风险从「链末端 + 资金方」挪回「每一手出让人」")
    print(f"[lab 4] 面值 {FACE / 100:,.0f} 元 / 份额守恒通过 / 贴息 {interest / 100:,.0f} 元 "
          f"/ 违约损失 无追索 {sum(abs(v) for v in nr.values()) / 100:,.0f} 元 vs 有追索 "
          f"{sum(abs(v) for v in wr.values()) / 100:,.0f} 元")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({
            "face_cents": FACE,
            "shares_cents": SHARES,
            "discount_bp": DISCOUNT_BP,
            "days": DAYS,
            "year_basis": YEAR,
            "discount_interest_cents": interest,
            "default_no_recourse_cents": nr,
            "default_with_recourse_cents": wr,
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
