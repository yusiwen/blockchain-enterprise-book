#!/usr/bin/env python3
"""Lab 5 · 对账差异定位：把「总额差 12 万」变成「这 40 个事件 ID 错了，原因分别是……」。

两种比法并排放：报表级（两边各算一遍再比总额）与事件级（同一份事件流按同一规则
版本重算）。差异是同一批差异，能定位的比例不同——这就是第 20 章那个式子里
(1 − 可自动定位比例) 一项的全部意义。

    python3 lab5_reconcile.py
    python3 lab5_reconcile.py --selftest
    python3 lab5_reconcile.py --report
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

SEED = 20261212
ORDERS = 600            # 月度订单数
DISCREPANCY_KINDS = ["口径", "时点", "跨期", "归属"]

# 报表法的 30 人天不是"差异多"造成的，而是四个动作的加总；事件级只保留其中两个。
REPORT_DAYS = {"制表取数": 8.0, "主键映射与匹配": 9.0, "差异定位": 7.5, "复核与沟通": 5.5}
EVENT_DAYS = {"取数与核对（自动）": 0.5, "处理例外": 4.5, "争议处理": 2.0, "复核与沟通": 1.0}


def truth(rng: random.Random) -> list[dict]:
    """一笔业务一条事件，金额为不含税分。"""
    evs = []
    for i in range(ORDERS):
        order = f"SO{i:05d}"
        amount = rng.randrange(50_000, 5_000_000)      # 500 元到 5 万元
        evs.append({"id": f"{order}-PLACED", "order": order, "kind": "order_placed",
                    "amount": amount, "qty": rng.randrange(1, 50), "period": "03"})
        evs.append({"id": f"{order}-SHIPPED", "order": order, "kind": "shipped",
                    "amount": amount, "qty": rng.randrange(1, 50), "period": "03"})
        evs.append({"id": f"{order}-RECEIVED", "order": order, "kind": "received",
                    "amount": amount, "qty": rng.randrange(1, 50), "period": "03",
                    "rebate_bearer": "品牌方"})
    return evs


def party_view(evs: list[dict], rng: random.Random) -> tuple[list[dict], list[dict]]:
    """模拟某一方的记录：复制真相，再按四类来源各注入一批偏差。返回 (记录, 注入清单)。"""
    view = [dict(e) for e in evs]
    injected = []
    picks = rng.sample(range(len(view)), 40)
    for n, idx in enumerate(picks):
        kind = DISCREPANCY_KINDS[n % 4]
        e = view[idx]
        if kind == "口径":
            e["amount"] = e["amount"] * 113 // 100      # 记成含税
        elif kind == "时点":
            e["period"] = "04"                          # 落在下个月
        elif kind == "跨期":
            e["kind"] = "returned"                      # 记成退货，与对方口径不同
        else:
            e["rebate_bearer"] = "平台"                 # 补贴承担方记错
        injected.append({"id": e["id"], "kind": kind})
    return view, injected


def total_only(a: list[dict], b: list[dict]) -> dict:
    """报表法：各算一个总额，比差额。差异额有了，差异在哪没有。"""
    ta = sum(e["amount"] for e in a)
    tb = sum(e["amount"] for e in b)
    return {"total_a": ta, "total_b": tb, "diff": abs(ta - tb), "located": 0,
            "unlocated": len(a)}


def event_level(a: list[dict], b: list[dict]) -> dict:
    """事件级：按事件 ID 对齐，逐条比金额、期间、类型、归属。"""
    by_id_b = {e["id"]: e for e in b}
    findings = []
    for ea in a:
        eb = by_id_b.get(ea["id"])
        if eb is None:
            findings.append({"id": ea["id"], "reason": "缺失", "delta": ea["amount"]})
            continue
        if ea["amount"] != eb["amount"]:
            findings.append({"id": ea["id"], "reason": "金额", "delta": eb["amount"] - ea["amount"]})
        if ea["period"] != eb["period"]:
            findings.append({"id": ea["id"], "reason": "期间", "delta": 0})
        if ea["kind"] != eb["kind"]:
            findings.append({"id": ea["id"], "reason": "类型", "delta": 0})
        if ea.get("rebate_bearer") != eb.get("rebate_bearer"):
            findings.append({"id": ea["id"], "reason": "归属", "delta": 0})
    return {"findings": findings, "located": len({f["id"] for f in findings})}


def main(argv: list[str]) -> int:
    rng = random.Random(SEED)
    evs = truth(rng)
    view, injected = party_view(evs, rng)

    rep = total_only(evs, view)
    ev = event_level(evs, view)

    print(f"月度订单 {ORDERS} 笔，事件 {len(evs)} 条，注入偏差 {len(injected)} 处\n")

    print("一、报表法（两边各算一遍再比）")
    print(f"   甲方总额 {rep['total_a'] / 100:>14,.0f} 元")
    print(f"   乙方总额 {rep['total_b'] / 100:>14,.0f} 元")
    print(f"   差额     {rep['diff'] / 100:>14,.0f} 元")
    print(f"   能定位到的事件：{rep['located']} 个 -> 全部 {len(evs)} 条记录都要人工过一遍\n")

    print("二、事件级（同一份事件流按同一规则版本重算）")
    by_reason: dict[str, int] = {}
    for f in ev["findings"]:
        by_reason[f["reason"]] = by_reason.get(f["reason"], 0) + 1
    for reason, n in sorted(by_reason.items(), key=lambda kv: -kv[1]):
        print(f"   {reason:<6}{n:>4} 条")
    print(f"   能定位到的事件：{ev['located']} / {len(evs)}")
    print("   前五条清单：")
    for f in ev["findings"][:5]:
        print(f"     {f['id']:<20} {f['reason']:<4} Δ{f['delta'] / 100:>12,.0f} 元")

    report_days = sum(REPORT_DAYS.values())
    event_days = sum(EVENT_DAYS.values())
    print("\n三、人天（本书算例，量级取自常见分销体系）")
    for k, v in REPORT_DAYS.items():
        print(f"   报表法  {k:<16}{v:>5.1f} 人天")
    print(f"   报表法  合计            {report_days:>5.1f} 人天/期")
    print(f"   事件级  合计            {event_days:>5.1f} 人天/期（只处理例外）")
    print(f"   其中「差异定位」这一项从 {REPORT_DAYS['差异定位']:.1f} 降到 0（定位由系统完成）")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({
            "seed": SEED, "orders": ORDERS, "events": len(evs),
            "injected": len(injected), "injected_kinds": by_reason,
            "report_mode": {"diff_cents": rep["diff"], "located": rep["located"]},
            "event_mode": {"located": ev["located"], "findings": len(ev["findings"])},
            "report_days": report_days, "event_days": event_days,
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")
    return 0


def selftest() -> int:
    rng = random.Random(SEED)
    evs = truth(rng)
    view, injected = party_view(evs, rng)

    rep = total_only(evs, view)
    ev = event_level(evs, view)

    assert rep["located"] == 0, "报表法不可能定位到任何事件"
    assert rep["diff"] > 0, "注入偏差之后总额必须不相等"
    assert ev["located"] == len(injected), f"事件级必须定位全部 {len(injected)} 处，得到 {ev['located']}"
    # 每一条注入的偏差都要在清单里出现，且原因归类正确
    reason_for = {"口径": "金额", "时点": "期间", "跨期": "类型", "归属": "归属"}
    reasons: dict[str, set[str]] = {}
    for f in ev["findings"]:
        reasons.setdefault(f["id"], set()).add(f["reason"])
    for item in injected:
        want = reason_for[item["kind"]]
        assert want in reasons.get(item["id"], set()), (item, reasons.get(item["id"]))
    # 人天：事件级必须显著低于报表法
    assert sum(EVENT_DAYS.values()) < sum(REPORT_DAYS.values()) / 2
    print("selftest ok")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
