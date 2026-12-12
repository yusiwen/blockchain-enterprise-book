# 不可篡改的边界

**区块链在企业里该用在哪、不该用在哪。**

这本书不教区块链是什么，教**判断某件事该不该上链**，并在该上的时候把它做对。全书只用一把尺子：这件事上链之后，把哪一类**事实认定成本**（verification cost）降下去了，代价记在谁头上。

在线阅读：<https://yusiwen.cn/blockchain-enterprise-book/>（GitHub Pages，走账号的自定义域名；`yusiwen.github.io` 会跳到这里）

## 这本书的结构

八个部分（含「出发前」两章）、33 章、14 个 Lab、12 个附录，正文约 10.7 万汉字：

| 部分 | 章 | 主题 |
|---|---|---|
| 0 · 出发前 | 1–2 | 一笔货款 120 天的成本结构；四条判据 |
| 1 · 机制 | 3–10 | 账本、哈希、共识、智能合约、身份、状态机、通证，最后是五次失败 |
| 2 · 技术基础 | 11–16 | 密码学原语、Merkle 与状态树、共识内部、执行模型、隐私与可验证计算、规模与互操作 |
| 3 · 场景一 | 17–19 | 上游供应商融资：核心企业信用为什么传不过三级 |
| 4 · 场景二 | 20–22 | 多方结算对账：差异可定位，而不是差异消失 |
| 5 · 场景三 | 23–25 | 碳数据：证据链的尽头是计量器具 |
| 6 · 工程 | 26–30 | 选型、数据架构、性能成本、治理章程、安全合规 |
| 7 · 决策 | 31–33 | 一页纸判定器、七种死法、合同与责任 |

第 1 部分给判断力，第 2 部分给实现能力。前者回答「该不该上链」，后者回答「上链之后它靠什么成立、评审一个实现该看哪里」——两部分都不假设你读过另一部分。

**四条判据**（第 2 章）：① 是否多主体 ② 是否有可信第三方 ③ 是否需要共享状态 ④ **有谁付钱、谁被迫用**。第四条是否决项——附录 D 记录了五个海外联盟的死法，它们前三条都成立。

## 三条阅读路径

- **决策者**（约 1.5 小时）：第 1、2、10、31 章 + 附录 D、G，第 2 部分整段可跳
- **工程师**（约 20 小时 + Lab）：第 4、7、8 章 → 第 11–16 章 → 第 18 或 21 或 24 章 → 第 26–30 章
- **评审**（约 40 分钟）：第 2、10 章 + 附录 D、E

详见 [附录 J · 三条阅读路径](src/appendix/reading.md)。

## 读这本书之前该知道的事

**先读 [附录 G · 本书的可信度分级](src/appendix/credibility.md)。** 它把这本书拆成三档：哪些被机器验证过（结构、引用、Lab、构建），哪些只是内部自洽（第 1 章的算例数字算得对，但星海是虚构的），哪些没有任何人做过（没有真实企业数据、没有外部专家评审、没有律师审过法律部分）。

一句话：**这本书能让你判断一件事该不该上链，并且在要做的时候不踩已知的坑。它不能让你引用任何一个数字去说服第三方。**

## 本地运行

```bash
# 构建站点（需要 mdBook 0.5+；flake 里有）
nix develop --command mdbook build && nix develop --command mdbook serve

# 验证：八步，秒级
bash scripts/verify.sh
```

`nix develop` 要求 nix 开了 flakes 与 `nix-command`（`experimental-features = nix-command flakes`）。没开、或者本机装不了 nix 时，直接用一个已有的 mdBook 0.5+ 也一样：`mdbook build && mdbook serve`，`scripts/verify.sh` 自己会去找 `PATH` 上的 mdbook，找不到再退到 `/nix/store`，都没有就打印 `[SKIP]` 而不是绿色。

**构建需要 `python3`**：`book.toml` 挂了一支预处理器（`scripts/mdbook_refs.py`），把正文里的 `{Rn}` 渲染成页脚注、给附录 C 注入 36 个来源锚点。定义全部来自 `facts/refs.toml`，源文件里一个字都不加——所以字数统计与引用双向检查看到的仍是原样。没有 python3 时 `mdbook build` 会明确报预处理器无法执行，不会静默丢脚注。

十四个 Lab 全部只用 Python 标准库，克隆下来没有依赖要装（在本机的 Python 3.13 上跑过）：

```bash
python3 labs/04-hash-and-chain/lab1_hash_chain.py           # 改一个字节，看链从哪里开始全红
python3 labs/18-life-of-a-voucher/lab4_voucher_flow.py      # 一份凭证的一生 + 两种追索条款
```

每个 Lab 用退出码给结论，`--selftest` 只跑内置断言。运行产物写到 `labs/NN-slug/report/`。

**六个技术 Lab 还装成了一条能跑的链**（`minichain/`，约 900 行，不引第三方依赖）：

```bash
python3 -m minichain.node demo        # 八项：建链、出块、重放对根、两种证明、三项故意破坏
```

它不复制 Lab 的代码，而是按路径读第 12、14 章那两份实现，所以链上跑出来的数与书里引用的数是同一个来源。`scripts/verify.sh` 的第五步就是它。

## 门禁检查什么

`scripts/gate.py` 八项：引用双向解析（36 条来源——法律按条、论文按断言、EIP 带版本）、关键数字不漂移（33 条钉住的数字）、中文标点、填充词、表格行宽、页内链接、章节结构（勾选框与小节一一对应）、孤儿页（存在的章节是否列进了 SUMMARY）。它自己也有 15 个用例的 selftest——一个安静地失去报错能力的检查器，会让它后面每一步都报「通过」。

细节见 [附录 I](src/appendix/gate.md)，写作约定见 [附录 A](src/appendix/conventions.md)。

## 目录

章节清单在 [`src/SUMMARY.md`](src/SUMMARY.md)，进度见 [`src/appendix/progress.md`](src/appendix/progress.md)（由 `scripts/probe.py --progress` 生成，不是手写的）。

## 这个仓库里的过程文档

`AUTHORING.md`（写作契约）、`REVIEW.md`（冷读六项检查）、`DELIVERY.md`（分批交付记录）、`PLAN-TECH.md`（技术基础卷的施工计划）不是给读者的正文，是把「这本书怎么被写出来、怎么被检查」摊开的原始材料。主线 27 章的状态都是「已复核」——由没有参与写作的代理按 `REVIEW.md` 逐章挑过；第 2 部分（第 11–16 章）是后加的六章，状态停在「已写」，尚未冷读。这一点写在附录 G 第三档里。

## 许可

- 正文（`src/` 下全部 Markdown、`README.md`）：**CC BY-NC-SA 4.0**，见 [LICENSE-BOOK.md](LICENSE-BOOK.md)
- 代码（`scripts/`、`labs/`、`minichain/`）：**MIT**，见 [LICENSE](LICENSE)

两个许可都不覆盖书中引用的第三方材料：法律条文按各自发布机关的条款、新闻报道按原媒体条款、数据集与平台数据按各自来源条款使用。来源清单在 [`facts/refs.toml`](facts/refs.toml)。
