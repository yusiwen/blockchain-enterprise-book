#!/usr/bin/env python3
"""Lab 6 · MRV 重算与拒答：第三方能不能用原始读数算出同一个数。

这个 Lab 的判据不是「算得准」，是「算不算得出」和「算不出时敢不敢拒」。五个场景，
四个应该被拒——拒答才是这套设计的产出，估算值不是。

    python3 lab6_mrv_recompute.py
    python3 lab6_mrv_recompute.py --selftest
    python3 lab6_mrv_recompute.py --report
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 一年 12,000 MWh（1200 万千瓦时）的用电，区域电网因子 0.58 tCO2/MWh。
# 12,000 × 0.58 = 6,960 吨，与第 17 章要点 2 的算例同一个数。
METER = {
    "meter_id": "M-ELEC-01",
    "site": "星海苏州二厂",
    "unit": "MWh",
    "calibration": {"cert": "CERT-2026-118", "valid_from": "2026-01-10", "valid_to": "2027-01-09"},
}

READINGS = [
    {"meter_id": "M-ELEC-01", "value": 3_100, "unit": "MWh", "sampled_at": "2026-03-31", "gateway": "GW-02"},
    {"meter_id": "M-ELEC-01", "value": 2_950, "unit": "MWh", "sampled_at": "2026-06-30", "gateway": "GW-02"},
    {"meter_id": "M-ELEC-01", "value": 3_020, "unit": "MWh", "sampled_at": "2026-09-30", "gateway": "GW-02"},
    {"meter_id": "M-ELEC-01", "value": 2_930, "unit": "MWh", "sampled_at": "2026-12-31", "gateway": "GW-02"},
]

FACTORS = [
    {"id": "GRID-CN-EAST", "value": 0.58, "unit": "tCO2/MWh",
     "valid_from": "2025-01-01", "valid_to": "2027-12-31", "source": "区域电网因子（本书算例）"},
]

METHOD = {"id": "ISO14064-1", "version": "2018", "boundary": "运营控制法"}

CLAIMED_TCO2E = sum(r["value"] for r in READINGS) * FACTORS[0]["value"]   # 报告里的数


def factor_for(reading: dict, factors: list[dict]) -> dict | None:
    """取适用于该读数时点的因子版本。因子有生效期，用错期是拒答理由之一。"""
    for f in factors:
        if f["valid_from"] <= reading["sampled_at"] <= f["valid_to"]:
            return f
    return None


def recompute(readings: list[dict], factors: list[dict], meter: dict) -> dict:
    """按登记的方法学重算。三类不满足即拒答，不给估算值。"""
    if not readings:
        return {"verdict": "INSUFFICIENT EVIDENCE", "reason": "没有原始读数（只有汇总数无法复算）"}

    total = 0.0
    for r in readings:
        # 1) 器具在读数时点必须处于检定有效期
        cal = meter["calibration"]
        if not (cal["valid_from"] <= r["sampled_at"] <= cal["valid_to"]):
            return {"verdict": "INSUFFICIENT EVIDENCE",
                    "reason": f"读数 {r['sampled_at']} 落在检定有效期 {cal['valid_to']} 之外"}
        # 2) 必须能找到一个在该时点生效的因子版本
        f = factor_for(r, factors)
        if f is None:
            return {"verdict": "INSUFFICIENT EVIDENCE",
                    "reason": f"读数 {r['sampled_at']} 没有适用的因子版本"}
        # 因子单位形如 tCO2/MWh：分母才必须与读数单位一致
        denom = f["unit"].split("/")[-1]
        if r["unit"] != denom:
            return {"verdict": "INSUFFICIENT EVIDENCE",
                    "reason": f"单位不匹配：读数 {r['unit']} vs 因子 {f['unit']}"}
        total += r["value"] * f["value"]
    return {"verdict": "OK", "result_tco2e": round(total, 3), "method": METHOD["id"]}


def check(claimed: float, recomputed: dict) -> dict:
    if recomputed["verdict"] != "OK":
        return recomputed
    if abs(claimed - recomputed["result_tco2e"]) > 0.5:
        return {"verdict": "INSUFFICIENT EVIDENCE",
                "reason": f"报告值 {claimed:,.0f} 与重算值 {recomputed['result_tco2e']:,.0f} 不一致"}
    return {"verdict": "OK", "result_tco2e": recomputed["result_tco2e"], "matches_report": True}


def scenarios() -> list[tuple[str, dict]]:
    expired_cal = dict(METER)
    expired_cal["calibration"] = {"cert": "CERT-2025-004", "valid_from": "2025-01-01", "valid_to": "2025-12-31"}

    late_factor = [{"id": "GRID-CN-EAST", "value": 0.58, "unit": "tCO2/MWh",
                    "valid_from": "2027-01-01", "valid_to": "2029-12-31", "source": "新版本尚未生效"}]

    return [
        ("① 正常：原始读数 + 有效因子 + 有效检定", check(CLAIMED_TCO2E, recompute(READINGS, FACTORS, METER))),
        ("② 检定证书过期", check(CLAIMED_TCO2E, recompute(READINGS, FACTORS, expired_cal))),
        ("③ 因子版本不覆盖读数时点", check(CLAIMED_TCO2E, recompute(READINGS, late_factor, METER))),
        ("④ 报告值与重算值不一致", check(CLAIMED_TCO2E * 0.88, recompute(READINGS, FACTORS, METER))),
        ("⑤ 只给了月度汇总、没有原始读数", check(CLAIMED_TCO2E, recompute([], FACTORS, METER))),
    ]


def selftest() -> int:
    rows = dict(scenarios())
    assert rows["① 正常：原始读数 + 有效因子 + 有效检定"]["verdict"] == "OK"
    assert abs(rows["① 正常：原始读数 + 有效因子 + 有效检定"]["result_tco2e"] - 6960.0) < 0.01
    for name in ["② 检定证书过期", "③ 因子版本不覆盖读数时点",
                 "④ 报告值与重算值不一致", "⑤ 只给了月度汇总、没有原始读数"]:
        assert rows[name]["verdict"] == "INSUFFICIENT EVIDENCE", (name, rows[name])
    # 单位不匹配也必须被拒
    bad = [dict(r, unit="kWh") for r in READINGS]
    assert recompute(bad, FACTORS, METER)["verdict"] == "INSUFFICIENT EVIDENCE"
    print("selftest ok")
    return 0


def main(argv: list[str]) -> int:
    print(f"计量器具 {METER['meter_id']} @ {METER['site']}，检定有效期至 {METER['calibration']['valid_to']}")
    print(f"因子 {FACTORS[0]['id']} = {FACTORS[0]['value']} {FACTORS[0]['unit']}，方法学 {METHOD['id']}")
    print(f"原始读数 {len(READINGS)} 条，合计 {sum(r['value'] for r in READINGS):,} MWh")
    print(f"报告申报值 {CLAIMED_TCO2E:,.0f} tCO2e\n")

    rows = scenarios()
    for name, res in rows:
        if res["verdict"] == "OK":
            print(f"{name:<34} OK   {res['result_tco2e']:>10,.0f} tCO2e  （与报告一致）")
        else:
            print(f"{name:<34} 拒答 {res['reason']}")

    ok = sum(1 for _, r in rows if r["verdict"] == "OK")
    print(f"\n{len(rows)} 个场景：{ok} 个可以出数，{len(rows) - ok} 个拒答")
    print("拒答不是失败，是这套设计的产出——一个敢说「算不出来」的系统，")
    print("才有可能让第三方相信它说「算得出来」的那一次。")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({
            "meter": METER["meter_id"], "readings": len(READINGS),
            "reading_total_mwh": sum(r["value"] for r in READINGS),
            "claimed_tco2e": CLAIMED_TCO2E,
            "scenarios": [{"name": n, **r} for n, r in rows],
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
