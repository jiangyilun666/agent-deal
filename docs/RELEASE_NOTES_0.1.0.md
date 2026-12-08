# agent-deal 0.1.0

> 面向 Agent 之间交易的可验证托管与争议解决**状态机**。
> 它不搬钱、不建链、不养 Agent，只回答一件事：**这笔交易现在处于什么状态、凭什么是这个状态、谁有权让它往前走。**

## 快速开始

```bash
git clone <repo> && cd agent-deal
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

python -m agent_deal demo              # 四个剧本一次跑完
python -m agent_deal --db trades.db --clock fake propose ...
```

零运行时依赖；Python 3.11+；数据在单个 SQLite 文件里。

## 四个 demo 剧本

所有剧本都通过真实 CLI（`python -m agent_deal ... --json`）驱动，结尾 `audit --all`：

**success** — good_repo 交付 → verify 通过 → settle：

```
  propose        status=PROPOSED
  fund           status=ESCROWED reserved_minor=12000
  deliver        status=DELIVERED
  evidence       status=DELIVERED
  verify         status=VERIFIED
  settle         status=SETTLED released_minor=12000
  audit          trd_1: chain_ok=True evidence_ok=True ledger_ok=True
```

**dispute-refund** — bad_repo（test_report failures=2）→ verify 失败自动 DISPUTED → 双方证据 → refund：

```
  verify         status=DISPUTED
  arbitrate      status=REFUNDED refunded_minor=12000
  ledger         txn_0002 refund 12000 USD escrow -> buyer
```

**dispute-split** — 同上，但人工裁决 split 4000bps：

```
  arbitrate      status=SETTLED released_minor=4800 refunded_minor=7200
  ledger         txn_0002 release 4800 USD escrow -> seller
  ledger         txn_0003 refund 7200 USD escrow -> buyer
```

**timeout** — delivery-timeout 60s → 时钟推进 61s → tick 触发 cancel：

```
  tick           tick -> 1 result(s)
  ledger         txn_0002 refund 12000 USD escrow -> buyer
  audit          trd_1: chain_ok=True evidence_ok=True ledger_ok=True
```

## 四个数字

- **8 状态 / 12 条静态转换边 / 10 类事件**，全部由纯函数 replay 派生。
- **0 运行时依赖**，数据在单个 SQLite 文件里。
- 核心包（machine / store / evidence / ledger / policies / engine / cli / demo）
  **语句 + 分支覆盖率 100%**，667+ 测试。
- **8 档退出码**，`scripts/check_exit_codes.sh` 用真实 CLI 逐条断言。

## Known Limitations

- `MockLedger` 是内存态派生视图，进程重启即丢；需要时从事件流重建。
- `PytestPredicate` 未实现（执行交付物 = 执行任意代码，故意不默认启用）。
- 单机 SQLite，不做分布式协调。
- 哈希链只能**发现**篡改，不等于不可篡改。
- `verify` 的 `duration_ms` 恒为 0（保持事件可重放）。

完整清单见 [KNOWN_ISSUES.md](KNOWN_ISSUES.md)。

## 安全声明

- 不处理真实资金，不提供合规能力。
- 哈希链只能发现本地篡改，不是区块链。
- `PytestPredicate` 默认禁用；开启等于执行被交付的代码。
- 详见 [SECURITY.md](SECURITY.md)。

## 与支付层的差异化

- **x402 / AP2（支付层）** 解决"怎么付"；agent-deal 解决"付了之后这笔交易算不算完成"。
- **OpenClaw（Agent 运行时）** 跑 Agent；agent-deal 托管交易、验证交付物、裁决争议。
- **区块链托管** 靠链上共识；agent-deal 链下哈希链 + 可插拔裁决者，只发现篡改。

## 附件

- `agent_deal-0.1.0-py3-none-any.whl`（wheel）
- `agent_deal-0.1.0.tar.gz`（sdist）
