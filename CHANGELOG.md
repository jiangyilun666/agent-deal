# Changelog

All notable changes to `agent-deal` are recorded here. This project is
versioned as **V1 (1.0.0)**; this file intentionally starts at that single
release and keeps no earlier iteration records.

## [1.0.0] - 2026-12-19

### Current V1 capabilities

- **Verifiable deal state machine**: `PROPOSED → ESCROWED → DELIVERED →
  VERIFIED → SETTLED`, failure branches into `DISPUTED` and arbitration
  outcomes `release / refund / split`; event sourcing with `replay()` as the
  only way to derive state.
- **Integrity**: append-only SQLite event store with hash chain verification,
  idempotent command log, optimistic concurrency (`expected_version`),
  content-addressed evidence store (`cas/<ab>/<digest>`) and schema migrations.
- **Signed events and identity**: Ed25519 (RFC 8032) signatures, `did:key` /
  `did:web` identifiers, JCS (RFC 8785) canonical encoding and
  fail-closed signature checks.
- **Merkle anchoring**: `anchor export` writes `agent-deal/anchor/v1` with a
  Merkle root and signed STH (`agent-deal/sth/v1`); `anchor verify` checks
  local file consistency and the STH signature offline.
- **Pluggable policies**: `VerificationPredicate` and `Arbiter` protocols with
  a `(name, version)` registry; `TestReportPredicate` and
  `SandboxAttestationPredicate` for agent-supply / agent-sandbox evidence.
- **Engine and operational surface**: `TradeEngine` as the only write entry,
  `tick` timeout driver, ledger repair/reconciliation, `Watcher` daemon,
  CLI (`python -m agent_deal`) with JSON envelopes, audit and report,
  `MockLedger`, W3C trace context + OTLP-JSON export, DID-based peer
  authentication with replay guard, and the stdlib live web demo.
- **Spec interop**: draft interop spec `0.1` (`spec/`) with JSON Schemas and
  golden conformance vectors for non-Python implementations.

### Honest limits

- Single-node reference implementation: no validator set, no BFT, no P2P
  consensus, no distributed coordination.
- No real money movement: the only bundled ledger is the in-memory
  `MockLedger`; there is no bank, chain or payment-rail integration.
- SCITT alignment is a profile, not certification; no IETF conformance or
  interoperability testing has been passed.
- Hash chains and Merkle anchoring detect local tampering; `anchor verify`
  does not prove inclusion in a public transparency log.
- Pure-Python Ed25519 is a reference implementation and not constant-time;
  `KeyringProvider` is a mock, and prompt-injection scanning is heuristic.
- DID support validates identifiers only; OTLP output is JSON structure, not
  protobuf/gRPC.
