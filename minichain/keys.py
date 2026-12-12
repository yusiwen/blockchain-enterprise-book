"""账户、密钥、签名。

**这里签的是对称的 MAC，不是数字签名。** 标准库没有 Ed25519/SM2，而本书不引第三方
依赖（`pyproject.toml` 的 dependencies 是空的）。所以「私钥」在这里是一段由账户名
派生出的共享密钥：能证明「这条消息出自知道该密钥的人」，但验签方也必须持有同一把
密钥——真实部署里这等于把私钥发给所有验证者。第 11 章要点 3 讲过 SM2/ECDSA 的构造，
第 2 部分首页也写了这条边界。想换成真签名，只需把 sign/verify 换成 `cryptography`
的 Ed25519，其余模块不用动。
"""

from __future__ import annotations

import hashlib
import hmac

_TAG = b"minichain/1"


def sha(*parts: bytes) -> bytes:
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.digest()


def secret(name: str) -> bytes:
    """账户名 -> 密钥。真实系统这里是 32 字节随机数并离线保管；这里为了可复现用派生。"""
    return sha(_TAG, b"sk", name.encode())


def address(name: str) -> int:
    """账户名 -> 20 位十六进制地址（取前 4 字节，便于打印）。"""
    return int.from_bytes(sha(_TAG, b"addr", name.encode())[:4], "big")


def sign(name: str, body: bytes) -> str:
    return hmac.new(secret(name), body, hashlib.sha256).hexdigest()


def verify(addr_name: str, body: bytes, sig: str) -> bool:
    return hmac.compare_digest(sign(addr_name, body), sig)


def name_of(addr: int) -> str:
    """反向查名，只用于演示输出；链上只认地址。"""
    return f"0x{addr:08x}"
