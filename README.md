# agent-deal

> 面向 Agent 之间交易的可验证托管与争议解决**状态机**。
> 它不搬钱、不建链、不养 Agent，只回答一件事：**这笔交易现在处于什么状态、凭什么是这个状态、谁有权让它往前走。**

版本 `0.1.0` · 状态：**P0–P7 已实现**（状态机 / 事件存储 / 证据 / 账本 / 策略 / 引擎 / CLI / demo）

---

## 它不是什么（Non-goals，按重要性排序）

| 不做 | 说明 |
|---|---|
| ❌ **真实资金** | 没有真实账户，没有法币结算。默认（且唯一）实现是 `MockLedger`，只记流水。 |
| ❌ **支付通道** | 不实现 x402 / 卡组织 / 银行 / 钱包。付款"发生没发生"由事件记录，不由此库执行。 |
| ❌ **区块链** | 没有代币、没有共识、没有智能合约。哈希链只用于发现本地篡改，见 [SECURITY.md](SECURITY.md)。 |
| ❌ **UI** | 没有前端、没有 Dashboard、没有 HTTP 服务。 |
| ❌ **Agent 运行时** | 不调度模型、不编排 prompt、不注册 tool。拿它当 Agent 框架是误用。 |
| ❌ **LLM 调用** | 库内零网络调用。裁决与验证都是普通 Python 对象。 |
| ❌ **复杂权限系统** | 只有 buyer / seller / arbiter / system 四个最小角色，不做 RBAC / 签名 / 不可否认性。 |

**一句话边界**：本项目的输出是**状态与证据**，不是**资金**。

## 它是什么

1. 一笔 Agent 交易的完整生命周期：`PROPOSED → ESCROWED → DELIVERED → VERIFIED → SETTLED`，失败分支进 `DISPUTED`，由 Arbiter 输出 `release / refund / split`。
2. 事件溯源：所有变化写成 `TradeEvent`，当前状态由 `replay()` 计算，没有任何可以直接改写的状态字段。
3. 可插拔的 `VerificationPredicate`、`Arbiter`、`Ledger`；证据不可变、内容寻址、带 sha256。

支付层解决的是"怎么付"，本项目解决的是"**付了之后，这笔交易算不算完成**"。

## 与相邻项目的差异化

| 相邻项目 | 它解决什么 | agent-deal 解决什么 | 边界 |
|---|---|---|---|
| **x402 / AP2**（支付层） | "怎么付"：把付款指令 / 凭证在 Agent 之间传递 | "付了之后这笔交易算不算完成"：状态、证据、争议 | 不实现付款，只记录付款事件 |
| **OpenClaw**（Agent 运行时） | 跑 Agent：调度模型、工具、会话 | 托管交易：验证交付物、裁决争议 | 不运行 Agent，不调 LLM |
| **区块链托管** | 链上共识 + 智能合约强制执行 | 链下哈希链 + 可插拔裁决者 | 哈希链只*发现*篡改，不等于不可篡改 |

## 现在的实现进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0 | 包骨架、错误层级、可注入时钟、canonical JSON、哈希链、CI | ✅ |
| P1 | 领域模型、事件信封、状态机转换表、守卫、纯函数 replay | ✅ 本仓库当前版本 |
| P2 | SQLite 事件存储、幂等日志、乐观并发、哈希链校验 | ✅ |
| P3 | 证据存储（CAS）、MockLedger、schema 迁移机制 | ✅ |
| P4 | 策略层：VerificationPredicate / Arbiter / PolicyRegistry | ✅ |
| P5 | 命令引擎：TradeEngine + tick 驱动器 + repair | ✅ |
| P6 | CLI：argparse 零依赖、JSON envelope、audit/report | ✅ |
| P7 | demo + 报告 + fixtures + 退出码脚本 | ✅ |
| P8 | 文档与 0.1.0 | ⬜ 未实现 |

### 当前进度：领域内核（P1）+ 事件存储（P2）+ 证据与账本（P3）+ 策略（P4）+ 引擎（P5）+ CLI（P6）+ demo（P7）

纯领域内核，零 I/O，零运行时依赖：

- **8 个状态 / 12 条转换边 / 10 类事件**；`EvidenceAttached` 是事实事件（5 个非终态下可追加，不换状态）。
- `replay(events, until_seq=None)` 只依赖事件流：不读时钟、不碰账本、不访问磁盘；空事件流抛 `EventStreamError("empty")` 而不是伪造初始状态。
- `TradeView.state_hash` 由确定性投影派生（构造时重算，不能注入），两次 replay 必然同哈希。
- 守卫以事件自身的 `created_at` 作为判定时刻，所以争议窗口 `ends_at-1µs / ends_at / +1µs` 三连是确定性的。
- 事件存储是 SQLite（标准库），`events` 表只有 INSERT：`seq` 在 `BEGIN IMMEDIATE` 里分配，`UNIQUE(trade_id, seq)` 兜底，`(trade_id, idempotency_key)` 一行命令日志保证重试零副作用。
- `verify_chain` 只用列和 `canonical_payload` 重算哈希，**不调用** `from_dict`——被校验的负载不能先被信任地解码一遍。
- 证据是内容寻址（`cas/<ab>/<digest>`），写一次、读时重算哈希；`MockLedger` 的 escrow 桶保证 `released + refunded <= reserved`。
- 策略层把「验证」和「裁决」做成可插拔协议：`VerificationPredicate` / `Arbiter`，注册表按 `(name, version)` 建键；`infrastructure_error` 把「谓词崩溃」和「交付物不合格」分开。
- 引擎是唯一写入口：守卫 → 谓词/仲裁者 → 契约校验 → `Ledger`（幂等）→ append 事件（内联 `txn_id`）；`tick` 驱动器把超时合成具体命令。
- CLI（`python -m agent_deal`）是薄壳：所有写命令委托给引擎，`--json` 输出字节稳定的 envelope，`audit` 做链校验 + 证据校验 + 账本对账。
- `machine/`、`store/`、`evidence/`、`ledger/`、`policies/`、`engine/`、`cli/`、`demo/` 语句 + 分支覆盖率 **100%**（`pytest --cov=agent_deal.machine --cov=agent_deal.store --cov=agent_deal.evidence --cov=agent_deal.ledger --cov=agent_deal.policies --cov=agent_deal.engine --cov=agent_deal.cli --cov=agent_deal.demo --cov-fail-under=95`）。

## Demo

```bash
python -m agent_deal demo            # 四个剧本一次跑完
python -m agent_deal demo --scenario timeout
```

四个剧本都通过真实 CLI（`python -m agent_deal ... --json`）驱动，结尾 `audit --all` 做整库体检：

- `success`：good_repo 交付 → verify 通过 → settle。
- `dispute-refund`：bad_repo 交付 → verify 失败自动 DISPUTED → 双方各提交证据 → arbitrate refund。
- `dispute-split`：同上，arbitrate split 4000bps。
- `timeout`：`--delivery-timeout 60` → 时钟推进 61s → tick 触发 cancel。

真实输出摘要（`python -m agent_deal demo --scenario timeout`）：

```
=== scenario: timeout ===
  propose        status=PROPOSED
  fund           status=ESCROWED reserved_minor=12000 released_minor=0 refunded_minor=0
  tick           tick -> 1 result(s)
  ledger         txn_0001 reserve 12000 USD buyer -> escrow
  ledger         txn_0002 refund 12000 USD escrow -> buyer
  audit          trd_1: chain_ok=True evidence_ok=True ledger_ok=True
  audit          1 trade(s), 1 healthy, 0 anomalous
```

## Report

```bash
python -m agent_deal report --trade-id trd_1 --format markdown   # 默认 markdown
python -m agent_deal report --trade-id trd_1 --format json       # 结构化数据
```

markdown 输出 = 摘要表 + 状态时间线 + 账本流水 + 「没有状态机会卡在哪」七行对比表：

```markdown
# Trade trd_1

## 摘要

| 字段 | 值 |
|---|---|
| 状态 | SETTLED |
| 版本 | 6 |
| 金额 | 12000 USD |
| 状态哈希 | … |

## 状态时间线

| seq | 事件 | actor | 时间 |
|---|---|---|---|
| 1 | TradeProposed | agent://buyer | 2024-01-01T00:00:00.000000Z |
| 2 | EscrowFunded | agent://buyer | 2024-01-01T00:00:00.000000Z |
…

## 账本流水

| txn | op | 金额 | from -> to |
|---|---|---|---|
| txn_0001 | reserve | 12000 USD | buyer -> escrow |
…

## 没有状态机会卡在哪

| 环节 | 没有状态机 | 有 agent-deal |
|---|---|---|
| 状态归属 | 三方各记一份，谁最新没人知道 | 唯一事件流，当前状态 SETTLED |
…
```

## 退出码

| 退出码 | 含义 | 触发 |
|---|---|---|
| 0 | 成功 | 命令完成 |
| 2 | 守卫拒绝 / 参数错误 | 角色不对、窗口关闭、缺参数 |
| 3 | 完整性失败 | 链校验失败、证据 sha256 不符 |
| 4 | 幂等冲突 | 同一 `--command-id` 指纹不同 |
| 5 | 并发冲突 | 期望版本与当前版本不一致 |
| 6 | 谓词基础设施错误 | 谓词崩溃 / 超时（不是"交付物不合格"） |
| 10 | 未分类的 `AgentDealError` | 兜底（如非法状态转换） |
| 1 | **不使用** | 无"不兼容"语义，见 `scripts/check_exit_codes.sh` |

`scripts/check_exit_codes.sh` 用真实 CLI 逐条断言上面七个码（1 不适用，注释说明）。

## 权威数据

`events` 表是**唯一权威数据**：状态一律由它 replay 得出，状态机不接受直接改写状态。

- 账本是**派生视图**：`MockLedger` 是内存态，进程重启即丢；需要时用 `repair_ledger_from_events` 从事件流重建，重建结果必须与真实流水逐字段一致（`audit` 每次都会这么做）。
- CLI 每个命令独立进程，因此 `_build` 在跑命令前先 `repair_ledger_from_events` 把账本从事件流重建——这是 P5「Ledger 先写」决定的直接后果。
- 哈希链只能**发现**篡改（`audit --all` 报 `chain_ok=false`），不能阻止能重写整个库的人。

### 窗口默认值

`propose` 的四个窗口标志（秒）：

| 标志 | 默认值 | 含义 |
|---|---|---|
| `--dispute-window` | 86400 | 交付后争议窗口（24h） |
| `--delivery-timeout` | 86400 | 交付截止（propose 起 24h） |
| `--verification-timeout` | 259200 | 交付后验证截止（72h） |
| `--settlement-timeout` | 259200 | 验证后清算截止（72h） |

`arbitration_timeout` 不暴露，固定 72h。

> `--delivery-timeout` 会被转换成 `delivery_deadline = now + timeout`；deadline 在 propose 时**固化**，所以 `fund` 要尽快，否则 deadline 会提前到期。这是有意的保守设计。

## 状态机

```mermaid
stateDiagram-v2
    direction LR
    [*] --> PROPOSED : TradeProposed
    PROPOSED --> ESCROWED : EscrowFunded
    PROPOSED --> CANCELLED : TradeCancelled
    ESCROWED --> DELIVERED : DeliverySubmitted
    ESCROWED --> CANCELLED : TradeCancelled / 交付超时
    DELIVERED --> VERIFIED : VerificationPassed
    DELIVERED --> DISPUTED : VerificationFailed
    DELIVERED --> DISPUTED : DisputeOpened（争议窗口内）
    DELIVERED --> CANCELLED : TradeCancelled（双方同意）
    VERIFIED --> SETTLED : SettlementReleased
    DISPUTED --> SETTLED : ArbitrationDecided（release / split）
    DISPUTED --> REFUNDED : ArbitrationDecided（refund）
    SETTLED --> [*]
    REFUNDED --> [*]
    CANCELLED --> [*]
```

设计全文见 [DESIGN.md](DESIGN.md)，含事件目录、转换表、定价与拆分取整规则、测试清单与任务分解。

## 快速开始

```bash
cd agent-deal
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python -m pytest -q
python -m pytest -q --cov=agent_deal.machine --cov=agent_deal.store --cov=agent_deal.evidence --cov=agent_deal.ledger --cov=agent_deal.policies --cov=agent_deal.engine --cov=agent_deal.cli --cov=agent_deal.demo --cov-fail-under=95
ruff check .
mypy src
bash scripts/check_exit_codes.sh
```

P0 唯一能"跑"的代码是基础设施层，例如：

```python
from datetime import UTC, datetime, timedelta

from agent_deal import FakeClock, canonical_json, event_hash, GENESIS_PREV_HASH

clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
clock.advance(timedelta(hours=24))

print(canonical_json({"amount_minor": 12000, "currency": "USD"}))
# b'{"amount_minor":12000,"currency":"USD"}'

print(event_hash({"event_id": "evt_1", "seq": 1, "prev_hash": GENESIS_PREV_HASH}))
```

`canonical_json` 会拒绝浮点金额（`12.0`）和非有限数（`NaN`/`Infinity`）——钱必须是最小单位整数，这一条从哈希层就开始守。

## 项目布局

```
agent-deal/
├── pyproject.toml          # hatchling，零运行时依赖
├── DESIGN.md               # 设计文档（评审稿）
├── SECURITY.md             # 安全模型与已知限制
├── src/agent_deal/
│   ├── errors.py           # 异常层级
│   ├── clock.py            # Clock / SystemClock / FakeClock
│   ├── canonical.py        # canonical_json：排序、无空格、拒绝 float
│   ├── hashing.py          # sha256_hex / event_hash
│   ├── models/             # 枚举、Actor、Amount、TradeTerms、TradeView
│   ├── events/             # 10 类 payload、事件信封、哈希链
│   ├── machine/            # 转换表、守卫、replay
│   ├── store/              # SQLite 事件存储 + 迁移
│   ├── evidence/           # 内容寻址证据存储
│   ├── ledger/             # MockLedger + 对账
│   ├── policies/           # VerificationPredicate / Arbiter / Registry
│   ├── engine/             # TradeEngine、tick、repair
│   ├── cli/main.py         # argparse 子命令、退出码、JSON envelope
│   └── demo.py             # 四个 demo 剧本（subprocess 驱动真实 CLI）
├── tests/                  # 667 例（含 golden 快照）
│   └── golden/             # success/dispute/split/timeout + report markdown
├── fixtures/
│   ├── good_repo/          # 全绿交付物（test_report: 0/5）
│   └── bad_repo/           # 2 个真实失败用例（test_report: 2/5）
├── examples/
│   ├── demo.py             # 薄包装：python examples/demo.py
│   └── expected_hashes.json# fixtures 的真实 sha256，demo 断言用
└── scripts/
    └── check_exit_codes.sh # 真实 CLI 断言 7 个退出码（1 不适用）
```

## 安全

**先读这条**：[SECURITY.md](SECURITY.md)。

- 哈希链只能**发现**篡改，不能阻止能重写整个 SQLite 文件的人——它不是区块链。
- `PytestPredicate`（在交付目录里真的跑测试）**默认禁用**，因为它等于执行被交付的代码；开启必须显式 `allow_code_execution=True`。
- 本项目不处理真实资金，也不提供合规能力。

## 路线图

`P0 骨架 → P1 领域内核 → P2 事件存储 → P3 证据+账本 → P4 策略 → P5 引擎 → P6 CLI → P7 demo+报告 → P8 文档与 0.1.0`（**已完成，0.1.0**）

每个阶段以测试组全绿 + 覆盖率为准入门槛，不是一个笼统的"写完了"。

## 许可

Apache-2.0（见 [LICENSE](LICENSE)）。
