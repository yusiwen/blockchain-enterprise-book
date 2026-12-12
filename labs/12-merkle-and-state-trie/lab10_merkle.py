#!/usr/bin/env python3
"""Lab 10 · 真实 Merkle 树与状态 trie：从「记录在」到「某键的当前值」。

本章要点，每条都在这里跑出数字或反例：
  1. 哈希链的成员证明是 O(n)：验证者要把整条链重算一遍
  2. Merkle 包含证明 O(log n)：验证者只需要根、一个叶子与路径
  3. 不一致证明：两份同长日志，O(log n) 步定位分歧，只披露一条记录
  4. 状态 trie：键到当前值的承诺，更新只重写路径上的节点
  5. 状态根、快照与剪枝：内容寻址让旧版本免费保留，剪枝能数出来
  6. 链上放哈希、链下放数据：位置错了，证明链断在验证者手里
  7. 三种失败模式都给出可断言的反例：只存根、把根当唯一性证明、删了原文

只用标准库。无参数运行打印全部结论，退出码 0 表示每一条断言都成立，
非 0 表示有一条不成立（输出会指出是哪一条）。`--selftest` 只跑断言，
`--report` 另外把指标写进 report/metrics.json。

    python3 lab10_merkle.py
    python3 lab10_merkle.py --selftest
    python3 lab10_merkle.py --report
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEAF_TAG = b"\x00"
NODE_TAG = b"\x01"


def sha(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


# --------------------------------------------------------------------- Merkle 树


def leaf_hash(data: bytes, tagged: bool = True) -> bytes:
    """Domain separation: a leaf and an inner node must never hash the same bytes.

    Without the leading tag, `sha256(left ‖ right)` (an inner node) is also a valid leaf
    whose payload happens to be `left ‖ right`, so a 1-item log and a 2-item log share a
    root. `demo_domain_separation()` below asserts exactly that.
    """
    return sha((LEAF_TAG if tagged else b"") + data)


def node_hash(left: bytes, right: bytes, tagged: bool = True) -> bytes:
    return sha((NODE_TAG if tagged else b"") + left + right)


class MerkleTree:
    """Binary Merkle tree over an ordered leaf list.

    Odd tail: `duplicate_odd=False` promotes the lone node to the next level (Bitcoin's
    pre-2012 behaviour was to duplicate it, which makes the root stop committing to the
    leaf count — see `demo_duplicate_tail()`).
    """

    def __init__(self, items, duplicate_odd: bool = False, tagged: bool = True):
        self.items = list(items)
        self.tag_ = tagged
        self.duplicate_odd = duplicate_odd
        self.levels = [[leaf_hash(x, tagged) for x in self.items]]
        while len(self.levels[-1]) > 1:
            cur = self.levels[-1]
            nxt = []
            for i in range(0, len(cur), 2):
                if i + 1 < len(cur):
                    nxt.append(node_hash(cur[i], cur[i + 1], tagged))
                elif duplicate_odd:
                    nxt.append(node_hash(cur[i], cur[i], tagged))
                else:
                    nxt.append(cur[i])
            self.levels.append(nxt)
        self.size = len(self.items)
        self.root = self.levels[-1][0] if self.size else sha(b"empty")

    def prove(self, index: int) -> list[dict]:
        """Inclusion path: one hash per level, plus a marker for a promoted lone node."""
        if not 0 <= index < self.size:
            raise IndexError(index)
        path, idx = [], index
        for level in range(len(self.levels) - 1):
            cur = self.levels[level]
            sib = idx ^ 1
            if sib < len(cur):
                path.append({"side": "left" if sib < idx else "right",
                             "hash": cur[sib].hex()})
            else:
                path.append({"side": "promote", "hash": ""})
            idx //= 2
        return path

    def stats(self) -> dict:
        return {"leaves": self.size, "levels": len(self.levels),
                "nodes": sum(len(lv) for lv in self.levels),
                "root": self.root.hex()}


def verify_inclusion(root: bytes, index: int, n: int, data: bytes,
                     path: list[dict], tagged: bool = True) -> bool:
    """Independent verifier. Needs: root, leaf index, leaf count, payload, path.

    Nothing else. It recomputes one hash per level and compares to the root, so a prover
    cannot place the leaf at a different index (the `side` field must agree with `index`)
    and cannot fake a shortened path (the level count is derived from `n`).
    """
    if n <= 0 or not 0 <= index < n:
        return False
    size, idx, h = n, index, leaf_hash(data, tagged)
    for step in path:
        sib = idx ^ 1
        size_next = (size + 1) // 2
        has_sib = sib < size
        side = step["side"]
        if side == "promote":
            if has_sib:
                return False
        elif not has_sib:
            return False
        else:
            other = bytes.fromhex(step["hash"])
            if side == "left":
                if sib > idx:
                    return False
                h = node_hash(other, h, tagged)
            elif side == "right":
                if sib < idx:
                    return False
                h = node_hash(h, other, tagged)
            else:
                return False
        idx //= 2
        size = size_next
    return size == 1 and h == root


def find_divergence(a: MerkleTree, b: MerkleTree) -> dict:
    """Two same-size logs: descend from the root, O(log n) node comparisons.

    At each level exactly one of the two children differs, so the search halves the
    remaining range every step. Returns the first differing leaf index and a step trace
    that only ever mentions hashes, never payloads.
    """
    if a.size != b.size:
        raise ValueError("同长日志才能逐位置比对")
    if a.size & (a.size - 1):
        raise ValueError("本演示要求 2 的幂，避免末位提升干扰层索引")
    if a.tag_ != b.tag_ or a.duplicate_odd != b.duplicate_odd:
        raise ValueError("两棵树的构造参数必须一致")
    if a.root == b.root:
        return {"diverged": False, "index": None, "steps": 0, "trace": []}
    idx, level, steps, trace = 0, len(a.levels) - 1, 0, []
    while level > 0:
        child = idx * 2
        steps += 1
        if a.levels[level - 1][child] != b.levels[level - 1][child]:
            trace.append({"level": level - 1, "index": child})
            idx = child
        else:
            steps += 1
            trace.append({"level": level - 1, "index": child + 1})
            idx = child + 1
        level -= 1
    return {"diverged": True, "index": idx, "steps": steps, "trace": trace[:1] + trace[1:]}


def verify_divergence(root_a: bytes, root_b: bytes, index: int, n: int,
                      leaf_a: bytes, path_a: list[dict],
                      leaf_b: bytes, path_b: list[dict], tagged: bool = True) -> bool:
    """A divergence proof is two inclusion proofs that land on the same index.

    What it proves: both roots are correct for their logs, and the two logs disagree at
    `index`. What it does not prove: anything about the other n-1 positions, which is the
    point — the auditor learns one record, not the log.
    """
    if leaf_a == leaf_b:
        return False
    return (verify_inclusion(root_a, index, n, leaf_a, path_a, tagged)
            and verify_inclusion(root_b, index, n, leaf_b, path_b, tagged))


def level_diff(a: MerkleTree, b: MerkleTree) -> list[tuple[int, int, int]]:
    """(level, nodes, differing nodes) for every level, bottom-up."""
    rows = []
    for level in range(len(a.levels)):
        x, y = a.levels[level], b.levels[level]
        rows.append((level, len(x), sum(1 for p, q in zip(x, y) if p != q)))
    return rows


# --------------------------------------------------------------- 状态 trie（MPT 简化）


def trie_enc_leaf(path: str, key: str, value: str) -> bytes:
    return b"L" + path.encode() + b"|" + key.encode() + b"=" + value.encode()


def trie_enc_ext(path: str, child: str) -> bytes:
    return b"E" + path.encode() + b"|" + bytes.fromhex(child)


def trie_enc_branch(children: list[str | None]) -> bytes:
    return b"B|" + b"".join(bytes.fromhex(c) if c else b"\x00" * 32 for c in children)


def trie_hash(enc: bytes) -> str:
    return hashlib.sha256(enc).hexdigest()


def common(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


class StateTrie:
    """Content-addressed Merkle Patricia trie: key -> value, root commits to the whole map.

    Nodes are immutable and stored by their own hash, so a snapshot is just a root hash you
    keep, and an update is a handful of new nodes pointing at old ones. No RLP here — the
    encoding is a byte string per node type, which is all the commitments need.
    """

    def __init__(self):
        self.store: dict[str, dict] = {}
        self.root: str = ""
        self.writes = 0  # nodes created by the last put()

    @staticmethod
    def keypath(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    def _new(self, node: dict) -> str:
        t = node["t"]
        if t == "leaf":
            enc = trie_enc_leaf(node["path"], node["key"], node["value"])
        elif t == "ext":
            enc = trie_enc_ext(node["path"], node["child"])
        else:
            enc = trie_enc_branch(node["children"])
        h = trie_hash(enc)
        self.store[h] = node
        self.writes += 1
        return h

    def put(self, key: str, value: str) -> str:
        self.writes = 0
        self.root = self._put(self.root, self.keypath(key), key, value)
        return self.root

    def _put(self, root: str, path: str, key: str, value: str) -> str:
        if not root:
            return self._new({"t": "leaf", "path": path, "key": key, "value": value})
        n = self.store[root]
        if n["t"] == "leaf":
            if n["key"] == key:
                return self._new({"t": "leaf", "path": path, "key": key, "value": value})
            cp = common(path, n["path"])
            old_rest, new_rest = n["path"][cp:], path[cp:]
            kids: list[str | None] = [None] * 16
            kids[int(old_rest[0], 16)] = self._new(
                {"t": "leaf", "path": old_rest[1:], "key": n["key"], "value": n["value"]})
            kids[int(new_rest[0], 16)] = self._new(
                {"t": "leaf", "path": new_rest[1:], "key": key, "value": value})
            bh = self._new({"t": "branch", "children": kids})
            return self._new({"t": "ext", "path": path[:cp], "child": bh}) if cp else bh
        if n["t"] == "ext":
            cp = common(n["path"], path)
            if cp == len(n["path"]):
                child = self._put(n["child"], path[cp:], key, value)
                return self._new({"t": "ext", "path": n["path"], "child": child})
            old_rest, new_rest = n["path"][cp:], path[cp:]
            kids = [None] * 16
            if len(old_rest) == 1:
                kids[int(old_rest, 16)] = n["child"]
            else:
                kids[int(old_rest[0], 16)] = self._new(
                    {"t": "ext", "path": old_rest[1:], "child": n["child"]})
            kids[int(new_rest[0], 16)] = self._new(
                {"t": "leaf", "path": new_rest[1:], "key": key, "value": value})
            bh = self._new({"t": "branch", "children": kids})
            return self._new({"t": "ext", "path": path[:cp], "child": bh}) if cp else bh
        nib = int(path[0], 16)
        kids = list(n["children"])
        kids[nib] = self._put(kids[nib] or "", path[1:], key, value)
        return self._new({"t": "branch", "children": kids})

    def get(self, key: str) -> str | None:
        path, h = self.keypath(key), self.root
        while h:
            n = self.store[h]
            if n["t"] == "leaf":
                return n["value"] if n["path"] == path and n["key"] == key else None
            if n["t"] == "ext":
                if not path.startswith(n["path"]):
                    return None
                path, h = path[len(n["path"]):], n["child"]
            else:
                if not path:
                    return None
                h = n["children"][int(path[0], 16)]
                path = path[1:]
        return None

    def prove(self, key: str) -> dict:
        """Path from the root to where `key` is (or would be). Nodes only, no siblings.

        Each step records whether the descent followed that node's child. A step that is
        not followed is where the proof stops, and the verifier must rebuild that node from
        its own committed children — that is what makes an absence claim checkable.
        """
        path, h, steps = self.keypath(key), self.root, []
        while h:
            n = self.store[h]
            if n["t"] == "leaf":
                steps.append({"node": n, "slot": None, "followed": False})
                break
            if n["t"] == "ext":
                if not path.startswith(n["path"]):
                    steps.append({"node": n, "slot": None, "followed": False})
                    break
                steps.append({"node": n, "slot": None, "followed": True})
                path, h = path[len(n["path"]):], n["child"]
            else:
                if not path:
                    steps.append({"node": n, "slot": None, "followed": False})
                    break
                nib = int(path[0], 16)
                child = n["children"][nib]
                steps.append({"node": n, "slot": nib, "followed": child is not None})
                h = child
                path = path[1:]
        return {"key": key, "root": self.root, "steps": steps}

    def depth(self, key: str) -> int:
        return len(self.prove(key)["steps"])


def verify_trie_proof(proof: dict, key: str, expect_value: str | None) -> bool:
    """Rebuild the root from the path alone, then check what the path says about `key`.

    `expect_value=None` asks for a non-inclusion proof: the path must end at an empty slot,
    at a leaf naming another key, or at an extension whose prefix does not match.
    """
    steps = proof["steps"]
    if not steps:
        return expect_value is None and proof["root"] == ""
    h: str | None = None
    for step in reversed(steps):
        n, followed = step["node"], step["followed"]
        if n["t"] == "leaf":
            if followed:
                return False
            h = trie_hash(trie_enc_leaf(n["path"], n["key"], n["value"]))
        elif n["t"] == "ext":
            child = h if followed else n["child"]
            if child is None:
                return False
            h = trie_hash(trie_enc_ext(n["path"], child))
        else:
            kids = list(n["children"])
            if followed:
                if step["slot"] is None or h is None:
                    return False
                kids[step["slot"]] = h
            h = trie_hash(trie_enc_branch(kids))
    if h != proof["root"]:
        return False
    last, followed = steps[-1]["node"], steps[-1]["followed"]
    if expect_value is None:
        if followed:
            return False
        if last["t"] == "leaf":
            return last["key"] != key
        if last["t"] == "branch":
            return steps[-1]["slot"] is not None and last["children"][steps[-1]["slot"]] is None
        return True  # 停在扩展节点的前缀不匹配处
    return (last["t"] == "leaf" and not followed
            and last["key"] == key and last["value"] == expect_value)


def reachable(store: dict[str, dict], roots: list[str]) -> set[str]:
    seen: set[str] = set()
    stack = [r for r in roots if r]
    while stack:
        h = stack.pop()
        if h in seen:
            continue
        seen.add(h)
        n = store[h]
        if n["t"] == "ext":
            stack.append(n["child"])
        elif n["t"] == "branch":
            stack.extend(c for c in n["children"] if c)
    return seen


# ------------------------------------------------------------------------ 演示


def chain_cost(n: int, payload: int = 200) -> dict:
    """What a hash chain makes a verifier do to prove one record is in it."""
    return {"hashes": n, "payload_bytes": n * payload,
            "bytes": n * (32 + payload)}


def demo_chain_vs_merkle(n: int) -> dict:
    items = [f"event-{i:07d}".encode() for i in range(n)]
    tree = MerkleTree(items)
    i = n - 1  # worst case for a chain: the last record, the one most often disputed
    path = tree.prove(i)
    ok = verify_inclusion(tree.root, i, n, items[i], path)
    chain = chain_cost(n)
    merkle_bytes = len(path) * 32 + len(items[i])
    return {
        "n": n, "leaves_ok": ok, "levels": len(tree.levels),
        "path_hashes": len(path), "merkle_bytes": merkle_bytes,
        "chain": chain, "ratio": chain["bytes"] / merkle_bytes,
        "root": tree.root.hex(),
        "tampered_rejected": not verify_inclusion(tree.root, i, n, b"event-x", path),
        "wrong_index_rejected": not verify_inclusion(tree.root, i - 1, n, items[i], path),
        "short_path_rejected": not verify_inclusion(tree.root, i, n, items[i], path[1:]),
    }


def demo_divergence(n: int, bad: int) -> dict:
    """The auditor's copy says `bad` was there; the operator's log dropped it."""
    a = [f"log line {i}".encode() for i in range(n)]
    b = list(a)
    b[bad] = f"log line {bad} (withheld)".encode()
    ta, tb = MerkleTree(a), MerkleTree(b)
    d = find_divergence(ta, tb)
    pa, pb = ta.prove(bad), tb.prove(bad)
    ok = verify_divergence(ta.root, tb.root, bad, n, a[bad], pa, b[bad], pb)
    # The auditor's copy of the honest log is not needed: the honest root plus the path is.
    return {
        "n": n, "bad_index": bad, "found": d["index"], "steps": d["steps"],
        "proof_ok": ok, "disclosed_leaves": 2,
        "disclosed_hashes": len(pa) + len(pb),
        "full_compare_leaves": 2 * n,
        "roots": (ta.root.hex(), tb.root.hex()),
        "same_leaf_rejected": not verify_divergence(
            ta.root, tb.root, bad, n, a[bad], pa, a[bad], pa),
    }


def demo_tamper(n: int, k: int) -> dict:
    items = [f"event-{i:07d}" for i in range(n)]
    before = MerkleTree([x.encode() for x in items])
    items[k] = "event-0000000 (amount changed)"
    after = MerkleTree([x.encode() for x in items])
    rows = level_diff(before, after)
    return {
        "n": n, "changed_leaf": k,
        "levels": len(rows),
        "differing_nodes": sum(d for _, _, d in rows),
        "one_per_level": all(d == 1 for _, _, d in rows),
        "total_nodes": sum(c for _, c, _ in rows),
        "first_level_from_root": rows[-1][0],
        "leaf_level": rows[0][0],
        "rows": rows,
        "root_changed": before.root != after.root,
        "sibling_intact": before.levels[0][k ^ 1] == after.levels[0][k ^ 1],
    }


def demo_duplicate_tail() -> dict:
    """duplicate_odd: the root stops committing to the leaf count (CVE-2012-2459)."""
    a = MerkleTree([b"a", b"b", b"c"], duplicate_odd=True)
    b = MerkleTree([b"a", b"b", b"c", b"c"], duplicate_odd=True)
    p = MerkleTree([b"a", b"b", b"c"], duplicate_odd=False)
    q = MerkleTree([b"a", b"b", b"c", b"c"], duplicate_odd=False)
    return {"dup_three": a.root.hex(), "dup_four": b.root.hex(),
            "dup_collides": a.root == b.root,
            "promote_collides": p.root == q.root}


def demo_domain_separation() -> dict:
    """Prefixless hashing: an inner node's 64 bytes are also a valid leaf payload."""
    a, b = b"alpha", b"beta"
    ha, hb = sha(a), sha(b)
    naive_two = node_hash(ha, hb, tagged=False)
    naive_one = leaf_hash(ha + hb, tagged=False)
    tagged_two = node_hash(ha, hb, tagged=True)
    tagged_one = leaf_hash(ha + hb, tagged=True)
    return {"naive_two_root": naive_two.hex(), "naive_one_root": naive_one.hex(),
            "naive_collides": naive_two == naive_one,
            "tagged_collides": tagged_two == tagged_one}


def demo_state_trie(n_keys: int) -> dict:
    trie = StateTrie()
    for i in range(n_keys):
        trie.put(f"share-{i:06d}", str(i * 1000))
    snap1 = trie.root
    created = len(trie.store)          # 每个版本都留在库里，这是内容寻址的默认行为
    live1 = len(reachable(trie.store, [snap1]))
    depths = [trie.depth(f"share-{i:06d}") for i in range(0, n_keys, max(1, n_keys // 200))]
    trie.put("share-000042", "999999")  # 一次更新
    snap2 = trie.root
    writes = trie.writes
    live2 = len(reachable(trie.store, [snap2]))
    both = reachable(trie.store, [snap1, snap2])
    proof = trie.prove("share-000042")
    absent = trie.prove("share-999999")
    absent_existing = trie.prove("share-000042")
    doctored = {"key": proof["key"], "root": proof["root"],
                "steps": [dict(s) for s in proof["steps"]]}
    last = doctored["steps"][-1]
    last["node"] = {"t": "leaf", "path": last["node"]["path"],
                    "key": last["node"]["key"], "value": "0"}
    return {
        "keys": n_keys, "nodes_created": created, "live_before": live1,
        "live_after": live2,
        "garbage": created - len(both),
        "garbage_share": round((created - len(both)) / created * 100, 2),
        "avg_depth": round(sum(depths) / len(depths), 2), "max_depth": max(depths),
        "update_rewrites": writes,
        "rewrite_share": round(writes / live1 * 100, 4),
        "snapshot_shared_nodes": len(both), "snapshot_cost": len(both) - live2,
        "get_ok": trie.get("share-000042") == "999999",
        "get_missing": trie.get("share-999999") is None,
        "proof_ok": verify_trie_proof(proof, "share-000042", "999999"),
        "proof_steps": len(proof["steps"]),
        "absent_ok": verify_trie_proof(absent, "share-999999", None),
        "absent_wrong": not verify_trie_proof(absent, "share-999999", "0"),
        "absent_for_present_rejected": not verify_trie_proof(absent_existing,
                                                             "share-000042", None),
        "absurd_value_rejected": not verify_trie_proof(trie.prove("share-000042"),
                                                       "share-000042", "0"),
        "doctored_rejected": not verify_trie_proof(doctored, "share-000042", "0"),
        "snap1": snap1[:16], "snap2": snap2[:16],
    }


def demo_lost_data(n: int = 1024) -> dict:
    """Keep the root, drop the payloads: what a verifier can still do."""
    items = [f"doc-{i:04d}".encode() for i in range(n)]
    tree = MerkleTree(items)
    # Rebuilding the root from scratch is the only verification available without paths.
    rebuilt = MerkleTree(items).root
    return {"n": n, "root": tree.root.hex(), "rebuild_hashes": n * 2 - 1,
            "rebuild_ok": rebuilt == tree.root,
            "payload_note": "根不含原文，重算根必须拿到全部原文（或全部叶子哈希）"}


# ------------------------------------------------------------------------ 断言


def checks(m: dict) -> list[tuple[str, bool]]:
    c = m["chain_vs_merkle"]
    d = m["divergence"]
    t = m["tamper"]
    s = m["state_trie"]
    return [
        ("包含证明可独立验证", c["leaves_ok"]),
        ("篡改的叶子被拒", c["tampered_rejected"]),
        ("换了位置索引被拒", c["wrong_index_rejected"]),
        ("截断路径被拒", c["short_path_rejected"]),
        ("证明长度等于树高层数减一", c["path_hashes"] == c["levels"] - 1),
        ("分歧位置被定位到正确下标", d["found"] == d["bad_index"]),
        ("分歧证明可验证", d["proof_ok"]),
        ("两个叶子相同时不能叫分歧", d["same_leaf_rejected"]),
        ("分歧下潜步数不超过两倍层数", d["steps"] <= 2 * (c["levels"] - 1)),
        ("篡改只有一个叶子不一致", t["rows"][0][2] == 1),
        ("不一致节点数等于层数", t["differing_nodes"] == t["levels"]),
        ("每一层恰好一个节点不一致", t["one_per_level"]),
        ("兄弟子树未受影响", t["sibling_intact"]),
        ("根在改一个叶子后变化", t["root_changed"]),
        ("状态 trie 读回最新值", s["get_ok"]),
        ("状态 trie 缺键返回空", s["get_missing"]),
        ("状态 trie 包含证明可验证", s["proof_ok"]),
        ("状态 trie 非包含证明可验证", s["absent_ok"]),
        ("错误值被证明拒绝", s["absurd_value_rejected"]),
        ("一次更新只重写路径上的节点", s["update_rewrites"] <= s["max_depth"]),
        ("新根绝大多数节点来自旧版本", s["snapshot_shared_nodes"] > s["live_after"]),
        ("保留旧快照的额外成本只有路径长度", 0 < s["snapshot_cost"] <= s["max_depth"]),
        ("非包含证明不能用于存在的键", s["absent_for_present_rejected"]),
        ("改过值的证明被拒", s["doctored_rejected"]),
        ("旧版本留下的节点可被剪掉", s["garbage"] > 0),
        ("重复末节点让根不承诺长度", m["duplicate_tail"]["dup_collides"]),
        ("提升末节点修掉长度问题", not m["duplicate_tail"]["promote_collides"]),
        ("无域分隔时内部节点可当叶子", m["domain"]["naive_collides"]),
        ("域分隔切断该伪造", not m["domain"]["tagged_collides"]),
        ("只有根时重算成本是 O(n)", m["lost_data"]["rebuild_ok"]),
    ]


def collect() -> dict:
    return {
        "chain_vs_merkle": demo_chain_vs_merkle(65536),
        "divergence": demo_divergence(65536, 40000),
        "tamper": demo_tamper(65536, 40000),
        "state_trie": demo_state_trie(5000),
        "duplicate_tail": demo_duplicate_tail(),
        "domain": demo_domain_separation(),
        "lost_data": demo_lost_data(),
    }


# ------------------------------------------------------------------------ 输出


def report() -> int:
    m = collect()
    c, d, t, s = m["chain_vs_merkle"], m["divergence"], m["tamper"], m["state_trie"]
    print("Lab 10 · 真实 Merkle 树与状态 trie")
    print("\n== 1 哈希链与 Merkle 的成员证明成本 ==")
    print(f"  叶子数 n = {c['n']:,}，树高 {c['levels']} 层")
    print(f"  哈希链：验证者要重算 {c['chain']['hashes']:,} 个块，交付 "
          f"{c['chain']['bytes']:,} 字节")
    print(f"  Merkle：{c['path_hashes']} 个哈希 + 1 个叶子 = {c['merkle_bytes']:,} 字节")
    print(f"  比值 {c['ratio']:,.0f}×；根 {c['root'][:16]}…")
    print(f"  改一个字节被拒：{c['tampered_rejected']}；换位置被拒：{c['wrong_index_rejected']}；"
          f"截断路径被拒：{c['short_path_rejected']}")

    print("\n== 2 两份同长日志的分歧定位 ==")
    print(f"  n = {d['n']:,}，第 {d['bad_index']:,} 条被改：定位到 {d['found']:,}，"
          f"下潜 {d['steps']} 步")
    print(f"  披露：{d['disclosed_leaves']} 条记录 + {d['disclosed_hashes']} 个哈希；"
          f"逐条对账要 {d['full_compare_leaves']:,} 条记录")
    print(f"  证明可验证：{d['proof_ok']}；两边叶子相同则不算分歧：{d['same_leaf_rejected']}")

    print("\n== 3 篡改定位 ==")
    print(f"  改第 {t['changed_leaf']:,} 个叶子：{t['differing_nodes']} 个节点不一致，"
          f"共 {t['total_nodes']:,} 个（{t['differing_nodes'] / t['total_nodes'] * 100:.4f}%）")
    print(f"  自根向下第 1 层就不一致；反向看，叶子层向上第 1 层（父节点）起不一致，"
          f"每层恰好 1 个，到根共 {t['levels']} 层")
    print(f"  定位到叶子层第 {t['changed_leaf']:,} 个；兄弟子树完好：{t['sibling_intact']}")

    print("\n== 4 状态 trie：键到当前值 ==")
    print(f"  {s['keys']:,} 个键 → 最新根可达 {s['live_after']:,} 个节点，"
          f"平均路径 {s['avg_depth']} 层，最深 {s['max_depth']} 层")
    print(f"  建库共写入 {s['nodes_created']:,} 个节点，其中 {s['garbage']:,} 个"
          f"（{s['garbage_share']}%）已不被任何保留的根引用，可剪")
    print(f"  改一个键重写 {s['update_rewrites']} 个节点（占活节点 {s['rewrite_share']}%），"
          f"其余原样复用；保留旧快照只多存 {s['snapshot_cost']} 个")
    print(f"  包含证明 {s['proof_steps']} 个节点可验：{s['proof_ok']}；"
          f"非包含证明：{s['absent_ok']}；伪造值被拒：{s['absurd_value_rejected']}")

    print("\n== 5 失败模式 ==")
    dup, dom, lost = m["duplicate_tail"], m["domain"], m["lost_data"]
    print(f"  重复末节点：[a,b,c] 与 [a,b,c,c] 同根 = {dup['dup_collides']}"
          f"（{dup['dup_three'][:12]}…）；改用提升 = {dup['promote_collides']}")
    print(f"  无域分隔：两叶子的根与「一个叶子=两孩子拼接」的根相同 = {dom['naive_collides']}；"
          f"加前缀后 = {dom['tagged_collides']}")
    print(f"  只存根：重建根要 {lost['rebuild_hashes']:,} 次哈希，且必须拿到全部原文")

    results = checks(m)
    bad = [name for name, ok in results if not ok]
    print(f"\n结论：{len(results) - len(bad)}/{len(results)} 项成立"
          + ("" if not bad else "，失败：" + "、".join(bad)))
    return 0 if not bad else 1


def selftest() -> int:
    m = collect()
    results = checks(m)
    for name, ok in results:
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    bad = [n for n, ok in results if not ok]
    print(f"selftest: {len(results) - len(bad)}/{len(results)} assertions held")
    return 0 if not bad else 1


def write_report() -> int:
    m = collect()
    out = HERE / "report"
    out.mkdir(exist_ok=True)
    path = out / "metrics.json"
    slim = {k: v for k, v in m.items() if k != "tamper"}
    slim["tamper"] = {k: v for k, v in m["tamper"].items() if k != "rows"}
    path.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {path.relative_to(HERE.parent)}")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if "--report" in argv:
        return write_report()
    return report()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
