# SPEC — Agent Settlement & Dispute Receipt Profile (SCITT Profile)

**Version:** `2.0.0` · **Status:** reference profile, single-node.

This document is normative. The Python package is a *reference implementation*
of this document; where the two disagree, this file wins.

---

## 0. Scope

The profile describes a **verifiable state machine around a payment**:

- an agreement (terms) becomes an append-only, signed event stream;
- a delivery comes with a **signed receipt** (from a sandbox / supply-chain
  tool), not a self-written JSON;
- a settlement or dispute is a signed decision over that stream.

It does **not** describe payments, consensus, or networking. There is no
validator set and no peer-to-peer layer in this version.

---

## 1. Canonical encoding

All hashed / signed material is encoded with **RFC 8785 (JCS)**:

- object keys sorted by **UTF-16 code units**;
- no insignificant whitespace (`{"a":1,"b":2}`);
- UTF-8 output;
- numbers are **integers only** (stricter than JCS; floats, NaN and Infinity
  are rejected). Inputs are validated before encoding.

A verifier in any language that implements RFC 8785 plus the integer
restriction produces byte-identical output.

---

## 2. Event envelope

```jsonc
{
  "event_id":      "string (<=128)",
  "trade_id":      "string (<=128)",
  "seq":           1,
  "event_type":    "TradeProposed | EscrowFunded | ... | CommandCompensated",
  "actor":         { "role": "BUYER|SELLER|ARBITER|SYSTEM", "did": "did:key:..." },
  "payload":       { /* per event type; see catalogue */ },
  "created_at":    "RFC 3339 UTC with 6 fractional digits, e.g. 2024-01-01T00:00:00.000000Z",
  "command_id":    "string (<=128)",
  "prev_hash":     "64 lowercase hex",
  "schema_version": 2,
  "trace_id":      "32 lowercase hex or empty",
  "span_id":       "16 lowercase hex or empty",
  "signer_did":    "did:key:... (MUST equal actor.did)",
  "actor_signature": "128 lowercase hex (Ed25519, RFC 8032)"
}
```

### 2.1 Hash domain

```
event_hash = sha256("agent-deal/event/v1" ‖ prev_hash ‖ canonical_json(H))
```

`H` is the **business** envelope: `event_id, trade_id, seq, event_type, actor,
payload, created_at, command_id, prev_hash, schema_version`, **plus**
`signer_did` and `actor_signature` **when the event is signed**.

Legacy (unsigned) events predate the signature fields and keep the old `H`, so
an old chain still verifies.

### 2.2 Signature

```
signature = Ed25519(signer_seed, canonical_json({
    "trade_id": ..., "event_type": ..., "actor": {...},
    "payload": {...}, "command_id": ..., "schema_version": ...
}))
```

`event_id` / `seq` / `created_at` / `prev_hash` are assigned by the store at
append time and are therefore **not** signed; the actor binds the trade, the
action, the payload and the command id.

**Fail-closed:** an event without `signer_did` + `actor_signature`, or whose
`signer_did` differs from `actor.did`, or whose signature does not verify, MUST
be rejected by the state machine.

---

## 3. TradeTerms

```jsonc
{
  "title": "string", "description": "string",
  "amount": { "minor": 12000, "currency": "USD" },
  "delivery_deadline": "timestamp | null",
  "dispute_window_s": 86400,
  "verification_timeout_s": 3600,
  "settlement_timeout_s": 3600,
  "arbitration_timeout_s": 3600,
  "verification_policy": { "name": "sandbox.attestation", "version": "1.0.0" },
  "arbitration_policy":  { "name": "fixed.refund",        "version": "1.0.0" },
  "required_evidence_kinds": ["sandbox_attestation"],
  "artifact_hash": "64 hex | null",
  "metadata": {},
  "stake_bps": 0
}
```

Amounts are **integer minor units** and must be positive.

---

## 4. Receipt (sandbox attestation)

The receipt is stored as `evidence` with `kind = "sandbox_attestation"` and is
JSON of the form:

```jsonc
{
  "artifact_sha256": "64 hex",          // MUST equal the delivery manifest digest
  "issuer_did":      "did:key:...",     // MUST be on the verifier's allow-list
  "tool":            "agent-sandbox",
  "contract_digest": "sha256:...",      // optional: the agreed interface
  "receipt":         { "success": true, /* tool-specific; the manifest binding reads .artifacts */ },
  "issued_at":       "timestamp",
  "signature":       "128 hex"          // Ed25519 over canonical_json(this minus signature)
}
```

`receipt.success` must be exactly `true`; a correctly signed deny attestation is
rejected with `attestation_denied` and cannot release escrow.

---

## 5. States and transitions

`PROPOSED → ESCROWED → DELIVERED → VERIFIED → SETTLED`, with `DISPUTED`,
`REFUNDED`, `CANCELLED` as the failure branches. The full matrix lives in the
reference implementation's `machine/transitions.py` and is exercised by the
test-suite.

---

## 6. Verification recipe

### 6.1 Offline anchor verification (recommended)

The reference CLI exports an anchor file and verifies it without contacting any
network:

```bash
# export: Merkle root + signed STH over the trade's event hashes
python -m agent_deal --db trade.db anchor export --trade-id <id> --output anchor.json

# verify: recompute the root, check tree size and the Ed25519 STH signature, offline
python -m agent_deal anchor verify --file anchor.json
```

`anchor.json` is of the form:

```jsonc
{
  "schema":       "agent-deal/anchor/v1",
  "leaves":       [ {"seq": 1, "event_hash": "64 hex", "state_hash": "64 hex"}, ... ],
  "merkle_root":  "64 hex",
  "tree_size":    3,
  "sth":          { /* agent-deal/sth/v1, Ed25519-signed */ }
}
```

`anchor verify` checks the file's **internal consistency** (the leaves build the
declared root, `tree_size` matches) and the **STH signature**; it does **not**
contact a public transparency log. Exporting is not publishing: an operator who
wants external immutability must publish the exported `merkle_root` / `sth`
somewhere outside this tool.

### 6.2 Manual re-verification (no library required)

1. Decode the event JSON.
2. Recompute `event_hash` (§2.1) with a JCS encoder; compare to the stored hash.
3. Check `prev_hash` chains to the previous event's hash.
4. Rebuild the signing payload (§2.2); verify the Ed25519 signature against the
   public key inside `signer_did`.
5. For a snapshot: recompute the Merkle root over the event hashes (RFC 6962
   leaf/inner hashing) and compare to the anchored root.

See [README.md](README.md#如何独立复验) for a worked example.
