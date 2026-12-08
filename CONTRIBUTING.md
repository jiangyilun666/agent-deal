# Contributing

## 开发环境

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"         # PyPI 文件主机慢时加 -i https://mirrors.aliyun.com/pypi/simple
pip install build               # 只有 scripts/build_wheel.sh 需要
```

零运行时依赖是硬约束：`pyproject.toml` 的 `dependencies` 必须保持为空。

## 跑测试

```bash
python -m pytest -q
```

## 四件套 gate

提交前必须全部通过：

```bash
python -m pytest -q --cov=agent_deal.machine --cov=agent_deal.store --cov=agent_deal.evidence --cov=agent_deal.ledger --cov=agent_deal.policies --cov=agent_deal.engine --cov=agent_deal.cli --cov=agent_deal.demo --cov-fail-under=95
ruff check .
mypy src
bash scripts/check_exit_codes.sh
```

或一条命令：`bash scripts/release_check.sh`。

## golden 快照重生成

`tests/golden/` 下有 6 个快照（success / dispute / split / timeout 四条路径 + 两份 report markdown）。
改动 CLI 输出、事件 payload 或 demo 序列后必须重生成：

```bash
PYTHONIOENCODING=utf-8 python tests/golden/_regenerate.py
```

**坑**：Windows 控制台默认把中文按 GBK 输出，不设 `PYTHONIOENCODING=utf-8` 会把 golden 写成
GBK，跨平台出现乱码。所有子进程调用（golden、demo、测试）都带这个环境变量，新写的脚本也要带。

## 提交前

- `bash scripts/check_exit_codes.sh` 必须 7/7 通过。
- 新增命令或事件时同步更新 README 的退出码表 / 窗口表与 CHANGELOG。
- 代码问题先记进 [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md)，不在文档轮里顺手改。
- 不要为了覆盖率写空测试；状态矩阵用参数化生成。
