"""交易信封与区块头。

一笔交易 = 一段可签名的字节串（body）+ 一个签名。区块 = 区块头（含两个根）+ 交易列表。
两个根分开是有原因的，这一章的分工在第 12 章：
    tx_root     这批交易是哪些（Merkle 树，含证明，能定位到第几条）
    state_root  执行完之后世界是什么样（状态 trie，键值可证）
把两者塞进同一个根，就再也说不出「交易没变、状态变了」还是「状态没变、交易被换了」。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from .deps import merkle

EMPTY_ROOT = hashlib.sha256(b"minichain/empty").hexdigest()


def canon(obj) -> bytes:
    """稳定的字节串：键排序、无空格、保留中文。签名与哈希都走它。"""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


@dataclass
class Tx:
    nonce: int
    sender: str
    to: int
    kind: str                 # "call" | "transfer" | "deploy"
    calldata: list = field(default_factory=list)
    amount: int = 0
    gas: int = 200_000
    source: str = ""          # 只有 deploy 用
    sig: str = ""

    # --- 签名与标识 -------------------------------------------------------
    def body(self) -> dict:
        """被签名的部分：除 sig 之外的全部字段。"""
        return {
            "nonce": self.nonce, "sender": self.sender, "to": self.to,
            "kind": self.kind, "calldata": list(self.calldata),
            "amount": self.amount, "gas": self.gas, "source": self.source,
        }

    def body_bytes(self) -> bytes:
        return canon(self.body())

    def txid(self) -> str:
        """交易标识覆盖签名：改一个签名字节，tx_root 也会变。"""
        d = self.body()
        d["sig"] = self.sig
        return sha(canon(d)).hex()

    def to_dict(self) -> dict:
        d = self.body()
        d["sig"] = self.sig
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Tx":
        return cls(
            nonce=int(d["nonce"]), sender=d["sender"], to=int(d["to"]),
            kind=d["kind"], calldata=[int(x) for x in d.get("calldata", [])],
            amount=int(d.get("amount", 0)), gas=int(d.get("gas", 200_000)),
            source=d.get("source", ""), sig=d.get("sig", ""),
        )


def intrinsic_gas(tx: Tx) -> int:
    """基础费 + 数据费。4 / 16 是 EIP-2028 的两个价（第 14 章要点 2 的同一套思路）。"""
    data = tx.body_bytes()
    zeros = sum(1 for b in data if b == 0)
    return 21_000 + 4 * zeros + 16 * (len(data) - zeros)


def tx_root(txs: list) -> tuple[str, "merkle.MerkleTree"]:
    tree = merkle.MerkleTree([bytes.fromhex(t.txid()) for t in txs])
    return tree.root.hex(), tree


@dataclass
class Block:
    height: int
    prev: str
    tx_root: str
    state_root: str
    gas_used: int
    ts: int
    txs: list
    receipts: list = field(default_factory=list)
    alloc: dict = field(default_factory=dict)   # 只有创世块用；进区块头，所以改它会改哈希

    def header(self) -> dict:
        return {
            "height": self.height, "prev": self.prev, "tx_root": self.tx_root,
            "state_root": self.state_root, "gas_used": self.gas_used, "ts": self.ts,
            "alloc": dict(sorted(self.alloc.items())),
        }

    @property
    def hash(self) -> str:
        return sha(canon(self.header())).hex()

    def to_dict(self) -> dict:
        d = self.header()
        d["hash"] = self.hash
        d["txs"] = [t.to_dict() for t in self.txs]
        d["receipts"] = self.receipts
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Block":
        return cls(
            height=int(d["height"]), prev=d["prev"], tx_root=d["tx_root"],
            state_root=d["state_root"], gas_used=int(d["gas_used"]), ts=int(d["ts"]),
            txs=[Tx.from_dict(t) for t in d["txs"]], receipts=d.get("receipts", []),
            alloc=dict(d.get("alloc", {})),
        )
