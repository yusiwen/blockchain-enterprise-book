#!/usr/bin/env python3
"""Lab 7 · 判据判定器：把第 2 章的四条判据变成一张能打印的一页纸。

设计上只有一条硬规矩：**先算否决，再算形态，永远不算总分**。一个没有总分的
工具无法被优化，它只能被回答——这是第 25 章要点 6 的全部内容。

    python3 lab7_judge.py                 # 四个内置场景，逐个出一页纸
    python3 lab7_judge.py --meeting       # 按评审顺序打印议程
    python3 lab7_judge.py --selftest
"""

from __future__ import annotations

import sys

# 四条判据。每条三个问题，第三个是防刷分问题（第 25 章要点 2）。
CRITERIA = {
    "c1": ("多主体", [
        "参与方是几个独立法人？",
        "各方利益是否一致（同一实际控制人即视为一致）？",
        "争议能否被一个上级裁掉？",
    ]),
    "c2": ("缺可信第三方", [
        "现有中介是谁？",
        "各方是否都认它出的差错单？",
        "它的收费是否可接受？",
    ]),
    "c3": ("需要共享状态", [
        "共享的是一个当前值，还是若干份数据？",
        "这个值是否驱动业务动作？",
        "读它的人是否多于写它的人？",
    ]),
    "c4": ("有人付费", [
        "谁掏钱？哪个预算科目？",
        "他为什么愿意（省下的钱进谁的报表）？",
        "他是自愿的，还是被迫接受的？",
    ]),
}

SCENARIOS = {
    "intra-group-procurement": {
        "title": "集团内部采购合同上链",
        "scores": {"c1": 0, "c2": 0, "c3": 1},
        "facts": {
            "c1": "7 家子公司均为集团全资，同一董事会，2025 年内部结算争议 0 起进入外部仲裁",
            "c2": "集团财务部是内部结算的唯一中介，7 家子公司都认它的裁定，2025 年处理争议 23 起",
            "c3": "合同状态需要一致，但读它的只有采购与法务 2 个部门，日均查询 40 次",
        },
        "payer": {"budget": "集团 IT 资本性支出", "willing": True, "coerced": False},
        "events_per_year": 120_000,
        "bytes_per_event": 1_200,
        "replicas": 3,
        "build_cny": 3_000_000,
        "amortise_years": 5,
        "opex_cny_per_year": 600_000,
        "conflict_moment": "record",       # record: 只关心「发生过没有」
    },
    "six-party-reconciliation": {
        "title": "六方分销结算对账",
        "scores": {"c1": 2, "c2": 2, "c3": 2},
        "facts": {
            "c1": "6 家独立法人，2025 年因口径差异发生 11 次结算争议，其中 2 次进入仲裁",
            "c2": "没有共同认可的中介；品牌方想当裁判但另 5 方不认它的差错单",
            "c3": "月末结算金额是一个当前值，6 方的付款动作都依赖它，月均 1 次全量重算",
        },
        "payer": {"budget": "品牌方供应链管理部年度预算", "willing": True, "coerced": False},
        "events_per_year": 5_000_000,   # 与第 25 章要点 3 的算例同参，正文的数字由这里打印
        "bytes_per_event": 1_200,
        "replicas": 3,
        "build_cny": 8_000_000,
        "amortise_years": 5,
        "opex_cny_per_year": 1_500_000,
        "conflict_moment": "period",       # period: 冲突在月末，差在哪
    },
    "core-enterprise-voucher": {
        "title": "核心企业主导的凭证流转",
        "scores": {"c1": 2, "c2": 2, "c3": 2},
        "facts": {
            "c1": "核心企业 + 3 级供应商共 412 家独立法人，上游对账期无议价权",
            "c2": "没有各方认可的中介，3 家银行只认核心企业自己的确权函",
            "c3": "凭证余额与持有人是一个当前值，付款与贴现都依赖它，日均 2400 笔贴现",
        },
        "payer": {"budget": "核心企业财务公司", "willing": True, "coerced": True},
        "events_per_year": 800_000,
        "bytes_per_event": 1_500,
        "replicas": 4,
        "build_cny": 9_000_000,
        "amortise_years": 5,
        "opex_cny_per_year": 2_000_000,
        "conflict_moment": "maturity",     # maturity: 冲突在到期日，付不付、付给谁
    },
    "cross-border-carbon": {
        "title": "出口产品的碳数据证据链",
        "scores": {"c1": 2, "c2": 2, "c3": 2},
        "facts": {
            "c1": "企业、客户、核查机构、监管 4 方独立，客户不认企业自报的数",
            "c2": "没有共同认可的核算中介，3 家核查机构互相不采信对方的抽样范围",
            "c3": "同一批次的排放量是一个当前值，直接决定能否清关，月均 1200 个批次",
        },
        "payer": {"budget": "出口事业部的合规预算（CBAM 证书成本的对冲）", "willing": True, "coerced": True},
        "events_per_year": 2_000_000,
        "bytes_per_event": 600,
        "replicas": 3,
        "build_cny": 4_000_000,
        "amortise_years": 5,
        "opex_cny_per_year": 800_000,
        "conflict_moment": "period",
    },
}


def fact_is_valid(text: str) -> bool:
    """A fact must contain a number or a name. 形容词不算事实（第 25 章要点 6）。"""
    has_digit = any(ch.isdigit() for ch in text)
    return has_digit and len(text) >= 8


def cost_model(sc: dict) -> dict:
    n = sc["events_per_year"]
    annual_bytes = n * sc["bytes_per_event"] * sc["replicas"]
    gb = annual_bytes / 1e9
    per_event = (sc["build_cny"] / sc["amortise_years"] + sc["opex_cny_per_year"]) / n
    return {
        "gb_per_year": gb,
        "gb_5y": gb * 5,
        "gb_10y": gb * 10,
        "cny_per_event": per_event,
        "annual_cny": sc["build_cny"] / sc["amortise_years"] + sc["opex_cny_per_year"],
    }


def judge(sc: dict) -> dict:
    """否决在前，形态在后，总分不参与任何分支。"""
    s = sc["scores"]
    invalid = [k for k, v in sc["facts"].items() if not fact_is_valid(v)]
    payer = sc["payer"]

    if invalid:
        return {"verdict": "未决", "reason": f"事实无效：{', '.join(invalid)} 里没有可核查的数字或名词", "form": "—"}
    if not payer.get("budget"):
        return {"verdict": "否决", "reason": "判据④不成立：说不出付费科目名称", "form": "不用链"}
    for k in ("c1", "c2", "c3"):
        if s[k] == 0:
            return {"verdict": "否决", "reason": f"判据 {CRITERIA[k][0]} 为 0 分", "form": "不用链"}
    if s["c1"] + s["c2"] + s["c3"] < 3:
        return {"verdict": "不建议", "reason": "前三项合计低于 3 分", "form": "不用链"}

    if s["c3"] == 1 and sc["conflict_moment"] == "record":
        form = "存证"
    elif sc["conflict_moment"] == "maturity":
        form = "凭证"
    elif sc["conflict_moment"] == "period":
        form = "对账"
    else:
        form = "存证"

    warn = ""
    if payer.get("coerced"):
        warn = "  [警告] 付费方是被迫接受的：这个模式能起来，但会撞监管（第 13 章）"
    return {"verdict": "可用", "reason": f"形态：{form}{warn}", "form": form}


def one_pager(key: str, sc: dict) -> str:
    c = cost_model(sc)
    r = judge(sc)
    lines = [
        "=" * 74,
        f"提案：{sc['title']}",
        "-" * 74,
        f"{'判据':<16}{'分':>3}  事实（必须含数字或名词）",
    ]
    for k, (name, _) in CRITERIA.items():
        score = sc["scores"].get(k, "—")
        lines.append(f"{name:<16}{score:>3}  {sc['facts'].get(k, sc['payer']['budget'])}")
    lines += [
        "-" * 74,
        f"成本量级：{sc['events_per_year']:,} 笔/年 × {sc['bytes_per_event']} B × {sc['replicas']} 副本",
        f"         存储 {c['gb_per_year']:.1f} GB/年（5 年 {c['gb_5y']:.0f} GB，10 年 {c['gb_10y']:.0f} GB）",
        f"         年成本 {c['annual_cny']:,.0f} 元 → 每笔 {c['cny_per_event']:.2f} 元",
        "-" * 74,
        f"结论：{r['verdict']} —— {r['reason']}",
        "=" * 74,
    ]
    return "\n".join(lines)


def selftest() -> int:
    r1 = judge(SCENARIOS["intra-group-procurement"])
    assert r1["verdict"] == "否决" and r1["form"] == "不用链", r1
    assert "多主体" in r1["reason"], r1

    r2 = judge(SCENARIOS["six-party-reconciliation"])
    assert r2["verdict"] == "可用" and r2["form"] == "对账", r2

    r3 = judge(SCENARIOS["core-enterprise-voucher"])
    assert r3["form"] == "凭证" and "警告" in r3["reason"], r3

    r4 = judge(SCENARIOS["cross-border-carbon"])
    assert r4["form"] == "对账", r4

    # ④ 不成立必须优先于前三项的分数
    no_payer = dict(SCENARIOS["six-party-reconciliation"])
    no_payer["payer"] = {"budget": "", "willing": False, "coerced": False}
    assert judge(no_payer)["verdict"] == "否决", judge(no_payer)

    # 形容词不算事实
    adjective_only = dict(SCENARIOS["six-party-reconciliation"])
    adjective_only["facts"] = dict(adjective_only["facts"])
    adjective_only["facts"]["c1"] = "多方参与、利益不同、情况复杂"
    assert judge(adjective_only)["verdict"] == "未决", judge(adjective_only)

    # 成本算例必须与第 25 章正文一致
    c = cost_model(SCENARIOS["six-party-reconciliation"])
    assert abs(c["cny_per_event"] - 0.62) < 0.01, c
    assert 17 <= c["gb_per_year"] <= 19, c
    print("selftest ok")
    return 0


def meeting() -> int:
    print("评审议程（顺序不换，第 25 章要点 5）\n")
    steps = [
        ("1. 提案一句话", "谁、对谁、为了让哪件事可被相信"),
        ("2. 判据② 缺可信第三方", "会上只需一个名字：现有中介是谁，各方是否都认它出的差错单"),
        ("3. 判据④ 有人付费", "必须带来预算科目名称；说不出即否决"),
        ("4. 判据①③", "多主体与共享状态，技术侧可自答"),
        ("5. 形态与成本", "前四步过了才进这一步，否则全是浪费"),
    ]
    for name, why in steps:
        print(f"{name}\n    {why}")
    print("\n不设总分。工具要么输出否决理由，要么输出形态建议。")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if "--meeting" in argv:
        return meeting()
    for key, sc in SCENARIOS.items():
        print(one_pager(key, sc))
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
