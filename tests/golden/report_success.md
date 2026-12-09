# Trade trd_1

## 摘要

| 字段 | 值 |
|---|---|
| 状态 | SETTLED |
| 版本 | 6 |
| 金额 | 12000 USD |
| 状态哈希 | e65bc2cff0fccfd33c9d8a757b6e38de4297007c47ebd8682b4bd73c3b949160 |

## 状态时间线

| seq | 事件 | actor | 时间 |
|---|---|---|---|
| 1 | TradeProposed | did:key:z6Mkj4GWMDNV95uSDogdoUTSNTZTTPc6ik8rA6RFv53YTqk8 | 2024-01-01T00:00:00.000000Z |
| 2 | EscrowFunded | did:key:z6Mkj4GWMDNV95uSDogdoUTSNTZTTPc6ik8rA6RFv53YTqk8 | 2024-01-01T00:00:00.000000Z |
| 3 | DeliverySubmitted | did:key:z6MkpHFupadayZsGd1DhKKKLUT2hD7rB6vMKebP6xRLb9g1i | 2024-01-01T00:00:00.000000Z |
| 4 | EvidenceAttached | did:key:z6Mkj4GWMDNV95uSDogdoUTSNTZTTPc6ik8rA6RFv53YTqk8 | 2024-01-01T00:00:00.000000Z |
| 5 | VerificationPassed | did:key:z6Mkj4GWMDNV95uSDogdoUTSNTZTTPc6ik8rA6RFv53YTqk8 | 2024-01-01T00:00:00.000000Z |
| 6 | SettlementReleased | did:key:z6Mkj4GWMDNV95uSDogdoUTSNTZTTPc6ik8rA6RFv53YTqk8 | 2024-01-01T00:00:00.000000Z |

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
| 事后复盘 | 聊天记录翻不到 | 6 个事件，state_hash e65bc2cff0fccfd3… |
