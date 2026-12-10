# Known Issues

**Current state: 2.0.x.** This is not a bug tracker — it is an honest list of
limits that still apply to the code on `main`. Old progress notes and
already-fixed entries have been removed; everything below was re-verified
against the current source.

## Cryptography

1. **Ed25519 是纯 Python 参考实现，非常量时间。** `src/agent_deal/crypto/ed25519.py`
   以 RFC 8032 向量为准、逐行可审计，但没有做侧信道加固，不是生产签名器。生产环境
   应把 HSM / KMS / `cryptography` 后端放到 `KeyProvider` 后面，事件信封不变。见
   README「Cryptography honesty」。

## Bookkeeping / storage

2. **`MockLedger` 是内存态派生视图，进程重启即丢。** CLI 每个命令的 `_build` 都会先
   调用 `repair_ledger_from_events` 从事件流重建账本（`cli/main.py`），否则 `fund` 的
   reserve 会在 `settle` 之前消失。代价是 O(总事件数)/命令；账本快照落盘是后续工作。

## Policies

3. **`PytestPredicate` 刻意未实现**：构造即抛 `NotImplementedError`
   （`policies/builtin.py`）。在交付目录里跑 pytest 等价于执行对方提交的任意代码，
   想开启必须自己实现并显式承担风险；默认路径是只读 `test_report` 的
   `TestReportPredicate`。

## Anchoring

4. **`anchor export` 只导出、不发布。** 导出的 `agent-deal/anchor/v1` 携带 Merkle 根
   与签名 STH（`agent-deal/sth/v1`），但工具不会把根 / STH 发布到任何外部透明日志或
   第三方——外部不可篡改性需要运维自己把 `merkle_root` / `sth` 归档到另一个信任域。
5. **`anchor verify` 不联网。** 它重算 Merkle 根、核对 `tree_size` 并校验 STH 的
   Ed25519 签名，即「文件自洽性 + 签名」；它**不**确认「这条根已被公共日志收录」，
   两者不要混淆。

## V2 引入的诚实边界（仍然成立）

6. **DID 只校验标识符**：没有 DID 文档解析器（`did:key` 不校验签名持有，`did:web` 不拉取 HTTPS 文档）。
7. **OTLP 是 JSON 结构**：`resourceSpans` / `scopeSpans` / `spans` 字段对齐 OTel-JSON，但不是 protobuf/gRPC 编码；需要 gRPC 的部署要走 Collector 转换。
8. **`KeyringProvider` 是 mock**：密钥写进 JSON 文件，不是硬件信任根；不要当作 TPM / Secure Enclave 使用。
9. **注入扫描是启发式**：正则命中常见措辞，不是完备的 prompt-injection 防护；LLM 验证器仍必须把交付字节当不可信输入。
10. **Watcher 是单进程 daemon**：不跨节点协调，多实例部署需要外部 leader 选举。

## Scope / non-goals（不是 bug）

- `MockLedger` 不持久化、哈希链只**发现**篡改、不做分布式协调、不做真实资金——见
  [SECURITY.md](SECURITY.md) 与 README 的 Non-goals。
- 单机 SQLite：没有 validator set、没有 BFT、没有 P2P 同步层。
