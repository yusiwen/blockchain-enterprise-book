"""链：状态 trie + 执行 + 出块 + 落盘 + 重放验证。

这一层就是第 8 章的事件溯源和第 12 章的状态根接上的地方：
    交易 -> 执行（第 14 章的燃料机） -> 状态变了 -> 写进状态 trie（第 12 章） -> 取根
重放验证用的也是同一条路径：**不信任何持久化的中间状态，只重放并比对根。**
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import keys
from .block import (EMPTY_ROOT, Block, Tx, canon, intrinsic_gas, sha,
                    tx_root as build_tx_root)
from .deps import merkle, vm

BLOCK_GAS_LIMIT = vm.BLOCK_GAS_LIMIT
DEPLOY_BASE = 50_000
DEPLOY_PER_OP = 200


class Rejected(Exception):
    """交易在入块前就被拒（签名、nonce、余额、燃料）。"""


class Chain:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else None
        self.trie = merkle.StateTrie()
        self.world = vm.World()
        self.nonces: dict[str, int] = {}
        self.blocks: list[Block] = []

    # ---------------------------------------------------------------- 状态
    @property
    def state_root(self) -> str:
        return self.trie.root or EMPTY_ROOT

    def _write_balance(self, addr: int) -> None:
        self.trie.put(f"bal:{addr}", str(self.world.cash.get(addr, 0)))

    def _write_slot(self, addr: int, key: int) -> None:
        self.trie.put(f"slot:{addr}:{key}", f"{self.world.slot(addr, key):064x}")

    def balance(self, name_or_addr) -> int:
        addr = name_or_addr if isinstance(name_or_addr, int) else keys.address(name_or_addr)
        return self.world.cash.get(addr, 0)

    def slot(self, addr: int, key: int) -> int:
        return self.world.slot(addr, key)

    # ---------------------------------------------------------------- 执行
    def apply(self, tx: Tx) -> dict:
        """执行一笔交易，返回回执。状态已提交；失败的状态回滚由 Machine 负责。"""
        base = intrinsic_gas(tx)
        if tx.gas < base:
            raise Rejected(f"燃料下限 {base} 大于给定 {tx.gas}")
        sender_addr = keys.address(tx.sender)
        if tx.kind == "transfer":
            if self.world.cash.get(sender_addr, 0) < tx.amount:
                raise Rejected("余额不足")
            self.world.cash[sender_addr] = self.world.cash.get(sender_addr, 0) - tx.amount
            self.world.cash[tx.to] = self.world.cash.get(tx.to, 0) + tx.amount
            self._write_balance(sender_addr)
            self._write_balance(tx.to)
            self.nonces[tx.sender] = tx.nonce + 1
            return {"tx": tx.txid(), "status": "STOP", "gas_used": base,
                    "writes": 2, "note": "transfer"}

        mark = len(self.world.journal)
        used = base
        if tx.kind == "deploy":
            prog = vm.assemble(tx.source, {})
            cost = DEPLOY_BASE + DEPLOY_PER_OP * len(prog.ops)
            if used + cost > tx.gas:
                raise Rejected("燃料不足（部署）")
            self.world.code[tx.to] = prog
            used += cost
            # 部署也必须改状态：代码哈希进 trie。真实链里账户的 codeHash 就是状态的一部分；
            # 少了这一笔，部署前后两个不同的世界会共用同一个 state_root——根漏报了状态，
            # 而「根能代表状态」是这本书第 12 章的全部前提。
            self.trie.put(f"code:{tx.to}", sha(tx.source.encode()).hex())
            status = "STOP"
        else:
            prog = self.world.code.get(tx.to)
            if prog is None:
                raise Rejected(f"地址 0x{tx.to:08x} 上没有代码")
            machine = vm.Machine(self.world, fuel=tx.gas - used)
            try:
                status, _ = machine.run(prog, list(tx.calldata), sender_addr, tx.to)
            except vm.OutOfFuel:
                status = "OUT_OF_GAS"
            used += machine.used
            if status != "STOP":
                # Machine 已经把状态回滚，但燃料不退：失败也付钱
                self._settle(tx, mark, used)
                return {"tx": tx.txid(), "status": status, "gas_used": used,
                        "writes": 0, "note": "reverted"}
        writes = self._settle(tx, mark, used)
        return {"tx": tx.txid(), "status": status, "gas_used": used,
                "writes": writes, "note": tx.kind}

    def _settle(self, tx: Tx, mark: int, used: int) -> int:
        """把这次交易碰过的槽与账户写进 trie，推进 nonce。返回写入的槽数。"""
        touched: set[tuple[int, int]] = set()
        for (addr, key), _old in self.world.journal[mark:]:
            touched.add((addr, key))
        for addr, key in touched:
            self._write_slot(addr, key)
        # 余额一律同步：真实实现只同步被触及的账户，这里账户数小于十，省掉记账
        for addr in list(self.world.cash):
            self._write_balance(addr)
        self.nonces[tx.sender] = tx.nonce + 1
        return len(touched)

    # ---------------------------------------------------------------- 出块
    def mine(self, txs: list[Tx], ts: int | None = None) -> Block:
        receipts, accepted = [], []
        gas_used = 0
        for tx in txs:
            expect = self.nonces.get(tx.sender, 0)
            if tx.nonce != expect:
                raise Rejected(f"nonce 应为 {expect}，收到 {tx.nonce}")
            if not keys.verify(tx.sender, tx.body_bytes(), tx.sig):
                raise Rejected("签名不成立")
            need = intrinsic_gas(tx)
            if gas_used + need > BLOCK_GAS_LIMIT:
                raise Rejected("区块燃料上限")
            receipt = self.apply(tx)
            gas_used += receipt["gas_used"]
            receipts.append(receipt)
            accepted.append(tx)
        root, _tree = build_tx_root(accepted)
        prev = self.blocks[-1].hash if self.blocks else "00" * 32
        height = len(self.blocks)
        blk = Block(height=height, prev=prev, tx_root=root, state_root=self.state_root,
                    gas_used=gas_used, ts=int(ts if ts is not None else time.time()),
                    txs=accepted, receipts=receipts)
        self.blocks.append(blk)
        return blk

    def genesis(self, alloc: dict[str, int], ts: int = 0) -> Block:
        """创世块：把初始分配写进状态，再取根。创世配置本身也是状态的一部分。"""
        for name, amount in alloc.items():
            self.world.cash[keys.address(name)] = amount
            self._write_balance(keys.address(name))
        blk = self.mine([], ts=ts)
        blk.alloc = dict(alloc)          # 进区块头：改一个分配额，创世哈希就变
        return blk

    # ---------------------------------------------------------------- 落盘
    def save_block(self, blk: Block) -> None:
        assert self.root is not None, "没有目录，无法落盘"
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / "blocks.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(blk.to_dict(), ensure_ascii=False) + "\n")

    @staticmethod
    def read_blocks(root: Path) -> list[Block]:
        path = Path(root) / "blocks.jsonl"
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(Block.from_dict(json.loads(line)))
        return out

    def append_mempool(self, tx: Tx) -> None:
        assert self.root is not None
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / "mempool.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(tx.to_dict(), ensure_ascii=False) + "\n")

    def read_mempool(self) -> list[Tx]:
        assert self.root is not None
        path = self.root / "mempool.jsonl"
        if not path.exists():
            return []
        return [Tx.from_dict(json.loads(l))
                for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def clear_mempool(self) -> None:
        assert self.root is not None
        (self.root / "mempool.jsonl").write_text("", encoding="utf-8")

    # ---------------------------------------------------------------- 重放
    @classmethod
    def replay(cls, root: Path) -> tuple["Chain", list[dict]]:
        """不信任持久化状态，从头重放每个块并比对两个根。返回 (链, 逐块报告)。"""
        chain = cls(root)
        report = []
        for blk in cls.read_blocks(root):
            problems = []
            want_prev = chain.blocks[-1].hash if chain.blocks else "00" * 32
            if blk.prev != want_prev:
                problems.append(f"prev 不接：期望 {want_prev[:12]}… 实际 {blk.prev[:12]}…")
            if blk.height != len(chain.blocks):
                problems.append(f"高度应为 {len(chain.blocks)}，实际 {blk.height}")
            want_root, _ = build_tx_root(blk.txs)
            if want_root != blk.tx_root:
                problems.append(f"tx_root 不符：重算 {want_root[:12]}… 记录 {blk.tx_root[:12]}…")
            for tx in blk.txs:
                if not keys.verify(tx.sender, tx.body_bytes(), tx.sig):
                    problems.append(f"签名不成立：{tx.sender} nonce={tx.nonce}")
                    break
            try:
                if blk.height == 0:
                    chain.genesis(blk.alloc, ts=blk.ts)
                else:
                    chain.mine(blk.txs, ts=blk.ts)
            except Rejected as exc:
                problems.append(f"重放被拒：{exc}")
                report.append({"height": blk.height, "ok": False, "problems": problems})
                break
            got = chain.blocks[-1]
            if got.state_root != blk.state_root:
                problems.append(
                    f"state_root 不符：重放 {got.state_root[:12]}… 记录 {blk.state_root[:12]}…")
            report.append({"height": blk.height, "ok": not problems, "problems": problems})
        return chain, report

    # ---------------------------------------------------------------- 证明
    def prove_tx(self, height: int, index: int) -> dict:
        blk = self.blocks[height]
        root, tree = build_tx_root(blk.txs)
        path = tree.prove(index)
        data = bytes.fromhex(blk.txs[index].txid())
        ok = merkle.verify_inclusion(bytes.fromhex(root), index, len(blk.txs), data, path)
        return {"height": height, "index": index, "n": len(blk.txs),
                "txid": data.hex(), "root": root, "path": path, "verified": ok}

    def prove_state(self, key: str) -> dict:
        proof = self.trie.prove(key)
        proof["expected_value"] = self.trie.get(key)
        proof["verified"] = merkle.verify_trie_proof(proof, key, proof["expected_value"])
        return proof

    def prove_slot(self, addr: int, slot: int) -> dict:
        return self.prove_state(f"slot:{addr}:{slot}")


def proof_root(proof: dict) -> str:
    """只从证明的节点重建根——不碰本地状态。用于「旧证明对新根」的判定。"""
    if not proof["steps"]:
        return ""
    h: str | None = None
    for step in reversed(proof["steps"]):
        n, followed = step["node"], step["followed"]
        if n["t"] == "leaf":
            h = merkle.trie_hash(merkle.trie_enc_leaf(n["path"], n["key"], n["value"]))
        elif n["t"] == "ext":
            child = h if followed else n["child"]
            h = merkle.trie_hash(merkle.trie_enc_ext(n["path"], child))
        else:
            kids = list(n["children"])
            if followed:
                kids[step["slot"]] = h
            h = merkle.trie_hash(merkle.trie_enc_branch(kids))
    return h or ""


def sha256_hex(b: bytes) -> str:
    return sha(b).hex()
