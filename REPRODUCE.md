# 一键复验 Agent Trust Stack（30 秒看闭环，完整复验约 10 分钟）

如果你不想看冗长的文档，不想装环境，只需要执行下面这一行命令，就能验证我们的端到端闭环：

```bash
# macOS / Linux
./reproduce.sh
```

```bat
:: Windows（cmd / PowerShell）
reproduce.bat
```

脚本会创建一个一次性 venv、以 editable 模式安装四个组件、跑完四套测试、跑全栈 Demo 和 6 个一致性向量，结束时删除临时环境，不改动你的全局 Python。

## 它会做什么

| 步骤 | 内容 |
|---|---|
| a | 检查 Python 3.11+ |
| b | 临时 venv + `pip install -e` 安装 agent-deal / sandbox / supply / contract（缺兄弟仓库时自动浅克隆） |
| c | 跑四个包的全部 pytest，汇总通过数 |
| d | 全栈 Demo：supply → sandbox → deal，提取 `VERIFIED` / `SETTLED` |
| e | 6 个语言无关一致性向量 |

## 实测耗时（不美化）

- **完整模式**：约 **9 分 50 秒**（590s，Windows 11 + Python 3.11，含建 venv 与 pip 安装）。
- **`--fast`**（只跑 d + e，给出端到端证据）：约 **1.5–2.5 分钟**（pip 缓存热 84s，冷启动 151s）。
- 如果四个包已经装好，直接跑 demo + 向量约 **10 秒**。

“30 秒”只适用于依赖已装、只跑 demo + 向量；从零开始的一键模式要装环境并跑 1957 个测试，做不到 30 秒，所以这里写实测值。

## 本机真实输出（`./reproduce.sh`）

```text
==> a. checking Python (needs >= 3.11)
OK  python: Python 3.11.2
==> b. creating a throw-away virtualenv in /c/Users/32824/AppData/Local/Temp/ats-reproduce.12648/venv
==> b. installing four components in editable mode
==> b. pip install -e /c/Users/32824/Documents/deepseek-harness/default-workspace/agent-deal /c/Users/32824/Documents/deepseek-harness/default-workspace/agent-sandbox /c/Users/32824/Documents/deepseek-harness/default-workspace/agent-supply /c/Users/32824/Documents/deepseek-harness/default-workspace/agent-contract
OK  four components installed in editable mode
==> c. running all four test suites
==> c. pytest agent-contract
OK  agent-contract: 319 passed in 2.65s
==> c. pytest agent-supply
OK  agent-supply: 327 passed in 15.78s
==> c. pytest agent-sandbox
OK  agent-sandbox: 368 passed in 55.02s
==> c. pytest agent-deal
OK  agent-deal: 943 passed, 2 skipped in 366.57s (0:06:06)
OK  four suites passed: 1957 tests
==> d. running the full-stack demo and extracting the verdict
      verify:   VERIFIED
      final:    SETTLED, released 12000
OK  demo reached VERIFIED -> SETTLED
==> e. running the 6 language-agnostic conformance vectors
conformance: 6 cases checked
OK  6 conformance vectors passed

============================================================
  ✅ ALL TESTS PASSED - ATS STACK IS FULLY REPRODUCIBLE
============================================================
elapsed: 590s (temp venv removed on exit)
```
