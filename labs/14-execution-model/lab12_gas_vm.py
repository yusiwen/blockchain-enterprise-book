#!/usr/bin/env python3
"""Lab 12 · gas 计量小栈机：一台只有二十几条指令的机器，和一张燃料表。

四件事一次演示：

    ① 一条 SSTORE 的燃料账 —— 20,000 gas 与它旁边的 PUSH 3 gas 差六千倍；
    ② 三种存储（storage / memory / calldata）的单价，同一个 32 字节值三种写法；
    ③ 循环的燃料爆炸 —— 迭代次数不变，燃料随持有人数线性涨，涨到区块装不下为止；
    ④ 一次重入 —— 先交互后生效，攻击者用 3 换到 6，缺口落在别的存款人头上。

机器是真的在跑：字节码由 `assemble()` 解析成指令序列，每条指令扣燃料，写状态走
日志（journal），所以 revert 能真的把状态退回去，而燃料不退。

    python3 lab12_gas_vm.py
    python3 lab12_gas_vm.py --selftest
    python3 lab12_gas_vm.py --report

燃料数值取自以太坊主网 2021 年柏林（EIP-2929）与伦敦（EIP-3529）两次硬分叉之后的
定价，属行业惯例；本书没有逐条核对黄皮书，只把它们当成一张「价格表」来用。真实字节
码是字节流，这里的指令用「操作码 + 参数」的元组表示，差别在编码，不在机器。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

UINT256 = 1 << 256

# ---------------------------------------------------------------- 燃料表（gas）
# 行业惯例：以太坊主网 2021 年柏林/伦敦之后的价格。整张表就是本章说的「计量即定价」：
# 每个数字都是治理投票改出来的参数，不是测出来的物理量。
FUEL: dict[str, int] = {
    "STOP": 0,
    "REVERT": 0,          # 失败不额外收费，但已经烧掉的燃料不退
    "PUSH": 3,
    "POP": 2,
    "DUP1": 3,
    "DUP2": 3,
    "DUP3": 3,
    "SWAP1": 3,
    "ADD": 3,
    "SUB": 3,
    "MUL": 5,
    "LT": 3,
    "GT": 3,
    "EQ": 3,
    "ISZERO": 3,
    "JUMP": 8,
    "JUMPI": 10,
    "CALLER": 2,
    "CALLDATALOAD": 3,
    "RETURN": 0,
    "MLOAD": 3,           # 另加内存扩容的二次项
    "MSTORE": 3,
    "LOG": 375,           # 另加 375/字节
}
FUEL_LOG_BYTE = 375
FUEL_CALL = 700           # 另加 9,000（转币）与 25,000（新建账户）
FUEL_CALL_VALUE = 9_000
FUEL_CALL_NEW_ACCOUNT = 25_000
FUEL_MEMORY = 3           # 每个 32 字节字的基础价，另加二次项
FUEL_SLOAD_COLD = 2_100   # EIP-2929：同一交易里第一次碰这个槽
FUEL_SLOAD_WARM = 100     # 之后每次
FUEL_SSTORE_SET = 20_000  # 0 -> 非 0：新建一个槽
FUEL_SSTORE_RESET = 2_900 # 非 0 -> 非 0：改写
FUEL_SSTORE_CLEAR_REFUND = 4_800  # EIP-3529：清空一个槽退回这么多（原为 15,000）
FUEL_CALLDATA_ZERO = 4
FUEL_CALLDATA_NONZERO = 16
BLOCK_GAS_LIMIT = 30_000_000


class OutOfFuel(Exception):
    """燃料烧完。真实链上这是「交易失败但手续费照付」。"""


class Halt(Exception):
    def __init__(self, status: str) -> None:
        self.status = status  # "STOP" / "REVERT" / "RETURN"


# ---------------------------------------------------------------- 世界与机器
class World:
    """一条链的全部状态：账户余额、合约存储、账户到代码的映射。"""

    def __init__(self) -> None:
        self.storage: dict[tuple[int, int], int] = {}
        self.cash: dict[int, int] = {}
        self.code: dict[int, "Program"] = {}
        self.warm: set[tuple[int, int]] = set()
        self.journal: list[tuple[tuple[int, int], int | None]] = []
        self.events: list[str] = []
        self.receipts: list[str] = []

    def slot(self, addr: int, key: int) -> int:
        return self.storage.get((addr, key), 0)

    def write(self, addr: int, key: int, value: int) -> None:
        k = (addr, key)
        self.journal.append((k, self.storage.get(k)))
        self.storage[k] = value & (UINT256 - 1)

    def snapshot(self) -> int:
        return len(self.journal)

    def rollback(self, mark: int) -> None:
        while len(self.journal) > mark:
            k, old = self.journal.pop()
            if old is None:
                self.storage.pop(k, None)
            else:
                self.storage[k] = old


class Machine:
    """一台燃料计量的栈机。调用深度上限与 63/64 转发规则都不模拟，只记录深度与「谁付燃料」。"""

    def __init__(self, world: World, fuel: int = BLOCK_GAS_LIMIT) -> None:
        self.world = world
        self.fuel = fuel
        self.used = 0
        self.max_depth = 0

    def charge(self, n: int) -> None:
        if self.fuel - n < 0:
            raise OutOfFuel(f"燃料不足：还需 {n}，剩 {self.fuel}")
        self.fuel -= n
        self.used += n

    def run(self, prog: "Program", calldata: list[int], sender: int, addr: int,
            depth: int = 1) -> tuple[str, list[int]]:
        self.max_depth = max(self.max_depth, depth)
        stack: list[int] = []
        mem_words = 0
        pc = 0
        mark = self.world.snapshot()
        try:
            while pc < len(prog.ops):
                op, arg = prog.ops[pc]
                pc += 1
                if op == "PUSH":
                    self.charge(FUEL["PUSH"])
                    stack.append(arg & (UINT256 - 1))
                elif op == "POP":
                    self.charge(FUEL["POP"])
                    stack.pop()
                elif op.startswith("DUP"):
                    self.charge(FUEL[op])
                    stack.append(stack[-int(op[3])])
                elif op == "SWAP1":
                    self.charge(FUEL["SWAP1"])
                    stack[-1], stack[-2] = stack[-2], stack[-1]
                elif op in {"ADD", "SUB", "MUL"}:
                    self.charge(FUEL[op])
                    a, b = stack.pop(), stack.pop()
                    v = a + b if op == "ADD" else (b - a if op == "SUB" else a * b)
                    stack.append(v & (UINT256 - 1))
                elif op in {"LT", "GT", "EQ"}:
                    self.charge(FUEL[op])
                    a, b = stack.pop(), stack.pop()
                    v = {"LT": a < b, "GT": a > b, "EQ": a == b}[op]
                    stack.append(1 if v else 0)
                elif op == "ISZERO":
                    self.charge(FUEL["ISZERO"])
                    stack.append(1 if stack.pop() == 0 else 0)
                elif op == "JUMP":
                    self.charge(FUEL["JUMP"])
                    pc = stack.pop()
                elif op == "JUMPI":
                    self.charge(FUEL["JUMPI"])
                    dest, cond = stack.pop(), stack.pop()
                    if cond:
                        pc = dest
                elif op == "CALLER":
                    self.charge(FUEL["CALLER"])
                    stack.append(sender)
                elif op == "CALLDATALOAD":
                    # 立即数当偏移：只认第 0 个字，够这套演示用
                    self.charge(FUEL["CALLDATALOAD"])
                    i = arg or 0
                    stack.append(calldata[i] if i < len(calldata) else 0)
                elif op == "MLOAD":
                    self.charge(FUEL["MLOAD"] + FUEL_MEMORY)
                    stack.pop()
                    stack.append(0)
                elif op == "MSTORE":
                    self.charge(FUEL["MSTORE"])
                    mem_words = max(mem_words, 1)
                    # 内存是按字线性加二次：3w + w²/512
                    self.charge(3 * mem_words + mem_words * mem_words // 512)
                    stack.pop()
                    stack.pop()
                elif op == "SLOAD":
                    key = stack.pop()
                    cold = (addr, key) not in self.world.warm
                    self.charge(FUEL_SLOAD_COLD if cold else FUEL_SLOAD_WARM)
                    self.world.warm.add((addr, key))
                    stack.append(self.world.slot(addr, key))
                elif op == "SSTORE":
                    key, value = stack.pop(), stack.pop()
                    cold = (addr, key) not in self.world.warm
                    old = self.world.slot(addr, key)
                    if cold:
                        self.charge(FUEL_SLOAD_COLD)
                        self.world.warm.add((addr, key))
                    if old == 0 and value != 0:
                        self.charge(FUEL_SSTORE_SET)
                    elif old != 0 and value == 0:
                        # 清空一个槽有退款（EIP-3529 从 15,000 降到 4,800）。真实规则把退款
                        # 上限压到本次用量的五分之一，并在交易结束时结算，这里都不模拟。
                        self.charge(FUEL_SSTORE_RESET)
                        self.fuel += FUEL_SSTORE_CLEAR_REFUND
                        self.used -= FUEL_SSTORE_CLEAR_REFUND
                    elif old != value:
                        self.charge(FUEL_SSTORE_RESET)
                    else:
                        # 写回同一个值：不改变状态，按暖读价收 100（EIP-2200 净值计量）
                        self.charge(FUEL_SLOAD_WARM)
                    self.world.write(addr, key, value)
                elif op == "LOG":
                    nbytes = stack.pop() if stack else 0
                    self.charge(FUEL["LOG"] + FUEL_LOG_BYTE * nbytes)
                    self.world.events.append(f"{addr}:{arg or ''}:{nbytes}B")
                elif op in {"CALL", "SEND"}:
                    # 真实 EVM 的 CALL 同时带 value 与 calldata；这里拆成两条，因为演示里
                    # 「带钱调用」和「只带参数的调用」正好是攻击的两端：金库用 SEND 付钱，
                    # 攻击者用 CALL 再进来。两条都会真的去跑对方的代码——这就是回调。
                    self.charge(FUEL_CALL)
                    word = stack.pop()
                    target = stack.pop()
                    if op == "SEND":
                        self.charge(FUEL_CALL_VALUE)
                        self.world.cash[addr] = self.world.cash.get(addr, 0) - word
                        self.world.cash[target] = self.world.cash.get(target, 0) + word
                    callee = self.world.code.get(target)
                    if callee is None:
                        stack.append(1)
                    else:
                        # 低层调用不抛异常：内层失败只回 0，外层继续跑
                        sub_mark = self.world.snapshot()
                        try:
                            status, _ = self.run(callee, [word], addr, target, depth + 1)
                        except (OutOfFuel, Halt) as exc:
                            status = getattr(exc, "status", "REVERT")
                        if status != "STOP":
                            # 内层的状态写回滚，但已经烧掉的燃料不退
                            self.world.rollback(sub_mark)
                        stack.append(1 if status == "STOP" else 0)
                elif op == "STOP":
                    raise Halt("STOP")
                elif op == "RETURN":
                    raise Halt("STOP")
                elif op == "REVERT":
                    raise Halt("REVERT")
                else:
                    raise Halt(f"未知指令 {op}")
            status = "STOP"
        except Halt as h:
            status = h.status
        except OutOfFuel:
            self.world.rollback(mark)
            raise
        if status != "STOP":
            self.world.rollback(mark)
        return status, stack


# ---------------------------------------------------------------- 汇编
class Program:
    def __init__(self, ops: list[tuple[str, int | None]], labels: dict[str, int]) -> None:
        self.ops = ops
        self.labels = labels


def assemble(src: str, symbols: dict[str, int] | None = None) -> Program:
    """极小的汇编器：标签、符号账户名、注释；只认识 FUEL 表里的指令。"""
    symbols = symbols or {}
    raw: list[tuple[str, str | None]] = []
    labels: dict[str, int] = {}
    for line in src.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        if line.endswith(":"):
            labels[line[:-1]] = len(raw)
            continue
        parts = line.split()
        raw.append((parts[0], parts[1] if len(parts) > 1 else None))
    ops: list[tuple[str, int | None]] = []
    for op, arg in raw:
        if arg is None:
            ops.append((op, None))
        elif arg in labels:
            ops.append((op, labels[arg]))
        elif arg in symbols:
            ops.append((op, symbols[arg]))
        else:
            ops.append((op, int(arg, 0)))
    return Program(ops, labels)


# ---------------------------------------------------------------- keccak-256
RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
ROT = [
    [0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56], [27, 20, 39, 8, 14],
]
M64 = (1 << 64) - 1


def _rol(x: int, n: int) -> int:
    n %= 64
    return x if not n else ((x << n) | (x >> (64 - n))) & M64


def _keccak_f(a: list[list[int]]) -> None:
    for rnd in range(24):
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                a[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], ROT[x][y])
        for x in range(5):
            for y in range(5):
                a[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y] & M64) & b[(x + 2) % 5][y])
        a[0][0] ^= RC[rnd]


def keccak256(data: bytes) -> bytes:
    """以太坊用的 keccak-256（填充 0x01），不是标准库 hashlib.sha3_256（填充 0x06）。"""
    rate = 136
    buf = bytearray(data)
    buf.append(0x01)
    while len(buf) % rate:
        buf.append(0x00)
    buf[-1] |= 0x80
    st = [[0] * 5 for _ in range(5)]
    for off in range(0, len(buf), rate):
        for i in range(rate // 8):
            st[i % 5][i // 5] ^= int.from_bytes(buf[off + i * 8:off + i * 8 + 8], "little")
        _keccak_f(st)
    return b"".join(st[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def selector(signature: str) -> str:
    return "0x" + keccak256(signature.encode())[:4].hex()


# ---------------------------------------------------------------- 程序
# 一个单租户的金库：slot 1 是「调用者的债权」，slot 3 是柜台现金的记账位。
# 真实合约会用 balances[msg.sender] 派生槽位，这里为了在汇编里读得下去只用一个槽。
VAULT_V1 = """
    CALLDATALOAD 0      # [amt]
    PUSH 1
    SLOAD               # [amt, debt]
    DUP2
    GT                  # [amt, amt>debt]
    PUSH L_REVERT
    JUMPI               # [amt]
    DUP1                # [amt, amt]
    CALLER              # [amt, amt, caller]
    DUP2                # [amt, amt, caller, amt]   value = amt
    SEND                # [amt, amt, ok]   先交互（把钱打给对方，对方的代码开始跑）
    POP                 # [amt]
    PUSH 1
    SLOAD               # [amt, debt]
    DUP2
    SUB                 # [amt, debt-amt]
    PUSH 1
    SSTORE              # [amt]            后生效
    STOP
L_REVERT:
    REVERT
"""

# 修好的版本：检查 → 生效 → 交互。顺序换一下，程序长度一样。
VAULT_V2 = """
    CALLDATALOAD 0      # [amt]
    PUSH 1
    SLOAD               # [amt, debt]
    DUP2
    GT
    PUSH L_REVERT
    JUMPI
    PUSH 1
    SLOAD               # [amt, debt]
    DUP2
    SUB                 # [amt, debt-amt]
    PUSH 1
    SSTORE              # [amt]            先生效
    DUP1
    CALLER
    DUP2
    SEND                # [amt, ok]        后交互
    POP
    STOP
L_REVERT:
    REVERT
"""

# 攻击合约：收到钱就被回调，回调里拿同一笔金额再进一次金库。
ATTACKER = """
    CALLDATALOAD 0      # [amt]
    DUP1
    PUSH 1
    LT                  # [amt, 1<amt]
    ISZERO              # [amt, amt<=1]
    PUSH L_STOP
    JUMPI               # amt<=1 就不再重入，让递归有底
    PUSH vault
    DUP2
    PUSH 1
    SUB                 # [amt, vault, amt-1]
    CALL
    POP
L_STOP:
    STOP
"""

# 栈约定：底部是计数器 i，顶部是累加器 acc。所以取 i 用 DUP2，不用 DUP1。
LOOP_READ = """
    PUSH 0              # [i]
    PUSH 0              # [i, acc]
L_TOP:
    DUP2                # [i, acc, i]
    PUSH N
    GT                  # [i, acc, N>i] 即 i<N
    ISZERO
    PUSH L_END
    JUMPI               # [i, acc]
    DUP2
    SLOAD               # [i, acc, v]    冷读第 i 个持有人的槽
    ADD                 # [i, acc+v]
    SWAP1
    PUSH 1
    ADD
    SWAP1               # [i+1, acc]
    PUSH L_TOP
    JUMP
L_END:
    STOP
"""

LOOP_WRITE = """
    PUSH 0
    PUSH 0
L_TOP:
    DUP2
    PUSH N
    GT
    ISZERO
    PUSH L_END
    JUMPI
    DUP2
    SLOAD               # [i, acc, v]
    ADD                 # [i, acc+v]
    DUP1                # [i, acc, acc]
    PUSH 3              # SSTORE 先弹键再弹值，所以键最后压进去
    SSTORE              # 写回共享的累计槽：每次都变，非 0 -> 非 0，2,900
    SWAP1
    PUSH 1
    ADD
    SWAP1
    PUSH L_TOP
    JUMP
L_END:
    STOP
"""


# ---------------------------------------------------------------- 场景
def scene_one_sstore() -> tuple[str, str, str]:
    """① 一条 SSTORE 的燃料账：20,000 旁边是 3。"""
    w = World()
    code = assemble("""
        PUSH 1
        PUSH 2
        ADD
        PUSH 1
        SSTORE
        STOP
    """)
    m = Machine(w, 100_000)
    m.run(code, [], 0, 0xCAFE)
    inner = FUEL["PUSH"] * 3 + FUEL["ADD"]
    sstore = FUEL_SSTORE_SET + FUEL_SLOAD_COLD
    return ("① 一条 SSTORE（新建槽）",
            f"{m.used:,} gas",
            f"SSTORE {sstore:,}（含 2,100 冷访问）占 {sstore * 1000 // m.used / 10}%，"
            f"其余四条指令合计 {inner}")


def scene_three_storages() -> list[tuple[str, str, str]]:
    """② 同一个 32 字节值：storage / calldata / memory 三种单价。"""
    w = World()
    m1 = Machine(w, 100_000)
    m1.run(assemble("PUSH 7\nPUSH 1\nSSTORE\nSTOP"), [], 0, 0xCAFE)   # 0 -> 7，新建槽

    # 改写同一个槽：先把槽预热，把 2,100 的冷访问从这一行里摘出去
    w2 = World()
    w2.storage[(0xCAFE, 1)] = 7
    w2.warm.add((0xCAFE, 1))
    m2 = Machine(w2, 100_000)
    m2.run(assemble("PUSH 5\nPUSH 1\nSSTORE\nSTOP"), [], 0, 0xCAFE)   # 7 -> 5，改写

    # 清空一个槽：收 2,900，退 4,800，净为负
    w3 = World()
    w3.storage[(0xCAFE, 1)] = 7
    w3.warm.add((0xCAFE, 1))
    m3 = Machine(w3, 100_000)
    m3.run(assemble("PUSH 0\nPUSH 1\nSSTORE\nSTOP"), [], 0, 0xCAFE)

    m4 = Machine(World(), 100_000)
    m4.run(assemble("PUSH 1\nPUSH 1\nMSTORE\nSTOP"), [], 0, 0xCAFE)
    calldata_word = 32 * FUEL_CALLDATA_NONZERO
    return [
        ("storage，改写已有槽", f"{m2.used:,}", "SSTORE 非 0 -> 非 0 = 2,900（槽已预热）"),
        ("storage，清空一个槽", f"{m3.used:,}", "收 2,900、退 4,800，再加 6 的指令，净 -1,894（真实规则把退款上限压到用量的五分之一，这里没模拟）"),
        ("memory，一个字", f"{m4.used:,}", "MSTORE 3 + 首字扩容 3"),
        ("calldata，一个字", f"{calldata_word:,}", "32 字节 × 16（非零字节），在交易层收，不在指令里收"),
    ]


def scene_loop(n: int, write: bool = False, fuel: int = BLOCK_GAS_LIMIT) -> int:
    """跑一遍循环，返回燃料用量；装不下就抛 OutOfFuel。"""
    w = World()
    for i in range(n):
        w.storage[(0xCAFE, i)] = 1
    src = (LOOP_WRITE if write else LOOP_READ).replace("PUSH N", f"PUSH {n}")
    m = Machine(w, fuel)
    m.run(assemble(src), [], 0, 0xCAFE)
    return m.used


def scene_loop_table() -> list[tuple[str, str, str]]:
    rows = []
    for n in (10, 100, 1_000):
        try:
            used = scene_loop(n)
            rows.append((f"只读 {n:,} 个持有人", f"{used:,} gas",
                         f"{used // n:,}/人，占区块 {used * 100 // BLOCK_GAS_LIMIT}%"))
        except OutOfFuel:
            rows.append((f"只读 {n:,} 个持有人", "装不下", "超出 30,000,000 的区块上限"))
    for n in (100, 1_000, 6_000):
        try:
            used = scene_loop(n, write=True)
            rows.append((f"读并改写 {n:,} 个份额", f"{used:,} gas",
                         f"{used // n:,}/人，占区块 {used * 100 // BLOCK_GAS_LIMIT}%"))
        except OutOfFuel:
            rows.append((f"读并改写 {n:,} 个份额", "装不下", "超出 30,000,000 的区块上限"))
    return rows


def scene_ceiling() -> tuple[int, int]:
    """这台机器自己找边界：二分到刚好装进一个区块的最大人数。"""
    def fits(n: int, write: bool) -> bool:
        try:
            scene_loop(n, write=write, fuel=BLOCK_GAS_LIMIT)
            return True
        except OutOfFuel:
            return False

    out = []
    for write in (False, True):
        lo, hi = 1, 20_000
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fits(mid, write):
                lo = mid
            else:
                hi = mid - 1
        out.append(lo)
    return out[0], out[1]


def build_world(vault_code: str, cash: int = 8, debt: int = 3) -> World:
    """柜台里有 8 个单位的现金（别人存的 5 加上攻击者自己的 3），欠调用者 3。"""
    w = World()
    w.code[0xAAAA] = assemble(ATTACKER, {"vault": 0xCAFE})
    w.code[0xCAFE] = assemble(vault_code)
    w.cash[0xCAFE] = cash
    w.storage[(0xCAFE, 1)] = debt
    return w


def fmt_uint(v: int) -> str:
    """uint256 绕回之后，十进制读数没有意义，标成 2^256 - x 才看得出来是负数。"""
    return f"2^256-{UINT256 - v}" if v >= UINT256 // 2 else str(v)


def scene_reentry(vault_code: str) -> tuple[str, int, int, int, int]:
    """从攻击者账户调用 vault.withdraw(3)。返回 (状态, 攻击者拿到, 柜台余额, 债权, 深度)。"""
    w = build_world(vault_code)
    m = Machine(w, BLOCK_GAS_LIMIT)
    status, _ = m.run(w.code[0xCAFE], [3], 0xAAAA, 0xCAFE)
    return (status, w.cash.get(0xAAAA, 0), w.cash.get(0xCAFE, 0),
            w.slot(0xCAFE, 1), m.max_depth)


def scene_revert() -> tuple[str, str, str]:
    """revert 把状态退回去，但不退燃料。"""
    w = World()
    code = assemble("""
        PUSH 9
        PUSH 1
        SSTORE
        REVERT
    """)
    m = Machine(w, 100_000)
    status, _ = m.run(code, [], 0, 0xCAFE)
    return (status, f"{m.used:,} gas",
            f"槽 1 结算后 = {w.slot(0xCAFE, 1)}（写入被退回），燃料 {m.used:,} 照付")


def scene_selector() -> list[tuple[str, str, str]]:
    sigs = ["transfer(address,uint256)", "balanceOf(address)", "withdraw(uint256)"]
    return [(s, selector(s), "keccak256 的前 4 字节") for s in sigs]


def run() -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    rows.append(scene_one_sstore())
    rows.extend(scene_three_storages())
    rows.extend(scene_loop_table())
    read_max, write_max = scene_ceiling()
    rows.append(("循环的天花板",
                 f"只读 {read_max:,} / 改写 {write_max:,}",
                 "刚好把一个 30,000,000 的区块烧完的人数；再多一人，这笔交易永远不可能成功"))
    for tag, code, cost in (("v1 先交互后生效", VAULT_V1, 3), ("v2 检查-生效-交互", VAULT_V2, 3)):
        status, got, vault_cash, debt, depth = scene_reentry(code)
        verdict = "取空" if got > cost else "失败"
        rows.append((f"重入 {tag}",
                     f"{verdict}，拿到 {got}",
                     f"柜台 8 -> {vault_cash}，债权 3 -> {fmt_uint(debt)}，调用深度 {depth}"))
    status, used, why = scene_revert()
    rows.append((f"顶层 {status}", used, why))
    for sig, sel, why in scene_selector():
        rows.append((sig, sel, why))
    return rows


def selftest() -> int:
    w = World()
    m = Machine(w, 100_000)
    m.run(assemble("PUSH 1\nPUSH 2\nADD\nPUSH 1\nSSTORE\nSTOP"), [], 0, 0xCAFE)
    assert m.used == 22_112, m.used
    assert w.slot(0xCAFE, 1) == 3

    # storage 比 calldata 贵 39 倍，比 memory 贵三千倍以上
    assert FUEL_SSTORE_SET // FUEL_CALLDATA_NONZERO == 1_250          # 每字节之比
    assert FUEL_SSTORE_SET > 3 * 32 * FUEL_CALLDATA_NONZERO           # 一个字之比

    # 循环：燃料随人数线性涨，超过区块上限就抛
    a, b = scene_loop(10), scene_loop(100)
    assert b > a * 9 and b < a * 11
    assert scene_loop(10_000) < BLOCK_GAS_LIMIT          # 只读还装得下
    try:
        scene_loop(10_000, write=True)
        raise AssertionError("写 10,000 份的循环应当抛 OutOfFuel")
    except OutOfFuel:
        pass

    # 重入：v1 被取空且债权绕回，v2 只付出应付的一份
    s1, got1, cash1, debt1, depth1 = scene_reentry(VAULT_V1)
    assert s1 == "STOP" and got1 == 6 and cash1 == 2 and depth1 >= 3
    assert debt1 != 0, "v1 的债权应当被减成负数并绕回"
    s2, got2, cash2, debt2, depth2 = scene_reentry(VAULT_V2)
    assert s2 == "STOP" and got2 == 3 and cash2 == 5 and debt2 == 0

    # revert 退状态、不退燃料
    status, _used, _why = scene_revert()
    assert status == "REVERT"

    # 选择器：三个公开向量
    assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert selector("transfer(address,uint256)") == "0xa9059cbb"
    assert selector("balanceOf(address)") == "0x70a08231"
    assert selector("withdraw(uint256)") == "0x2e1a7d4d"
    print("selftest ok")
    return 0


def main(argv: list[str]) -> int:
    print(f"指令 {len(FUEL) + 2} 条（含 CALL 与 SEND），区块上限 {BLOCK_GAS_LIMIT:,} gas\n")
    rows = run()
    width = max(len(r[0]) for r in rows)
    for name, verdict, why in rows:
        print(f"{name:<{width}}  {verdict:<22} {why}")

    s1, got1, cash1, debt1, _ = scene_reentry(VAULT_V1)
    print(f"\nv1 的债权被减到 {fmt_uint(debt1)}（有符号读作 -{UINT256 - debt1}）：三个人共用 8 个单位的柜台现金，"
          f"攻击者用 3 换到 {got1}，缺口落在别人头上。")
    print("顺序换一下，同样的三条语句，攻击拿到的只有它自己存的那一份。")
    print("结论：SSTORE 是这台机器上唯一贵的东西，循环把它乘上人数，重入把生效挪到交互之后——"
          "三件事都不是代码风格问题。")

    if "--report" in argv:
        out = Path(__file__).parent / "report"
        out.mkdir(exist_ok=True)
        read_max, write_max = scene_ceiling()
        (out / "metrics.json").write_text(json.dumps({
            "block_gas_limit": BLOCK_GAS_LIMIT,
            "sstore_set": FUEL_SSTORE_SET,
            "sstore_reset": FUEL_SSTORE_RESET,
            "loop_max_read_only": read_max,
            "loop_max_read_write": write_max,
            "reentry_v1": {"received": got1, "vault_cash": cash1, "debt": debt1, "status": s1},
            "selectors": {s: selector(s) for s in
                          ("transfer(address,uint256)", "balanceOf(address)", "withdraw(uint256)")},
            "scenarios": [{"name": n, "verdict": v, "why": w} for n, v, w in rows],
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nreport -> {out / 'metrics.json'}")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--selftest" in args:
        raise SystemExit(selftest())
    raise SystemExit(main(args))
