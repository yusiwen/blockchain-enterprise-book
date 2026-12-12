#!/usr/bin/env python3
"""Lab 8 · 成本与增长模型：把「TPS 多少」换成三个能算的数。

延迟、吞吐、存储增长由三件不同的东西决定，混成一个 TPS 数就没法规划。这个 Lab
按第 28 章的方法把四个数算出来：年存储增长、峰值吞吐、延迟分解、每笔成本。参数
与第 2、31 章的算例同源（500 万笔/年、1.2 KB、3 副本、800 万建设、150 万运维）。

    python3 lab8_cost_model.py
    python3 lab8_cost_model.py --selftest
    python3 lab8_cost_model.py --report
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PARAMS = {
    "events_per_year": 5_000_000,
    "bytes_per_event": 1_200,       # 事件字段 + 两次签名
    "replicas": 3,
    "build_cny": 8_000_000,
    "amortise_years": 5,
    "opex_cny_per_year": 1_500_000,
    "peak_factor": 8,               # 峰值是均值的 8 倍（月末结算集中）
    "business_seconds_per_day": 10 * 3600,
    "nodes": 4,
    "rtt_ms": 25,                   # 跨城往返
    "consensus_rounds": 3,          # BFT 三阶段
    "signatures_per_event": 2,
    "sig_verify_us": 50,            # 单次验签耗时（毫秒级实现的乐观值）
    "write_amplification": 3,       # 索引 + WAL + 快照
}

SECONDS_PER_YEAR = 365 * 24 * 3600


def storage_growth(p: dict) -> dict:
    per_year_bytes = p["events_per_year"] * p["bytes_per_event"] * p["replicas"]
    gb = per_year_bytes / 1e9
    return {
        "gb_per_year": gb,
        "gb_5y": gb * 5,
        "gb_10y": gb * 10,
        "per_year_bytes": per_year_bytes,
    }


def throughput(p: dict) -> dict:
    avg = p["events_per_year"] / SECONDS_PER_YEAR
    peak = p["events_per_year"] * p["peak_factor"] / (365 * p["business_seconds_per_day"])
    return {"avg_tps": avg, "peak_tps": peak}


def latency_breakdown(p: dict) -> dict:
    consensus = p["consensus_rounds"] * p["rtt_ms"]
    sig_ms = p["signatures_per_event"] * p["sig_verify_us"] / 1000
    return {"consensus_ms": consensus, "signature_ms": sig_ms,
            "other_ms": 15.0, "total_ms": consensus + sig_ms + 15.0}


def cost(p: dict) -> dict:
    annual = p["build_cny"] / p["amortise_years"] + p["opex_cny_per_year"]
    return {
        "annual_cny": annual,
        "cny_per_event": annual / p["events_per_year"],
        "cny_per_event_with_writes": annual / p["events_per_year"],
    }


def report() -> dict:
    p = PARAMS
    st, tp, lat, co = storage_growth(p), throughput(p), latency_breakdown(p), cost(p)
    return {"storage": st, "throughput": tp, "latency": lat, "cost": co,
            "write_bytes_per_event": p["bytes_per_event"] * p["write_amplification"]}


def main(argv: list[str]) -> int:
    p = PARAMS
    r = report()
    print(f"业务量 {p['events_per_year']:,} 笔/年，单事件 {p['bytes_per_event']} B，"
          f"{p['replicas']} 副本，{p['nodes']} 节点\n")

    print("一、存储增长（只增不减）")
    print(f"   每年 {r['storage']['gb_per_year']:.1f} GB   5 年 {r['storage']['gb_5y']:.0f} GB   "
          f"10 年 {r['storage']['gb_10y']:.0f} GB")
    print(f"   写放大 ×{p['write_amplification']}：单事件实际落盘 "
          f"{r['write_bytes_per_event']:,} B（索引 + WAL + 快照）")
    big = storage_growth({**p, "bytes_per_event": 10_000})
    print(f"   若把原文（10 KB）直接上链：每年 {big['gb_per_year']:.0f} GB，"
          f"10 年 {big['gb_10y']:.0f} GB —— 这是第 27 章那条规矩的价格")

    print("\n二、吞吐（两个数，不是一个）")
    print(f"   均值 {r['throughput']['avg_tps']:.2f} TPS")
    print(f"   峰值 {r['throughput']['peak_tps']:.2f} TPS"
          f"（峰值因子 {p['peak_factor']}×，营业时段 {p['business_seconds_per_day'] // 3600} 小时/天）")
    print("   容量规划按峰值买，按均值付钱；混成一个 TPS 数的方案通常只报了均值")

    print("\n三、延迟分解")
    print(f"   共识往返 {r['latency']['consensus_ms']:.0f} ms"
          f"（{p['consensus_rounds']} 轮 × {p['rtt_ms']} ms）")
    print(f"   验签     {r['latency']['signature_ms']:.1f} ms"
          f"（{p['signatures_per_event']} 次 × {p['sig_verify_us']} µs）")
    print(f"   其他     {r['latency']['other_ms']:.0f} ms（入队、落盘、返回）")
    print(f"   合计     {r['latency']['total_ms']:.0f} ms —— 能优化的只有 15 ms 那一项")

    print("\n四、每笔成本")
    print(f"   年成本 {r['cost']['annual_cny']:,.0f} 元（建设 {p['build_cny']:,.0f}/"
          f"{p['amortise_years']} 年 + 运维 {p['opex_cny_per_year']:,.0f}）")
    print(f"   每笔   {r['cost']['cny_per_event']:.2f} 元")
    print("   参照：一次人工核对 3 分钟约 3 元；一次数据库写入约 0.0001 元。")
    print("   落在两者之间，说明它是「省钱的自动化」还是「昂贵的审计」，取决于它替代的是哪一件。")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(
            json.dumps({"params": p, **r}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")
    return 0


def selftest() -> int:
    r = report()
    # 与第 2、31 章同源：18 GB/年、90 GB、180 GB、0.62 元/笔
    assert abs(r["storage"]["gb_per_year"] - 18.0) < 0.1, r["storage"]
    assert abs(r["storage"]["gb_5y"] - 90.0) < 0.5
    assert abs(r["storage"]["gb_10y"] - 180.0) < 1.0
    assert abs(r["cost"]["cny_per_event"] - 0.62) < 0.01, r["cost"]
    # 延迟里共识占绝对多数，能优化的只有一小块
    assert r["latency"]["consensus_ms"] > 3 * r["latency"]["signature_ms"]
    # 峰值必须显著高于均值
    assert r["throughput"]["peak_tps"] > 10 * r["throughput"]["avg_tps"]
    print("selftest ok")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
