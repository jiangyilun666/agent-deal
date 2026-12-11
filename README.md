# Agent Settlement & Dispute Receipt Profile (SCITT Profile)

> 🚀 **Want to see it in action right now?** Run `./reproduce.sh` (or `reproduce.bat` on Windows) to verify the entire stack with one command — all four test suites, the full-stack demo and the 6 conformance vectors, ending with `✅ ATS STACK IS FULLY REPRODUCIBLE`. Use `--fast` for just the demo + vectors.

> ⚠️ **本项目不是分布式共识网络，而是单节点的、基于 SCITT 的回执与争议状态机参考实现。**
> 没有 validator set、没有 BFT、没有 P2P 同步层；所有事件单节点落库、签名、可外部锚定。

> A **SCITT-shaped profile** for AI-agent settlement: verifiable delivery receipts and
dispute resolution, with signed, append-only, externally-anchorable events.
>
> It does not move money, does not build a chain, does not run agents. It answers one
> question: **what state is this deal in, why is it in that state, and who is allowed to
> move it forward** — with every answer attributable to a key.

> **Limitations in one line:** this is a single-node reference state machine, the
> bundled ledger is an in-memory mock, network-level enforcement must be supplied
> by a gateway, and `anchor verify` checks local file consistency plus the STH
> signature — not public-log inclusion.

版本 `2.2.0` · 状态：**SCITT profile 收窄版**（签名事件 / did:key 身份 / 可锚定快照）

## Language-agnostic spec（Draft Interop Spec v0.1）

`spec/` contains the JSON Schemas (`attestation-envelope.schema.json`,
`policy-hint.schema.json`) and golden `conformance-tests/` cases for
non-Python implementations. It is a **draft** (`0.1.0`): one reference
implementation, no external adopter yet.
`examples/standalone_attestation_demo.py` shows the
single-layer path: an external runner emits a spec envelope without importing
`agent-sandbox`, and `agent-deal` verifies and settles it. For a non-Python
implementation, start with
[`spec/ADOPTION_GUIDE.md`](spec/ADOPTION_GUIDE.md).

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

## Limitations

- **SCITT alignment is not certification.** The model is a SCITT-shaped profile
  reference; it has not passed IETF conformance or interoperability testing.
- **Single-node reference implementation.** There is no validator set, BFT, P2P
  sync, or membership service. A gateway/operator must add network-level
  authentication, authorization, and availability guarantees.
- **No real money movement.** The only bundled ledger is `MockLedger`, an
  in-memory accounting view; it does not persist across process restarts and is
  rebuilt from events. There is no bank, chain, or payment-rail integration.
- **Merkle anchoring is local/offline.** `anchor export` exports a root and a
  signed tree head; `anchor verify` checks file consistency and the signature.
  It does not prove that a public transparency log has accepted the root.
- **Cryptography is a reference implementation.** Pure-Python Ed25519 is not
  constant-time; production keys belong behind an HSM/KMS/`cryptography`-backed
  `KeyProvider`.
- **SQLite is the only bundled store.** Concurrency and durability are local
  process/SQLite properties, not distributed consensus properties.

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
| P8 | 文档与 2.2.0 | ✅ |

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
- `machine/`、`store/`、`evidence/`、`ledger/`、`policies/`、`engine/`、`cli/`、`demo/` 全包覆盖率 **96%**（CI 门禁 95%）（`pytest --cov=agent_deal.machine --cov=agent_deal.store --cov=agent_deal.evidence --cov=agent_deal.ledger --cov=agent_deal.policies --cov=agent_deal.engine --cov=agent_deal.cli --cov=agent_deal.demo --cov=agent_deal.observability --cov=agent_deal.security --cov=agent_deal.sanitizer --cov=agent_deal.watcher --cov=agent_deal.crypto --cov=agent_deal.policy --cov=agent_deal.server --cov=agent_deal.async_kernel --cov=agent_deal.snapshot --cov=agent_deal.trust --cov=agent_deal.merkle --cov=agent_deal.net --cov-fail-under=95`）。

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
>
> 外部锚定的导出与离线校验命令见下文[如何独立复验](#如何独立复验)。

## 如何独立复验

复验分两层：先用 CLI 的 `anchor` 子命令离线校验锚定文件，再用 JCS 手算哈希作为更深一层的兜底。你**不需要安装这个库**。

### 第一层：离线校验锚定文件

```bash
# 1) 导出锚定文件：Merkle 根 + 签名 STH，叶子是这笔交易的每个事件
python -m agent_deal --db trade.db anchor export --trade-id trd_1 --output anchor.json

# 2) 离线校验：不需要 --db，也不联网
python -m agent_deal anchor verify --file anchor.json
```

`anchor.json` 是 `agent-deal/anchor/v1`：`leaves`（`seq` / `event_hash` / `state_hash`）、
`merkle_root`、`tree_size`，外加一个经 Ed25519 签名的 `sth`（`agent-deal/sth/v1`）。
`anchor verify` 会重算 Merkle 根、核对 `tree_size`、并验证 STH 的签名——全部在本地完成。

> **边界**：`anchor verify` 校验的是**文件自洽性 + STH 签名**，**不会**联系任何公共透明日志；
> `anchor export` 也只**导出**、不**发布**。想要外部不可篡改性，需要运维自己把导出的
> `merkle_root` / `sth` 归档到另一个信任域（另一个组织 / 透明日志）。

### 第二层（兜底）：手算哈希，只要 JCS

拿到事件 JSON 和公钥，按 [SPEC.md](SPEC.md) §6.2 手算：

```python
# 1. 用任意 RFC 8785 (JCS) 实现重算事件哈希
H = {k: v for k, v in event.items() if k in BUSINESS_FIELDS}
if "signer_did" in event:            # 已签名事件把签名也纳入哈希
    H |= {"signer_did": event["signer_did"], "actor_signature": event["actor_signature"]}
expected = sha256(b"agent-deal/event/v1" + bytes.fromhex(event["prev_hash"]) + jcs(H))
assert expected.hex() == event["hash"]

# 2. 用 did:key 里的公钥验签（RFC 8032 Ed25519）
payload = jcs({k: event[k] for k in ("trade_id", "event_type", "actor", "payload",
                                     "command_id", "schema_version")})
assert ed25519_verify(public_key_from_did(event["signer_did"]), payload,
                      bytes.fromhex(event["actor_signature"]))

# 3. 快照的 Merkle 根：对事件哈希做 RFC 6962 叶子/内部节点哈希后求根
assert merkle_root([e["hash"] for e in events]) == snapshot["merkle_root"]
```

要点：

| 规则 | 值 |
|---|---|
| 规范编码 | RFC 8785 (JCS)，键按 **UTF-16 code unit** 排序，整数 only |
| 哈希域 | `sha256("agent-deal/event/v1" ‖ prev_hash ‖ jcs(H))` |
| 签名域 | `jcs({trade_id, event_type, actor, payload, command_id, schema_version})` |
| 签名算法 | Ed25519（RFC 8032），`signer_did` 里就是公钥 |
| 快照 | 叶子 `sha256(0x00 ‖ event_hash ‖ state_hash)`，内部 `sha256(0x01 ‖ left ‖ right)` |

**Fail-closed**：未签名、`signer_did ≠ actor.did`、验签失败——任一不满足，状态机直接拒绝该事件。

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

## Live web demo（v2.2.0）

纯标准库、零 CDN 的实时演示：Agent A 雇佣 Agent B 生成 sum/mean 代码，四张卡片依次点亮，资金在真实 `MockLedger` 里锁定 → 验证 → 放款（或退款）。

```bash
python web_demo/server.py        # http://127.0.0.1:8080/
```

![ATS live web demo — a settled cycle](web_demo/screenshot.png)

后端不是 mock：`/api/run` 真实调用 `agent_contract.parse_contract()` + `match_contracts()`、`agent_supply.audit_skill_dir()`、`agent_sandbox.generate_attestation()` + `sign_attestation()`、`agent_deal.SandboxAttestationPredicate` + `settle()`；前端通过 SSE 显示真实事件与真实的 `MockLedger` 余额。细节见 [web_demo/README.md](web_demo/README.md)。

真实 `curl` 输出（settled；无头环境未截图，这里贴真实事件流）：

```json
{"kind": "module", "module": "deal", "status": "done", "message": "SETTLED. 12,000 USD released to Agent B.", "data": {"state": "SETTLED", "events": 6, "state_hash": "8779330e87f8d3fc2f884e6b9508349bdf8273d90898ff63d747a10313670ef8"}}
{"kind": "money", "note": "Escrow → Agent B: 12,000 USD", "wallet": {"buyer": 88000, "escrow": 0, "seller": 12000}}
{"kind": "done", "status": "settled", "trade_id": "trd_web_34974bfc", "wallet": {"buyer": 88000, "escrow": 0, "seller": 12000}, "elapsed_ms": 7280}
```

打开 “Agent B delivers malicious code” 开关后，`agent-supply` 的 AST 审计失败，supply 卡片变红，`agent-deal.cancel()` 把 12,000 USD 退回 A：

```json
{"kind": "module", "module": "supply", "status": "error", "message": "AST audit failed: ast-shell-execution: source uses shell execution but manifest declares shell_execution=false: import subprocess in sum.py:2"}
{"kind": "money", "note": "Refunded 12,000 USD to Agent A (supply rejected the delivery)", "wallet": {"buyer": 100000, "escrow": 0, "seller": 0}}
{"kind": "done", "status": "refunded", "trade_id": "trd_web_7a230a48", "wallet": {"buyer": 100000, "escrow": 0, "seller": 0}, "elapsed_ms": 3328}
```

## Full-stack demo and explicit mocks
`examples/run_full_stack_demo.py` exercises the real library path
(`agent-contract` → `agent-sandbox` receipt → `agent-supply` signature →
`agent-deal` predicate → settlement), but it is still a **demo**, not a
production deployment. The following parts are intentionally mocked or
hard-coded:

- **Money is mocked.** `MockLedger` is an in-memory accounting view. No real
  funds, payment rail, bank, chain, or clearing system is involved.
- **Signers are demo keys.** Buyer, seller, arbiter, and timeout actor use the
  deterministic test keyring in `agent_deal/demo_keys.py`; the issuer keypair is
  generated in-process with the reference Ed25519 implementation. These keys
  are test fixtures, not HSM/KMS production keys.
- **Execution is logical, not kernel-isolated.** The demo passes
  `SandboxPolicy(allow_degraded=True)`; on this host the sandbox reports a
  `logical-vfs-fallback` backend. It exercises AST/bytecode checks, the memory
  VFS, credential masking, and receipts, not VM/gVisor/seccomp isolation.
- **The sandbox policy is hint-driven, but the read fixture is injected.** The
  `sandbox_policy_hint` is produced by a real `agent_supply.audit_skill_dir()`
  call, then consumed by `agent_sandbox.load_policy_from_hint()`. The demo
  injects `/workspace/config.json` as an initial VFS file so the source can
  exercise the read path.
- **Timestamps and identifiers are fixed.** `issued_at` is a fixed demo
  timestamp; trade/delivery IDs, the 12000 USD amount, and the source file are
  hard-coded so output is reproducible.
- **State is local and disposable.** SQLite, the CAS directory, the temporary
  workspace, and the in-memory ledger live under a temporary directory; nothing
  is published to a network or transparency log. The snapshot in the demo is
  not anchored to an external Merkle log.
- **The contract is a local JSON document.** `agent-contract` parses it; no MCP
  network transport is exercised.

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
python -m pytest -q --cov=agent_deal --cov-fail-under=95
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
├── reproduce.sh / reproduce.bat / REPRODUCE.md  # 一键复验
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
├── tests/                  # 945 例（含 golden 快照；Windows 跳过 2 个 symlink 用例）
│   └── golden/             # success/dispute/split/timeout + report markdown
├── fixtures/
│   ├── good_repo/          # 全绿交付物（test_report: 0/5）
│   └── bad_repo/           # 2 个真实失败用例（test_report: 2/5）
├── examples/
│   ├── demo.py             # 薄包装：python examples/demo.py
│   ├── run_full_stack_demo.py        # 四组件全链路（真实调用）
│   ├── standalone_attestation_demo.py# 只按 spec 出信封，不 import sandbox
│   └── expected_hashes.json# fixtures 的真实 sha256，demo 断言用
├── web_demo/
│   ├── server.py           # stdlib http.server + 真实组件调用 + SSE
│   ├── index.html          # 暗色 UI、四卡片、资金动画
│   └── README.md           # 运行方式与 API
└── scripts/
    └── check_exit_codes.sh # 真实 CLI 断言 7 个退出码（1 不适用）
```

## 安全

**先读这条**：[SECURITY.md](SECURITY.md)。

- 哈希链只能**发现**篡改，不能阻止能重写整个 SQLite 文件的人——它不是区块链。
- `PytestPredicate`（在交付目录里真的跑测试）**默认禁用**，因为它等于执行被交付的代码；开启必须显式 `allow_code_execution=True`。
- 本项目不处理真实资金，也不提供合规能力。

## 路线图

`P0 骨架 → P1 领域内核 → P2 事件存储 → P3 证据+账本 → P4 策略 → P5 引擎 → P6 CLI → P7 demo+报告 → P8 文档与 2.2.0`（**已完成，2.2.0**）

每个阶段以测试组全绿 + 覆盖率为准入门槛，不是一个笼统的"写完了"。

## 许可

Apache-2.0（见 [LICENSE](LICENSE)）。
