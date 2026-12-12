# 附录 B · 三个场景的事件表与状态机

这一页是可以直接交给开发的东西：四组事件表、每条事件的签名方、以及状态机的迁移规则。字段名用英文（代码里照抄），说明用中文。

约定：

- 每条事件有全局唯一的 `event_id`（建议 `主体码-业务单号-序号`），不可重复。
- `payload_hash` 是链下原文（合同、单据、发票影像）的 sha256；原文不入链。
- `signed_by` 至少两个签名（转入方与转出方，或写入方与确认方），缺一个即视为未生效。
- 所有金额用整数分（`amount_cents`），不用浮点。
- 更正不修改原事件，只追加 `*_reversal` 事件并在 `reverses` 字段指回原 `event_id`。

## 一、场景一：应收凭证（第 12 章）

### 事件表

| 事件 | 关键字段 | 签名方 | 触发状态迁移 |
|---|---|---|---|
| `trade_evidence_lodged` | `voucher_ref`, `doc_set[]`, `payload_hash`, `invoice_no` | 债权人（供应商） | → 待确权 |
| `debtor_confirmed` | `voucher_ref`, `payer_id`, `amount_cents`, `due_date`, `waives_defence=true`, `payable_to_holder=true` | 债务人（核心企业） | 待确权 → 已确权 |
| `share_transferred` | `voucher_ref`, `from`, `to`, `amount_cents`, `residual_cents`, `underlying_invoice`, `recourse=yes/no` | 转出方 + 受让方 | 已确权 → 已流转（份额拆分） |
| `discounted` | `share_id`, `financier_id`, `amount_cents`, `rate_bp`, `recourse=yes/no` | 持有人 + 资金方 | 已流转 → 已融资 |
| `settlement_scheduled` | `voucher_ref`, `due_date`, `holder_manifest[]` | 平台（按规则） + 债务人确认 | 任意 → 待清付 |
| `settled` | `share_id`, `paid_cents`, `bank_ref` | 付款行回单 + 收款方 | 待清付 → 已清付 |
| `defaulted` | `share_id`, `days_past_due`, `recourse_target` | 持有人 | 待清付 → 已违约 |
| `share_reversed` | `share_id`, `reverses`, `reason_code` | 原转出方 + 原受让方 | 任何非终态 → 已红冲 |

### 状态机

「已流转」是「已确权」的子状态：它只表示份额已经拆过或转过，凭证本身仍处在已确权阶段。第 8 章的 Lab 3 把这个子状态并进了「已确权」（拆分不改变状态，迁移规则不变）。实现时可以二选一，但**不要两套混用**：如果保留「已流转」，`discounted` 的起点必须是它；如果合并，`discounted` 的起点就是「已确权」。

```
        trade_evidence_lodged
                 │
                 ▼
             待确权 ──debtor_confirmed──▶ 已确权
                 │                          │
                 │                    share_transferred（可多次拆分）
                 │                          ▼
                 │                      已流转 ──discounted──▶ 已融资
                 │                          │                     │
                 └──── debtor rejects ──────┴── settlement_scheduled ──┐
                                              ▼                        │
                                           待清付 ──settled──▶ 已清付（终态）
                                              │
                                              └──defaulted──▶ 已违约 ──（追索链）
```

**非法迁移必须有测试**：`待确权 → 已融资` 必须被拒绝（未确权的凭证不能融资）；`已清付 → 已流转` 必须被拒绝（终态不可再转让）。

### 三条不变式

```
Σ 所有 share.amount_cents == voucher.amount_cents          逐笔校验，任何写入前后都必须成立
Σ settled.share 的 paid_cents <= share.amount_cents        不允许超付
已融资份额在清偿前不可再次转让                               share.state != 'financed'
```

## 二、场景二：对账事件（第 15 章）

### 事件表

| 事件 | 关键字段 | 签名方 | 说明 |
|---|---|---|---|
| `order_placed` | `order_id`, `buyer`, `seller`, `amount_cents`, `tax_mode`, `rule_version` | 买方 | 起点，单签即可 |
| `shipped` | `order_id`, `qty`, `carrier`, `dispatched_at` | 发货方 + 承运方 | 双签：承运方确认提货 |
| `received` | `order_id`, `qty_accepted`, `qty_rejected`, `received_at` | 收货方 + 承运方 | 双签：这是「何时算交付」的唯一依据 |
| `returned` | `order_id`, `qty`, `reason_code`, `returned_at` | 买方 + 卖方 | 双签：退货要卖方认 |
| `rebate_allocated` | `period`, `payer`, `bearer`, `amount_cents`, `rule_version` | 补贴方 + 承担方 | 争议最多的一类 |
| `settlement_rule_changed` | `rule_id`, `from_version`, `to_version`, `effective_at`, `approved_by[]` | 全体成员或按章程门槛 | 改口径必须留痕 |
| `invoice_issued` | `order_id`, `invoice_no`, `amount_cents`, `tax_mode` | 开票方 | 与链上金额勾稽 |
| `settled` | `period`, `net_amount_cents`, `bank_ref` | 付款方 + 收款方 | 资金由持牌机构执行 |
| `dispute_opened` / `dispute_resolved` | `event_id`, `evidence[]`, `resolution` | 争议双方 | 争议对象是事件 ID，不是总额 |

### 状态机（单笔事件）

```
   drafted ──sign(双方)──▶ confirmed ──match(规则版本一致)──▶ matched
      │                        │                                │
      │                        └──mismatch──▶ disputed ──▶ resolved(matched | escalated)
      │
      └── voided（未签前可撤）
```

**关键设计**：`received` 事件的 `received_at` 是「交付时点」的唯一真相来源；合同里写「签收后 90 天」时，起算点取这个字段，不取任何一方的 ERP 时间戳。这一个字段就把第 1 章那个「起算点被挪 30 天」的接缝钉死了。

## 三、场景三：MRV 事件（第 18 章）

### 事件表

| 事件 | 关键字段 | 签名方 | 说明 |
|---|---|---|---|
| `meter_registered` | `meter_id`, `type`, `site`, `calibration_cert`, `valid_until` | 企业 + 计量机构 | 器具先行，数据才有主体 |
| `reading_recorded` | `meter_id`, `value`, `unit`, `sampled_at`, `gateway_cert` | IoT 网关（设备证书） | 原始读数，不是月度汇总 |
| `production_recorded` | `batch_id`, `output_qty`, `unit`, `period` | 企业 ERP | 用于算单位产品能耗 |
| `factor_versioned` | `factor_id`, `value`, `unit`, `source`, `valid_from`, `valid_to` | 方法学登记方 | 因子有生效期 |
| `method_versioned` | `method_id`, `standard`, `boundary`, `version` | 方法学登记方 | 核算边界与标准版本 |
| `emission_computed` | `batch_id`, `method_id`, `factor_ids[]`, `result_tco2e`, `inputs_hash` | 企业 | 必须能由 `reading_recorded` 重算 |
| `verified` | `period`, `verifier_id`, `sample_scope[]`, `opinion` | 第三方核查机构 | 含抽样范围，不含「已核实」三个字了事 |
| `certificate_cancelled` | `cert_id`, `quantity`, `cancelled_for` | 登记机构 | 防双重计算 |

### 重算契约（Lab 6 实现）

```
result = Σ (reading × factor) over 该批次覆盖的读数
assert result == emission_computed.result_tco2e   # 不成立则拒绝出报告
assert reading.sampled_at ∈ factor 的生效区间      # 因子用错期即拒
assert meter.calibration.valid_until >= reading.sampled_at  # 器具过期即拒
```

三条断言任一失败，输出 `INSUFFICIENT EVIDENCE` 而不是一个估算值。**链在这件事上的价值不是让数据可信，是让「重算」这件事在任何一方手里都能跑出同一个结果**——而可复现才是被采信的原因。

## 四、三组事件表的共同结构

写完这三组你会发现它们是同一个东西：**一个业务动作 → 一条事件 → 至少两个签名 → 一个只增不改的状态机**。差别只在字段名。这也解释了为什么第 8 章把这些抽象成「状态、事件与份额」三件事：学会一次，三个场景都是它的实例。
