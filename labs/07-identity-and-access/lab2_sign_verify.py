#!/usr/bin/env python3
"""Lab 2 · 签名与验签：三个性质，以及「共享账号」为什么毁掉审计。

**重要说明**：这个 Lab 用 HMAC-SHA256 演示签名的机制（对称版），真实部署应当用
SM2 / Ed25519 这类非对称算法——本书的做法是「结构用标准库演示，强度交给专业库」。
这里要看的不是密码学强度，而是四件事：只有持密钥者能签、改一个字节就验不过、
换了人签就验不过、以及两个人共用一把密钥时账本分不出是谁。

    python3 lab2_sign_verify.py
    python3 lab2_sign_verify.py --selftest
    python3 lab2_sign_verify.py --report
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
from pathlib import Path

# 主体 -> 密钥（演示用；真实部署里这是每人一把、存在 HSM 或安全芯片里）
KEYRING = {
    "星海-张工": b"key-zhang",
    "恒星-李工": b"key-li",
    "汇川-王工": b"key-wang",
}

# 反例：两个人共用一把密钥——这正是「共享服务账号」在链上的样子
SHARED_KEY = b"key-shared-account"


def sign(payload: dict, key: bytes) -> str:
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hmac.new(key, body, hashlib.sha256).hexdigest()


def verify(payload: dict, key: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(payload, key), signature)


def scenario() -> list[tuple[str, str, str]]:
    """返回 (场景, 结论, 说明)。"""
    rows = []

    event = {"event_id": "V-001-SHIPPED", "qty": 100, "amount_cents": 10_000_000, "at": "2026-03-28"}
    sig_zhang = sign(event, KEYRING["星海-张工"])

    # ① 正常：本人签名，本人验签
    ok = verify(event, KEYRING["星海-张工"], sig_zhang)
    rows.append(("① 本人签名、本人验签", "通过" if ok else "失败", "签名绑定 payload 与密钥"))

    # ② 篡改 payload：数量 100 改成 120
    tampered = dict(event, qty=120)
    ok = verify(tampered, KEYRING["星海-张工"], sig_zhang)
    rows.append(("② 改动 payload 后验签", "通过" if ok else "失败", "改一个字段，签名即失效"))

    # ③ 换人验签：用李工的密钥去验张工的签名
    ok = verify(event, KEYRING["恒星-李工"], sig_zhang)
    rows.append(("③ 用他人密钥验签", "通过" if ok else "失败", "签名与密钥一一绑定"))

    # ④ 同一事件，两人各签一次：各自密钥 -> 签名不同；共享密钥 -> 签名完全相同
    event4 = {"event_id": "V-002-RECEIVED", "qty": 100, "at": "2026-04-02"}
    own_a = sign(event4, KEYRING["星海-张工"])
    own_b = sign(event4, KEYRING["恒星-李工"])
    shared_a = sign(event4, SHARED_KEY)
    shared_b = sign(event4, SHARED_KEY)
    distinguishable = own_a != own_b
    indistinguishable = shared_a == shared_b
    rows.append((
        "④ 共享账号：两人签同一事件",
        "不可区分" if indistinguishable else "可区分",
        f"各自密钥时签名{'不同（可追责）' if distinguishable else '相同'}；"
        f"共享密钥时签名{'完全相同（不可追责）' if indistinguishable else '不同'}",
    ))
    return rows


def selftest() -> int:
    rows = dict((n, (r, w)) for n, r, w in scenario())
    assert rows["① 本人签名、本人验签"][0] == "通过"
    assert rows["② 改动 payload 后验签"][0] == "失败"
    assert rows["③ 用他人密钥验签"][0] == "失败"
    assert rows["④ 共享账号：两人签同一事件"][0] == "不可区分"

    # 「不可区分」的机制证明：同一事件、两人、共享密钥 -> 签名字节完全相同
    event = {"event_id": "X-1", "qty": 1}
    assert sign(event, SHARED_KEY) == sign(event, SHARED_KEY)
    assert sign(event, KEYRING["星海-张工"]) != sign(event, KEYRING["恒星-李工"]), \
        "各自密钥必须产生不同签名，否则账本无法追责"
    print("selftest ok")
    return 0


def main(argv: list[str]) -> int:
    print("签名-验签的四个场景（HMAC-SHA256 演示）\n")
    rows = scenario()
    for name, verdict, why in rows:
        print(f"{name:<22} {verdict:<6} {why}")
    passed = sum(1 for _, v, _ in rows if v == "通过")
    print(f"\n4 个场景：{passed} 个通过、{sum(1 for _, v, _ in rows if v == '失败')} 个失败、"
          f"{sum(1 for _, v, _ in rows if v == '不可区分')} 个不可区分")
    print("第四个场景不是算法失败，是身份设计失败：算法忠实地证明了「有人持有这把钥匙」，")
    print("而账本需要的是「谁签的」。这两句话在纠纷里的价值完全不同。")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({
            "scenarios": [{"name": n, "verdict": v, "why": w} for n, v, w in rows],
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
