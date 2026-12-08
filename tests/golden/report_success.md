# Trade trd_1

## 摘要

| 字段 | 值 |
|---|---|
| 状态 | SETTLED |
| 版本 | 6 |
| 金额 | 12000 USD |
| 状态哈希 | e7a3d10bdb422ef530b7847cd002bcb752de5cf36a4b9ae5c31468e168ff66e5 |

## 状态时间线

| seq | 事件 | actor | 时间 |
|---|---|---|---|
| 1 | TradeProposed | agent://buyer | 2024-01-01T00:00:00.000000Z |
| 2 | EscrowFunded | agent://buyer | 2024-01-01T00:00:00.000000Z |
| 3 | DeliverySubmitted | agent://seller | 2024-01-01T00:00:00.000000Z |
| 4 | EvidenceAttached | agent://buyer | 2024-01-01T00:00:00.000000Z |
| 5 | VerificationPassed | agent://buyer | 2024-01-01T00:00:00.000000Z |
| 6 | SettlementReleased | agent://buyer | 2024-01-01T00:00:00.000000Z |

## 账本流水

| txn | op | 金额 | from -> to |
|---|---|---|---|
| txn_0001 | reserve | 12000 USD | buyer -> escrow |
| txn_0002 | release | 12000 USD | escrow -> seller |

## 没有状态机会卡在哪

| 环节 | 没有状态机 | 有 agent-deal |
|---|---|---|
| 状态归属 | 三方各记一份，谁最新没人知道 | 唯一事件流，当前状态 SETTLED |
| 版本是哪个 | 附件命名 final_v3.zip | manifest aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa（1 个 artifact） |
| 测试过没过 | 卖方口头说过了 | passed |
| 钱在哪 | 悬在通道里，靠人肉对账 | escrow 0 USD |
| 争议何时截止 | 没有截止，无限期拖 | 无争议 |
| 谁裁决 | 谁声音大谁赢 | 无裁决 |
| 事后复盘 | 聊天记录翻不到 | 6 个事件，state_hash e7a3d10bdb422ef5… |
