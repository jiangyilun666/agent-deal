# Agent Settlement & Dispute Receipt Profile（agent-deal）中文说明

**中文** · [English README](README.md)

- **版本：** 1.0.0（V1）
- **包名 / 命令：** `agent_deal` / `python -m agent_deal`
- **许可：** Apache-2.0
- **Python：** 3.11+
- **运行时依赖：** 无（纯标准库）
- **状态：** SCITT profile 收窄版（签名事件 / did:key 身份 / 可锚定快照）。

## 一句话定位

agent-deal 是面向 Agent 间交易的**可验证托管与争议解决状态机参考实现**：
用事件溯源记录“这笔交易处于什么状态、为什么、谁能推进它”，并让每个结论可追溯到密钥与证据。

它不碰钱、不做链、不跑 Agent。付款怎么发生是支付层（如 x402）的事；它回答的是
“付了之后，这笔交易算不算完成”。这是**单节点**实现，没有共识层、没有 validator set。

## 专业词汇注释

| 术语 | 白话解释 | 在本项目里指什么 |
| --- | --- | --- |
| SCITT | IETF 的“透明可验证回执”方向的一套概念 | 本仓库是 **SCITT 形状的 profile**，不是标准认证；未通过 IETF 一致性/互操作测试 |
| 回执（Receipt） | 对交付或处置结果的可验证记录 | 签名事件 + 证据引用 + 可锚定快照；`SandboxAttestationPredicate` 可消费沙箱回执 |
| 托管（Escrow） | 先把钱/权益冻结，满足条件再释放或退款 | 状态机 `PROPOSED → ESCROWED → DELIVERED → VERIFIED → SETTLED`，失败分支 `DISPUTED` |
| 事件溯源 | 不直接改状态，只追加事件，再回放算出状态 | 所有变化写成 `TradeEvent`；`replay(events)` 是唯一的派生方式 |
| 争议托管 / 裁决 | 双方谈不拢时由仲裁者决定释放、退款或拆分 | `Arbiter` 可插拔；结果 `release / refund / split` 由签名事件记录 |
| Merkle 锚定 / STH | 把一批事件哈希压成一个根，并用签名头固定 | `anchor export` 产出 `agent-deal/anchor/v1` 与 `agent-deal/sth/v1`；`anchor verify` 只做离线自洽性+验签 |
| JCS | RFC 8785 规定的“规范化 JSON”，让哈希可复现 | 事件哈希与签名域都走 JCS；金额必须是最小单位整数，拒绝浮点/NaN |
| 谓词验证（VerificationPredicate） | 用可插拔规则判断交付物是否合格 | `TestReportPredicate`、`SandboxAttestationPredicate` 等；谓词崩溃记 `infrastructure_error`，不算“交付物不合格” |
| MockLedger | 只记账、不真正转账的账本 | 默认且唯一内置 `Ledger`：内存态、进程重启即丢、由事件流重建 |

## 示例说明

### 1. 跑通四个演示剧本

```bash
python -m agent_deal demo --scenario timeout
```

`demo` 通过真实 CLI（`python -m agent_deal ... --json`）驱动 `success`、`dispute-refund`、
`dispute-split`、`timeout` 四个剧本，并为每个剧本运行 `audit` 检查链、证据和账本一致性。
`--scenario all` 一次跑完；不传 `--scenario` 也是全跑。

### 2. 离线锚定与复验

```bash
python -m agent_deal --db trade.db anchor export --trade-id trd_1 --output anchor.json
python -m agent_deal anchor verify --file anchor.json
```

`anchor export` 导出 Merkle 根、叶子与签名 STH，只**导出**不发布；`anchor verify` 不读数据库、不联网，
只校验**文件自洽性 + STH 签名**，**不会**联系任何公共透明日志。需要外部不可篡改性，必须由运维把
`merkle_root` / `sth` 归档到另一个信任域。

### 3. 生成交易报告 / 实时演示

```bash
python -m agent_deal report --trade-id trd_1 --format markdown
python web_demo/server.py        # http://127.0.0.1:8080/
```

报告输出摘要、状态时间线、账本流水与对比表；`web_demo/server.py` 是零 CDN、纯标准库的演示，
后端真实调用 `agent_contract`、`agent_supply`、`agent_sandbox` 与本库，资金走真实 `MockLedger`。

## 能力与诚实边界

**能做的：**

- 事件溯源状态机（8 状态 / 12 条转换边 / 10 类事件），SQLite 只追加事件存储、幂等命令日志、
  乐观并发、哈希链校验；内容寻址证据存储与 schema 迁移；
- 纯 Python Ed25519（RFC 8032）签名事件、`did:key` / `did:web` 标识、JCS 规范化、fail-closed 验签；
- Merkle 快照与 STH 导出/离线校验；
- 可插拔 `VerificationPredicate` / `Arbiter`、引擎、`tick` 超时驱动、账本重建、`Watcher` 守护进程、
  结构化 CLI、审计与报告、OTLP-JSON 追踪、基于 DID 的对等认证与重放防护、stdlib 实时 Web 演示；
- 跨语言草案规范 `0.1`（`spec/`）：JSON Schema 与黄金一致性用例。

**诚实的边界：**

- **不处理真实资金**：`MockLedger` 是内存态记账，不持久化；没有银行/链/支付通道集成。
- **单节点参考实现**：没有 validator set、BFT、P2P 同步或分布式协调。
- **SCITT 对齐不是认证**：没有通过 IETF 一致性或互操作测试。
- **哈希链与锚定只发现本地篡改**：能重写整个数据库并重算链的人可以绕过；`anchor verify` 不证明公共日志收录。
- **密码学是参考实现**：纯 Python Ed25519 非常量时间，生产密钥应放在 HSM/KMS/`cryptography` 后端；
  `KeyringProvider` 是 mock；提示注入扫描是启发式过滤，不是安全边界。
- DID 只校验标识符（不解析 DID 文档）；OTLP 是 JSON 结构，不是 protobuf/gRPC。
- 是参考实现，不是生产级审计过的结算系统。

## 与 ATS 其他组件 / OMNI 的关系

- ATS 组件：本仓库负责**托管状态机与争议/回执**；上游 [agent-contract](https://github.com/jiangyilun666/agent-contract)
  做契约与握手检查，[agent-supply](https://github.com/jiangyilun666/agent-supply) 做技能审计与签名，
  [agent-sandbox](https://github.com/jiangyilun666/agent-sandbox) 生成沙箱回执，本库通过
  `SandboxAttestationPredicate` 验证并结算。`examples/run_full_stack_demo.py` 串联了这条链路（仍是 demo）。
- OMNI 是独立的本地优先桌面 Agent 项目（[omni](https://github.com/jiangyilun666/omni)），
  与本组件没有代码级依赖；本组件不声称已被 OMNI 生产集成。

## 验证与测试（本轮实测）

在本机 Windows 上运行（2026-12-19）：

```text
python -m pytest -q        -> 952 passed, 2 skipped（跳过的是 symlink 用例，本机环境不允许）
python -m ruff check .     -> All checks passed!
python -m mypy             -> Success: no issues found in 64 source files
```

本轮**没有**重测覆盖率（CI 以 `--cov-fail-under=95` 为门禁）；完整测试耗时约 6 分 49 秒。
测试里的 `python -m pytest -q` 之外，README 快速开始还列出了 `scripts/check_exit_codes.sh`。

## 文档导航

- 详细技术参考（英文，主要文档）：[README.md](README.md)
- 规范与设计：[SPEC.md](SPEC.md)、[DESIGN.md](DESIGN.md)、[spec/ADOPTION_GUIDE.md](spec/ADOPTION_GUIDE.md)
- 安全模型与已知限制：[SECURITY.md](SECURITY.md)、[KNOWN_ISSUES.md](KNOWN_ISSUES.md)
- 变更记录：[CHANGELOG.md](CHANGELOG.md) · 一键复验：[REPRODUCE.md](REPRODUCE.md)
