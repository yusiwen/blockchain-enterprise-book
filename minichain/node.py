"""命令行与端到端演示。

    python3 -m minichain.node --dir .chain init
    python3 -m minichain.node --dir .chain deploy --key alice --to 0x100 --source-file inc.asm
    python3 -m minichain.node --dir .chain submit --key alice --to 0x100 --kind call --arg 1
    python3 -m minichain.node --dir .chain transfer --key alice --to 0x200 --amount 10
    python3 -m minichain.node --dir .chain mine
    python3 -m minichain.node --dir .chain verify
    python3 -m minichain.node --dir .chain prove --height 2 --index 1
    python3 -m minichain.node --dir .chain status
    python3 -m minichain.node demo          # 五项端到端 + 三项故意破坏

`demo` 是给门禁跑的那条：它自己建链、自己毁链，退出码非零即失败。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from . import keys
from .block import Tx
from .chain import Chain, Rejected, proof_root
from .deps import merkle

try:  # 允许 `python3 minichain/node.py` 与 `-m` 两种跑法
    from . import chain as chain_mod
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from minichain import chain as chain_mod

COUNTER = """\
# 计数器：槽 0 自增 1
PUSH 0
SLOAD
PUSH 1
ADD
PUSH 0
SSTORE
STOP
"""

VAULT = """\
# 金库：把 calldata[0] 写进槽 0（写 0 就是清空）
CALLDATALOAD 0
PUSH 0
SSTORE
STOP
"""


# ------------------------------------------------------------------ 工具
def signed(key: str, to: int, kind: str, nonce: int, calldata=None,
           amount: int = 0, source: str = "", gas: int = 200_000) -> Tx:
    tx = Tx(nonce=nonce, sender=key, to=to, kind=kind,
            calldata=list(calldata or []), amount=amount, source=source, gas=gas)
    tx.sig = keys.sign(key, tx.body_bytes())
    return tx


def mine_and_save(chain: Chain, txs: list[Tx]) -> dict:
    blk = chain.mine(txs)
    chain.save_block(blk)
    return {"height": blk.height, "hash": blk.hash, "tx_root": blk.tx_root,
            "state_root": blk.state_root, "gas_used": blk.gas_used,
            "txs": len(blk.txs)}


def open_chain(d: Path) -> Chain:
    """从磁盘重建：重放所有块，回到最新状态。"""
    chain, _report = Chain.replay(d)
    return chain


# ------------------------------------------------------------------ demo
def demo(verbose: bool = True) -> dict:
    work = Path(tempfile.mkdtemp(prefix="minichain-"))
    d = work / "node-a"
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if verbose:
            print(f"[{'ok' if ok else 'FAIL'}] {name} — {detail}")

    # 1. 创世 + 部署 + 出块
    a = Chain(d)
    g = a.genesis({"alice": 1000, "bob": 1000}, ts=1_700_000_000)
    a.save_block(g)
    deploy = signed("alice", 0x100, "deploy", 0, source=COUNTER)
    b1 = mine_and_save(a, [deploy])
    check("部署写进世界、区块带两个根",
          b1["txs"] == 1 and len(b1["tx_root"]) == 64 and len(b1["state_root"]) == 64,
          f"块 {b1['height']}：tx_root {b1['tx_root'][:12]}… state_root {b1['state_root'][:12]}…")

    # 2. 四笔交易：三次自增、一次转账
    #    四笔（而不是三笔）是为了让交易树的叶子数是 2 的幂——Lab 10 的分歧定位
    #    按层索引下潜，末位提升会把它算错，所以那边明确要求 2 的幂。
    txs = [
        signed("alice", 0x100, "call", 1, [1]),
        signed("bob", 0x100, "call", 0, [1]),
        signed("alice", 0x100, "call", 2, [1]),
        signed("alice", keys.address("bob"), "transfer", 3, amount=10),
    ]
    b2 = mine_and_save(a, txs)
    counter = a.slot(0x100, 0)
    check("执行结果落在状态里",
          counter == 3 and a.balance("bob") == 1010 and a.balance("alice") == 990,
          f"槽 0x100[0]={counter}，alice={a.balance('alice')}，bob={a.balance('bob')}，"
          f"块燃料 {b2['gas_used']}")

    # 3. 另一台机器从磁盘重放，得到同一个状态根
    b_node = open_chain(d)
    check("重放得同一个 state_root",
          b_node.state_root == a.state_root,
          f"原 {a.state_root[:12]}… 重放 {b_node.state_root[:12]}…，块数 {len(b_node.blocks)}")

    # 4. 交易包含证明
    proof = b_node.prove_tx(b2["height"], 1)
    check("交易有包含证明（只给根与路径）", proof["verified"],
          f"第 {proof['index']}/{proof['n']} 笔，路径 {len(proof['path'])} 步")

    # 5. 状态证明
    key = f"slot:{0x100}:0"
    sp = b_node.prove_slot(0x100, 0)
    check("状态槽有证明（键、值、路径）", sp["verified"],
          f"{key} = {sp['expected_value']}，路径 {len(sp['steps'])} 层，"
          f"根 {b_node.state_root[:12]}…")

    # ---- 破坏 A：改一笔已入块的交易 -------------------------------------
    d_a = work / "tamper-tx"
    shutil.copytree(d, d_a)
    path = d_a / "blocks.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    obj = json.loads(lines[b2["height"]])
    obj["txs"][1]["calldata"] = [9]
    lines[b2["height"]] = json.dumps(obj, ensure_ascii=False)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _chain_a, rep_a = Chain.replay(d_a)
    bad = [r for r in rep_a if not r["ok"]]
    check("改一笔交易 -> 重放对不上根",
          bool(bad) and any("tx_root" in p for r in bad for p in r["problems"]),
          (bad[0]["problems"][0] if bad else "没报错"))

    # ---- 破坏 B：在交易树上定位到第几条 ---------------------------------
    real = merkle.MerkleTree([bytes.fromhex(t.txid()) for t in a.blocks[b2["height"]].txs])
    forged_txs = list(a.blocks[b2["height"]].txs)
    forged = Tx.from_dict({**forged_txs[1].to_dict(), "calldata": [9]})
    forged.sig = keys.sign("bob", forged.body_bytes())
    forged_txs[1] = forged
    fake = merkle.MerkleTree([bytes.fromhex(t.txid()) for t in forged_txs])
    div = merkle.find_divergence(real, fake)
    check("两份根不同 -> 定位到具体位置", div.get("index") == 1,
          f"定位 index={div.get('index')}，比较 {div.get('steps')} 次")

    # ---- 破坏 C：拿旧证明对新根 ----------------------------------------
    old = b_node.prove_slot(0x100, 0)
    b3 = mine_and_save(a, [signed("alice", 0x100, "call", 4, [1])])
    fresh = open_chain(d)
    stale_root = proof_root(old)
    ok_stale = merkle.verify_trie_proof(old, key, old["expected_value"])
    check("旧证明对新根不成立",
          ok_stale and stale_root != fresh.state_root and fresh.slot(0x100, 0) == 4,
          f"旧根 {stale_root[:12]}… 新根 {fresh.state_root[:12]}…，新值 {fresh.slot(0x100, 0)}")

    shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for c in checks if c["ok"])
    return {"checks": checks, "passed": passed, "total": len(checks)}


# ------------------------------------------------------------------ CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="minichain", description="一条能跑的玩具链")
    ap.add_argument("--dir", default=".chain", help="链目录（默认 .chain）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="建链并写创世块")
    p.add_argument("--alloc", action="append", default=None,
                   help="创世分配 name=amount，可重复")

    p = sub.add_parser("deploy", help="部署合约")
    p.add_argument("--key", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--source-file", default=None)

    p = sub.add_parser("submit", help="提交调用")
    p.add_argument("--key", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--arg", action="append", type=int, default=[])

    p = sub.add_parser("transfer", help="转账")
    p.add_argument("--key", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--amount", type=int, required=True)

    sub.add_parser("mine", help="把交易池里的交易打成块")
    sub.add_parser("verify", help="重放全部区块并核对两个根")
    sub.add_parser("status", help="打印高度、两个根、余额与槽")
    sub.add_parser("demo", help="端到端演示 + 三项故意破坏")

    p = sub.add_parser("prove", help="出证明")
    p.add_argument("--height", type=int, default=None)
    p.add_argument("--index", type=int, default=0)
    p.add_argument("--slot", default=None, help="状态槽 addr:slot")

    args = ap.parse_args(argv)

    if args.cmd == "demo":
        res = demo()
        print(f"\n{res['passed']}/{res['total']} 项通过")
        return 0 if res["passed"] == res["total"] else 1

    d = Path(args.dir)

    if args.cmd == "init":
        alloc = {"alice": 1000, "bob": 1000}
        if args.alloc:
            alloc = {}
            for item in args.alloc:
                name, amount = item.split("=", 1)
                alloc[name] = int(amount)
        if (d / "blocks.jsonl").exists():
            print(f"{d} 已经有链了；换 --dir 或先删掉", file=sys.stderr)
            return 2
        c = Chain(d)
        blk = c.genesis(alloc)
        c.save_block(blk)
        print(json.dumps({"height": blk.height, "state_root": blk.state_root,
                          "hash": blk.hash, "alloc": alloc}, ensure_ascii=False))
        return 0

    if not (d / "blocks.jsonl").exists():
        print(f"{d} 里没有链，先 init", file=sys.stderr)
        return 2

    chain = open_chain(d)

    if args.cmd in {"deploy", "submit", "transfer"}:
        # nonce 要算上交易池里同一发件人还没入块的：否则连发两笔都会拿到同一个号
        pending = chain.read_mempool()
        queued = sum(1 for t in pending if t.sender == args.key)
        nonce = chain.nonces.get(args.key, 0) + queued
        to = int(args.to, 0)
        if args.cmd == "deploy":
            src = (Path(args.source_file).read_text(encoding="utf-8")
                   if args.source_file else COUNTER)
            tx = signed(args.key, to, "deploy", nonce, source=src)
        elif args.cmd == "transfer":
            tx = signed(args.key, to, "transfer", nonce, amount=args.amount)
        else:
            tx = signed(args.key, to, "call", nonce, args.arg)
        chain.append_mempool(tx)
        print(json.dumps({"queued": tx.txid(), "nonce": nonce, "kind": tx.kind},
                         ensure_ascii=False))
        return 0

    if args.cmd == "mine":
        pending = chain.read_mempool()
        if not pending:
            print("交易池是空的", file=sys.stderr)
            return 1
        try:
            info = mine_and_save(chain, pending)
        except Rejected as exc:
            print(f"拒绝：{exc}", file=sys.stderr)
            return 1
        chain.clear_mempool()
        print(json.dumps(info, ensure_ascii=False))
        return 0

    if args.cmd == "verify":
        _c, report = Chain.replay(d)
        ok = all(r["ok"] for r in report)
        for r in report:
            print(f"块 {r['height']}: {'ok' if r['ok'] else 'FAIL'}"
                  + ("" if r["ok"] else "  " + "; ".join(r["problems"])))
        print(json.dumps({"ok": ok, "blocks": len(report),
                          "state_root": chain.state_root}, ensure_ascii=False))
        return 0 if ok else 1

    if args.cmd == "status":
        print(json.dumps({
            "height": len(chain.blocks) - 1,
            "head": chain.blocks[-1].hash,
            "state_root": chain.state_root,
            "balances": {n: chain.balance(n) for n in ("alice", "bob")},
            "nonces": chain.nonces,
            "slots": {f"0x100:{k}": chain.slot(0x100, k) for k in range(2)},
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "prove":
        if args.slot:
            addr, k = args.slot.split(":")
            pr = chain.prove_slot(int(addr, 0), int(k))
            pr.pop("steps", None)
        else:
            height = args.height if args.height is not None else len(chain.blocks) - 1
            pr = chain.prove_tx(height, args.index)
            pr["path"] = [{"side": s["side"], "hash": s["hash"][:16] + "…"} for s in pr["path"]]
        print(json.dumps(pr, ensure_ascii=False, indent=2))
        return 0 if pr.get("verified") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
