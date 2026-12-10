# Trade trd_1

## 摘要

| 字段 | 值 |
|---|---|
| 状态 | REFUNDED |
| 版本 | 5 |
| 金额 | 12000 USD |
| 状态哈希 | 6de65126cad1361a1bb1651e50d6a9ec7f325b34583adfb5e4a69ddfb9157a75 |

## 状态时间线

| seq | 事件 | actor | 时间 |
|---|---|---|---|
| 1 | TradeProposed | did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9 | 2024-01-01T00:00:00.000000Z |
| 2 | EscrowFunded | did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9 | 2024-01-01T00:00:00.000000Z |
| 3 | DeliverySubmitted | did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww | 2024-01-01T00:00:00.000000Z |
| 4 | VerificationFailed | did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9 | 2024-01-01T00:00:00.000000Z |
| 5 | ArbitrationDecided | did:key:z6MkhVcdx8KznZk87x4JZsqiMMr3FP9BaqDpJzA6zSrSgqRg | 2024-01-01T00:00:00.000000Z |

## 账本流水

| txn | op | 金额 | from -> to |
|---|---|---|---|
| txn_0001 | reserve | 12000 USD | buyer -> escrow |
| txn_0002 | refund | 12000 USD | escrow -> buyer |

## 没有状态机会卡在哪

| 环节 | 没有状态机 | 有 agent-deal |
|---|---|---|
| 状态归属 | 三方各记一份，谁最新没人知道 | 唯一事件流，当前状态 REFUNDED |
| 版本是哪个 | 附件命名 final_v3.zip | manifest aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa（1 个 artifact） |
| 测试过没过 | 卖方口头说过了 | failed: always_fail |
| 钱在哪 | 悬在通道里，靠人肉对账 | escrow 0 USD |
| 争议何时截止 | 没有截止，无限期拖 | 无争议 |
| 谁裁决 | 谁声音大谁赢 | manual |
| 事后复盘 | 聊天记录翻不到 | 5 个事件，state_hash 6de65126cad1361a… |
