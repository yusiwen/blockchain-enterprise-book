#!/usr/bin/env python3
"""Lab 1 · 最小哈希链：改一个字节，看它从哪里开始全红。

本章要点：
  1. 哈希的三条性质里，抗第二原像与抗碰撞管的是不同的事
  2. 链式结构让「改一处」变成「改到底」
  3. Merkle 树把 n 条记录的证明路径压到 log n 条

只用标准库。无参数运行；`--selftest` 只跑断言，不依赖任何外部文件。

    python3 lab1_hash_chain.py
    python3 lab1_hash_chain.py --selftest
    python3 lab1_hash_chain.py --report      # 写 report/metrics.json 并打印路径
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

EVENTS = [
    "trade_evidence_lodged voucher=V-001 doc_set=4",
    "debtor_confirmed voucher=V-001 amount_cents=100000000",
    "share_transferred voucher=V-001 from=B to=C amount_cents=50000000",
    "share_transferred voucher=V-001 from=C to=D amount_cents=20000000",
    "discounted share=S-003 financier=bank rate_bp=700",
]


def h(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def block_hash(index: int, prev: str, payload: str) -> str:
    return h(f"{index}|{prev}|{payload}")


def build(payloads: list[str]) -> list[dict]:
    chain, prev = [], "0" * 64
    for i, p in enumerate(payloads):
        cur = block_hash(i, prev, p)
        chain.append({"index": i, "prev": prev, "payload": p, "hash": cur})
        prev = cur
    return chain


def verify(chain: list[dict]) -> tuple[bool, int]:
    """Return (ok, first_bad_index). Recomputation uses each block's own payload.

    A verifier that only checks `hash == block_hash(...)` catches an edited payload in the
    block where it was edited. It catches a *re-chained* forgery only through `prev`, which
    is why the two checks are reported separately below.
    """
    prev = "0" * 64
    for b in chain:
        if block_hash(b["index"], b["prev"], b["payload"]) != b["hash"]:
            return False, b["index"]
        if b["prev"] != prev:
            return False, b["index"]
        prev = b["hash"]
    return True, -1


def bits_differ(a: str, b: str) -> int:
    """Hamming distance between two sha256 hex digests, in bits of the 256-bit digest."""
    ba, bb = bytes.fromhex(a), bytes.fromhex(b)
    return sum(bin(x ^ y).count("1") for x, y in zip(ba, bb))


def merkle_path_len(n: int) -> int:
    """Ceil(log2(n)) — the number of sibling hashes a Merkle proof carries."""
    depth, width = 0, n
    while width > 1:
        width = (width + 1) // 2
        depth += 1
    return depth


def selftest() -> int:
    chain = build(EVENTS)
    ok, bad = verify(chain)
    assert ok and bad == -1, "a fresh chain must verify"

    # 改一个字节：把第 2 块里的 50000000 改成 50000001
    tampered = [dict(b) for b in chain]
    tampered[2]["payload"] = tampered[2]["payload"].replace("50000000", "50000001")
    ok2, bad2 = verify(tampered)
    assert not ok2 and bad2 == 2, f"tampering block 2 must fail at 2, got {bad2}"

    # 伪造者同时重算本块哈希：本块自洽，但下一块的 prev 对不上
    forged = [dict(b) for b in tampered]
    forged[2]["hash"] = block_hash(2, forged[2]["prev"], forged[2]["payload"])
    ok3, bad3 = verify(forged)
    assert not ok3 and bad3 == 3, f"a re-hashed block must be caught by its child, got {bad3}"

    # 一条哈希的性质：改动 1 个字符应让约一半的位翻转
    d = bits_differ(h(EVENTS[0]), h(EVENTS[0][:-1] + "X"))
    assert 80 <= d <= 180, f"expected ~128 of 256 bits to differ, got {d}"

    assert merkle_path_len(8) == 3 and merkle_path_len(1024) == 10
    print("selftest ok")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()

    chain = build(EVENTS)
    print(f"链长 {len(chain)} 块，每块 payload 约 {len(EVENTS[0])} 字符\n")
    print(f"{'块':>2}  {'prev(前 12)':<14}{'hash(前 12)':<14}payload")
    for b in chain:
        print(f"{b['index']:>2}  {b['prev'][:12]:<14}{b['hash'][:12]:<14}{b['payload'][:44]}")

    ok, bad = verify(chain)
    print(f"\n完整性校验：{'通过' if ok else f'第 {bad} 块失败'}")

    # 篡改第 2 块，只改一个字符里的一个数字
    tampered = [dict(b) for b in chain]
    tampered[2]["payload"] = tampered[2]["payload"].replace("50000000", "50000001")
    ok1, bad1 = verify(tampered)
    print(f"篡改第 2 块的金额后：{'通过' if ok1 else f'第 {bad1} 块失败'}（本块哈希不再匹配）")

    # 篡改者同时重算本块哈希
    forged = [dict(b) for b in tampered]
    forged[2]["hash"] = block_hash(2, forged[2]["prev"], forged[2]["payload"])
    ok2, bad2 = verify(forged)
    print(f"伪造者同时重算第 2 块哈希后：{'通过' if ok2 else f'第 {bad2} 块失败'}（父指针断）")

    d = bits_differ(h(EVENTS[0]), h(EVENTS[0][:-1] + "X"))
    print(f"\n改动 1 个字符：sha256 的 256 位里有 {d} 位翻转（期望约 128）")

    n = len(chain)
    print(f"\nMerkle 证明路径：{n} 个叶子要 {merkle_path_len(n)} 条兄弟哈希；"
          f"1024 个叶子要 {merkle_path_len(1024)} 条；朴素串链要 {n} 条")
    print(f"单块哈希 {len(chain[0]['hash']) * 4} 位，等于 sha256 输出长度")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({
            "blocks": len(chain),
            "tamper_detected_at": bad1,
            "rehash_detected_at": bad2,
            "bits_flipped_one_char": d,
            "merkle_path_len_5": merkle_path_len(n),
            "merkle_path_len_1024": merkle_path_len(1024),
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
