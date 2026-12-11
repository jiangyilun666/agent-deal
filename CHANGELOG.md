## [2.2.0] - 2026-12-11

### Added

- `web_demo/`: a stdlib-only live demo (`http.server`) of the whole stack.
  - `server.py`: `POST /api/run` really instantiates and matches
    `agent-contract` contracts, audits the seller source with `agent-supply`,
    executes it and signs the attestation with `agent-sandbox`, then verifies,
    settles or refunds with `agent-deal`'s predicate + `MockLedger`.
    `GET /api/stream` streams the truthful JSON event log over SSE.
  - `index.html`: dark single-page UI with four component cards, live terminal,
    wallet/escrow animation and a “malicious code” sabotage switch.
  - `README.md`: run instructions, API, real curl output and honest limits.
- The main README’s Demo section now shows the live web demo and the real
  `curl` JSON from a settled and a refunded cycle.

### Changed

- Version bumped to 2.2.0 (new user-facing feature, no breaking changes).

## [2.1.3] - 2026-12-11

### Added

- `reproduce.sh` (Linux/macOS) and `reproduce.bat` (Windows): one command
  creates a throw-away virtualenv, installs the four components in editable
  mode (shallow-cloning missing sibling repos), runs all four test suites, the
  full-stack demo and the six conformance vectors, then prints
  `✅ ALL TESTS PASSED - ATS STACK IS FULLY REPRODUCIBLE`. `--fast` skips the
  suites and gives the demo + vector proof.
- `REPRODUCE.md`: one-page instructions, the measured runtime, and the real
  terminal output from this machine.
- The README now opens with the one-command reproduction line.

## [2.1.2] - 2026-12-11

### Fixed

- Removed the leftover `github.com/example/agent-deal` placeholders from the
  bottom of this file. `[Unreleased]` now compares against the released
  `v2.1.2` tag, and `[0.1.0]` points at the real `0.1.0` git tag (that early
  version was tagged without a GitHub release page, so a release URL would 404).

### Added

- `spec/ADOPTION_GUIDE.md`: a 10-minute integration guide for non-Python
  implementations — envelope JSON template, RFC 8785 + Ed25519 signing steps,
  consumer verification order and failure reasons, conformance vectors, and the
  known limits of the draft.
- `.github/ISSUE_TEMPLATE/`: structured bug-report and feature-request forms
  plus `config.yml`, so external adopters can file reproducible reports.

## [2.1.1] - 2026-12-11

### Fixed

- **Missing conformance test**: added `tests/test_spec_conformance.py`, which
  loads `spec/conformance-tests/cases.json`, validates every fixture against the
  JSON Schemas, re-checks signatures and artifact digests, and asserts the
  policy-hint mapping. It runs as part of `pytest`; the 2.1.0 changelog claimed
  this file before it existed.
- **Fail-closed documentation**: the `agent-supply` opt-out is
  `--ignore-unknown`; `--fail-on-unknown` is the stricter gate, not an exception.

### Changed

- Demoted the cross-component contract from "Spec 1.0" to **Draft Interop Spec
  (v0.1)**: `spec_version` is `0.1.0` and the schema `$id` values live under
  `spec/0.1/`. The contract has one reference implementation and no external
  adopter yet.

## [2.1.0] - 2026-12-11

### Added

- Language-agnostic `spec/` directory: JSON Schemas for the signed attestation
  envelope and the supply policy hint, plus JSON conformance fixtures.
- `examples/standalone_attestation_demo.py`: an external runner that never
  imports `agent-sandbox`, emits a spec envelope, and settles a deal.
- `tests/test_spec_conformance.py` keeps the schemas and golden vectors
  mechanically checked.

### Changed

- README/test-count and coverage-gate metadata now match the current suite
  (`934 passed`, 96% full-package coverage, `--cov-fail-under=95`).

## [2.0.1] - 2026-12-10

### Added

- `anchor` subcommand: `anchor export --trade-id <id> --output <file>` writes an
  `agent-deal/anchor/v1` file (leaves + `merkle_root` + `tree_size` + a signed
  `sth`), and `anchor verify --file <file>` re-checks root, tree size and the
  Ed25519 STH signature offline, without `--db` and without touching the network.

### Fixed

- **Integration interface mismatch**: the agent-sandbox signed attestation
  envelope now matches `SandboxAttestationPredicate`, so a real sandbox receipt
  verifies end-to-end instead of failing on shape.
- **Linux CI regression**: golden fixtures are normalised for CRLF/LF so the
  snapshots compare byte-for-byte on the Linux runners.

## [2.0.0] - 2026-12-10

### Changed (breaking)

- **Protocol/spec separation**: `SPEC.md` is now normative (event envelope,
  TradeTerms, Receipt, hash/signature domains); the Python package is a
  reference implementation.
- **RFC 8785 (JCS)** canonical encoding: object keys sort by UTF-16 code units.
- **Fail-closed signing**: every event must carry `signer_did` + `actor_signature`;
  the engine refuses to write without a key, and `verify_event_binding()` rejects
  unsigned events, signer/actor mismatches (`IdentityMismatchError`) and bad
  signatures (`SignatureVerificationError`).
- **Deterministic demo keyring** (`demo_keys.py`) so the CLI and tests can sign;
  production keys belong in an HSM / KMS.

### Added

- `ManifestBindingPredicate` (anti-swap: every artifact bound to the receipt).
- `RevocationList` (CRL) in `trust/kms.py`.
- "如何独立复验" section in README: verify a receipt with no library, JCS only.

### Removed

- `dag.py`, `sync/crdt.py`, `net/gossip.py`, `net/sth.py`, `net/message.py`,
  `economics/staking.py` and their tests (no consensus / P2P layer).
- README V5/V6 sections.

## [1.0.0-rc.1] - 2026-12-10

### Changed (breaking)

- **Scope narrowed**: the project is now the *Agent Settlement & Dispute Receipt Profile
  (SCITT Profile)* -- verifiable state around a payment, not a payment rail.
- **Event non-repudiation**: `TradeEvent` gains `signer_did` + `actor_signature`, both part
  of the hashed envelope. The engine signs each event with the actor's did:key when a
  signer is configured. Legacy unsigned events keep the old hash domain.
- **Pseudo-consensus removed**: `net/consensus.py` (BFTGate + 2/3 multisig, no validator
  set) is deleted. The honest model is single-node event sourcing + optional external
  anchoring.
- **Full-stack integration**: `SandboxAttestationPredicate` verifies a signed
  `agent-sandbox` receipt, and `examples/run_full_stack_demo.py` chains
  agent-contract -> agent-supply -> agent-sandbox -> agent-deal for real.

### Fixed

- Repository hygiene: temp/golden/pip artefacts untracked and git-ignored
  (840 tracked files -> 163).

# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims
at [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.7.0] - 2026-12-10

### Added

- **节点身份**：`net/identity.py` 的 `NodeIdentity`（did:key）与 `PeerTrustStore` 白名单。
- **消息认证**：`net/message.py` 的 `SignedMessage`（Ed25519 签名）+ `ReplayGuard`（防重放）。
- **长连接 + 心跳**：`net/gossip.py` 重写为持久连接，ping/pong 每 5s，15s 判定离线。
- **BFT 多签**：`net/consensus.py` 的 `TransactionProposal` / `VoteSignature` / `BFTConfirmation` / `BFTGate`，资金事件需 2/3 确认。
- **红队测试**：伪造身份、篡改消息、重放、假死离线、未达法定数不落账。

### Changed

- Gossip 从"每消息建连"改为持久连接；`node_id` 由自报字符串改为公钥派生的 did:key。

## [0.6.0] - 2026-12-10

### Added

- **Merkle DAG**：`dag.py` 多父引用节点，节点哈希覆盖排序后的父列表，Kahn 拓扑重放。
- **P2P Gossip**：`net/gossip.py` 基于 `asyncio.start_server` / `open_connection` 的真实 TCP 同步，
  `announce` / `request` / `sync` 三种消息，分区恢复后自动收敛。
- **STH 广播**：`net/sth.py` 的 `SignedTreeHead`（Ed25519 签名）+ `TransparencyGossip`，检测分裂视图。
- **混沌测试**：`tests/chaos_test.py` 启动 3 个真实端口节点，模拟分区 + 冲突 + 恢复，断言 DAG 收敛、补偿闭环、STH 对齐。

### Changed

- DAG 的 fork 由 `compensate()` 自动生成 `CommandCompensated` 节点（多父：赢家 + 败方）。

## [0.5.0] - 2026-12-10

### Added

- **CRDT 无损合并**：败方事件不再丢弃，生成 `CommandCompensated` 补偿事实（含败方 command_id）。
- **Merkle 快照锚定**：`merkle.py` 的透明日志（RFC 6962 inclusion proof），快照加载前必须验证。
- **云原生 KMS**：`KeyProvider` 对齐 AWS/GCP 语义（`create_key`/`describe_key`/`sign`/`verify`，
  `SigningAlgorithmSpec`、`MessageType: RAW/DIGEST`），`MockAWSKMS` / `MockGCPKMS` + 具体错误码。
- **动态质押**：`stake_bps` 下放到 `TradeTerms`（单笔覆盖），`ReputationEngine` 按信誉给 2%~100%。

### Changed

- 事件目录扩到 12 类（新增 `CommandCompensated`）。
- `MergeResult.dropped` 移除，改为 `compensations` / `winners` / `compensated_command_ids`。

## [0.3.0] - 2026-12-09

### Added

- **纯 Python Ed25519**（RFC 8032 全部测试向量），`did:key` 由真实公钥派生并验签。
- **DID Document 生成器**（Ed25519VerificationKey2020）。
- **asyncio 微内核**：`AsyncTradeNode` 用 `asyncio.Lock` + OCC 串行化写入。
- **`AbstractTradeStore`** 协议 + **`FileStore`**（JSONL + 跨进程锁文件 + OCC）。
- **`PolicyEngine`**：AST 白名单沙箱表达式 DSL，动态验证/裁决，按交易绑定。
- **`TradeNodeServer`**：JSON-RPC 2.0 over HTTP + Prometheus `/metrics` + OTLP `/traces`。
- **v1 → v2 事件 upcast**：旧账本无缝升级（遥测字段移出哈希域）。

### Changed

- 事件哈希域收敛为「业务事实」：`trace_id` / `span_id` 不再参与哈希，v1 账本可原样验证。
- 事件 schema 支持 1 与 2 两个版本共存。

### Known Limitations

- Ed25519 是「正确但非恒定时间」的实现，不是侧信道加固的生产签名器。
- WebSocket 未实现（JSON-RPC over HTTP 已覆盖需求）。
- Redis / Kafka 适配器是占位接口。

## [0.2.0] - 2026-12-09

### Added

- **W3C DID 身份**：`DID` 强类型模型（`did:key` / `did:web` 严格校验），`Actor.did` 取代字符串标识。
- **可观测性**：事件信封新增 `trace_id` / `span_id`（确定性派生、参与哈希），`OTLPExporter` 输出 OTLP-JSON，引擎命令开启 span。
- **运行时守护**：`Watcher` daemon 线程，按间隔自动 tick 逾期交易。
- **AI 原生安全**：`sanitizer` 检测 prompt injection，拒绝交付并落 `SecurityViolation` 事实事件。
- **可插拔签名**：`SignatureProvider` 协议 + `SoftwareProvider`（HMAC）+ `KeyringProvider`（mock Keychain）。
- **红蓝对抗 fuzzing**：Hypothesis 随机命令序列，验证不崩溃 / 不负余额 / 终态不可变。
- 11 个事件类型（新增 `SecurityViolation` 事实事件）。

### Changed

- 事件 schema 升到 `v2`（信封含 trace 字段）；`__version__` 与 wheel 版本升到 `0.2.0`。
- 覆盖率命令扩展到 observability / security / sanitizer / watcher。

### Known Limitations

- DID 只做标识符校验，不解析 DID 文档（无网络解析器）。
- OTLP 是 JSON 结构，不是 protobuf/gRPC。
- `KeyringProvider` 是 mock，不是硬件信任根。
- 注入扫描是启发式，不是安全边界。

## [0.1.0] - 2026-12-08

### Added

- 状态机：8 个状态、12 条静态转换边（仲裁按 release/refund/split 区分），守卫与纯函数 replay。
- 事件溯源：10 类事件、sha256 哈希链、canonical JSON、事件信封 `schema_version`。
- SQLite 事件存储：append-only `events` 表、幂等命令日志、乐观并发、迁移机制。
- 内容寻址证据存储（CAS）+ 证据索引。
- `MockLedger`：buyer / seller / escrow 三类桶，escrow 不变量 `released + refunded <= reserved`，对账报告。
- 策略层：4 个验证谓词 + 2 个仲裁者 + `PolicyRegistry`。
- 命令引擎：10 个命令 + `tick` 驱动器 + `repair_ledger_from_events`。
- CLI（`python -m agent_deal`）：17 个命令、`demo` 入口、JSON envelope、8 档退出码。
- demo：4 个剧本（success / dispute-refund / dispute-split / timeout），全部经真实 CLI 驱动。
- `report --format markdown`：摘要表 + 状态时间线 + 账本流水 + 七行对比表。
- 退出码契约脚本（`scripts/check_exit_codes.sh`）、发布检查脚本、wheel 构建脚本。
- 6 个 golden 快照（4 条路径 + 2 份 report markdown）。

### Known Limitations

- `MockLedger` 是内存态派生视图，进程重启即丢；需要时从事件流重建。
- `PytestPredicate` 未实现（构造即抛 `NotImplementedError`）。
- 单机 SQLite，不做分布式协调。
- 哈希链只能**发现**篡改，不等于不可篡改（能重写整个库的人仍然能重写）。
- `verify` 的 `duration_ms` 恒为 0（保持事件可重放，见 DESIGN.md 偏差记录第 7 条）。

### Security

- 见 [SECURITY.md](SECURITY.md)。

[Unreleased]: https://github.com/jiangyilun666/agent-deal/compare/v2.2.0...HEAD
[0.1.0]: https://github.com/jiangyilun666/agent-deal/tree/0.1.0
