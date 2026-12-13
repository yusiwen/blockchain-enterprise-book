# 代码地图：仓库里的代码是什么、不是什么

这本书的代码分三层，每一层回答一个不同的问题。三层都只用 Python 标准库，克隆下来没有依赖要装。

## 三条命令

```bash
bash scripts/verify.sh                          # 门禁九步：全部数字、全部 Lab、站点、脚注链接
python3 -m minichain.node demo                  # 八个断言：建链、出块、重放对根、两种证明、三项破坏
python3 -m scenario.run                         # 十步业务流：开票 → 拆分 → 贴现 → 违约 → 对账 → 碳 → 判定
```

## 第一层：`labs/` —— 每章一个演示件

十四个 Lab，每个只回答本章的一个问题，输入数据在文件内生成，输出是 stdout（`--report` 另写 `report/metrics.json`）。

| Lab | 章 | 回答什么 | 行数 |
|---|---|---|---|
| `04-hash-and-chain/lab1_hash_chain.py` | 4 | 改一个字节，链从哪里开始全红 | 157 |
| `07-identity-and-access/lab2_sign_verify.py` | 7 | 签/验签、改一字节就失败 | 120 |
| `08-state-events-shares/lab3_state_machine.py` | 8 | 事件溯源 + 份额不变式 + 非法迁移 | 202 |
| `11-cryptographic-primitives/lab9_len_ext.py` | 11 | 长度扩展攻击、哈希承诺 | 265 |
| `12-merkle-and-state-trie/lab10_merkle.py` | 12 | 包含证明、分歧定位、状态 trie | 695 |
| `13-consensus-internals/lab11_pbft.py` | 13 | quorum 不等式、消息量、追赶概率 | 209 |
| `14-execution-model/lab12_gas_vm.py` | 14 | 燃料计量的栈机、重入 | 732 |
| `15-privacy-and-verifiable-compute/lab13_range_proof.py` | 15 | 位分解范围证明 | 332 |
| `16-scale-and-interop/lab14_htlc.py` | 16 | HTLC 两条路径、轻客户端 | 336 |
| `18-life-of-a-voucher/lab4_voucher_flow.py` | 18 | 凭证一生 + 两种追索条款 | 130 |
| `21-event-level-reconciliation/lab5_reconcile.py` | 21 | 报表法 vs 事件级对账 | 172 |
| `24-evidence-chain-for-mrv/lab6_mrv_recompute.py` | 24 | MRV 重算与四类拒答 | 152 |
| `28-performance-and-cost/lab8_cost_model.py` | 28 | 每事件成本、存储增长 | 143 |
| `31-feasibility-in-one-page/lab7_judge.py` | 31 | 四条判据判定器 | 247 |

## 第二层：`minichain/` —— 六个技术 Lab 接成一条链

| 模块 | 职责 | 用哪一章的代码 |
|---|---|---|
| `keys.py` | 地址、签名、验签（**HMAC，对称**） | 11 |
| `block.py` | 交易信封、区块头、交易根 | 12（Merkle 树） |
| `chain.py` | 状态 trie、执行、出块、落盘、重放 | 12（trie）+ 14（燃料机） |
| `node.py` | 命令行 + 八项演示 | — |

**它按路径加载 `labs/` 的两个模块，不复制。** 理由是书里引用的 28,961 倍、22,112 gas、1,521 次签名都出自那两份文件；抄一份就等于给书加第二份真相。

## 第三层：`scenario/` —— 三个业务场景接成一条时间线

| 模块 | 职责 |
|---|---|
| `story.py` | 十步；份额不变式调 Lab 3、贴息与追索调 Lab 4、对账调 Lab 5、MRV 调 Lab 6、判定调 Lab 7 |
| `run.py` | 命令行：`--upto N`、`--json`、`--keep DIR` |
| `deps.py` | 按路径加载五个 Lab 与 minichain |

链在这条流里只做一件事：**给事件盖章**。第 6 步证明「这条事件没被改过」，第 10 步写明它做不到的三件事（证不了内容为真、证不了计量器具准、给不了法律效力）。

## `scripts/` —— 门禁

| 脚本 | 作用 |
|---|---|
| `gate.py` | 八项内容检查 + 15 用例自测 |
| `probe.py` | 章数、Lab 数、字数、结构不变量、进度页 |
| `chars.py` | 单章字数（测量工具，不是门禁） |
| `labs_smoke.py` | 每个声明的 Lab 无参数可跑 |
| `minichain_smoke.py` | 八项断言 + CLI 往返 |
| `mdbook_refs.py` | 构建期把 `{Rn}` 变页脚注 + 附录 C 锚点；`--check` 校验链接 |
| `fix404.py` | 404 页相对资源改绝对路径 |
| `verify.sh` | 上面全部 + `scenario` + mdbook + 脚注链接 |

## 这套代码不是什么

- **不是可部署的区块链。** `minichain` 没有网络、没有共识协议、签名是对称 MAC（验签方必须持同一把密钥）。这三条写在 `minichain/keys.py` 的文件头。
- **不是生产系统。** 没有并发、没有持久化数据库、没有权限模型；`blocks.jsonl` 是给人看的。
- **不替你决定该不该上链。** 判定器（Lab 7）只是把第 2 章四条判据写成代码，输入是你要填的事实与分数。

**正文不复制实现。** 章节里的代码块是摘录与讲解，唯一真相是这些文件；改动它们，书里的数字会跟着变——这一点由 `verify.sh` 的计数与 Lab 步骤守着。
