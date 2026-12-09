# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims
at [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/example/agent-deal/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/example/agent-deal/releases/tag/v0.1.0
