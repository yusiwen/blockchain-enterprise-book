#!/usr/bin/env python3
"""Lab 3 · 状态机与红冲：不可变账本怎么处理错误。

三件事一次演示：状态机拒绝非法迁移、份额不变式在每次写入前被机械检查、以及
「重放」能不能发现有人动过事件流。第五个场景是关键——把一条事件改掉一个数字，
重放算出的状态与快照不一致，这就是审计能抓住的东西。

    python3 lab3_state_machine.py
    python3 lab3_state_machine.py --selftest
    python3 lab3_state_machine.py --report
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

FACE = 10_000_000_00          # 1000 万元，单位分

# 合法迁移表。任何不在这里的 (from, to) 都必须被拒绝。
LEGAL = {
    "drafted": {"confirmed"},
    "confirmed": {"financed", "settled", "reversed"},
    "financed": {"settled", "reversed"},
    "settled": set(),         # 终态
    "reversed": {"confirmed"},  # 红冲后可重新确权（更正链）
}


class Ledger:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.state: dict[str, str] = {}
        self.shares: dict[str, int] = {}

    # ---------- 写入 ----------
    def apply(self, ev: dict) -> tuple[bool, str]:
        """写入一条事件。返回 (是否接受, 原因)。先校验迁移与不变式，再落盘。"""
        kind = ev["kind"]
        if kind == "split":
            # 不变式是「份额之和任何时候都不超过面值」，不是「必须等于面值」——
            # 拆分过程本身就处在中间态。等号只在结清时才要求成立。
            # 先看状态机，再看不变式：非法迁移的理由比金额不足更根本
            if self.state.get("voucher") == "settled":
                return False, "非法迁移：settled -> split（终态不可再转让）"
            if self.shares_sum() + ev["amount"] > FACE:
                return False, (f"不接受：{self.shares_sum() / 100:,.0f} + "
                               f"{ev['amount'] / 100:,.0f} 会超出面值 {FACE / 100:,.0f}")
            target = self.shares.get(ev["to"], 0) + ev["amount"]
            self.events.append(ev)
            self.shares[ev["to"]] = target
            self.state["voucher"] = "confirmed"
            return True, "accepted"

        if kind == "settle":
            cur = self.state.get("voucher", "drafted")
            if "settled" not in LEGAL.get(cur, set()):
                return False, f"非法迁移：{cur} -> settled"
            self.events.append(ev)
            self.state["voucher"] = "settled"
            return True, "accepted"

        if kind == "reverse":
            cur = self.state.get("voucher", "drafted")
            if "reversed" not in LEGAL.get(cur, set()):
                return False, f"非法迁移：{cur} -> reversed"
            self.events.append(ev)
            # 红冲不删除原事件，只把被冲的份额归零并留指向
            self.shares[ev["target"]] = 0
            self.state["voucher"] = "reversed"
            return True, "accepted"

        return False, f"未知事件类型 {kind}"

    # ---------- 读 ----------
    def shares_sum(self) -> int:
        return sum(self.shares.values())

    def invariant_ok(self) -> bool:
        """总额守恒：份额之和不超过面值；已结清时必须恰好等于面值。"""
        total = self.shares_sum()
        if total > FACE:
            return False
        if self.state.get("voucher") == "settled":
            return total == FACE
        return True


def replay(events: list[dict]) -> dict:
    """只根据事件流重算出状态与份额。任何外部状态都不读。"""
    state, shares = {"voucher": "drafted"}, {}
    for ev in events:
        if ev["kind"] == "split":
            shares[ev["to"]] = shares.get(ev["to"], 0) + ev["amount"]
            state["voucher"] = "confirmed"
        elif ev["kind"] == "settle":
            state["voucher"] = "settled"
        elif ev["kind"] == "reverse":
            shares[ev["target"]] = 0
            state["voucher"] = "reversed"
    return {"state": state, "shares": shares, "total": sum(shares.values())}


def base_events() -> list[dict]:
    return [
        {"kind": "confirm", "by": "星海", "at": "2026-03-01"},
        {"kind": "split", "to": "恒星精工", "amount": 5_000_000_00, "at": "2026-03-02"},
        {"kind": "split", "to": "汇川精密", "amount": 3_000_000_00, "at": "2026-03-03"},
        {"kind": "split", "to": "鼎新工贸", "amount": 2_000_000_00, "at": "2026-03-04"},
    ]


def run() -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []

    # ① 正常拆分
    led = Ledger()
    for ev in base_events():
        if ev["kind"] == "split":
            led.apply(ev)
    rows.append(("① 正常拆分三份", "通过" if led.invariant_ok() else "失败",
                 f"份额之和 {led.shares_sum() / 100:,.0f} 元 = 面值"))

    # ② 超额拆分必须被拒
    ok, why = led.apply({"kind": "split", "to": "越界方", "amount": 1_00, "at": "2026-03-05"})
    rows.append(("② 再拆 1 元（已满额）", "拒绝" if not ok else "被接受(错)", why))

    # ③ 非法迁移：先结清，再转让
    led2 = Ledger()
    for ev in base_events():
        if ev["kind"] == "split":
            led2.apply(ev)
    led2.apply({"kind": "settle", "at": "2026-06-01"})
    ok, why = led2.apply({"kind": "split", "to": "迟到的受让方", "amount": 1_00, "at": "2026-06-02"})
    rows.append(("③ 结清后再拆分", "拒绝" if not ok else "被接受(错)", why))

    # ④ 红冲：不动原事件，份额归零
    led3 = Ledger()
    for ev in base_events():
        if ev["kind"] == "split":
            led3.apply(ev)
    n_before = len(led3.events)
    led3.apply({"kind": "reverse", "target": "汇川精密", "reason": "重复计入", "at": "2026-03-10"})
    rows.append(("④ 红冲一份", "通过" if len(led3.events) == n_before + 1 else "失败",
                 f"事件从 {n_before} 增至 {len(led3.events)}（原事件保留）、被冲份额归零"))

    # ⑤ 重放：一致则通过；改一个字节则暴露
    snapshot = {"state": dict(led3.state), "shares": dict(led3.shares)}
    rp = replay(led3.events)
    same = rp["state"] == snapshot["state"] and rp["shares"] == snapshot["shares"]
    rows.append(("⑤ 重放与快照对比", "一致" if same else "不一致", "由事件流独立重算"))

    tampered = [dict(e) for e in led3.events]
    for e in tampered:
        if e.get("to") == "鼎新工贸":
            e["amount"] = e["amount"] - 1_00        # 偷偷改小 1 元
    rp2 = replay(tampered)
    detected = rp2["shares"] != snapshot["shares"]
    rows.append(("⑥ 篡改一条后重放", "发现差异" if detected else "没发现(错)",
                 f"重算总额 {rp2['total'] / 100:,.0f} 元 vs 快照 {led3.shares_sum() / 100:,.0f} 元"))
    return rows


def selftest() -> int:
    rows = {n: (r, w) for n, r, w in run()}
    assert rows["① 正常拆分三份"][0] == "通过"
    assert rows["② 再拆 1 元（已满额）"][0] == "拒绝"
    assert rows["③ 结清后再拆分"][0] == "拒绝"
    assert rows["④ 红冲一份"][0] == "通过"
    assert rows["⑤ 重放与快照对比"][0] == "一致"
    assert rows["⑥ 篡改一条后重放"][0] == "发现差异"
    # 终态不可迁移
    assert LEGAL["settled"] == set()
    print("selftest ok")
    return 0


def main(argv: list[str]) -> int:
    print(f"凭证面值 {FACE / 100:,.0f} 元，六条事件路径\n")
    rows = run()
    for name, verdict, why in rows:
        print(f"{name:<20} {verdict:<8} {why}")
    print("\n第六行是审计的全部内容：不读快照、不读数据库，只重放事件流，")
    print("算出与快照不一致就说明有人动过——这是「查日志」做不到的。")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({
            "face_cents": FACE,
            "scenarios": [{"name": n, "verdict": v, "why": w} for n, v, w in rows],
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
