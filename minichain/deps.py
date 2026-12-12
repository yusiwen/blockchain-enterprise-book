"""按文件路径加载 labs/ 下的两个模块。

为什么不复制：Lab 10 的 Merkle/状态树与 Lab 12 的燃料机是第 12、14 章正文引用的
冻结代码，书里的每个数字都出自它们。链条如果自己抄一份，两份实现就会各自演化，
「书上的 28,961 倍」和「链上跑的」早晚不是一回事。所以链条只读、不改。

为什么不 import：目录名带连字符（`12-merkle-and-state-trie`），不是合法包名。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(rel: str, name: str):
    path = REPO / rel
    if not path.exists():
        raise FileNotFoundError(
            f"找不到 {path}。minichain 依赖 labs/ 下的第 12、14 章代码；"
            "请从仓库根目录运行，或确认 labs/ 完整。"
        )
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


merkle = _load("labs/12-merkle-and-state-trie/lab10_merkle.py", "mc_lab10_merkle")
vm = _load("labs/14-execution-model/lab12_gas_vm.py", "mc_lab12_vm")
