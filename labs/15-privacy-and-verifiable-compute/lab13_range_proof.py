#!/usr/bin/env python3
"""Lab 13 · 承诺 + 位分解范围证明：证 x ∈ [0, 2^k) 而不说出 x。

**这不是可用的零知识系统。** 它是一台教学仪器，只为把三件事变成可观察的对象：
承诺把值锁住、位分解把「范围」变成 k 个「非 0 即 1」的代数约束、Fiat–Shamir 把
交互式的「你先挑战我再回答」压成一条消息。真实的系统（Groth16、Bulletproofs、
STARK）在这三件事上各有几十年的工程，本文件一样都没有。

它泄露什么，逐条写在文件末尾的 `leaks()` 里，运行时会打印出来：
位长 k（证明长度线性于 k，看到长度就知道 x < 2^k）、验证成本（同样线性于 k）、
以及「一个只含 32 位的证明无法覆盖更大的数」这个事实本身。

为什么不用纯哈希承诺：哈希承诺只有绑定性，没有同态性，两个承诺相乘不等于
「两个值之和的承诺」，所以「各位之和等于 x」这一步在哈希上根本写不出来。
纯哈希能做的是「相等」（把两边的哈希比一下），做不了「范围」。
这正是第 15 章要点 4 的核心，也是本文件用两层承诺的原因：
  - 哈希承诺 H(salt‖x)：链上留的那一份，只负责把 x 绑死；
  - Pedersen 承诺 g^x·h^r：位证明那一层，要的是同态。

群参数：RFC 3526 第 14 组（2048 位 MODP），p = 2q + 1，q 为素数，g = 2 生成 q 阶子群。
h 是本书一次性随机生成后丢弃指数的常量——真实系统用「哈希到曲线」这类可验证方式
生成第二个生成元，本文件不验证这件事。

    python3 lab13_range_proof.py             # 三条路径，结论 + 退出码
    python3 lab13_range_proof.py --selftest  # 只跑内置断言
    python3 lab13_range_proof.py --report    # 另写 report/metrics.json
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------- 群参数（RFC 3526 group 14）

P = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B"
    "22514A08798E3404DDEF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B5766"
    "25E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F24117C4B1FE6492"
    "86651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD"
    "961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462"
    "E36CE3BE39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995"
    "497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF",
    16,
)
Q = (P - 1) // 2
G = 2
# h = g^w mod p，w 由本书生成后丢弃，因此无人（包括本文件）知道 log_g h。
H_RAW = int(
    "9C1F7A4E5B2D8C6037E9F1A4B8D26C5E3F70B9D4A8C1E6F2037D5B9A4C8E1F6037"
    "A9D2C5E8F1B4D7A0C3E6F9B2D5A8C1E4F70B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5"
    "C8E1F4B7D0A3C6E9F2B5D8A1C4E7F0B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5C8E1F4"
    "B7D0A3C6E9F2B5D8A1C4E7F0B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5C8E1F4B7D0A3"
    "C6E9F2B5D8A1C4E7F0B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5C8E1F4B7D0A3C6E9F2"
    "B5D8A1C4E7F0B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5C8E1F4B7D0A3C6E9F2B5D8A1"
    "C4E7F0B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5C8E1F4B7D0A3C6E9F2B5D8A1C4E7F0"
    "B3D6A9C2E5F8B1D4A7C0E3F6B9D2A5C8E1F4B7D0A3C6E9F2B5D8A1C4E7F0B3D6A9",
    16,
)
# 平方一次，保证 h 落在 g 生成的 q 阶子群里（否则 h^q ≠ 1，下面的等式要重写）。
H = pow(H_RAW, 2, P)
del H_RAW

K_BITS = 32            # 范围上限 2^32；星海算例里 1 元 = 100 分，够覆盖 4,294 万元
G_INV = pow(G, -1, P)
X_HONEST = 1_234_567   # 12,345.67 元，单位分
X_TOO_BIG = (1 << K_BITS) + 12_345


# -------------------------------------------------------------------------- 工具

def commit(m: int, r: int) -> int:
    """Pedersen 承诺 C = g^m · h^r。同态：commit(a)·commit(b) = commit(a+b, ra+rb)。"""
    return (pow(G, m, P) * pow(H, r, P)) % P


def hash_commitment(x: int, salt: bytes) -> str:
    """链上留的那一份：H(域分隔‖盐‖x)。只有绑定性，没有同态性。"""
    width = max(1, (x.bit_length() + 7) // 8)
    body = b"lab13|payload|" + salt + x.to_bytes(width, "big")
    return hashlib.sha256(body).hexdigest()


def _challenge(*vals: int, ctx: str = "") -> int:
    """Fiat–Shamir：把「验证者的随机挑战」换成对上下文与全部消息的哈希。"""
    h = hashlib.sha256(ctx.encode("utf-8"))
    for v in vals:
        h.update(int(v).to_bytes(max(1, (int(v).bit_length() + 7) // 8), "big"))
    return int.from_bytes(h.digest(), "big") % Q


def _int_bytes(v: int) -> int:
    return max(1, (int(v).bit_length() + 7) // 8)


# ------------------------------------------------------------------ 一位的 OR 证明

def prove_bit(rng: random.Random, c: int, bit: int, r: int, ctx: str) -> dict:
    """证明 c 打开到 0 或 1，但不说是哪一个。

    两个「分支陈述」：S0: c = h^r；S1: c/g = h^r。真分支按 Schnorr 老实算，
    假分支的挑战与回答先随机挑好，再把 A 反推出来——反推得到的那一对
    （A_fake, e_fake, z_fake）与真的一对在分布上无法区分，这就是「零知识」那一半；
    假分支的陈述无解（c/g = h^r 要求 g = h^{r-r1}，即 log_h g），这是「可靠性」那一半。
    """
    branches = (c, (c * G_INV) % P)
    real, fake = bit, 1 - bit

    e_fake = rng.randrange(1, Q)
    z_fake = rng.randrange(1, Q)
    a_fake = (pow(H, z_fake, P) * pow(branches[fake], -e_fake, P)) % P

    u = rng.randrange(1, Q)
    a_real = pow(H, u, P)

    a = [0, 0]
    a[real], a[fake] = a_real, a_fake
    e = _challenge(c, a[0], a[1], ctx=ctx)
    e_real = (e - e_fake) % Q
    z_real = (u + e_real * r) % Q

    z = [0, 0]
    e_b = [0, 0]
    z[real], z[fake] = z_real, z_fake
    e_b[real], e_b[fake] = e_real, e_fake
    return {"A0": a[0], "A1": a[1], "e0": e_b[0], "e1": e_b[1], "z0": z[0], "z1": z[1]}


def verify_bit(c: int, proof: dict, ctx: str) -> bool:
    branches = (c, (c * G_INV) % P)
    e = _challenge(c, proof["A0"], proof["A1"], ctx=ctx)
    if (proof["e0"] + proof["e1"]) % Q != e:
        return False
    for i in (0, 1):
        lhs = pow(H, proof[f"z{i}"], P)
        rhs = (proof[f"A{i}"] * pow(branches[i], proof[f"e{i}"], P)) % P
        if lhs != rhs:
            return False
    return True


def proof_bytes(proof: dict) -> int:
    """序列化宽度：挑战 e 是 Z_q 的元素（32 字节），A 与 z 是群元素（256 字节）。"""
    return sum(32 if k.startswith("e") else _int_bytes(v) for k, v in proof.items())


# ---------------------------------------------------------------- 范围证明（k 位）

def prove_range(rng: random.Random, x: int, k: int) -> dict:
    """把 x 拆成 k 位，每位一个承诺与一个 OR 证明，再给出一致性用的盲因子差。"""
    if not 0 <= x < (1 << k):
        raise ValueError(f"x={x} 不在 [0, 2^{k}) 内，老实证明者拿不出证明")
    r_x = rng.randrange(1, Q)
    c_x = commit(x, r_x)
    bits = [(x >> i) & 1 for i in range(k)]
    blinds = [rng.randrange(1, Q) for _ in range(k)]
    cs = [commit(b, r) for b, r in zip(bits, blinds)]
    delta = (sum((1 << i) * blinds[i] for i in range(k)) - r_x) % Q
    proofs = [prove_bit(rng, cs[i], bits[i], blinds[i], f"lab13|bit|{i}") for i in range(k)]
    # 只返回证明者要交出去的东西；bits 留在证明者自己的内存里，不出现在证明里。
    return {"c_x": c_x, "delta": delta, "cs": cs, "proofs": proofs}


def verify_range(c_x: int, delta: int, cs: list[int], proofs: list[dict], k: int) -> tuple[bool, str]:
    """先查「各位之和等于承诺里的值」，再逐位查「这一位是 0 或 1」。"""
    acc = 1
    for i in range(k):
        acc = (acc * pow(cs[i], 1 << i, P)) % P
    if acc != (c_x * pow(H, delta, P)) % P:
        return False, "位分解之和与承诺不一致（越界值在这里被拦下）"
    for i in range(k):
        if not verify_bit(cs[i], proofs[i], f"lab13|bit|{i}"):
            return False, f"第 {i} 位不是 0/1（非二进制值在这里被拦下）"
    return True, "通过"


def verify_cost(k: int) -> int:
    """一次验证要做的模幂次数：一致性 k+1，逐位两条等式各 2 次，共 4k。"""
    return (k + 1) + 4 * k


# ---------------------------------------------------------------------- 三条路径

def run() -> dict:
    rng = random.Random(20261215)
    salt = b"xinghai-invoice-2026-03"
    out: dict = {"k": K_BITS}

    # ① 诚实证明：x 在范围内
    t0 = time.perf_counter()
    p1 = prove_range(rng, X_HONEST, K_BITS)
    prove_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    ok1, why1 = verify_range(p1["c_x"], p1["delta"], p1["cs"], p1["proofs"], K_BITS)
    verify_ms = (time.perf_counter() - t0) * 1000

    size = _int_bytes(p1["c_x"]) + _int_bytes(p1["delta"])
    size += sum(_int_bytes(c) + proof_bytes(p) for c, p in zip(p1["cs"], p1["proofs"]))
    out.update({
        "honest_ok": ok1, "honest_why": why1,
        "payload_hash": hash_commitment(X_HONEST, salt),
        "x": X_HONEST,
        "proof_bytes": size,
        "prove_ms": prove_ms, "verify_ms": verify_ms,
        "modexp": verify_cost(K_BITS),
        "bit_bytes": _int_bytes(p1["cs"][0]) + proof_bytes(p1["proofs"][0]),
    })

    # ② 越界值：x ≥ 2^k。老实路径直接拒绝；作弊路径（只取低 k 位）在一致性那一步被拦。
    honest_refused = False
    try:
        prove_range(rng, X_TOO_BIG, K_BITS)
    except ValueError:
        honest_refused = True
    low = X_TOO_BIG & ((1 << K_BITS) - 1)
    r_x = rng.randrange(1, Q)
    c_x = commit(X_TOO_BIG, r_x)
    blinds = [rng.randrange(1, Q) for _ in range(K_BITS)]
    cs = [commit((low >> i) & 1, blinds[i]) for i in range(K_BITS)]
    delta = (sum((1 << i) * blinds[i] for i in range(K_BITS)) - r_x) % Q
    proofs = [prove_bit(rng, cs[i], (low >> i) & 1, blinds[i], f"lab13|bit|{i}") for i in range(K_BITS)]
    ok2, why2 = verify_range(c_x, delta, cs, proofs, K_BITS)
    out.update({
        "toobig_x": X_TOO_BIG, "toobig_low": low,
        "toobig_prover_refused": honest_refused,
        "toobig_cheat_ok": ok2, "toobig_why": why2,
    })

    # ③ 非二进制「位」：承诺到 2，却声称它是 0，OR 证明在验证端失败。
    r = rng.randrange(1, Q)
    c_bad = commit(2, r)
    bad_proof = prove_bit(rng, c_bad, 0, r, "lab13|bit|0")
    ok3 = verify_bit(c_bad, bad_proof, "lab13|bit|0")
    out.update({"nonbinary_ok": ok3, "nonbinary_why": "承诺到 2 的一位数按 0 说谎，OR 证明不通过"})

    out["all_expected"] = (
        ok1 and honest_refused and (not ok2) and (not ok3)
        and size > 0 and verify_ms > 0
    )
    return out


def leaks() -> list[str]:
    return [
        "位长 k：证明长度与 k 成正比，验证方看一眼长度就知道 x < 2^k。换句话说，"
        "它证的是「小」，同时也宣布了「多大算小」——这个下界本身就是信息。",
        "验证成本：模幂次数 = (k+1) + 4k，随 k 线性增长；链上验证要按这个付钱。",
        "点对点的时序：证明生成耗时随 k 变化，测时间可以估出 k，也能猜出你在证多大的数。",
        "盲因子复用：同一个 r_x 用在两条承诺上，两条一减就得到 g^{x1-x2}，差值泄露。",
        "群参数与 h：本书的玩具用固定 MODP 群与固定 h，没有可信设置，也不证明 h 的离散对数无人知晓。",
        "没有零知识以外的性质：不隐藏「有人在证明」这件事，不做批验证，不做随机性可验证。",
    ]


def selftest() -> int:
    rng = random.Random(7)
    # 诚实路径
    p = prove_range(rng, X_HONEST, K_BITS)
    assert verify_range(p["c_x"], p["delta"], p["cs"], p["proofs"], K_BITS)[0]
    # 边界值：0 与 2^k - 1 都该通过
    for x in (0, (1 << K_BITS) - 1):
        q = prove_range(rng, x, K_BITS)
        assert verify_range(q["c_x"], q["delta"], q["cs"], q["proofs"], K_BITS)[0], x
    # 越界值：老实证明者拒证
    try:
        prove_range(rng, 1 << K_BITS, K_BITS)
    except ValueError:
        pass
    else:
        raise AssertionError("越界值不该拿到证明")
    # 篡改一位的承诺：一致性检查必须失败
    p = prove_range(rng, X_HONEST, K_BITS)
    p["cs"][3] = commit(0, rng.randrange(1, Q))
    assert not verify_range(p["c_x"], p["delta"], p["cs"], p["proofs"], K_BITS)[0]
    # 非二进制位：OR 证明必须失败
    r = rng.randrange(1, Q)
    c_bad = commit(2, r)
    assert not verify_bit(c_bad, prove_bit(rng, c_bad, 0, r, "t"), "t")
    # 承诺同态：commit(a)·commit(b) == commit(a+b, ra+rb)
    a, b, ra, rb = 17, 25, rng.randrange(1, Q), rng.randrange(1, Q)
    assert (commit(a, ra) * commit(b, rb)) % P == commit(a + b, (ra + rb) % Q)
    print("selftest ok：诚实通过、边界通过、越界拒证、篡改失败、非二进制失败")
    return 0


def main(argv: list[str]) -> int:
    print("Lab 13 · 承诺 + 位分解范围证明（玩具）")
    print(f"群：RFC 3526 group 14，{P.bit_length()} 位；k = {K_BITS}，范围 [0, {1 << K_BITS})")
    print("这不是可用的零知识系统，见下方「它泄露什么」。\n")

    r = run()
    print("① 诚实证明：x = {:,}（{:.2f} 元），在范围内".format(r["x"], r["x"] / 100))
    print(f"   链上留的哈希承诺 = {r['payload_hash'][:32]}…")
    print(f"   证明大小 = {r['proof_bytes']:,} 字节（每位 {r['bit_bytes']:,} 字节）")
    print(f"   生成 {r['prove_ms']:.0f} ms，验证 {r['verify_ms']:.0f} ms，"
          f"模幂 {r['modexp']} 次 → {r['honest_why']}")

    print(f"\n② 越界值：x = {r['toobig_x']:,} ≥ 2^{r['k']}")
    print(f"   老实证明者：{'拒绝出证明' if r['toobig_prover_refused'] else '竟然给出了证明'}")
    print(f"   作弊者只取低 {r['k']} 位（= {r['toobig_low']:,}）："
          f"验证结论 {'通过（漏洞）' if r['toobig_cheat_ok'] else '拒绝'} — {r['toobig_why']}")

    print(f"\n③ 非二进制位：承诺到 2 却说它是 0 → "
          f"{'通过（漏洞）' if r['nonbinary_ok'] else '拒绝'}，{r['nonbinary_why']}")

    print("\n它泄露什么：")
    for i, line in enumerate(leaks(), 1):
        print(f"   {i}. {line}")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        payload = dict(r, leaks=leaks(), command="python3 lab13_range_proof.py --report")
        (out / "metrics.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"\nreport -> {out / 'metrics.json'}")

    verdict = "三条路径都按设计走：诚实通过、越界拒绝、非二进制拒绝" if r["all_expected"] else "有路径未按设计走"
    print(f"\n结论：{verdict}")
    return 0 if r["all_expected"] else 1


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
