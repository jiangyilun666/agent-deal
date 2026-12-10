# Agent Settlement & Dispute Receipt Profile (SCITT Profile)

> A **SCITT-shaped profile** for AI-agent settlement: verifiable delivery receipts and
dispute resolution, with signed, append-only, externally-anchorable events.
>
> It does not move money, does not build a chain, does not run agents. It answers one
> question: **what state is this deal in, why is it in that state, and who is allowed to
> move it forward** — with every answer attributable to a key.

版本 `1.0.0-rc.1` · 状态：**SCITT profile 收窄版**（签名事件 / did:key 身份 / 可锚定快照）

## Scope: 支付前后，不是支付本身

**We do not touch payments.** Payment rails (x402, cards, banks, stablecoins) are
someone else's layer. What this profile covers is the **verifiable state around a
payment**:

- before payment: the agreement (terms, deadlines, policies) is a signed, replayable fact;
- after payment: the delivery is a signed receipt, and the settlement/release/refund is a
  signed decision that no party can later deny;
- when it goes wrong: a dispute is a signed event, and arbitration is a signed outcome.

So: **payments = x402; the receipt, the state machine and the dispute trail = this repo.**

## Cryptography honesty

The Ed25519 implementation in `crypto/ed25519.py` is a **reference implementation**
(RFC 8032 vectors, pure Python, easy to audit). It is **not constant-time** and it is
**not a production signer**. For anything that must resist side channels, put a real
HSM / KMS / `cryptography`-backed signer behind the `KeyProvider` interface;
the event envelope does not change.

> 纯 Python 的 Ed25519 仅供参考。生产环境请使用 HSM / KMS / `cryptography` 库。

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
| ❌ **复杂权限系统** | 只有 buyer / seller / arbiter / system 四个最小角色。事件有 `signer_did` + `actor_signature`（不可否认性），但没有 RBAC / 证书链 / 撤销列表。 |
| ❌ **共识 / BFT** | 没有 validator set，没有 2/3 多签。单机事件溯源 + 可选外部锚定，见 [KNOWN_ISSUES.md](KNOWN_ISSUES.md)。 |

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
- `machine/`、`store/`、`evidence/`、`ledger/`、`policies/`、`engine/`、`cli/`、`demo/` 语句 + 分支覆盖率 **100%**（`pytest --cov=agent_deal.machine --cov=agent_deal.store --cov=agent_deal.evidence --cov=agent_deal.ledger --cov=agent_deal.policies --cov=agent_deal.engine --cov=agent_deal.cli --cov=agent_deal.demo --cov=agent_deal.observability --cov=agent_deal.security --cov=agent_deal.sanitizer --cov=agent_deal.watcher --cov=agent_deal.crypto --cov=agent_deal.policy --cov=agent_deal.server --cov=agent_deal.async_kernel --cov=agent_deal.snapshot --cov=agent_deal.trust --cov=agent_deal.sync --cov=agent_deal.economics --cov=agent_deal.merkle --cov=agent_deal.dag --cov=agent_deal.net --cov-fail-under=95`）。

## 工业级特性（V2）

V2 在核心状态机之上加了六层能力，全部保持零运行时依赖：

### W3C DID 身份
- `Actor.did` 是强类型 `DID`，不再是裸字符串；支持 `did:key`（严格校验 base58btc multibase + Ed25519 multicodec `0xed01`）与 `did:web`（小写域名 + 路径段）。
- `Actor(Role.BUYER, DID.parse("did:key:z6Mk..."))`；非法 DID 在构造/解析处即被拒绝。
- `IdentityProvider` 是扩展点（本仓库做标识符校验，不做 DID 文档解析）。

### OpenTelemetry 导出
- 每个事件携带 W3C Trace Context 的 `trace_id` / `span_id`，由 command id 确定性派生，所以 replay 仍可逐字节重放（它们参与哈希，篡改可检测）。
- `OTLPExporter().export(events)` 输出 OTLP-JSON（`resourceSpans → scopeSpans → spans`），可直接喂 Datadog / Jaeger / Collector。
- 引擎在转账、裁决时开启 span。

### 运行时守护进程
- `Watcher(engine_factory, interval_seconds=…)` 是 daemon 线程：每 N 秒扫描未终态交易、比对**动态读取**的当前时钟，自动合成 `tick` 命令，闭合运行时循环。
- 每周期用独立 SQLite 连接（连接不跨线程共享）；单次错误不杀线程，错误进 `last_error` / `on_error`。

### Prompt Injection 防护
- `sanitizer.scan_delivery()` 在交付哈希被接受**之前**扫描文本特征（"ignore previous instructions"、"system prompt override"、"you must approve" 等）。
- 命中即拒绝交付，并落一条 `SecurityViolation` **事实事件**（不换状态），事后可审计。

### 可插拔签名
- `SignatureProvider` 协议；`SoftwareProvider`（HMAC-SHA256，密钥来自注入字典或 `AGENT_DEAL_KEY_*` 环境变量）。
- `KeyringProvider` 是**系统 Keychain 的 mock**（stdlib 没有跨平台 Keychain API）；硬件信任根（TPM / Secure Enclave）实现同一协议即可接入。

### 红蓝对抗 fuzzing
- `tests/test_fuzzing.py` 用 Hypothesis 生成随机命令序列，断言：引擎只抛 `AgentDealError`、余额永不为负、`released + refunded <= reserved`、终态一律不可变。
- `hypothesis` 只是 **dev** 依赖，运行时依赖仍然为零。

> **诚实边界**：DID 只校验标识符（不解析 DID 文档）；OTLP 是 JSON 结构（不是 protobuf/gRPC wire format）；`KeyringProvider` 是 mock，不是硬件信任根；注入扫描是启发式过滤，不是安全边界。详见 [KNOWN_ISSUES.md](KNOWN_ISSUES.md)。

## V3 架构：异步微内核 + 密码学

```mermaid
flowchart TB
    Client["Agent SDK / CLI"] --> RPC
    subgraph Node["TradeNodeServer (asyncio)"]
        RPC["JSON-RPC 2.0 · /rpc"]
        Prom["/metrics · Prometheus"]
        Otlp["/traces · OTLP-JSON"]
    end

    RPC --> Lock
    subgraph Kernel["AsyncTradeNode 微内核"]
        Lock["asyncio.Lock（每笔交易一把）"]
        Occ["OCC · expected_version"]
    end
    Lock --> Occ

    Occ --> Replay
    subgraph Domain["纯同步领域内核（无 I/O）"]
        Replay["replay()"]
        Guards["guards()"]
    end
    Replay --> Guards

    Occ --> Store
    subgraph Store["AbstractTradeStore"]
        File["FileStore · JSONL + 锁文件"]
        Sql["SqliteStore"]
        Adapter["Redis / Kafka adapter（占位）"]
    end

    subgraph Crypto["密码学（stdlib）"]
        Ed["Ed25519（RFC 8032）"]
        Did["did:key / did:web + DID Document"]
    end
    Ed --> Did

    subgraph Policy["PolicyEngine"]
        Sandbox["AST 白名单沙箱"]
        Dsl["验证 / 裁决 DSL"]
    end
    Sandbox --> Dsl

    Prom --> Store
    Otlp --> Store
```

**关键设计**

| 维度 | 实现 | 为什么 |
|---|---|---|
| 密码学 | 纯 Python Ed25519（RFC 8032 向量全过） | HMAC 是对称的，双方共享密钥无法作为公开标准；Ed25519 只广播公钥 |
| 身份 | `did:key` 自证（标识符就是公钥）+ DID Document 生成 | 无解析器、无网络即可验签 |
| 并发 | `asyncio.Lock`（协程）+ 锁文件（进程）+ `expected_version`（OCC） | 三层各自兜住一层：协程、进程、跨节点 |
| 领域核心 | 保持**纯同步** | 状态机是纯 CPU + 无 I/O，包成 async 只加噪音；异步属于编排层 |
| 存储 | `AbstractTradeStore` 协议 + `FileStore` 实现 | 换 Redis/Kafka 不碰领域核心 |
| 策略 | 表达式 DSL + AST 白名单（禁 import/属性/执行） | 恶意策略在注册期就拒绝，不在交易期 |
| 接口 | JSON-RPC over HTTP + `/metrics` + `/traces` | Agent 走网络而不是 CLI；监控走标准协议 |

## V5：无损合并、快照锚定、云原生 KMS

V5 修掉 V4 的三个硬伤：合并丢事件、快照不可防内鬼、KMS 语义不对齐。

```mermaid
flowchart TB
    subgraph Merge["CRDT 无损合并（补偿事务）"]
        A["Replica A: fund(ma)"] --> LW["LWW 裁决<br/>(lamport, replica_id, event_id)"]
        B["Replica B: fund(mb)"] --> LW
        LW --> W["赢家 EscrowFunded(mb) 生效"]
        LW --> C["败家 → CommandCompensated(ma)<br/>含败方 command_id"]
        C --> BAL["总账平账：锁定 = 释放 + 退回<br/>零 command 丢失"]
    end
    subgraph Snap["快照锚定（Merkle 透明日志）"]
        EV["事件哈希链"] --> ML["MerkleLog<br/>leaf = sha256(0x00 ‖ event_hash ‖ state_hash)"]
        ML --> PF["InclusionProof（审计路径）"]
        PF --> SN["Snapshot<br/>projection + state_hash + merkle_root + proof"]
        SN --> LD["load()<br/>verify_inclusion + root 比对"]
        LD -->|"不一致"| RJ["SnapshotTamperedError"]
    end
    subgraph KMS["硬件信任根（AWS/GCP 语义）"]
        KP["KeyProvider<br/>create_key / describe_key / sign / verify"] --> AWS["MockAWSKMS"]
        KP --> GCP["MockGCPKMS"]
    end
    Merge --> Snap
```

**三个关键机制**

| 机制 | 实现 | 保证 |
|---|---|---|
| 补偿事务 | 败方事件 → `CommandCompensated` 事实事件（no-op，含败方 command_id） | 任何 command 都不会从账本里消失 |
| 快照锚定 | 叶子 = `sha256(0x00 ‖ event_hash ‖ state_hash)`，加载时验证包含证明 + root | 伪造投影会改变 state_hash → 证明失败 |
| 动态质押 | `TradeTerms.stake_bps` 单笔覆盖；`ReputationEngine` 按信誉给 2%~100% | 低信誉被迫 100% 质押 |

## V6：Merkle DAG + P2P Gossip

V6 把事件存储从线性链升级为**多父 Merkle DAG**，并加了一层真实 TCP 的 Gossip 网络。

```mermaid
flowchart LR
    subgraph DAG["Merkle DAG（多父引用）"]
        P["TradeProposed<br/>parents: [GENESIS]"] --> F1["EscrowFunded A<br/>parents: [P]"]
        P --> F2["EscrowFunded C<br/>parents: [P]"]
        F1 --> C1["CommandCompensated<br/>parents: [F1, F2]"]
        F2 --> C1
        C1 --> D["DeliverySubmitted<br/>parents: [F1, C1]"]
    end
    subgraph NET["P2P Gossip（asyncio TCP）"]
        A["Node A"] <-->|"announce / request"| B["Node B"]
        B <-->|"announce / request"| C["Node C"]
        A -. "分区期间本地追加" .-> A2["fork"]
        C -. "分区期间本地追加" .-> C2["fork"]
    end
    subgraph STH["Signed Tree Head"]
        B --> S1["STH: (tree_size, root_hash) + Ed25519 签名"]
        S1 -->|"gossip"| A
        S1 -->|"gossip"| C
        A --> S2["新节点: 向 2 个随机邻居比对 root"]
    end
    DAG --> NET
```

**三个核心机制**

| 机制 | 实现 | 保证 |
|---|---|---|
| DAG 拓扑重放 | Kahn 算法，`(created_at, event_id)` 破平局 | 父节点永远先于子节点被应用 |
| 节点哈希 | `sha256(canonical_json({event_hash, sorted(parents)}))` | 父列表换序是同一节点，改任一父即变哈希 |
| Gossip 增量同步 | `announce` 推送节点 + `request` 拉取缺失父节点（Git fetch） | 分区恢复后自动补齐、最终一致 |
| STH 广播 | `tree_size + root_hash` 用 Ed25519 签名后 gossip | 同尺寸不同 root = 检测到分裂视图 |

## 可选：联盟网络（P2P）

身份与消息是密码学绑定的，但**没有共识层**：

| 机制 | 实现 | 保证 |
|---|---|---|
| 节点身份 | `did:key` = Ed25519 公钥；`PeerTrustStore` 白名单 | 冒充者无法通过握手 |
| 消息认证 | `SignedMessage(seq, signature)` + `ReplayGuard` | 篡改即验签失败；旧 seq 断连 |
| 存活检测 | 长连接 + `ping`/`pong`，15s 无响应判离线 | 半开连接不会假装在线 |

> **We removed the BFT layer.** V7 shipped a 2/3 multisig gate with no validator set --
> that was pseudo-consensus and it has been deleted. The honest model is single-node
> event sourcing plus optional external anchoring (Merkle root / STH), which is what the
> SCITT profile needs.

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
python -m pytest -q --cov=agent_deal.machine --cov=agent_deal.store --cov=agent_deal.evidence --cov=agent_deal.ledger --cov=agent_deal.policies --cov=agent_deal.engine --cov=agent_deal.cli --cov=agent_deal.demo --cov=agent_deal.observability --cov=agent_deal.security --cov=agent_deal.sanitizer --cov=agent_deal.watcher --cov=agent_deal.crypto --cov=agent_deal.policy --cov=agent_deal.server --cov=agent_deal.async_kernel --cov=agent_deal.snapshot --cov=agent_deal.trust --cov=agent_deal.sync --cov=agent_deal.economics --cov=agent_deal.merkle --cov=agent_deal.dag --cov=agent_deal.net --cov-fail-under=95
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
