# Known Issues

Issues found while delivering 0.1.0 that are **intentionally deferred to 0.1.1**.
Nothing here changes the correctness of the state machine; most are scalability or
scope notes.

## Correctness / semantics

1. **`verify` 的 `duration_ms` 恒为 0**。谓词耗时非确定，进 payload 会让事件哈希不可重放。
   需要真实耗时的场景应写进 `metadata`。见 DESIGN.md「与初稿的偏差记录」第 7 条。
2. **tick 的仲裁超时固定 refund**，不读 `terms.arbitration_policy`。这是有意的保守默认
   （沉默即升级时退款最不坏），不是 bug。见第 5 条偏差记录。
3. **`deliver --artifact-hash` 的 `size_bytes` 恒为 0**。只给了哈希、没有文件时无法知道大小；
   `--artifact-file` 会填入真实大小。审计只看 sha256，大小不参与判定。

## Scalability

4. **CLI 每个命令都从事件流重建账本**（`_build` 里的 `repair_ledger_from_events`）。
   MockLedger 是内存态，这是跨进程一致性的代价；代价是 O(总事件数)/命令。
   0.1.1 可以考虑把账本快照落盘。
5. **`audit --all` 逐笔重建账本**，大库上偏慢；同样可以靠账本快照缓解。

## Tooling / environment

6. **退出码脚本里的 concurrency / infrastructure 是模拟的**：并发冲突本身是环境条件，
   脚本用 `python -c` 注入，不是在 shell 里真跑两个写者。真实 CLI 路径（argparse / 派发 /
   退出码映射）仍然被完整执行。
7. **golden 快照依赖 `PYTHONIOENCODING=utf-8`**：Windows 控制台默认 GBK，不设该变量会把
   golden 写成 GBK。`tests/golden/_regenerate.py` 与所有测试子进程都已带这个变量。
8. **`python -m build` 用 `--no-isolation`**：需要当前环境已装 hatchling（`pip install -e .` 会带）。
   CI 的 release job 显式装了 `build`。
9. **symlink 测试在 Windows 本地跳过**：环境不允许创建 symlink；CI（Linux）上会跑。

## Scope / non-goals（不是 bug）

10. **`MockLedger` 不持久化**、**哈希链只发现篡改**、**不做分布式协调**、**不做真实资金**——
    这些都是 README 的 Non-goals，见 [SECURITY.md](SECURITY.md)。
11. **`PytestPredicate` 未实现**：构造即抛 `NotImplementedError`，因为执行交付物 = 执行任意代码。
12. **证据存储不加密**：CAS 是明文内容寻址，见 SECURITY.md 第 6 条。
