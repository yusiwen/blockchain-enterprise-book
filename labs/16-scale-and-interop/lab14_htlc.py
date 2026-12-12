#!/usr/bin/env python3
"""Lab 14 · 哈希时间锁的两条路径，与一个只装块头的轻客户端。

本章要点：

  1. 跨链交换能成立，靠的是「原像 + 期限」这两个约束同时上锁，不是靠互相信任
  2. 两条路径必须都跑通：期限内取走、过期后退回；只写成功路径的演示会漏掉真正的争论点
  3. 轻客户端只拿块头，验证两件事——头链没断、交易在某个块的根下面
  4. 头部链能定位「哪一块被改了」，但它证不了「这笔交易有效」，也证不了「这条链是真的」

只用标准库。无参数运行打印四条结论并以退出码表达成败；
`--selftest` 只跑断言，不读任何外部文件。

    python3 lab14_htlc.py
    python3 lab14_htlc.py --selftest
    python3 lab14_htlc.py --report      # 写 report/metrics.json 并打印路径
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

FEN = 100                      # 1 元 = 100 分
DEADLINE = 44_200              # 期限（块高）：开立后 43,200 块，按 2 秒一块是 24 小时
AMOUNT = 200_000_000           # 200 万元，单位分
OPEN_HEIGHT = 1000

# 星海的一条凭证付款，金额与第 1 章的单笔口径一致，属本书虚构设定（R1）。
SECRET = "发票号 FP-2026-0001 的收款确认码"


def h(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------- 哈希时间锁


class Htlc:
    """一笔哈希时间锁（hash time lock contract）的账：开立、取走、退款三个动作。

    `hashlock` 锁住「谁有权取」——只有知道原像的一方；
    `deadline` 锁住「什么时候还能取」——过了这个块高只剩退款一条路。
    两个约束少一个都不安全：只有哈希锁，收款方可以永远不取，钱永远卡住；
    只有时间锁，任何人都能在期限内凭猜谜取走。
    """

    def __init__(self, payer: str, payee: str, amount: int, secret: str, deadline: int) -> None:
        self.payer = payer
        self.payee = payee
        self.amount = amount
        self.hashlock = h(secret)
        self.deadline = deadline
        self.state = "open"          # open -> claimed / refunded，终态不再变化

    def claim(self, preimage: str, height: int) -> tuple[bool, str]:
        if self.state != "open":
            return False, f"状态已是 {self.state}，同一笔锁不能结算两次"
        if height > self.deadline:
            return False, f"高度 {height} 已过期限 {self.deadline}，只剩退款一条路"
        if h(preimage) != self.hashlock:
            return False, "原像的哈希与 hashlock 不符"
        self.state = "claimed"
        return True, f"原像正确，{self.payee}在高度 {height} 取走 {self.amount / FEN:,.2f} 元"

    def refund(self, height: int) -> tuple[bool, str]:
        if self.state != "open":
            return False, f"状态已是 {self.state}，没有可退的款"
        if height <= self.deadline:
            return False, f"高度 {height} 未到期限 {self.deadline}，退款被拒"
        self.state = "refunded"
        return True, f"期限已过，{self.payer}在高度 {height} 取回 {self.amount / FEN:,.2f} 元"


def run_htlc_paths() -> dict:
    """两条路径各跑一次，并试四种非法动作。返回可打印、可断言的结果。"""
    out: dict = {"open_height": OPEN_HEIGHT, "deadline": DEADLINE, "amount_fen": AMOUNT,
                 "hashlock": None, "paths": {}, "rejects": []}

    # ---- 成功路径：收款方在期限内用正确原像取走
    ok = Htlc("星海装备", "恒星精工", AMOUNT, SECRET, DEADLINE)
    out["hashlock"] = ok.hashlock
    rejected_early = ok.refund(OPEN_HEIGHT + 10)                     # 期限内退款应被拒
    out["rejects"].append(("期限内退款", rejected_early[0], rejected_early[1]))
    bad = ok.claim("猜一个原像", OPEN_HEIGHT + 20)                    # 错原像应被拒
    out["rejects"].append(("错原像取款", bad[0], bad[1]))
    claimed = ok.claim(SECRET, OPEN_HEIGHT + 40)
    out["paths"]["success"] = {"accepted": claimed[0], "note": claimed[1],
                               "state": ok.state, "height": OPEN_HEIGHT + 40}
    twice = ok.claim(SECRET, OPEN_HEIGHT + 41)                       # 二次取款应被拒
    out["rejects"].append(("二次取款", twice[0], twice[1]))

    # ---- 超时退款路径：收款方一直没取，付款方在期限后取回
    to = Htlc("星海装备", "汇川精密", AMOUNT, "另一个只有汇川知道的原像", DEADLINE)
    early = to.refund(DEADLINE)                                      # 正好到期那天仍不能退
    out["rejects"].append(("到期日当天退款", early[0], early[1]))
    late_claim = to.claim("另一个只有汇川知道的原像", DEADLINE + 1)   # 过了期限不能取
    out["rejects"].append(("过期后取款", late_claim[0], late_claim[1]))
    refunded = to.refund(DEADLINE + 1)
    out["paths"]["refund"] = {"accepted": refunded[0], "note": refunded[1],
                              "state": to.state, "height": DEADLINE + 1}

    out["deadline_width"] = DEADLINE - OPEN_HEIGHT
    return out


# ------------------------------------------------------------------- 简化轻客户端


def merkle_root(txids: list[str]) -> tuple[str, list[list[str]]]:
    """块内交易的根，以及整棵树的每一层（建证明要用）。奇数个就复制最后一个。

    每一层都补成偶数长度再往上算：不补的话，`index ^ 1` 在上一层会越界，
    这正是「证明在满二叉树上成立、在奇数叶子上崩」的那类实现错误。
    """
    if not txids:
        return h(""), [[]]
    leaf = [h(t) for t in txids]
    levels = [leaf + [leaf[-1]] if len(leaf) % 2 else list(leaf)]
    while len(levels[-1]) > 1:
        cur = levels[-1]
        nxt = [h(cur[i] + cur[i + 1]) for i in range(0, len(cur), 2)]
        levels.append(nxt + [nxt[-1]] if len(nxt) % 2 and len(nxt) > 1 else nxt)
    return levels[-1][0], levels


def merkle_proof(txids: list[str], index: int) -> list[tuple[str, str]]:
    """包含证明：从叶子走到根，每层带一条兄弟哈希和它的位置（left / right）。"""
    _, levels = merkle_root(txids)
    proof, i = [], index
    for level in levels[:-1]:
        sib = i ^ 1
        side = "left" if sib < i else "right"
        proof.append((side, level[sib]))
        i //= 2
    return proof


def verify_proof(txid: str, proof: list[tuple[str, str]], root: str) -> bool:
    cur = h(txid)
    for side, sib in proof:
        cur = h(sib + cur) if side == "left" else h(cur + sib)
    return cur == root


def header_hash(hd: dict) -> str:
    return h(f"{hd['height']}|{hd['prev']}|{hd['root']}|{hd['producer']}")


def make_chain(n: int = 6, start: int = 100, txs_per_block: int = 6) -> list[dict]:
    """造一条只含块头的链，块体另存一份——轻客户端只拿 headers。"""
    headers, prev = [], "0" * 64
    for i in range(n):
        txids = [f"tx-{start + i}-{j}" for j in range(txs_per_block)]
        root, _ = merkle_root(txids)
        hd = {"height": start + i, "prev": prev, "root": root,
              "producer": f"validator-{i % 3}"}
        hd["hash"] = header_hash(hd)
        headers.append(hd)
        prev = hd["hash"]
    return headers


def verify_headers(headers: list[dict], checkpoint: dict) -> tuple[bool, int, str]:
    """返回 (是否通过, 第一个坏掉的下标, 说明)。检查点本身是外部给定的信任锚。"""
    if not headers:
        return False, -1, "没有块头"
    if headers[0]["prev"] != checkpoint["hash"]:
        return False, 0, f"第 0 个块头的父哈希不等于检查点 {checkpoint['height']}"
    prev, prev_h = checkpoint["hash"], checkpoint["height"]
    for i, hd in enumerate(headers):
        if hd["height"] != prev_h + 1:
            return False, i, f"块高不连续：{prev_h} 后面是 {hd['height']}"
        if header_hash(hd) != hd["hash"]:
            return False, i, f"第 {hd['height']} 块的块头哈希与内容不符"
        if hd["prev"] != prev:
            return False, i, f"第 {hd['height']} 块的父哈希断链"
        prev, prev_h = hd["hash"], hd["height"]
    return True, -1, f"{len(headers)} 个块头从检查点 #{checkpoint['height']} 延伸，未断链"


def prove_tx(headers: list[dict], bodies: dict, height: int, txid: str) -> dict:
    """轻客户端拿一条包含证明，判断某交易是否在链上——它没有块体。"""
    hd = next((x for x in headers if x["height"] == height), None)
    if hd is None:
        return {"in_chain": False, "why": f"没有高度 {height} 的块头", "proof_len": 0}
    txids = bodies[height]
    if txid not in txids:
        return {"in_chain": False, "why": "块体里没有这笔交易（证明无法构造）", "proof_len": 0}
    proof = merkle_proof(txids, txids.index(txid))
    ok = verify_proof(txid, proof, hd["root"])
    return {"in_chain": ok, "why": "根匹配" if ok else "根不匹配", "proof_len": len(proof),
            "root": hd["root"]}


def run_light_client() -> dict:
    headers = make_chain()
    bodies = {hd["height"]: [f"tx-{hd['height']}-{j}" for j in range(6)] for hd in headers}
    checkpoint = {"height": 99, "hash": headers[0]["prev"]}
    out: dict = {"blocks": len(headers), "header_bytes": 200,
                 "checkpoint": checkpoint["height"]}

    ok, bad, why = verify_headers(headers, checkpoint)
    out["chain"] = {"ok": ok, "first_bad": bad, "why": why}

    height = 103
    good = prove_tx(headers, bodies, height, "tx-103-4")
    out["inclusion"] = {"height": height, "txid": "tx-103-4", **good}

    # 篡改一：改第 104 块的根（伪造者没有重算自己的头哈希）
    forged = [dict(x) for x in headers]
    forged[4]["root"] = h("伪造的根")
    ok1, bad1, why1 = verify_headers(forged, checkpoint)
    out["tamper_header"] = {"detected": not ok1, "first_bad": bad1, "why": why1,
                            "height": forged[bad1]["height"] if bad1 >= 0 else None}

    # 篡改二：伪造者连头哈希一起重算——自洽的那个头通过，但它的子块父哈希对不上
    forged2 = [dict(x) for x in headers]
    forged2[4]["root"] = h("伪造的根")
    forged2[4]["hash"] = header_hash(forged2[4])
    ok2, bad2, why2 = verify_headers(forged2, checkpoint)
    out["tamper_rehashed"] = {"detected": not ok2, "first_bad": bad2, "why": why2,
                              "height": forged2[bad2]["height"] if bad2 >= 0 else None}

    # 篡改三：块体里换掉一笔交易——证明对不上根，轻客户端只能拒绝
    swapped = {k: list(v) for k, v in bodies.items()}
    swapped[height] = ["tx-103-0"] + [f"tx-103-{j}" for j in range(1, 6)] + ["tx-103-9"]
    bad_proof = prove_tx(headers, swapped, height, "tx-103-9")
    out["tamper_body"] = {"rejected": not bad_proof["in_chain"], "why": bad_proof["why"]}

    # 规模：一块 200 B 的块头，出块间隔 2 秒，一年要下多少
    per_year = 365 * 86400 // 2
    out["headers_per_year"] = per_year
    out["headers_per_year_bytes"] = per_year * out["header_bytes"]
    return out


# --------------------------------------------------------------------------- 运行


def selftest() -> int:
    r = run_htlc_paths()
    assert r["paths"]["success"]["accepted"] and r["paths"]["success"]["state"] == "claimed"
    assert r["paths"]["refund"]["accepted"] and r["paths"]["refund"]["state"] == "refunded"
    assert all(not ok for _, ok, _ in r["rejects"]), "每一种非法动作都必须被拒"

    lc = run_light_client()
    assert lc["chain"]["ok"] and lc["chain"]["first_bad"] == -1
    assert lc["inclusion"]["in_chain"] and lc["inclusion"]["proof_len"] == 3
    assert lc["tamper_header"]["detected"] and lc["tamper_header"]["first_bad"] == 4
    assert lc["tamper_rehashed"]["detected"] and lc["tamper_rehashed"]["first_bad"] == 5
    assert lc["tamper_body"]["rejected"]
    assert lc["headers_per_year"] == 15_768_000
    assert verify_proof("tx-x", [("left", h("a")), ("right", h("b"))], h("nope")) is False
    print("selftest ok")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()

    r = run_htlc_paths()
    lc = run_light_client()
    failures = 0

    def check(label: str, ok: bool) -> None:
        nonlocal failures
        if not ok:
            failures += 1
        print(f"  [{'ok' if ok else 'FAIL'}] {label}")

    span = r["deadline_width"] * 2
    print(f"一、哈希时间锁：{AMOUNT / FEN / 10000:,.0f} 万元，期限 = 高度 {DEADLINE}"
          f"（宽度 {r['deadline_width']:,} 块，按 2 秒一块约 {span / 3600:,.0f} 小时）")
    print(f"    hashlock = {r['hashlock'][:16]}…（原像不进账本，只进哈希）")

    s = r["paths"]["success"]
    print(f"  成功路径  开立 @{OPEN_HEIGHT} → 取走 @{s['height']}：{s['note']}")
    check("成功路径的终态是 claimed", s["accepted"] and s["state"] == "claimed")

    f = r["paths"]["refund"]
    print(f"  退款路径  开立 @{OPEN_HEIGHT} → 退款 @{f['height']}：{f['note']}")
    check("退款路径的终态是 refunded", f["accepted"] and f["state"] == "refunded")

    print(f"  {len(r['rejects'])} 种非法动作：")
    for name, accepted, why in r["rejects"]:
        print(f"    {'放行' if accepted else '拒绝'}  {name}：{why}")
    check("全部非法动作都被拒", all(not ok for _, ok, _ in r["rejects"]))

    print(f"\n二、简化轻客户端：{lc['blocks']} 个块头，检查点 #{lc['checkpoint']}，每头 {lc['header_bytes']} B")
    print(f"    头链校验：{lc['chain']['why']}")
    check("未篡改的头链通过校验", lc["chain"]["ok"])

    inc = lc["inclusion"]
    print(f"    包含证明：tx-{inc['height']} 用了 {inc['proof_len']} 条兄弟哈希，结论 {inc['why']}")
    check("包含证明成立", inc["in_chain"])

    th = lc["tamper_header"]
    print(f"    改 #{th['height']} 的根：{th['why']} → 定位到第一个坏块 #{th['height']}")
    check("被改的块头在它自己那一块被抓到", th["detected"] and th["first_bad"] == 4)

    tr = lc["tamper_rehashed"]
    print(f"    连头哈希一起重算：{tr['why']} → 定位到 #{tr['height']}")
    check("重算哈希的伪造由子块抓到", tr["detected"] and tr["first_bad"] == 5)

    tb = lc["tamper_body"]
    print(f"    换掉块体里的一笔交易：证明对不上根，{tb['why']}，轻客户端拒绝")
    check("块体被换、证明不成立", tb["rejected"])

    print(f"\n三、只装块头的代价：出块间隔 2 秒，一年 {lc['headers_per_year']:,} 个块头，"
          f"{lc['headers_per_year_bytes'] / 1e9:.2f} GB")
    print("    这个量级说明轻客户端仍要检查点：从创世同步一年头部就要 GB 级流量，")
    print("    而检查点由谁签，谁就是这条链在轻客户端眼里的信任锚。")

    print(f"\n四、结论：两条路径都成立（期限内凭原像取走、过期后退回），")
    print(f"    {lc['blocks']} 个块头里 {inc['proof_len']} 条兄弟哈希即可证明一笔交易在链上，")
    print(f"    块头被改会在它自己或它的子块处暴露——但「交易有效」不在轻客户端的能力范围内。")
    check("四条结论全部成立", failures == 0)

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps(
            {"htlc": r, "light_client": {k: v for k, v in lc.items() if k != "checkpoint"},
             "failures": failures}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
