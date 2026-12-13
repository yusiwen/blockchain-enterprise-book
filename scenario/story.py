"""十步业务流：一张凭证从开票走到违约，同一批账去对账，同一批读数做碳核算。

每一步都返回结构化结果并带一条可判定的断言。数字不在这里算——份额不变式来自 Lab 3，
贴息与两种追索来自 Lab 4，对账来自 Lab 5，MRV 来自 Lab 6，判定来自 Lab 7。这个文件
只负责**把它们的输入输出接起来**，以及把每一步的事件锚到链上（minichain）。

链在这条流里只做一件事：给事件盖章。它证明「这条事件从签发到现在没被改过」，
不证明发票是真的、不证明计量器具是准的、不给法律效力——第 10 步把这三条写在纸上。
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .deps import Chain, Rejected, keys, lab3, lab4, lab5, lab6, lab7

FACE = 1_000_000_000            # 1,000 万元，单位：分（与 Lab 4 同一口径）
TERM_DAYS = 120
ISSUED_ON = date(2026, 3, 1)
VOUCHER_NO = "V-2026-0001"

ANCHOR_ADDR = 0x100
ANCHOR_SRC = """\
# 锚定合约：calldata[0] 是槽位，calldata[1] 是事件哈希（整 256 位）
# SSTORE 先弹键再弹值，所以先压值、后压键
CALLDATALOAD 1
CALLDATALOAD 0
SSTORE
STOP
"""


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def ev_hash(ev: dict) -> str:
    return hashlib.sha256(canon(ev)).hexdigest()


def yuan(cents: int) -> str:
    return f"{cents / 100:,.0f} 元"


@dataclass
class Step:
    n: int
    title: str
    ok: bool
    lines: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)


class Story:
    def __init__(self, chain_dir: Path | None = None):
        self._tmp = None
        if chain_dir is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="scenario-chain-")
            chain_dir = Path(self._tmp.name) / "chain"
        self.chain_dir = Path(chain_dir)
        self.chain = Chain(self.chain_dir)
        self.chain.save_block(self.chain.genesis({}, ts=1_770_000_000))
        self.nonce = 0
        self.anchors: list[dict] = []          # 已锚定的事件（顺序即槽位）
        self.blocks: dict[str, int] = {}       # 步骤名 -> 块高
        self.ledger = lab3.Ledger()
        self.steps: list[Step] = []

    # ---------------------------------------------------------------- 工具
    def _send(self, kind: str, to: int, calldata=None, source: str = "") -> None:
        from minichain.block import Tx
        tx = Tx(nonce=self.nonce, sender="core", to=to, kind=kind,
                calldata=[int(x) for x in (calldata or [])], source=source, gas=400_000)
        tx.sig = keys.sign("core", tx.body_bytes())
        self.nonce += 1
        self._pending = getattr(self, "_pending", []) + [tx]

    def _mine(self, label: str) -> int:
        pending = getattr(self, "_pending", [])
        if not pending:
            return len(self.chain.blocks) - 1
        blk = self.chain.mine(pending)
        self.chain.save_block(blk)
        self._pending = []
        self.blocks[label] = blk.height
        return blk.height

    def _anchor(self, ev: dict) -> dict:
        slot = len(self.anchors)
        h = ev_hash(ev)
        self._send("call", ANCHOR_ADDR, [slot, int(h, 16)])
        rec = {"slot": slot, "hash": h, "event": ev}
        self.anchors.append(rec)
        return rec

    # ---------------------------------------------------------------- 十步
    def step1_issue(self) -> Step:
        due = ISSUED_ON + timedelta(days=TERM_DAYS)
        ev = {"kind": "issue", "voucher": VOUCHER_NO, "issuer": "星海装备",
              "payee": "恒星精工", "face": FACE, "at": ISSUED_ON.isoformat(),
              "due": due.isoformat()}
        self.issue = ev
        return Step(1, "开出应付凭证", FACE == 1_000_000_000, [
            f"凭证 {VOUCHER_NO}：星海装备 → 恒星精工，面值 {yuan(FACE)}，账期 {TERM_DAYS} 天",
            f"开票 {ISSUED_ON}，到期 {due}；到期日之前它既不是现金，也不是应收账款融资",
            "这一段没有任何链上动作：开票是双方的事，链没有资格替他们记账",
        ], {"face_cents": FACE, "due": due.isoformat()})

    def step2_confirm_and_split(self) -> Step:
        confirm = {"kind": "confirm", "voucher": VOUCHER_NO, "by": "星海装备",
                   "at": "2026-03-01"}
        shares = [("恒星精工", lab4.SHARES["B"], "2026-03-02"),
                  ("汇川精密", lab4.SHARES["C"], "2026-03-03"),
                  ("鼎新工贸", lab4.SHARES["D"], "2026-03-04")]
        accepted = []
        for ev in [confirm]:
            self._anchor(ev)
        for to, amount, at in shares:
            ev = {"kind": "split", "voucher": VOUCHER_NO, "to": to, "amount": amount, "at": at}
            ok, why = self.ledger.apply(ev)
            accepted.append((to, amount, ok, why))
            self._anchor(ev)
        height = self._mine("anchors")
        total = self.ledger.shares_sum()
        all_ok = all(a[2] for a in accepted) and self.ledger.invariant_ok() and total == FACE
        return Step(2, "确权与三次拆分", all_ok, [
            f"核心企业确权后，凭证拆成 {len(shares)} 份：" +
            "、".join(f"{to} {yuan(amt)}" for to, amt, _, _ in accepted),
            f"份额之和 {yuan(total)}，与面值一致——这条不变式由 Lab 3 的状态机守着",
            f"四条事件（确权 + 三次拆分）锚进块 {height}，共 {len(self.anchors)} 个槽位",
        ], {"shares": {a[0]: a[1] for a in accepted}, "block": height})

    def step3_decay(self) -> Step:
        segments = [("星海装备→恒星精工", True, "核心企业确权，可直接核"),
                    ("恒星精工→汇川精密", False, "只有转让双方自证"),
                    ("汇川精密→鼎新工贸", False, "只有转让双方自证")]
        direct = sum(1 for _, d, _ in segments if d)
        return Step(3, "逐级核验的衰减", direct == 1, [
            f"{len(segments)} 段转让里，{direct} 段有核心企业背书，{len(segments) - direct} 段只有双方自证",
            "越往下，资金方要相信的中间人越多；链能让每段「当时这么记的」不可改，",
            "但它不能替中间人保证「记的是真的」——这正是第 18 章要点 4 的那条线",
        ], {"segments": [{"path": p, "verifiable": d, "why": w} for p, d, w in segments]})

    def step4_discount(self) -> Step:
        d_share = lab4.SHARES["D"]
        interest = lab4.discount_interest(d_share, lab4.DISCOUNT_BP, lab4.DAYS)
        payout = d_share - interest
        ev = {"kind": "discount", "voucher": VOUCHER_NO, "holder": "鼎新工贸",
              "face": d_share, "interest": interest, "payout": payout,
              "days": lab4.DAYS, "bp": lab4.DISCOUNT_BP, "at": "2026-03-20"}
        self._anchor(ev)
        height = self._mine("discount")
        return Step(4, "持票人贴现", interest == 3_500_000, [
            f"鼎新工贸拿 {yuan(d_share)} 的份额，剩余 {lab4.DAYS} 天贴现，年化 {lab4.DISCOUNT_BP / 100:.1f}%",
            f"贴息 {yuan(interest)}（{lab4.DAYS} 天 / 360 天年基），到账 {yuan(payout)}",
            f"贴现事件锚进块 {height}——这一笔在链上有了时间戳，但仍不等于核心企业会付钱",
        ], {"interest_cents": interest, "payout_cents": payout, "block": height})

    def step5_default(self) -> Step:
        interest = lab4.discount_interest(lab4.SHARES["D"], lab4.DISCOUNT_BP, lab4.DAYS)
        nr = lab4.default_no_recourse(interest)
        wr = lab4.default_with_recourse(interest)
        nr_total = -sum(v for k, v in nr.items() if v < 0)
        wr_total = -sum(v for k, v in wr.items() if v < 0)
        ok = nr["bank"] == -(lab4.SHARES["D"] - interest) and wr["bank"] == 0
        return Step(5, "到期违约：两种追索条款", ok, [
            f"核心企业到期不付。无追索：资金方损失放款本金 {yuan(-nr['bank'])}，合计损失 {yuan(nr_total)}",
            f"有追索：资金方全额收回，损失 {yuan(wr_total)} 由每一手按自己转出的份额承担",
            f"差额 {yuan(wr_total - nr_total)} 就是「追索权」的价格——第 19 章那次整改改的是它",
        ], {"no_recourse": nr, "with_recourse": wr,
            "no_recourse_total": nr_total, "with_recourse_total": wr_total})

    def step6_proof(self) -> Step:
        h = self.blocks.get("anchors")
        if h is None:
            return Step(6, "链上证明", False, ["没有锚定块，跳过"], {})
        idx = 3                                    # 第 4 条事件：汇川 → 鼎新
        proof = self.chain.prove_tx(h, idx)
        slot = self.anchors[idx]
        sp = self.chain.prove_slot(ANCHOR_ADDR, idx)
        replayed, report = Chain.replay(self.chain_dir)
        same = replayed.state_root == self.chain.state_root
        ok = (proof["verified"] and sp["verified"]
              and sp["expected_value"] == f"{int(slot['hash'], 16):064x}" and same)
        return Step(6, "链上证明：这条事件有没有被改过", ok, [
            f"块 {h} 第 {idx} 笔：包含证明 {len(proof['path'])} 步，根 {proof['root'][:12]}…",
            f"状态槽 {idx} 里存的就是这条事件的哈希；重放整条链，state_root 逐字相同",
            "这是链在这条流里能说的全部：事件没被改过。它说不出事件当初是否属实",
        ], {"block": h, "index": idx, "tx_root": proof["root"],
            "state_root": self.chain.state_root, "replayed_same": same})

    def step7_reconcile(self) -> Step:
        import random
        rng = random.Random(lab5.SEED)
        evs = lab5.truth(rng)
        view, injected = lab5.party_view(evs, rng)
        rep = lab5.total_only(evs, view)
        ev = lab5.event_level(evs, view)
        report_days = sum(lab5.REPORT_DAYS.values())
        event_days = sum(lab5.EVENT_DAYS.values())
        ok = rep["located"] == 0 and ev["located"] == len(injected)
        return Step(7, "同期账目的事件级对账", ok, [
            f"同一期 {len(evs)} 条事件、注入 {len(injected)} 处偏差；报表法只给出差额 {yuan(rep['diff'])}，定位到 0 条",
            f"事件级定位到 {ev['located']} 条，全部 {len(ev['findings'])} 个发现逐条带事件 ID 与原因",
            f"人天：报表法 {report_days:.1f} → 事件级 {event_days:.1f}（差异定位由系统完成）",
        ], {"events": len(evs), "injected": len(injected),
            "report_diff_cents": rep["diff"], "report_located": rep["located"],
            "event_located": ev["located"], "findings": len(ev["findings"]),
            "report_days": report_days, "event_days": event_days,
            "first_findings": ev["findings"][:3]})

    def step8_carbon(self) -> Step:
        scen = lab6.scenarios()
        ok_n = sum(1 for _, r in scen if r.get("verdict") == "OK")
        rows = [(name, r.get("verdict"), r.get("reason") or f"{r.get('result_tco2e', 0):,.1f} tCO2e")
                for name, r in scen]
        return Step(8, "同一期的碳核算", ok_n == 1, [
            f"{len(scen)} 个场景：{ok_n} 个出数、{len(scen) - ok_n} 个拒答",
            "拒答不是失败：第 ② 个场景检定证书过期、第 ③ 个因子版本不覆盖、第 ⑤ 个没有原始读数",
            f"能出数的那一个：{rows[0][2]}（报告值与重算值一致才算过）",
        ], {"scenarios": [{"name": n, "verdict": v, "detail": d} for n, v, d in rows],
            "ok_count": ok_n})

    def step9_judge(self) -> Step:
        sc = lab7.SCENARIOS["core-enterprise-voucher"]
        j = lab7.judge(sc)
        cost = lab7.cost_model(sc)
        return Step(9, "判定器收口", j["verdict"] == "可用", [
            f"第 2 章四条判据：{j['verdict']} —— {j['reason']}",
            f"成本：{sc['events_per_year']:,} 事件/年 → {cost['cny_per_event']:.2f} 元/事件，"
            f"年存储 {cost['gb_per_year']:.1f} GB（3 副本）",
            "判据④（有人付钱且不是被迫）是这一步的唯一否决项",
        ], {"verdict": j["verdict"], "form": j["form"],
            "cost": {k: round(v, 4) for k, v in cost.items()}})

    def step10_onepager(self) -> Step:
        d = {s.n: s.data for s in self.steps}
        lines = [
            f"凭证 {VOUCHER_NO}：面值 {yuan(FACE)}，账期 {TERM_DAYS} 天，{len(self.anchors)} 条事件已锚定",
            f"拆分：恒星精工 {yuan(lab4.SHARES['B'])}、汇川精密 {yuan(lab4.SHARES['C'])}、"
            f"鼎新工贸 {yuan(lab4.SHARES['D'])}（份额守恒）",
            f"贴现：贴息 {yuan(d[4]['interest_cents'])}，到账 {yuan(d[4]['payout_cents'])}",
            f"违约：无追索损失 {yuan(d[5]['no_recourse_total'])}，有追索 "
            f"{yuan(d[5]['with_recourse_total'])}（差额是追索权的价格）",
            f"对账：报表法定位 0 条 / 事件级定位 {d[7]['event_located']} 条，"
            f"人天 {d[7]['report_days']:.0f} → {d[7]['event_days']:.0f}",
            f"碳：{d[8]['ok_count']}/{len(d[8]['scenarios'])} 个场景能出数",
            f"判定：{d[9]['verdict']}（形态：{d[9]['form']}）",
            "",
            "链做不到的三件事（第 4 章要点 5 的那条界线，往下各有专章）：",
            "  ① 不能证明内容为真——伪造的合同哈希与时间戳也都是真的，它只证明「某时刻已存在」",
            "  ② 不能证明计量器具是准的——证据链的尽头是检定证书（第 24 章）",
            "  ③ 不能给法律效力——追索权、坏账认定、税务口径都不在链上（第 33 章）",
        ]
        return Step(10, "一页纸", True, lines, {"anchors": len(self.anchors),
                                                "blocks": len(self.chain.blocks)})

    # ---------------------------------------------------------------- 编排
    def run(self, upto: int = 10) -> list[Step]:
        order = [self.step1_issue, self.step2_confirm_and_split, self.step3_decay,
                 self.step4_discount, self.step5_default, self.step6_proof,
                 self.step7_reconcile, self.step8_carbon, self.step9_judge,
                 self.step10_onepager]
        # 第 1 步要先把锚定合约部署好：部署本身也是一笔交易，进块 1
        from minichain.block import Tx
        tx = Tx(nonce=self.nonce, sender="core", to=ANCHOR_ADDR, kind="deploy",
                source=ANCHOR_SRC, gas=400_000)
        tx.sig = keys.sign("core", tx.body_bytes())
        self.nonce += 1
        self._pending = [tx]
        self._mine("deploy")

        for fn in order[:upto]:
            try:
                step = fn()
            except Rejected as exc:
                step = Step(len(self.steps) + 1, fn.__name__, False, [f"交易被拒：{exc}"])
            self.steps.append(step)
        return self.steps

    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
