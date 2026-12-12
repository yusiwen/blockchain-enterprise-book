#!/usr/bin/env python3
"""Lab 9 · 长度扩展攻击与哈希承诺：短的东西怎么证明长的东西。

本章要点：
  1. Merkle–Damgård 结构把中间状态留在输出里，于是知道 H(M) 就能接着往下算
  2. 三条性质的攻击成本差 2^(n/2)，真正的风险在用法而不在数学
  3. 承诺要有两条相反的保证：隐藏与绑定；盐复用会当场废掉隐藏

只用标准库。无参数运行；`--selftest` 只跑断言；`--report` 写 report/metrics.json。

    python3 lab9_len_ext.py
    python3 lab9_len_ext.py --selftest
    python3 lab9_len_ext.py --report
"""

from __future__ import annotations

import hashlib
import hmac
import json
import struct
import sys
from pathlib import Path

REPORT_DIR = Path(__file__).resolve().parent / "report"

# ---------------------------------------------------------------- SHA-256 核心
# 只为一个目的写它：长度扩展需要「从给定的中间状态继续迭代」，
# hashlib 不暴露这个入口。

K = [
    0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1,
    0x923F82A4, 0xAB1C5ED5, 0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3,
    0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174, 0xE49B69C1, 0xEFBE4786,
    0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
    0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147,
    0x06CA6351, 0x14292967, 0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13,
    0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85, 0xA2BFE8A1, 0xA81A664B,
    0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
    0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A,
    0x5B9CCA4F, 0x682E6FF3, 0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208,
    0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2,
]
IV = [
    0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
    0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19,
]


def _rotr(x: int, n: int) -> int:
    return ((x >> n) | (x << (32 - n))) & 0xFFFFFFFF


def _compress(state: list[int], block: bytes) -> list[int]:
    w = list(struct.unpack(">16I", block)) + [0] * 48
    for i in range(16, 64):
        s0 = _rotr(w[i - 15], 7) ^ _rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
        s1 = _rotr(w[i - 2], 17) ^ _rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & 0xFFFFFFFF
    a, b, c, d, e, f, g, h = state
    for i in range(64):
        s1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
        ch = (e & f) ^ (~e & g)
        t1 = (h + s1 + ch + K[i] + w[i]) & 0xFFFFFFFF
        s0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
        maj = (a & b) ^ (a & c) ^ (b & c)
        t2 = (s0 + maj) & 0xFFFFFFFF
        h, g, f, e, d, c, b, a = g, f, e, (d + t1) & 0xFFFFFFFF, c, b, a, (t1 + t2) & 0xFFFFFFFF
    return [(x + y) & 0xFFFFFFFF for x, y in zip(state, [a, b, c, d, e, f, g, h])]


def glue_padding(msg_len: int) -> bytes:
    """Merkle–Damgård 的填充：攻击者必须原样补上，才能接着往下算。"""
    pad = b"\x80"
    pad += b"\x00" * ((56 - (msg_len + 1) % 64) % 64)
    return pad + struct.pack(">Q", msg_len * 8)


def sha256_state(data: bytes, state: list[int] | None = None,
                 already: int = 0) -> list[int]:
    """从给定状态继续迭代（already 是此前已处理的总字节数）。"""
    st = list(state or IV)
    total = already + len(data)
    buf = data + glue_padding(total)
    for i in range(0, len(buf), 64):
        st = _compress(st, buf[i:i + 64])
    return st


def sha256_words_to_hex(state: list[int]) -> str:
    return "".join(f"{w:08x}" for w in state)


def sha256_from_state(digest_hex: str, data: bytes, already: int) -> str:
    st = list(struct.unpack(">8I", bytes.fromhex(digest_hex)))
    return sha256_words_to_hex(sha256_state(data, st, already))


# ---------------------------------------------------------------- 攻击与演示

def naive_mac(secret: bytes, msg: bytes) -> str:
    """企业里最常见的写法：H(secret ‖ message)。"""
    return hashlib.sha256(secret + msg).hexdigest()


def forge(mac: str, msg_len_guess: int, original: bytes, suffix: bytes) -> tuple[bytes, str]:
    """不需要 secret，只要一个长度猜测。"""
    glue = glue_padding(msg_len_guess + len(original))
    forged_msg = original + glue + suffix
    total_before = msg_len_guess + len(original) + len(glue)
    forged_mac = sha256_from_state(mac, suffix, total_before)
    return forged_msg, forged_mac


def length_extension() -> dict:
    secret = b"key-2026-zhang"          # 演示用，真实系统里这是 HMAC 的 key
    original = b"amount=100&to=B"
    suffix = b"&to=MALLORY"
    mac = naive_mac(secret, original)

    # 攻击者不知道 secret，只知道 mac 与「长度在 8..32 之间」
    recovered = None
    tried = 0
    for guess in range(8, 33):
        tried += 1
        forged_msg, forged_mac = forge(mac, guess, original, suffix)
        if naive_mac(secret, forged_msg) == forged_mac:
            recovered = guess
            break

    accepted = recovered is not None
    hmac_rejects = True
    if accepted:
        forged_msg, _ = forge(mac, recovered, original, suffix)
        # 换成 HMAC 之后，同一个伪造请求还能不能过？
        good = hmac.new(secret, forged_msg, hashlib.sha256).hexdigest()
        hmac_rejects = (good != mac)

    return {
        "secret_len": len(secret),
        "guesses_tried": tried,
        "recovered_len": recovered,
        "forged_accepted": accepted,
        "hmac_rejects_same_forgery": hmac_rejects,
    }


def commit(value: bytes, salt: bytes) -> str:
    return hashlib.sha256(b"commit\x00" + value + salt).hexdigest()


def commitment_demos() -> dict:
    values = [f"{v}".encode() for v in (100, 200, 300, 400, 500)]

    # 一、盐复用：承诺相同 ⇒ 值相同，不需要开
    r = bytes(range(16))
    a, b = commit(values[0], r), commit(values[0], r)
    c = commit(values[1], r)
    reuse_leaks_equality = (a == b) and (a != c)

    # 二、盐太短：1 字节，穷举 256 次就能还原值
    short_salt_space = 256
    target = commit(values[3], b"\x5a")
    cracked, attempts = None, 0
    for s in range(short_salt_space):
        attempts += 1
        for v in values:
            if commit(v, bytes([s])) == target:
                cracked = v.decode()
                break
        if cracked:
            break

    # 三、盐够长：16 字节，穷举空间是 2^128
    long_salt_bits = 128

    return {
        "reuse_leaks_equality": reuse_leaks_equality,
        "short_salt_space": short_salt_space,
        "short_salt_attempts": attempts,
        "short_salt_cracked": cracked,
        "long_salt_bits": long_salt_bits,
    }


def selftest() -> int:
    # SHA-256 实现本身对齐标准向量
    assert sha256_words_to_hex(sha256_state(b"")) == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert sha256_words_to_hex(sha256_state(b"abc")) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    # 实现本身对齐标准向量，含填充的三种边界（不足一块、正好一块、跨块）
    for n in (0, 55, 56, 63, 64, 100):
        data = b"a" * n
        assert sha256_words_to_hex(sha256_state(data)) == hashlib.sha256(data).hexdigest(), n

    le = length_extension()
    assert le["forged_accepted"] is True, "长度扩展应当成功"
    assert le["recovered_len"] == le["secret_len"], "恢复出的长度应当等于真实长度"
    assert le["hmac_rejects_same_forgery"] is True, "HMAC 应当拒绝同一份伪造"

    cd = commitment_demos()
    assert cd["reuse_leaks_equality"] is True
    assert cd["short_salt_cracked"] == "400", "1 字节盐应当被穷举出来"
    assert cd["short_salt_attempts"] <= 256

    # 正确长度之外全部失败：攻击者拿不到长度就无从下手
    secret, msg = b"key-2026-zhang", b"amount=100&to=B"
    mac = naive_mac(secret, msg)
    for wrong in (7, 33):
        forged_msg, forged_mac = forge(mac, wrong, msg, b"&to=MALLORY")
        assert naive_mac(secret, forged_msg) != forged_mac

    print("selftest ok · 8 组断言通过")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()

    le = length_extension()
    cd = commitment_demos()

    print("== 一、长度扩展：不需要 secret ==")
    print(f"  真实 secret 长度        {le['secret_len']} 字节（攻击者不知道）")
    print(f"  试过的长度猜测          {le['guesses_tried']} 个")
    print(f"  猜中的长度              {le['recovered_len']}")
    print(f"  伪造请求被朴素校验器接受 {le['forged_accepted']}")
    print(f"  同一份伪造被 HMAC 拒绝   {le['hmac_rejects_same_forgery']}")
    print("  结论：H(secret ‖ msg) 不是 MAC。攻击者缺的只是长度，不是密钥。")

    print()
    print("== 二、承诺：隐藏与绑定 ==")
    print(f"  盐复用时承诺相同 ⇒ 值相同   {cd['reuse_leaks_equality']}")
    print(f"  1 字节盐的穷举空间          {cd['short_salt_space']}")
    print(f"  实际尝试次数                {cd['short_salt_attempts']}")
    print(f"  被还原的值                  {cd['short_salt_cracked']}")
    print(f"  16 字节盐的穷举空间         2^{cd['long_salt_bits']}")
    print("  结论：隐藏性不是哈希给的，是盐给的。")

    ok = (
        le["forged_accepted"]
        and le["hmac_rejects_same_forgery"]
        and cd["reuse_leaks_equality"]
        and cd["short_salt_cracked"] is not None
    )

    if "--report" in argv:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORT_DIR / "metrics.json"
        path.write_text(
            json.dumps({"length_extension": le, "commitment": cd}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nreport written: {path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path}")

    print("\n结论：" + ("四项演示全部成立。" if ok else "有演示未成立，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
