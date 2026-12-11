# agent-deal 设计文档 v0.1（评审稿）

> 状态：**Draft for review**。本文只定义契约与边界，不包含实现代码。
> 确认后按 §21 的阶段推进；未确认前不写业务代码。
> 文档自身即第一个交付物；实现阶段的分支为 `feat/01-core` … `feat/08-release`。

---

## 0. 一句话

**agent-deal 是一笔 Agent 交易的完整生命周期状态机：托管、交付、验证、争议、裁决、清算。
它不搬钱、不建链、不养 Agent，只保证"这笔交易现在到底处于什么状态、凭什么是这个状态、谁有权让它往前走"可以被审计和重放。**

## 0.1 为什么不是又一个支付层

| 能力 | x402 类支付协议 | Agent 框架的 tool 调用 | agent-deal |
|---|---|---|---|
| 付款指令 | ✅ 是核心 | ❌ 不管 | ✅（MockLedger，只记账） |
| 交付物是什么、哈希多少 | ❌ | ❌ | ✅ Evidence + sha256 |
| 交付是否合格 | ❌ | ❌ | ✅ VerificationPredicate（可插拔） |
| 不合格怎么办 | ❌ 钱已出 | ❌ | ✅ DISPUTED 状态 + 证据窗口 |
| 谁裁决、裁决记录在哪 | ❌ | ❌ | ✅ Arbiter + ArbitrationDecided 事件 |
| 争议中资金在哪 | ❓ 取决于通道 | ❌ | ✅ escrow 账户，事件可查 |
| 事后能不能重放"当时为什么这么判" | ❌ | ❌ | ✅ 事件溯源 + 哈希链 + `replay --until` |
| 超时怎么处理 | ❌ | ❌ | ✅ 显式 `tick`，沉默即升级 |

一句话差异：**别人解决"怎么付"，本项目解决"付了之后这笔交易算不算完成"。**

## 0.2 命名

| 候选 | 评价 |
|---|---|
| **agent-deal**（推荐保留） | 短、可读、PyPI 上 `agent-deal` / `agent_deal` 同名，语义直白 |
| escrowmachine | 太窄，暗示只做托管 |
| dealstate | 好念，但 `state` 撞名严重 |
| tradewitness | 突出"见证"，弱化状态机 |

结论：dist 名 `agent-deal`，import 名 `agent_deal`，CLI 入口 `agent-deal`。README 里保留一句 "formerly / aka" 便于改名。

---

## 1. 边界

### 1.1 做（MVP）

- Python 3.11+ 纯标准库实现的库 + CLI demo，**零运行时依赖**。
- 事件溯源（SQLite append-only）+ replay 派生状态。
- 8 状态交易状态机，非法转换抛 `InvalidTransition`。
- 可插拔 `VerificationPredicate` / `Arbiter` / `Ledger`。
- 不可变证据 + sha256 内容寻址 + 完整性校验。
- 可注入时钟；争议窗口 / 交付超时 / 仲裁超时全覆盖。
- 命令幂等键（重复提交零副作用）。
- 审计命令：哈希链校验、证据校验、账本对账、replay 一致性。
- 两个 demo 场景 + 一份"没有状态机会卡在哪"的对比报告。

### 1.2 不做（写进 README 的 Non-Goals）

- ❌ 真实资金 / 真实支付通道 / 法币通道 / 退款到银行卡。
- ❌ 区块链、代币、智能合约、共识。
- ❌ Web UI、Dashboard、任何前端。
- ❌ Agent 运行时、prompt 编排、LLM 调用、工具调度。
- ❌ 复杂权限系统（只做最小角色校验：buyer / seller / arbiter / system）。
- ❌ 分布式调度、消息队列、多租户 SaaS。
- ❌ 合规（KYC/AML/税务）。金额只用整数最小单位记账。

### 1.3 一句话划线

> 本项目的输出是**状态与证据**，不是**资金**。所有资金动作只写进 MockLedger 的流水表。

---

## 2. 设计原则（实现时的裁判规则）

| # | 原则 | 落地方式 |
|---|---|---|
| P1 | **事件是唯一事实源** | 只有 `events` 表可写；`TradeState` 由 `replay()` 计算，frozen dataclass，无 setter；任何"改状态"必须先产生事件 |
| P2 | **时间不产生隐式状态** | `replay` 是纯函数，不读系统时钟；超时由显式 `tick` 命令检查 `clock.now()` 后发出具体转换事件 |
| P3 | **决策与执行分离** | Predicate / Arbiter 是纯函数，只拿到只读视图，返回值不落库；写事件、动账本由 Engine 统一执行 |
| P4 | **钱只跟着事件动** | 每一次 `reserve/release/refund` 的 `ledger_txn_id` 都写进事件 payload；replay 绝不调用 Ledger |
| P5 | **一切可重放** | 给定 DB 或事件 JSON，同一份代码必须得到逐字节相同的 `TradeState`（含 `state_hash`） |
| P6 | **沉默即升级** | 超时默认把交易推向"需要裁决"（DISPUTED→退款 / DELIVERED→escalate），绝不静默放款；唯一例外是 VERIFIED 后的卖方保护窗口 |
| P7 | **整数钱** | 金额是 `int` 最小单位 + 3 字母货币码；禁止 float、禁止 Decimal 入事件 |
| P8 | **能嵌入** | 库形态优先，CLI 只是 demo；无全局状态，所有依赖构造注入 |

---

## 3. 架构

```mermaid
flowchart LR
    subgraph 入口
        CLI["CLI<br/>agent-deal"]
        LIB["嵌入方<br/>import agent_deal"]
    end
    subgraph 核心
        ENG["DealEngine<br/>命令 → 守卫 → 事件"]
        MACH["machine<br/>转换表 / replay / guards"]
        POL["policies<br/>Predicate / Arbiter registry"]
        AUD["audit<br/>哈希链 / 证据 / 对账"]
    end
    subgraph 插件接口（Protocol）
        VP["VerificationPredicate"]
        AR["Arbiter"]
        LG["Ledger"]
        CLK["Clock"]
    end
    subgraph 适配器
        SQL[("SQLite<br/>event store")]
        EV[("EvidenceStore<br/>cas/sha256")]
        ML["MockLedger"]
        SC["SystemClock / ManualClock"]
    end
    CLI --> ENG
    LIB --> ENG
    ENG --> MACH
    ENG --> POL
    ENG --> AUD
    POL -.依赖注入.-> VP
    POL -.依赖注入.-> AR
    ENG -.依赖注入.-> LG
    ENG -.依赖注入.-> CLK
    ENG --> SQL
    ENG --> EV
    LG --- ML
    CLK --- SC
```

分层规则（用 import linter 或 ruff 的 TID 规则约束）：

```
cli → engine → machine/audit → policies/store/ledger/evidence → models/errors/clock
```
反向 import 一律禁止；`models` 层不允许 import `store`，保证谓词拿不到数据库。

### 3.1 成功路径时序

```mermaid
sequenceDiagram
    participant B as 买方 Agent
    participant E as DealEngine
    participant S as TradeStore
    participant L as MockLedger
    participant V as TestReportPredicate
    B->>E: propose(...) idem=k-propose
    E->>S: append TradeProposed
    B->>E: fund(...) idem=k-fund
    E->>L: reserve(trade_id, 12000, USD)
    E->>S: append EscrowFunded{ledger_txn_id}
    Note over B: 卖方 Agent 交付
    participant SE as 卖方 Agent
    SE->>E: deliver(commit, artifacts) idem=k-deliver
    E->>S: append DeliverySubmitted
    SE->>E: evidence add(test_report)
    B->>E: verify() idem=k-verify
    E->>V: verify(trade_view, delivery, evidence)
    V-->>E: VerificationResult(passed=True, refs=[...])
    E->>S: append VerificationPassed
    B->>E: settle() idem=k-settle
    E->>L: release(trade_id, 12000, USD)
    E->>S: append SettlementReleased{ledger_txn_id}
    Note over S: replay → SETTLED
```

### 3.2 争议路径时序

```mermaid
sequenceDiagram
    participant B as 买方 Agent
    participant E as DealEngine
    participant A as Arbiter
    participant L as MockLedger
    B->>E: verify() idem=k-verify
    E->>S: append VerificationFailed{failures=2, refs}
    Note over E: 状态 → DISPUTED（不等买方手动 dispute）
    B->>E: evidence add(log, test_report)
    participant SE as 卖方 Agent
    SE->>E: evidence add(rebuttal)
    Note over E: tick() 到期 → 仲裁超时默认退款（若 arbiter 未决定）
    B->>E: arbitrate(action=refund, reason=...)
    E->>A: resolve(trade_view, dispute, evidence)
    A-->>E: ArbitrationDecision(action=REFUND)
    E->>L: refund(trade_id, 12000, USD)
    E->>S: append ArbitrationDecided{action=refund, ledger_txn_id}
    Note over E: replay → REFUNDED
```

---

## 4. 领域模型

所有模型都是 `@dataclass(frozen=True, slots=True)`，集合一律用 `tuple`，`metadata` 用 `MappingProxyType` 包裹的 canonical dict。序列化统一走 `to_canonical_json()`。

### 4.1 基础类型

| 类型 | 定义 | 约束 |
|---|---|---|
| `MinorUnits` | `NewType("MinorUnits", int)` | `> 0`（退款/零额在 ledger 层用 0 表示"无操作"） |
| `Currency` | `NewType("Currency", str)` | `^[A-Z]{3}$`，大写规范化，不做汇率 |
| `Amount` | `frozen dataclass(minor: int, currency: str)` | `minor >= 0`；算术只允许同币种 |
| `Actor` | `frozen dataclass(role: Role, agent_id: str)` | `agent_id` 形如 `agent://buyer-codex`，仅字符串 |
| `Role` | `Enum`: `BUYER, SELLER, ARBITER, SYSTEM` | |
| `TradeId` / `EventId` / `EvidenceId` / `DeliveryId` / `DisputeId` | `NewType(str)` | `prefix_uuid7` 形态：`trd_0192...`，宽度固定便于日志排序 |
| `Timestamp` | `datetime`（UTC、aware、微秒精度） | 禁止 naive datetime，构造时校验 |

### 4.2 交易与条款

```python
@dataclass(frozen=True, slots=True)
class TradeTerms:
    title: str                      # 1..200
    description: str                # 0..4000
    amount: Amount                  # 托管总额
    delivery_deadline: Timestamp | None
    dispute_window: timedelta       # 交付后争议窗口，默认 24h
    verification_timeout: timedelta # 交付后无人验证 → escalate，默认 = dispute_window
    settlement_timeout: timedelta   # VERIFIED 后无人清算 → 强制放款，默认 72h
    arbitration_timeout: timedelta  # DISPUTED 后无人裁决 → 默认决策，默认 72h
    verification_policy: PolicyRef  # {name, version, config}
    arbitration_policy: PolicyRef
    required_evidence_kinds: tuple[str, ...]  # 交付时必须齐备的证据种类
    metadata: Mapping[str, Any]
```

```python
@dataclass(frozen=True, slots=True)
class PolicyRef:
    name: str        # registry key，如 "tests.report" / "fixed.refund"
    version: str     # 语义化版本，写入事件，保证未来 replay 可解释
    config: Mapping[str, Any]
```

> 为什么把 `PolicyRef` 存进事件而不是只存 policy 对象：**replay 必须能在不看当前代码的情况下解释"当时用的是哪条规则"**。policy 的 `name+version` 和 `config` 是交易条款的一部分。

### 4.3 交付物

```python
@dataclass(frozen=True, slots=True)
class ArtifactRef:
    path: str            # 相对路径，禁止 ".." 与绝对路径（路径穿越守卫）
    sha256: str          # 64 hex lower
    size_bytes: int
    media_type: str | None

@dataclass(frozen=True, slots=True)
class Delivery:
    delivery_id: DeliveryId
    submitted_by: Actor
    commit: str | None                  # 如 git sha，可为空
    summary: str
    artifacts: tuple[ArtifactRef, ...]
    manifest_sha256: str                # canonical(artifacts) 的 sha256，便于一句话比对
    evidence_refs: tuple[EvidenceId, ...]
    submitted_at: Timestamp
```

### 4.4 证据

```python
@dataclass(frozen=True, slots=True)
class Evidence:
    evidence_id: EvidenceId
    trade_id: TradeId
    kind: str                        # test_report | commit | bundle | log | transcript | attestation | rebuttal
    sha256: str                      # 内容哈希，唯一真相
    uri: str                         # cas://sha256/ab/abcdef... 默认；也允许 file:// / https:// 只做引用
    media_type: str
    size_bytes: int
    submitted_by: Actor
    description: str
    created_at: Timestamp
    metadata: Mapping[str, Any]
```

不可变的四道锁：

1. `frozen=True` + `slots=True` → 改字段直接 `FrozenInstanceError`。
2. 内容落 CAS：`<root>/sha256/<前2位>/<hash>`，`O_EXCL` 写入，已存在则校验后复用（write-once）。
3. 写入前**先算哈希再落盘**，读取时**重新算哈希**，不一致抛 `EvidenceIntegrityError`。
4. 事件里只放 `evidence_id + sha256 + kind`，永远不放正文；正文不可变，引用可复核。

### 4.5 争议与裁决

```python
@dataclass(frozen=True, slots=True)
class Dispute:
    dispute_id: DisputeId
    opened_by: Actor
    reason_code: str            # not_delivered | wrong_artifact | tests_failed | scope_mismatch | other
    claim: str                  # 买方主张
    evidence_refs: tuple[EvidenceId, ...]
    opened_at: Timestamp
    deadline: Timestamp         # opened_at + arbitration_timeout

class ArbitrationAction(str, Enum):
    RELEASE = "release"     # 全额给卖方
    REFUND  = "refund"      # 全额退买方
    SPLIT   = "split"       # 按 seller_bps 拆分（MVP 已支持，见 §14）

@dataclass(frozen=True, slots=True)
class ArbitrationDecision:
    action: ArbitrationAction
    reason: str
    seller_bps: int | None              # action=SPLIT 时必填，0..10000
    metadata: Mapping[str, Any]
    decided_by: str                     # arbiter name，如 "manual" / "evidence.weight"
```

### 4.6 谓词结果

```python
@dataclass(frozen=True, slots=True)
class VerificationResult:
    passed: bool
    reason: str | None                 # passed=False 时给出人类可读原因
    evidence_refs: tuple[EvidenceId, ...]   # 判定依据（必须能在 store 中解析到）
    metadata: Mapping[str, Any]        # 如 {"failed_tests": ["test_x"], "duration_ms": 812}
```

### 4.7 派生状态（replay 的唯一产物）

```python
@dataclass(frozen=True, slots=True)
class TradeState:
    trade_id: TradeId
    status: TradeStatus            # 8 状态枚举
    terms: TradeTerms
    buyer: Actor
    seller: Actor
    delivery: Delivery | None
    dispute: Dispute | None
    verification: VerificationRecord | None
    arbitration: ArbitrationRecord | None
    evidence_refs: tuple[EvidenceId, ...]     # 按提交顺序
    ledger_refs: tuple[str, ...]              # 按发生顺序
    reserved_minor: int
    released_minor: int
    refunded_minor: int
    outcome: str | None            # release | refund | split | cancelled | None
    created_at: Timestamp
    updated_at: Timestamp
    version: int                   # == len(events)，乐观并发用
    last_event_hash: str           # 哈希链尾，审计用
    state_hash: str                # canonical(state_without_hash) 的 sha256，replay 一致性用
```

**只读视图**：`TradeView` 是 `TradeState` 的子集投影（去掉 policy 对象、去掉 metadata 中的敏感键），专供 Predicate / Arbiter 使用。谓词签名拿到的是 `TradeView` 而不是 `TradeState`，从类型层面杜绝"谓词顺手改状态"。

### 4.8 其他

```python
@dataclass(frozen=True, slots=True)
class LedgerTxn:
    txn_id: str
    trade_id: TradeId
    kind: Literal["RESERVE", "RELEASE", "REFUND"]
    amount: Amount
    account_from: str       # buyer | escrow | seller
    account_to: str
    idempotency_key: str
    created_at: Timestamp

@dataclass(frozen=True, slots=True)
class EscrowBalance:
    reserved: int
    released: int
    refunded: int
    remaining: int          # reserved - released - refunded，必须 >= 0

@dataclass(frozen=True, slots=True)
class CommandEnvelope:
    command_id: str
    kind: CommandKind
    trade_id: TradeId | None      # propose 时为空
    actor: Actor
    idempotency_key: str
    expected_version: int | None  # 乐观并发，可选
    payload: Mapping[str, Any]
    issued_at: Timestamp

@dataclass(frozen=True, slots=True)
class CommandResult:
    event_ids: tuple[EventId, ...]
    state: TradeState
    replayed: bool                # True = 命中幂等键，未产生新事件
```

---

## 5. 状态机

### 5.1 图

```mermaid
stateDiagram-v2
    direction LR
    [*] --> PROPOSED : TradeProposed
    PROPOSED --> ESCROWED : EscrowFunded<br/>(ledger.reserve)
    PROPOSED --> CANCELLED : TradeCancelled
    ESCROWED --> DELIVERED : DeliverySubmitted
    ESCROWED --> CANCELLED : TradeCancelled<br/>交付超时 / 双方同意
    DELIVERED --> VERIFIED : VerificationPassed
    DELIVERED --> DISPUTED : VerificationFailed
    DELIVERED --> DISPUTED : DisputeOpened<br/>(争议窗口内)
    DELIVERED --> DISPUTED : 验证超时<br/>escalate
    DELIVERED --> CANCELLED : TradeCancelled<br/>(需双方同意)
    VERIFIED --> SETTLED : SettlementReleased<br/>(release / 清算超时)
    DISPUTED --> SETTLED : ArbitrationDecided<br/>(release / split)
    DISPUTED --> REFUNDED : ArbitrationDecided<br/>(refund / 仲裁超时默认)
    SETTLED --> [*]
    REFUNDED --> [*]
    CANCELLED --> [*]
```

### 5.2 状态表

| 状态 | 含义 | 资金位置 | 终态 | 允许的写事件 |
|---|---|---|---|---|
| `PROPOSED` | 已提议，未托管 | 无 | 否 | `EscrowFunded`, `TradeCancelled`, `EvidenceAttached` |
| `ESCROWED` | 资金已锁定在 escrow | escrow = amount | 否 | `DeliverySubmitted`, `TradeCancelled`, `EvidenceAttached` |
| `DELIVERED` | 卖方已交交付物 | escrow = amount | 否 | `VerificationPassed`, `VerificationFailed`, `DisputeOpened`, `TradeCancelled`, `EvidenceAttached` |
| `VERIFIED` | 验证通过，待清算 | escrow = amount | 否 | `SettlementReleased`, `EvidenceAttached` |
| `DISPUTED` | 争议中，等裁决 | escrow = amount | 否 | `ArbitrationDecided`, `EvidenceAttached` |
| `SETTLED` | 已清算给卖方（含 split） | escrow = 0 | **是** | 无（只读注解类事件也拒绝） |
| `REFUNDED` | 已全额退款买方 | escrow = 0 | **是** | 无 |
| `CANCELLED` | 取消（funded 状态下必已退款） | escrow = 0 | **是** | 无 |

### 5.3 转换表（唯一权威，实现时用数据驱动）

`∅` 表示交易尚未存在。任何不在下表 `(from, event_type, 可选 payload 谓词)` 中的组合 → `InvalidTransition`。

| # | from | 命令 | 事件 | to | 守卫 | 副作用 |
|---|---|---|---|---|---|---|
| T01 | ∅ | `propose` | `TradeProposed` | PROPOSED | 金额>0、货币合法、时限>0、policy 已注册 | 无 |
| T02 | PROPOSED | `fund` | `EscrowFunded` | ESCROWED | 金额/货币与条款一致 | `ledger.reserve` |
| T03 | PROPOSED | `cancel` | `TradeCancelled` | CANCELLED | 无 | 无（未托管） |
| T04 | ESCROWED | `deliver` | `DeliverySubmitted` | DELIVERED | 卖方身份；未过 `delivery_deadline`；必需证据齐备；artifact 路径合法 | 无 |
| T05 | ESCROWED | `cancel` | `TradeCancelled` | CANCELLED | 买方，或（双方同意），或交付超时 | `ledger.refund` 全额 |
| T06 | DELIVERED | `verify` | `VerificationPassed` | VERIFIED | predicate `passed=True` | 无 |
| T07 | DELIVERED | `verify` | `VerificationFailed` | DISPUTED | predicate `passed=False` / 异常 / 超时 | 自动开争议（`dispute` 字段由该事件内联） |
| T08 | DELIVERED | `dispute` | `DisputeOpened` | DISPUTED | `now <= dispute_window_ends_at`（**含等号**） | 无 |
| T09 | DELIVERED | `cancel` | `TradeCancelled` | CANCELLED | 必须双方 actor 同意（见 §5.4） | `ledger.refund` 全额 |
| T10 | VERIFIED | `settle` | `SettlementReleased` | SETTLED | 无 | `ledger.release` 全额 |
| T11 | DISPUTED | `arbitrate` | `ArbitrationDecided` (release) | SETTLED | arbiter 返回 RELEASE | `ledger.release` 全额 |
| T12 | DISPUTED | `arbitrate` | `ArbitrationDecided` (refund) | REFUNDED | arbiter 返回 REFUND | `ledger.refund` 全额 |
| T13 | DISPUTED | `arbitrate` | `ArbitrationDecided` (split) | SETTLED | arbiter 返回 SPLIT 且 `split_enabled` | `ledger.release(部分)` + `ledger.refund(余数)` |
| T14 | DELIVERED | `tick`(verification_timeout) | `VerificationFailed` | DISPUTED | 已过 `verification_deadline` 且无验证记录 | reason=`verification_timeout` |
| T15 | VERIFIED | `tick`(settlement_timeout) | `SettlementReleased` | SETTLED | 已过 `settlement_deadline` | `ledger.release` 全额，`trigger=timeout` |
| T16 | DISPUTED | `tick`(arbitration_timeout) | `ArbitrationDecided` | REFUNDED | 已过 `arbitration_deadline` 且 policy=`refund_buyer` | `ledger.refund` 全额，`decided_by="timeout"` |
| T17 | ESCROWED | `tick`(delivery_timeout) | `TradeCancelled` | CANCELLED | 已过 `delivery_deadline` | `ledger.refund` 全额 |
| — | 其他任意组合 | 任意 | 任意 | — | — | **抛 `InvalidTransition`** |

补充规则：

- **`EvidenceAttached` 不是状态转换**，只追加事实事件；允许状态：`PROPOSED / ESCROWED / DELIVERED / VERIFIED / DISPUTED`，终态拒绝。
- **`tick` 不是事件类型**：它是驱动器，只负责"发现到期 → 合成一个具体命令"，因此转换表里出现的永远是具体事件。
- **`SPLIT` 的终态是 `SETTLED`**，并额外记录 `outcome=split` + `refunded_minor>0`。理由：拆分同样意味着"交易闭合且资金已分配完毕"，与退款是互斥结果；如果引入 `PARTIALLY_SETTLED` 状态，所有下游消费者都要多处理一个终态，收益不抵成本。事件里 `released_minor / refunded_minor / seller_bps` 三个字段已足够还原分配。
- **VERIFIED 后不可取消、不可争议**：验证通过即视为合格，只能走向结算；对买方悔单的防护由 T15 清算超时承担。
- **交付超时后不允许再 `deliver`**：`delivery_deadline` 到期后卖方再交付 → `DeliveryTooLate`（见 §10 错误模型），必须走 `tick` 退款或买方主动 `cancel`。

### 5.4 双方同意取消

最小实现（不引入权限系统）：

`cancel` 在 `ESCROWED` 由买方单方发起即可（钱在托管，未交付，退款无风险）；
在 `DELIVERED` 必须带 `consent: ("buyer", "seller")` 双方 actor 标识，Engine 只校验"字段里同时出现买卖双方 id"，**不做签名**（签名留作未来扩展，文档里明确这是"诚实假设"，不是安全边界）。这条限制写进 README 的"安全声明"：本库不提供不可否认性。

### 5.5 非法转换的失败语义

```python
class InvalidTransition(AgentDealError):
    from_status: TradeStatus
    event_type: str
    reason: str        # "no such edge" | "terminal state" | "unknown trade"
```

- 不做"容错跳过"，不写 `CommandRejected` 事件，不留半状态。
- CLI 退出码 `2`，stderr 打印 `ILLEGAL: DELIVERED --Settle--> (no edge)`，并给出**当前可用命令列表**。

---

## 6. 事件目录

### 6.1 信封

```python
@dataclass(frozen=True, slots=True)
class TradeEvent:
    event_id: EventId
    trade_id: TradeId
    seq: int                  # 每笔交易内 1,2,3...，UNIQUE(trade_id, seq)
    global_seq: int           # 全库单调，仅用于跨交易排序（load_all_events）
    type: str
    payload: Mapping[str, Any]   # 每类事件的固定字段，已校验
    actor: Actor
    idempotency_key: str      # 触发该事件的命令幂等键（审计用）
    command_id: str
    occurred_at: Timestamp    # clock.now() 的业务时间
    recorded_at: Timestamp    # 落库时间（测试里可与 occurred_at 不同）
    schema_version: int       # 事件版本，供 upcast
    prev_hash: str            # 上一事件 hash；创世 = "0"*64
    hash: str                 # sha256 链
```

哈希链：

```
hash = sha256("agent-deal/event/v1" ‖ prev_hash ‖ canonical_json(信封去掉 hash 字段))
```

作用：**防篡改检测**，不是防篡改保证——单机 SQLite 的 DBA 可以整库重写。文档中明确这一区分，避免用户误以为这是区块链。

### 6.2 事件清单（10 个）

| # | type | 目标状态 | 关键字段 | 说明 |
|---|---|---|---|---|
| E01 | `TradeProposed` | PROPOSED | buyer, seller, terms（含全部 PolicyRef）、created_at | 交易诞生 |
| E02 | `EscrowFunded` | ESCROWED | amount, currency, ledger_txn_id, reserved_at | 托管完成 |
| E03 | `TradeCancelled` | CANCELLED | reason, trigger(`buyer`/`mutual`/`timeout`), consent, refund_minor, ledger_txn_id | 取消 |
| E04 | `DeliverySubmitted` | DELIVERED | delivery（含 artifacts、manifest_sha256）、evidence_refs | 交付 |
| E05 | `VerificationPassed` | VERIFIED | predicate(name,version), result, duration_ms, evidence_refs | 验证通过 |
| E06 | `VerificationFailed` | DISPUTED | 同上 + reason_code 映射 + 内联 dispute(dispute_id, opened_at, deadline) | 验证失败 / 验证超时 escalate |
| E07 | `DisputeOpened` | DISPUTED | dispute_id, opened_by, reason_code, claim, evidence_refs, deadline | 买方主动争议 |
| E08 | `EvidenceAttached` | （不变） | evidence_id, sha256, kind, uri, size, submitted_by, description | 证据上链（事实事件） |
| E09 | `SettlementReleased` | SETTLED | ledger_txn_id, released_minor, trigger(`verification`/`timeout`) | 清算给卖方 |
| E10 | `ArbitrationDecided` | SETTLED / REFUNDED | action, reason, decided_by, seller_bps?, released_minor, refunded_minor, ledger_txn_ids, trigger(`arbiter`/`timeout`), evidence_refs | 裁决 |

设计取舍说明：

- **不设 `VerificationAttempted`**：一次验证必然有结果（pass/fail/异常/超时），异常与超时都归为 fail，避免"尝试了但没结论"的中间态。
- **不设单独的 `FundsReleased` 事实事件**：金额与 `ledger_txn_id` 直接内联在 `SettlementReleased` / `ArbitrationDecided` / `TradeCancelled` 里，减少事件数，账本对账时以事件为准。
- **`verification` 失败自动进 DISPUTED**（T07）：买方不需要再点一次"我要争议"，因为失败本身就是争议的充分条件；省掉一次可能被忘记的调用。

### 6.3 示例 payload

```json
{
  "type": "TradeProposed",
  "payload": {
    "buyer":  {"role": "BUYER",  "agent_id": "agent://buyer-codex"},
    "seller": {"role": "SELLER", "agent_id": "agent://seller-dev"},
    "terms": {
      "title": "implement rate-limiter module",
      "amount": {"minor": 12000, "currency": "USD"},
      "delivery_deadline": "2026-12-08T12:00:00.000000Z",
      "dispute_window": "PT24H",
      "verification_policy": {"name": "tests.report", "version": "1.0.0",
        "config": {"required_tests": ["test_limiter.py"], "max_failures": 0}},
      "arbitration_policy": {"name": "evidence.weight", "version": "1.0.0", "config": {}},
      "required_evidence_kinds": ["test_report"]
    }
  }
}
```

```json
{
  "type": "ArbitrationDecided",
  "payload": {
    "action": "refund",
    "reason": "delivered commit has 2 failing tests in the required suite; seller rebuttal does not address failures",
    "decided_by": "evidence.weight",
    "trigger": "arbiter",
    "released_minor": 0,
    "refunded_minor": 12000,
    "ledger_txn_ids": ["txn_0192a...e3"],
    "evidence_refs": ["evd_0192...01", "evd_0192...02"]
  }
}
```

---

## 7. 时间与超时

```python
class Clock(Protocol):
    def now(self) -> Timestamp: ...

class SystemClock:        # datetime.now(timezone.utc)
class ManualClock:        # now() 返回注入值；set(ts) / advance(delta)
class FrozenClock(ManualClock)  # 同值反复返回，测试默认
```

**唯一规则：`replay()` 永不读时钟。** 截止时间在事件里是**绝对值**，由发起命令的时钟算出后写死：

| 截止时间 | 计算时机 | 存于 |
|---|---|---|
| `delivery_deadline` | propose | TradeProposed.terms |
| `dispute_window_ends_at` = `delivery.submitted_at + dispute_window` | deliver | DeliverySubmitted 派生，replay 可算 |
| `verification_deadline` = `delivered_at + verification_timeout` | 同上 | 同上 |
| `settlement_deadline` = `verified_at + settlement_timeout` | verify | VerificationPassed 派生 |
| `arbitration_deadline` = `disputed_at + arbitration_timeout` | 争议开启 | Dispute.deadline / VerificationFailed 内联 |

`tick(trade_id | all)` 语义：

1. 对每个非终态交易，用 `clock.now()` 比对上述截止时间；
2. 到期则合成**具体命令**（T14/T15/T16/T17），走完整守卫与幂等流程；
3. 未到期 → 返回 `no-op`，**不写事件**（避免心跳污染事件流）；
4. 幂等：同一时钟值重复 `tick` 不会产生第二个事件（因为状态已变，第二次就是 `InvalidTransition`... 见下）。

> 实现注意：`tick` 的内部命令使用确定性幂等键 `tick:{trade_id}:{deadline_kind}:{deadline_ts}`，因此重复 `tick` 命中幂等，安全返回 `replayed=True`，不会抛 `InvalidTransition`。这条写进测试（T-TIME-06）。

---

## 8. 幂等与并发

### 8.1 幂等

- 作用域：`(trade_id, idempotency_key)`；`propose` 用 `—`（尚无 trade）作用域 `("__new__", key)`。
- 指纹 = `sha256(canonical(command.kind, trade_id, actor.role, payload))`。
- 结果：`command_log(scope, key) → {fingerprint, event_ids, result_json}`。

| 情形 | 行为 | 返回 |
|---|---|---|
| 首次 | 执行、写事件、写 command_log | `replayed=False` |
| 重复 + 指纹相同 | **不产生任何副作用**，返回首次结果 | `replayed=True` |
| 重复 + 指纹不同 | 拒绝，**不执行** | 抛 `IdempotencyConflict`（退出码 4） |

副作用覆盖面：事件数、账本 txn、证据落盘三处都必须幂等。证据用内容寻址天然幂等；账本 `reserve/release/refund` 必须带 `idempotency_key=command_key+":"+step`，MockLedger 内部按 key 去重。

### 8.2 并发

- SQLite `PRAGMA journal_mode=WAL; synchronous=FULL; busy_timeout=5000`。
- 写事件在 `BEGIN IMMEDIATE` 事务里：读 `MAX(seq)` → 校验 `expected_version` → 追加 → 更新 command_log，一起提交。
- 乐观并发：调用方可给 `expected_version`；不匹配 → `ConcurrencyError(expected, actual)`，退出码 5。
- 多进程同时追加同一交易：靠 `UNIQUE(trade_id, seq)` + `BEGIN IMMEDIATE` 保证只有一个成功。
- **不加锁到进程外**：这是单机库，不是分布式协调器（明确 non-goal）。

---

## 9. 插件接口

### 9.1 三个 Protocol

```python
class VerificationPredicate(Protocol):
    name: str
    version: str
    def verify(
        self,
        trade: TradeView,                 # 只读投影
        delivery: Delivery,
        evidence: Sequence[Evidence],     # 已按 evidence_refs 解析成对象
    ) -> VerificationResult: ...

class Arbiter(Protocol):
    name: str
    version: str
    def resolve(
        self,
        trade: TradeView,
        dispute: Dispute,
        evidence: Sequence[Evidence],
    ) -> ArbitrationDecision: ...

class Ledger(Protocol):
    def reserve(self, *, trade_id, amount, idempotency_key, at) -> LedgerTxn: ...
    def release(self, *, trade_id, amount, to, idempotency_key, at) -> LedgerTxn: ...
    def refund(self,  *, trade_id, amount, to, idempotency_key, at) -> LedgerTxn: ...
    def balance(self, trade_id) -> EscrowBalance: ...
    def entries(self, trade_id) -> Sequence[LedgerTxn]: ...
```

约束：

- 谓词/裁决者**不接收 Engine、不接收 Store、不接收 Clock**，只能看数据。它们要做 IO（比如跑测试）就自己做，但结果必须落成 Evidence，而不是"口头返回"。
- 谓词抛异常 → **不吞**，Engine 捕获后记为 `VerificationFailed{reason="predicate_error", metadata.error=类型+消息}` 并进 DISPUTED（P6 沉默即升级）。`strict_policy_errors=True` 时可改为直接抛 `PolicyError`。
- 返回的 `evidence_refs` 必须全部能在 store 中解析，否则 `PolicyContractError`。

### 9.2 内置实现

| 插件 | 用途 | 备注 |
|---|---|---|
| `AlwaysPass` / `AlwaysFail` | 接线与 demo | — |
| `TestReportPredicate` | 读取 `test_report` 证据（JSON），要求 `failures<=max_failures` 且必需用例存在 | demo 主用；**不执行代码**，只读报告 |
| `ManifestHashPredicate` | 校验 artifact 哈希与约定清单一致 | 防"交了个不一样的包" |
| `PytestPredicate` | 在交付目录内 `python -m pytest --json-report`，超时 120s，产出 `test_report` 证据 | **会执行被交付代码**，默认关闭，需 `allow_code_execution=True`（见 §20） |
| `AllOf / AnyOf / Not` | 组合 | 组合器也要暴露 name/version |
| `FixedArbiter(action)` | 预设裁决，demo 与回放 | — |
| `ManualArbiter` | 人工裁决：`submit_decision(trade_id, decision)` 入队，`resolve` 时取 | demo 争议路径用；队列落 JSON 文件 |
| `EvidenceWeightArbiter` | 规则裁决：有失败测试证据 → refund；买方无证据且卖方有 attestation → release；否则按 claim 类型默认 | 纯函数、可解释，输出 reason 里写清依据 |
| `TimeoutArbiter` | 超时默认决策（默认 refund） | 由 T16 调用 |

注册表：

```python
class PolicyRegistry:
    def register(self, plugin) -> None           # 按 (name, version) 注册
    def get(self, ref: PolicyRef) -> Any         # 缺失 → UnknownPolicy
    def list(self) -> list[PolicyMeta]           # CLI `policies list`
```

第三方向注册：`importlib.metadata.entry_points(group="agent_deal.predicates")`，**零额外依赖**。MVP 只需内置，entry point 机制留接口（P8 可选）。

---

## 10. 金额与 split

- 全部整数最小单位；`Amount.minor` 只做加减；JSON 里永远是整数，绝不出现 `12.00`。
- 货币字符串 3 位大写；同一交易内货币不可变；跨币种操作 → `CurrencyMismatch`。
- 零额操作：`amount=0` 的 release/refund 视为 no-op，不写账本流水、不写事件（split 退化为全给一方时走单边分支）。

**拆分取整规则（必须写在文档里，否则实现必然分歧）：**

```
seller_bps ∈ [0, 10000]
released = (amount_minor * seller_bps) // 10000      # 向下取整
refunded = amount_minor - released                   # 余数归买方
断言: released + refunded == amount_minor
```

| amount | seller_bps | released | refunded | 说明 |
|---|---|---|---|---|
| 12000 | 5000 | 6000 | 6000 | 整除 |
| 12001 | 5000 | 6000 | 6001 | 余数 1 归买方 |
| 999 | 3333 | 332 | 667 | 向下取整 |
| 1 | 5000 | 0 | 1 | 退化为全退 |
| 1 | 10000 | 1 | 0 | 退化为全给卖方 |
| 100 | 0 | 0 | 100 | 全退 |

- `seller_bps=0` → 只调 `refund`；`=10000` → 只调 `release`；否则两条流水。
- 两条流水的顺序固定为 **先 refund 后 release**（失败中断时偏向买方），且都写进同一个 `ArbitrationDecided.ledger_txn_ids`。
- 手续费：MVP 恒为 0，字段预留 `fee_bps=0`，不实现分账。

---

## 11. Ledger 与 MockLedger

- 账户模型：`buyer / seller / escrow / arbiter_pool`（MVP 只用前三个）。
- MockLedger 内存 + 可选 JSON 持久化（`--ledger-file`），仅用于 demo 与测试。
- 不变量（每次操作后断言，失败抛 `LedgerInvariantError`）：
  1. `0 <= remaining == reserved - released - refunded`
  2. `escrow` 账户总额 == 所有非终态交易的 `amount` 之和
  3. 一次交易内货币唯一
  4. 同一 `(trade_id, idempotency_key)` 只产生一条流水
- 与事件的关系：**事件是账本的权威，账本是事件的投影**。`audit` 会重放交易、按事件里的 `ledger_txn_ids` 核对流水金额与方向，不一致 → `ReconciliationError`。
- 真实 Ledger 适配器不提供（non-goal）。Protocol 留在这里，是为了证明"可替换"，不是为了暗示"能用"。

---

## 12. TradeStore

```python
class TradeStore(Protocol):
    def append_event(self, draft: EventDraft) -> TradeEvent: ...
    def append_events(self, drafts: Sequence[EventDraft]) -> list[TradeEvent]: ...  # 原子
    def load_events(self, trade_id: TradeId) -> list[TradeEvent]: ...
    def load_all_events(self) -> Iterator[TradeEvent]: ...
    def replay(self, trade_id, *, until_seq: int | None = None) -> TradeState: ...
    def replay_all(self) -> dict[TradeId, TradeState]: ...
    def get_command_record(self, scope, key) -> CommandRecord | None: ...
    def verify_chain(self, trade_id) -> ChainReport: ...
    def rebuild_projections(self) -> None: ...
```

`until_seq` 支撑审计用例："争议发生时，账上到底什么状态"——`replay(until_seq=dispute_event_seq - 1)`。

### 12.1 SQLite schema（草案）

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;

CREATE TABLE events (
  global_seq      INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id        TEXT    NOT NULL UNIQUE,
  trade_id        TEXT    NOT NULL,
  seq             INTEGER NOT NULL,
  type            TEXT    NOT NULL,
  payload_json    TEXT    NOT NULL,
  actor_json      TEXT    NOT NULL,
  idempotency_key TEXT    NOT NULL,
  command_id      TEXT    NOT NULL,
  occurred_at     TEXT    NOT NULL,
  recorded_at     TEXT    NOT NULL,
  schema_version  INTEGER NOT NULL,
  prev_hash       TEXT    NOT NULL,
  hash            TEXT    NOT NULL,
  UNIQUE (trade_id, seq)
);
CREATE INDEX idx_events_trade ON events(trade_id, seq);
CREATE INDEX idx_events_type  ON events(type);
CREATE INDEX idx_events_time  ON events(occurred_at);

CREATE TABLE command_log (
  scope        TEXT NOT NULL,
  idem_key     TEXT NOT NULL,
  fingerprint  TEXT NOT NULL,
  trade_id     TEXT,
  event_ids    TEXT NOT NULL,
  result_json  TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  PRIMARY KEY (scope, idem_key)
);

CREATE TABLE evidence_index (          -- 元数据索引；正文在 CAS 目录
  evidence_id  TEXT PRIMARY KEY,
  trade_id     TEXT NOT NULL,
  sha256       TEXT NOT NULL,
  kind         TEXT NOT NULL,
  uri          TEXT NOT NULL,
  media_type   TEXT NOT NULL,
  size_bytes   INTEGER NOT NULL,
  submitted_by TEXT NOT NULL,
  description  TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  metadata_json TEXT NOT NULL
);
CREATE INDEX idx_evidence_trade ON evidence_index(trade_id, created_at);
CREATE INDEX idx_evidence_sha   ON evidence_index(sha256);

CREATE TABLE trade_projection (        -- 纯缓存，可随时 drop + rebuild
  trade_id     TEXT PRIMARY KEY,
  status       TEXT NOT NULL,
  version      INTEGER NOT NULL,
  state_hash   TEXT NOT NULL,
  state_json   TEXT NOT NULL,
  derived_from_seq INTEGER NOT NULL,
  rebuilt_at   TEXT NOT NULL
);
```

- `events` 表**只有 INSERT**，代码里不出现 `UPDATE events` / `DELETE FROM events`（用 grep 测试守护）。
- `trade_projection` 明确标注为"派生缓存"，`audit` 会校验其 `state_hash` 与全量 replay 一致，不一致就报 `ProjectionDrift` 并提示 `rebuild-projections`。

---

## 13. 错误模型

```python
class AgentDealError(Exception): ...                    # 基类
├── InvalidTransition            # 状态图不允许
├── GuardViolation               # 状态允许但守卫不过
│   ├── DisputeWindowClosed
│   ├── DeliveryTooLate
│   ├── MissingRequiredEvidence
│   ├── MissingMutualConsent
│   ├── InsufficientEvidence      # 仲裁所需证据不足
│   └── UnsupportedDecision       # 如 split 被配置禁用
├── IdempotencyConflict
├── ConcurrencyError
├── EvidenceIntegrityError
├── PolicyContractError           # 谓词返回非法结果 / 引用不存在的证据
├── UnknownPolicy
├── LedgerInvariantError / InsufficientFunds / CurrencyMismatch
├── ProjectionDrift
└── ReconciliationError
```

CLI 退出码：

| 码 | 含义 |
|---|---|
| 0 | 成功（含 `replayed=true`） |
| 2 | `InvalidTransition` / `GuardViolation` |
| 3 | 完整性失败（证据 / 哈希链 / 对账） |
| 4 | 幂等冲突 |
| 5 | 并发冲突 |
| 6 | policy 契约 / 未知 policy |
| 10 | 未捕获异常（打印 traceback + 建议 `audit`） |

---

## 14. 文件树

```
agent-deal/
├── pyproject.toml                  # hatchling; requires-python>=3.11; 零 runtime deps
├── README.md                       # mermaid 状态图、快速开始、安全声明、差异化
├── DESIGN.md                       # 本文
├── SECURITY.md                     # 威胁模型 + 报告方式
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE                         # Apache-2.0
├── .gitignore
├── .pre-commit-config.yaml         # ruff / ruff-format / mypy / pytest-fast
├── Makefile                        # make test/lint/type/demo/audit
├── .github/workflows/ci.yml        # 3.11/3.12/3.13 × Linux/Windows/macOS
│
├── docs/
│   ├── state-machine.md            # 状态图 + 转换表（与 README 同源）
│   ├── event-catalog.md            # 10 个事件的字段表 + JSON 示例
│   ├── policies.md                 # 如何写自定义谓词/裁决者（含最小示例）
│   ├── audit-and-replay.md         # 哈希链、replay、对账、时间旅行
│   ├── why-not-x.md                # 与 x402 / AP2 / 区块链托管 / 事务框架的差异
│   ├── demo-transcript.md          # 两个 demo 的真实输出
│   └── adr/
│       ├── 0001-event-sourcing-on-sqlite.md
│       ├── 0002-money-as-int-minor-units.md
│       ├── 0003-clock-injection-and-explicit-tick.md
│       ├── 0004-pluggable-predicates-and-arbiters.md
│       └── 0005-split-rounding-remainder-to-buyer.md
│
├── src/agent_deal/
│   ├── __init__.py                 # 只导出公共 API：DealEngine, protocols, models
│   ├── __main__.py                 # python -m agent_deal → cli.main
│   ├── version.py
│   ├── errors.py
│   ├── clock.py
│   ├── ids.py                      # prefix_uuid7 + IdGenerator 注入
│   ├── canonical.py                # canonical_json / sha256 / state_hash
│   ├── models/
│   │   ├── __init__.py
│   │   ├── enums.py                # Role, TradeStatus, ArbitrationAction, CommandKind
│   │   ├── actors.py
│   │   ├── money.py                # Amount, split 取整
│   │   ├── terms.py
│   │   ├── delivery.py
│   │   ├── evidence.py
│   │   ├── dispute.py              # Dispute, ArbitrationDecision
│   │   ├── results.py              # VerificationResult, CommandResult
│   │   └── state.py                # TradeState, TradeView
│   ├── events/
│   │   ├── __init__.py
│   │   ├── envelope.py             # TradeEvent, EventDraft, 哈希链
│   │   ├── payloads.py             # 10 个 payload 的强类型定义与校验
│   │   ├── catalog.py              # type ↔ 类 注册表
│   │   └── upcast.py               # 版本迁移钩子
│   ├── machine/
│   │   ├── __init__.py
│   │   ├── transitions.py          # 转换表（数据）+ is_allowed
│   │   ├── guards.py               # 时限/身份/证据齐备校验
│   │   └── replay.py               # pure: (state, event) -> state
│   ├── store/
│   │   ├── __init__.py
│   │   ├── protocol.py
│   │   ├── sqlite_store.py
│   │   ├── migrations/0001_init.sql
│   │   └── projections.py
│   ├── evidence_store.py           # CAS 落盘、校验、解析
│   ├── ledger/
│   │   ├── __init__.py
│   │   ├── protocol.py
│   │   └── mock_ledger.py
│   ├── policies/
│   │   ├── __init__.py
│   │   ├── protocol.py             # 两个 Protocol + PolicyRef
│   │   ├── registry.py
│   │   ├── predicates/
│   │   │   ├── simple.py           # AlwaysPass / AlwaysFail / ManifestHash
│   │   │   ├── test_report.py      # TestReportPredicate（读证据，不执行）
│   │   │   ├── pytest_runner.py    # PytestPredicate（执行，默认禁用）
│   │   │   └── combinators.py      # AllOf / AnyOf / Not
│   │   └── arbiters/
│   │       ├── fixed.py
│   │       ├── manual.py
│   │       ├── evidence_weight.py
│   │       └── timeout.py
│   ├── engine.py                   # DealEngine：命令编排、守卫、原子多事件
│   ├── audit.py                    # 哈希链 / 证据 / 对账 / replay 一致性
│   ├── report.py                   # "没有状态机会卡在哪" 报告生成
│   └── cli/
│       ├── __init__.py
│       ├── main.py                 # argparse 根解析、全局选项、退出码映射
│       ├── commands.py             # 12 个子命令的 handler
│       ├── render.py               # 文本/表格/JSON 渲染
│       └── demo/
│           ├── __init__.py
│           ├── scenario_success.py
│           ├── scenario_dispute.py
│           ├── compare.py
│           └── fixtures/
│               ├── good_repo/{src/rate_limiter.py,tests/{test_limiter.py,report.json},pyproject.toml}
│               └── bad_repo/{src/rate_limiter.py,tests/{test_limiter.py,report.json},pyproject.toml}
│
└── tests/
    ├── conftest.py                 # 工厂：临时 DB、FrozenClock、MockLedger、引擎
    ├── factories.py                # make_trade / make_delivery / make_evidence
    ├── unit/
    │   ├── test_money_split.py
    │   ├── test_transitions_matrix.py
    │   ├── test_guards_deadlines.py
    │   ├── test_replay.py
    │   ├── test_canonical_hash.py
    │   ├── test_evidence_store.py
    │   ├── test_mock_ledger.py
    │   ├── test_idempotency.py
    │   └── test_policies.py
    ├── integration/
    │   ├── test_sqlite_store.py
    │   ├── test_engine_success.py
    │   ├── test_engine_dispute.py
    │   ├── test_timeouts.py
    │   ├── test_cancel_paths.py
    │   ├── test_audit.py
    │   └── test_concurrency.py
    ├── property/
    │   ├── test_replay_determinism.py
    │   └── test_event_sequence_fuzz.py
    ├── e2e/
    │   ├── test_cli_commands.py
    │   ├── test_cli_json_schema.py
    │   └── test_demo_scripts.py
    ├── snapshots/                  # CLI JSON 输出 golden files
    └── fixtures/
```

---

## 15. CLI

全局：`--db PATH`（默认 `.agent-deal/trades.db`）、`--clock real|fake`、`--now ISO`、`--json`、`--quiet`、`--verbose`。

| 命令 | 用途 | 关键参数 |
|---|---|---|
| `init` | 建库 + 迁移 | `--db`、`--evidence-dir` |
| `propose` | 新建交易 → PROPOSED | `--buyer --seller --amount --currency --title --delivery-deadline --dispute-window --verify-policy --arbiter --evidence-dir --idem` |
| `fund` | 托管 → ESCROWED | `--trade --idem` |
| `deliver` | 交付 → DELIVERED | `--trade --commit --artifact PATH... --evidence PATH... --summary --idem` |
| `evidence add` | 追加证据 | `--trade --kind --file --description --idem` |
| `verify` | 跑谓词 → VERIFIED / DISPUTED | `--trade --idem [--auto-settle]` |
| `settle` | 清算 → SETTLED | `--trade --idem` |
| `dispute` | 开启争议 → DISPUTED | `--trade --reason-code --claim --evidence ID... --idem` |
| `arbitrate` | 提交/触发裁决 | `--trade --action release\|refund\|split [--seller-bps] --reason --idem` |
| `cancel` | 取消 → CANCELLED | `--trade --reason [--consent buyer,seller] --idem` |
| `tick` | 推进超时 | `[--trade] --now ISO \| --advance 2h` |
| `show` | 当前状态摘要 | `--trade [--until SEQ] [--json]` |
| `timeline` | 事件时间线 | `--trade [--json]` |
| `evidence list\|show\|verify` | 证据清单/详情/重算哈希 | `--trade` / `--id` |
| `ledger` | 账本流水 + escrow 余额 | `--trade [--json]` |
| `audit` | 哈希链 / 证据 / 对账 / replay 一致性 | `[--trade] [--all] [--json]` |
| `report` | 生成"没有状态机会卡在哪"对比报告 | `--trade --out FILE [--format md\|json]` |
| `policies list` | 列出注册的谓词/裁决者及版本 | — |
| `demo success\|dispute\|all` | 端到端跑剧本 | `--workdir DIR [--now ISO]` |

示例输出（`show`）：

```
Trade trd_0192ab…c3f1                      status: REFUNDED (terminal)
  title      implement rate-limiter module
  buyer      agent://buyer-codex        seller  agent://seller-dev
  amount     USD 120.00 (12000 minor)   escrow  0
  release    0                          refund  12000
  delivery   dly_…9a  commit 7f3c2d1  artifacts 2  manifest sha256 4b1e…
  dispute    dsp_…e2  reason tests_failed  opened 2026-12-07T21:10:12Z
  outcome    refund via evidence.weight (arbiter)
  events     9  (seq 1..9)   last_hash 9f2c…1d
  deadlines  delivery 2026-12-08T12:00Z | dispute end 2026-12-08T21:10Z | arbitration 2026-12-10T21:10Z
```

退出码见 §13；`--json` 输出为稳定 schema（golden file 测试守护）。

---

## 16. Demo 剧本

### 16.1 成功路径 `demo success`

1. `propose`：12000 USD-cent，交付期限 +24h，争议窗口 24h，`tests.report` 谓词要求 `max_failures=0`。
2. `fund`：MockLedger `reserve 12000`，escrow=12000。
3. `deliver`：把 `fixtures/good_repo` 打成交付物（2 个 artifact + `test_report` 证据，`report.json` 里 `failures=0, tests=12`）。
4. `verify`：`TestReportPredicate` 读证据 → passed → VERIFIED。
5. `settle`：`release 12000` → SETTLED。
6. `show` / `timeline` / `ledger` / `audit` 全绿。
7. 输出 markdown：`demo/out/success-report.md`。

### 16.2 争议路径 `demo dispute`

1. 同 1–3，但交付 `fixtures/bad_repo`，`report.json` 显示 `failures=2`。
2. `verify` → `VerificationFailed` → 自动 DISPUTED（不需买方手动开争议，展示"失败即争议"）。
3. 买方 `evidence add --kind log`（CI 日志）；卖方 `evidence add --kind rebuttal`（"那 2 个失败用例不在验收范围"）。
4. `arbitrate --action refund`：`EvidenceWeightArbiter` 规则命中 → REFUND。
5. `refund 12000` → REFUNDED；`show` 显示 outcome=refund、decided_by、依据的证据哈希。
6. 额外演示：`--action split --seller-bps 4000` 在另一笔交易上走 `release 4800 + refund 7200`（展示 split 预留能力）。
7. 输出 `demo/out/dispute-report.md`。

### 16.3 对比报告 `report`

结构（markdown，约 1.5 页）：

| 环节 | 没有状态机（邮件/Slack/临时脚本） | 有 agent-deal |
|---|---|---|
| 状态归属 | 三方各记一份，谁最新没人知道 | 唯一事件流，`show` 即真相 |
| 交付物"是哪个版本" | 附件命名 `final_v3.zip` | manifest sha256，一哈希定版本 |
| "测试过了吗" | 卖方口头说过了 | 谓词 + test_report 证据 + 证据哈希 |
| 钱在哪 | 悬在通道里，靠人肉对账 | escrow 余额可由事件重算 |
| 争议何时截止 | 没有截止，无限期拖 | dispute_window 写入事件，`tick` 判定 |
| 谁裁决 | 谁声音大谁赢 | Arbiter 输出 + reason + 证据引用 |
| 事后复盘 | 聊天记录翻不到 | `replay --until` + `timeline` + `audit` |
| 卡点 | **"钱付了、货不对、没人拍板"** | 该状态有名字：DISPUTED，且有出口和时限 |

报告由 `report.py` 从**真实事件流**生成（不是静态文案），所以每次 demo 的数字都对得上。

---

## 17. 测试清单

目标：分支覆盖 ≥ 95%（machine/store/engine），总覆盖 ≥ 90%；测试总数约 180–220。

| 组 | 用例 ID | 要点 |
|---|---|---|
| **状态矩阵** | T-STATE-01..N | 8 状态 × 11 事件全组合（参数化生成），断言"允许 → 命中预期目标"或"抛 InvalidTransition"；守护表驱动完整性 |
| | T-STATE-10 | 终态拒绝任何事件（含 EvidenceAttached） |
| | T-STATE-11 | 未知事件类型 → UnknownEvent，不静默 |
| **守卫** | T-GUARD-01 | 争议窗口边界：`ends_at - 1µs` 通过、`ends_at` 通过（含等号）、`+1µs` 抛 DisputeWindowClosed |
| | T-GUARD-02 | 交付超时：`deadline` 前通过、之后 DeliveryTooLate |
| | T-GUARD-03 | 必需证据缺失 → MissingRequiredEvidence |
| | T-GUARD-04 | DELIVERED 取消缺双方同意 → MissingMutualConsent |
| | T-GUARD-05 | 身份：卖方不能 fund、买方不能 deliver、非 arbiter 不能 arbitrate |
| | T-GUARD-06 | 金额/货币与条款不符 → CurrencyMismatch / InvalidAmount |
| **幂等** | T-IDEM-01 | 同 key 同 payload 两次 → 1 个事件，`replayed=True`，账本 0 新增 |
| | T-IDEM-02 | 同 key 异 payload → IdempotencyConflict，且**无任何副作用** |
| | T-IDEM-03 | 同 key 跨交易互不干扰 |
| | T-IDEM-04 | tick 的确定性幂等键：重复 tick 不产生重复事件 |
| | T-IDEM-05 | 幂等命中时返回的 state 与首次逐字段相等（含 state_hash） |
| **存储/哈希链** | T-STORE-01 | append/load 顺序、seq 连续、global_seq 单调 |
| | T-STORE-02 | UNIQUE(trade_id, seq) 冲突时不产生半写 |
| | T-STORE-03 | 哈希链重算一致；手工改一行 → verify_chain 报断点 |
| | T-STORE-04 | 事务原子性：多事件 append_events 中途失败 → 全部回滚 |
| | T-STORE-05 | 代码里不存在 `UPDATE events` / `DELETE FROM events`（grep 守护测试） |
| | T-STORE-06 | 投影漂移：手改 projection → audit 报 ProjectionDrift → rebuild 修复 |
| **replay** | T-REPLAY-01 | 同事件流 replay 两次 → state_hash 相同 |
| | T-REPLAY-02 | 从 DB 导出的 JSON 流与直接 replay 结果一致 |
| | T-REPLAY-03 | `until_seq` 时间旅行：争议前一刻的 status/资金正确 |
| | T-REPLAY-04 | replay **不调用** Ledger/Clock（用 mock 断言零调用） |
| | T-REPLAY-05 | upcast：v1 payload 进入 v2 代码仍可 replay |
| **金额/拆分** | T-MONEY-01 | 拆分取整表（§10 六行全部） |
| | T-MONEY-02 | released+refunded 恒等式（property test，随机 amount/bps） |
| | T-MONEY-03 | 零/负数金额拒绝；float 输入拒绝 |
| | T-MONEY-04 | 跨币种拒绝 |
| **证据** | T-EVD-01 | 落盘后可重算出同哈希；内容一致复用不重复写 |
| | T-EVD-02 | 篡改文件 → EvidenceIntegrityError |
| | T-EVD-03 | frozen：改字段抛 FrozenInstanceError |
| | T-EVD-04 | 路径穿越（`../../etc/passwd`）拒绝 |
| | T-EVD-05 | 事件中不含证据正文（只含 id/hash/kind） |
| | T-EVD-06 | 谓词引用了不存在的 evidence_id → PolicyContractError |
| **谓词/裁决者** | T-POL-01 | 内置谓词在固定输入下结果确定（跑两次同结果） |
| | T-POL-02 | 谓词抛异常 → VerificationFailed(error) → DISPUTED |
| | T-POL-03 | TestReportPredicate：failures 边界 0/1、必需用例缺失、坏 JSON |
| | T-POL-04 | PytestPredicate 默认禁用；开启后超时被杀并记为失败 |
| | T-POL-05 | ManualArbiter：无决定时 → 未决；决定后消费一次 |
| | T-POL-06 | FixedArbiter 三种 action 全路径 |
| | T-POL-07 | SPLIT 在 `split_enabled=False` 时 → UnsupportedDecision |
| | T-POL-08 | 未注册 policy → UnknownPolicy，且不写事件 |
| **账本** | T-LEDGER-01 | reserve→release 后 remaining=0 |
| | T-LEDGER-02 | 超额 release/refund → LedgerInvariantError |
| | T-LEDGER-03 | 同 idem key 只一条流水 |
| | T-LEDGER-04 | 与事件对账一致；手改流水 → ReconciliationError |
| **超时** | T-TIME-01..04 | T14/T15/T16/T17 四条超时转换各一例，用 ManualClock 精确控制 |
| | T-TIME-05 | 未到期 tick → zero events, zero ledger ops |
| | T-TIME-06 | 时钟回拨（now < occurred_at）→ ClockRegression |
| **端到端** | T-E2E-01 | 成功路径全流程 → SETTLED + escrow=0 |
| | T-E2E-02 | 争议路径全流程 → REFUNDED |
| | T-E2E-03 | 三条取消路径（PROPOSED / ESCROWED / DELIVERED 双方同意） |
| | T-E2E-04 | split 路径：金额拆分 + 状态 + outcome |
| **CLI** | T-CLI-01 | 每个子命令 `--json` 输出匹配 golden snapshot |
| | T-CLI-02 | 退出码矩阵（0/2/3/4/5/6）各一例 |
| | T-CLI-03 | 错误信息含可操作提示（可用命令列表） |
| | T-CLI-04 | `demo all` 在临时目录 < 10s 完成，且二次运行幂等 |
| **并发** | T-CONC-01 | 多进程并发 append 同一交易：一胜多败 ConcurrencyError，无丢事件 |
| | T-CONC-02 | expected_version 不匹配 → 明确报错 |
| **属性/fuzz** | T-PROP-01 | 随机事件序列：要么抛异常，要么落到合法状态（无"半状态"） |
| | T-PROP-02 | 任意合法流：`sum(ledger release+refund) == reserved`（终态必平账） |
| | T-PROP-03 | 任意流 replay 两次哈希一致 |

覆盖率门槛写进 CI：`--cov-fail-under=95`。

---

## 18. 安全声明（进 README / SECURITY.md）

1. **不使用真实资金。** MockLedger 是内存/JSON 记账器。任何把它接上真实通道的行为都不在本项目支持范围内。
2. **不是信任边界。** 身份只是字符串标签，无签名、无不可否认性。双方共谋即可伪造同意（`consent` 字段不做密码学校验）。
3. **哈希链不是区块链。** 它只能发现"有人改了旧行"，不能阻止有能力重写整库的人。
4. **执行交付物 = 执行任意代码。** `PytestPredicate` 默认禁用，开启需显式 `allow_code_execution=True`；建议只在容器/禁网环境使用，并设超时与内存上限。文档给出"只读测试报告"的安全替代方案（`TestReportPredicate`）。
5. **SQLite 单机。** 并发上限取决于 WAL 与本地文件系统；跨机无协调。
6. **证据正文可能含敏感信息。** CAS 目录不是加密存储；提供 `--redact-keys` 用于事件 metadata 脱敏，正文加密不在 MVP 范围，文档明确建议使用加密卷。

---

## 19. 与同类的关系（写进 `docs/why-not-x.md`）

| 对比对象 | 它解决什么 | 本项目为什么不是它 |
|---|---|---|
| x402 / AP2 等支付协议 | 让 Agent 能发起并结算一次付款 | 我们是付款**之后**的状态机；我们甚至可以完全不用它们 |
| 区块链托管 / 智能合约 | 用共识保证裁决可信 | 我们不做共识，单机 SQLite，裁决者是普通 Python 对象 |
| 工作流引擎（Temporal 等） | 长事务编排、重试 | 我们不碰执行与重试；我们只规定"什么状态合法" |
| 会计/账本库（beancount 等） | 复式记账 | 我们不追求复式平衡，只做 escrow 单账户资金流与事件对账 |
| Agent 框架 tool 层 | 让模型调用函数 | 我们不调度模型；我们给"交易"一个可验证的骨架 |

---

## 20. 任务分解

依赖顺序严格；每阶段结束跑 `make lint type test` 并提交一个小 PR。预估按 1 人全职计。

| 阶段 | 内容 | 产出 / DoD | 估时 |
|---|---|---|---|
| **P0 基建** | pyproject、ruff/mypy/pytest 配置、CI、LICENSE、Makefile、`canonical.py`、`ids.py`、`clock.py`、`errors.py` | `make test` 在空测试集上绿；`import agent_deal` 可用；CI 三平台跑通 | 0.5d |
| **P1 领域内核**（无 IO） | `models/*`、`events/*`、`machine/transitions.py`、`machine/guards.py`、`machine/replay.py`、`models/money.split` | T-STATE-*、T-REPLAY-01..05、T-MONEY-* 全绿；`machine/` 覆盖 ≥95% | 1.5d |
| **P2 事件存储** | `store/protocol.py`、`sqlite_store.py`、迁移、哈希链、command_log、投影缓存 | T-STORE-*、T-IDEM-01..05、T-CONC-* 全绿；篡改检测有效 | 1.5d |
| **P3 证据 + 账本** | `evidence_store.py`（CAS）、`ledger/protocol.py`、`mock_ledger.py` | T-EVD-*、T-LEDGER-* 全绿；不变量断言生效 | 1d |
| **P4 策略** | `policies/*` 含 registry、TestReport/Manifest/Always*、Fixed/Manual/EvidenceWeight/Timeout | T-POL-* 全绿；自定义谓词的文档示例可跑 | 1d |
| **P5 引擎** | `engine.py`：12 命令编排、守卫、幂等、原子多事件、tick 驱动器、auto-settle 组合 | T-E2E-01..04、T-TIME-*、T-GUARD-* 全绿 | 1.5d |
| **P6 CLI** | `cli/main.py`、12 子命令、渲染、JSON schema、退出码 | T-CLI-01..04 全绿；`--help` 对每个命令可用 | 1d |
| **P7 Demo + 报告** | fixtures、两个剧本、`report.py`、`demo all` | 一条命令产出两份 md 报告；总时长 <10s | 0.5d |
| **P8 文档与发布** | README（mermaid + 快速开始 + 安全 + 差异化）、docs/*、ADR、CHANGELOG、0.1.0 打包 | `uv build` / `pip install .` 后可跑 demo；README 自测清单全过 | 1d |

合计 **≈ 9.5 人日**。可并行点：P3 与 P4 互相独立，P6 可在 P5 的 facade 稳定后与 P7 并行。

**明确不做（Phase 9+ 备选，不进 MVP）**：Postgres 后端、多裁决者共识、上诉/复核、双人签名同意、手续费分账、真实支付适配器、Web 查看器、LLM 裁决者。

---

## 21. 待你确认的 6 个决策

| # | 决策 | 我的建议 | 备选 |
|---|---|---|---|
| D1 | split 的终态 | **`SETTLED` + `outcome=split`**（不新增状态） | 新增 `PARTIALLY_SETTLED` |
| D2 | split 是否进 MVP | **进**（只是整数乘除，接口不留空壳更诚实），可用 `--no-split` 禁用 | 只做 release/refund，接口预留 |
| D3 | 验证失败后是否自动开争议 | **是**（T07 一步到位） | 要求买方再显式 `dispute` |
| D4 | 超时默认行为 | **沉默即升级**：DELIVERED→DISPUTED；DISPUTED→退款；VERIFIED→强制放款（保护卖方） | 全默认退款 / 全人工 |
| D5 | split 余数归属 | **买方**（`released = floor(amount*bps/10000)`） | 卖方 / 按最大余数法 |
| D6 | 包名 | **`agent-deal` / `agent_deal`** | 改名（DIFF 很小，P0 前定即可） |

另有 3 个我按"最保守"默认处理、如无异议就不再问的：零运行时依赖（不用 typer/pydantic，手写 dataclass 校验）；证据正文只落 CAS 不落 DB；DELIVERED 双方取消用字符串 consent 而非签名。

---

## 22. 风险与反模式（实现时自我提醒）

| 风险 | 缓解 |
|---|---|
| 悄悄变成"支付项目" | README 第一屏就写非目标；Ledger 只有 Mock 一个实现 |
| 状态与事件双写导致漂移 | 投影只是缓存，`audit` 校验 + `rebuild-projections` |
| 谓词偷偷改状态 | Protocol 只传 `TradeView`，frozen；谓词拿不到 store |
| 时间导致 replay 不确定 | replay 禁止读时钟；超时只能由 `tick` 合成事件 |
| 事件 schema 演化把老库打死 | `schema_version` + upcast 钩子 + T-REPLAY-05 |
| 演示很酷、库没法用 | 所有能力先有 Protocol，再有默认实现；`engine.py` 是唯一入口 |
| 把哈希链吹成不可篡改 | SECURITY.md 第 3 条明确区分 |
| 为了覆盖率高写空测试 | 状态矩阵用参数化生成，property test 兜底不变量 |

---

*等待确认：以上设计。确认后我按 P0→P8 顺序提交代码，每个阶段附测试报告与 demo 输出。*

---

## 与初稿的偏差记录

以下七处是初稿到实现之间的有意偏差。初稿正文保持不动，以此节为准。

### 1. 转换表：17 行 → 12 条静态边，仲裁用 3 个 action 区分

- **初稿写了什么**：§5.3 用一张 17 行的转换表，把交付超时、验证超时、争议窗口关闭、结算超时，以及 release/refund/split 三种裁决各自列成一行。
- **实际实现了什么**：`machine/transitions.py` 只有 12 条静态 `Transition`；其中 `(DISPUTED, ArbitrationDecided)` 用 `payload.action`（release/refund/split）区分成 3 条边；超时不单独建边——`tick` 合成的就是普通命令会写的那几种事件。`EvidenceAttached` 是事实边，运行时按当前状态动态放行，不占静态行。
- **为什么改**：若把 `(from, event, action, trigger)` 四元组都当键，同一条超时路径会在矩阵里出现两次（"timeout 边"和"普通边"各一行），既重复计数又让"哪些状态可到"难以一眼校验。

### 2. EvidenceAttached 允许在 PROPOSED 下

- **初稿写了什么**：证据事件只列在 ESCROWED / DELIVERED / VERIFIED / DISPUTED。
- **实际实现了什么**：`EvidenceAttached` 是事实事件，允许在全部 5 个非终态下追加，不换状态。
- **为什么改**：「先交测试报告、再交付」是真实流程；PROPOSED 阶段就要能挂证据，否则验证谓词在交付前无证可读。

### 3. 窗口落 TradeTerms 字段，而不是 PolicyRef.config

- **初稿写了什么**：把窗口长度放进 `PolicyRef.config`。
- **实际实现了什么**：窗口是 `TradeTerms` 的一等字段（`dispute_window` / `verification_timeout` / `settlement_timeout` / `arbitration_timeout`；`delivery_deadline` 为绝对时刻，由 `delivery-timeout` 在 propose 时换算）。
- **为什么改**：窗口是交易条款，不是某个 policy 的配置；放进 config 会让同一条款在两个 policy 里各存一份，replay 时无法确定哪个是权威。

### 4. arbitrate 增加 decision 参数

- **初稿写了什么**：`arbitrate(trade_id, actor, command_id)`，决策只来自注册表仲裁者。
- **实际实现了什么**：`arbitrate(..., decision=None)`；`decision` 非空时直接采用（`decided_by="manual"`），为空时仍走 `registry.get(terms.arbitration_policy)`。
- **为什么改**：CLI 的 `arbitrate --action release|refund|split` 是人工裁决，需要把显式决策传进引擎；不传时行为与初稿一致。

### 5. tick 的仲裁超时固定 refund

- **初稿写了什么**：仲裁超时按 `terms.arbitration_policy` 的决策执行。
- **实际实现了什么**：`_arbitrate_timeout` **不读** `terms.arbitration_policy`，固定 `action=refund`、`decided_by="timeout"`。
- **为什么改**：沉默即升级时退款是最不坏的选择——release 会把钱给一个买方正在争议的卖方，split 会凭空发明一个没人要求过的比例。超时默认是保守策略，不是仲裁者意见。

### 6. MockLedger 是内存态派生视图

- **初稿写了什么**：账本持久化，与事件流并列。
- **实际实现了什么**：`MockLedger` 只在内存里；权威数据只有 `events` 表；`repair_ledger_from_events` 可从事件流重建，`audit` 每次都验证重建结果与真实流水一致。
- **为什么改**：事件溯源里账本是派生视图；把它当第二份真相会导致双写漂移。代价是跨进程/重启要重建（CLI 每个命令前都会做）。

### 7. verify 的 duration_ms 恒为 0

- **初稿写了什么**：`VerificationPassed.duration_ms` 记录谓词实际耗时。
- **实际实现了什么**：引擎恒写 `duration_ms=0`。
- **为什么改**：耗时非确定；它进 payload 就会进事件哈希，进而让 `state_hash` 不可重放。需要真实耗时的场景应写进 `metadata`（允许但非哈希稳定），而不是这个字段。
