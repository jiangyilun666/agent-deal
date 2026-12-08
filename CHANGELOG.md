# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims
at [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
