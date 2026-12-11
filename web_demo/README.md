# ATS Live Web Demo

A one-page, zero-CDN, stdlib-only web demo of the whole Agent Trust Stack. It
shows the four components **really running**, in order, with the money moving
in `agent-deal`'s `MockLedger`:

> Agent A hires Agent B to deliver sum/mean code. A escrows 12,000 USD, the
> stack checks the contract, audits the source, executes it, signs an
> attestation, and only then releases the money — or refunds A if supply/audit
> rejects the delivery.

![ATS live demo — settled cycle](screenshot.png)

The screenshot above is a real settled cycle from this machine; the main
README's **Demo** section also contains the raw `curl` JSON.

## Run it

From the `agent-deal` root:

```bash
python web_demo/server.py
# Agent Trust Stack demo listening on http://127.0.0.1:8080/
```

Then open <http://127.0.0.1:8080/> and press **▶️ Start Trust Cycle**.

Requirements:

- Python 3.11+ (only the standard library is needed by the server itself);
- `agent-contract`, `agent-supply` and `agent-sandbox` checked out next to
  `agent-deal` (the server bootstraps their `src/` paths automatically), or
  installed in the same interpreter.

No framework, no build step, no CDN, no external font. The frontend is a single
`index.html`; the backend is `http.server.ThreadingHTTPServer`.

## What actually runs

| Step | Real call |
|---|---|
| 1. Semantic check | `agent_contract.parse_contract()` → `AgentContract` × 2 → `match_contracts()` joins `sum.compute` |
| 2. Supply audit | `agent_supply.audit_skill_dir()` parses the source with `ast`, compares it with `manifest.json`, emits `sandbox_policy_hint` |
| 3. Sandbox execute | `agent_sandbox.load_policy_from_hint()` → `generate_attestation()` runs the code in the logical VFS → `sign_attestation()` signs the envelope with an in-process Ed25519 key |
| 4. SCITT escrow | `agent_deal.TradeEngine` funds the escrow, `SandboxAttestationPredicate` verifies the signed envelope against the manifest, then `settle()` releases or `cancel()` refunds |

The `time.sleep(0.35)` calls only exist so a human can watch the state change.

## The sabotage switch

Enable **“Agent B delivers malicious code”** before starting. The delivered
source contains `import subprocess` while `manifest.json` declares
`shell_execution: false`. `agent-supply` raises `PermissionMismatchError`; the
supply card turns red and `agent-deal.cancel()` refunds the 12,000 USD to A.

## API

```bash
# health (does the server see all four packages?)
curl -s localhost:8080/api/health

# start a run: {"malicious": true|false}
curl -s -X POST localhost:8080/api/run -H 'Content-Type: application/json' -d '{}'
# -> {"run_id": "...", "stream": "/api/stream?run_id=..."}

# live NDJSON-over-SSE events
curl -N "localhost:8080/api/stream?run_id=<id>"
```

Event kinds: `module` (running/done/error + real log line), `money` (wallet
snapshot), `done` (settled/refunded/error), `fatal`/`error`.

Real stream tail from a settled cycle on this machine:

```json
{"kind": "module", "module": "deal", "status": "done", "message": "SETTLED. 12,000 USD released to Agent B.", "data": {"state": "SETTLED", "events": 6, "state_hash": "8779330e87f8d3fc2f884e6b9508349bdf8273d90898ff63d747a10313670ef8"}}
{"kind": "money", "note": "Escrow → Agent B: 12,000 USD", "wallet": {"buyer": 88000, "escrow": 0, "seller": 12000}}
{"kind": "done", "status": "settled", "trade_id": "trd_web_34974bfc", "wallet": {"buyer": 88000, "escrow": 0, "seller": 12000}, "elapsed_ms": 7280}
```

Refunded cycle (`malicious: true`):

```json
{"kind": "module", "module": "supply", "status": "error", "message": "AST audit failed: ast-shell-execution: source uses shell execution but manifest declares shell_execution=false: import subprocess in sum.py:2"}
{"kind": "money", "note": "Refunded 12,000 USD to Agent A (supply rejected the delivery)", "wallet": {"buyer": 100000, "escrow": 0, "seller": 0}}
{"kind": "done", "status": "refunded", "trade_id": "trd_web_7a230a48", "wallet": {"buyer": 100000, "escrow": 0, "seller": 0}, "elapsed_ms": 3328}
```

## Honest limits

- **Localhost only by default.** `--host 0.0.0.0` exists for LAN demos, but this
  is not a hardened public service: no auth, no rate limiting, in-memory runs.
- **Money is a mock.** `MockLedger` is in-memory accounting; the wallet numbers
  are derived from real ledger counters + the signed event stream. No real
  funds, no chain.
- **Execution is logical.** The sandbox uses `allow_degraded=True` and reports
  `logical-vfs-fallback` (AST/bytecode gates + memory VFS), not VM/gVisor
  isolation.
- **Keys are demo keys.** Buyer/seller/arbiter use `demo_keys.py`; the issuer
  keypair is generated in-process with the reference Ed25519 implementation.
- **One process, one demo.** Runs share no durable state; the temporary
  SQLite/CAS workspace is deleted when the cycle ends.
