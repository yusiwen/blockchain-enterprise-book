"""按路径加载 labs/ 里的五个业务 Lab 与 minichain。

理由和 `minichain/deps.py` 一样：目录名带连字符（`18-life-of-a-voucher`），不是合法包名；
更重要的是**不复制实现**。贴息公式、追索分配、对账口径、MRV 拒答条件、判定器规则，
在书里都是被引用过的具体函数，抄一份就等于给书加了第二份真相。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _load(rel: str, name: str):
    path = REPO / rel
    if not path.exists():
        raise FileNotFoundError(f"找不到 {path}；scenario 依赖 labs/ 与 minichain/，请从仓库根目录运行")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


lab3 = _load("labs/08-state-events-shares/lab3_state_machine.py", "sc_lab3_state")
lab4 = _load("labs/18-life-of-a-voucher/lab4_voucher_flow.py", "sc_lab4_voucher")
lab5 = _load("labs/21-event-level-reconciliation/lab5_reconcile.py", "sc_lab5_reconcile")
lab6 = _load("labs/24-evidence-chain-for-mrv/lab6_mrv_recompute.py", "sc_lab6_mrv")
lab7 = _load("labs/31-feasibility-in-one-page/lab7_judge.py", "sc_lab7_judge")

from minichain import keys  # noqa: E402
from minichain.chain import Chain, Rejected  # noqa: E402
