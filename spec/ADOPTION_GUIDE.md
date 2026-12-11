# How to integrate ATS into your agent framework

> **10-minute guide.** 《如何将 ATS 接入你的 Agent 框架》——本指南面向非 Python
> 实现者：你不需要安装、导入或运行 ATS 的任何代码，就能产出 agent-deal 能验收的
> 一致性回执，或者反过来校验别人产出的回执。

This guide targets the **Draft Interop Spec (v0.1)** in this directory. Read it
as a draft, not a stable standard: there is one reference implementation and no
external adopter yet. The normative JSON Schemas are
[`attestation-envelope.schema.json`](attestation-envelope.schema.json) and
[`policy-hint.schema.json`](policy-hint.schema.json); executables vectors live in
[`conformance-tests/`](conformance-tests/). If this guide and a schema disagree,
the schema wins.

You only need three primitives:

| Primitive | Standard | Notes |
|---|---|---|
| SHA-256 | FIPS 180-4 | lowercase hex output |
| RFC 8785 (JCS) canonical JSON | RFC 8785 | keys sorted by UTF-16 code units, no whitespace, UTF-8, no floats |
| Ed25519 | RFC 8032 | 64-byte signature, lowercase hex (128 chars) |

Nothing in the envelope is Python-specific. A Node, Go, Rust or JVM
implementation that has the three primitives above is a first-class producer.

---

## Which layer are you integrating?

Pick **one**; the four ATS components are deliberately not a monolith.

| You are... | Produce / consume | Contract |
|---|---|---|
| an execution sandbox / runner | produce a signed **attestation envelope** | §1 below |
| a settlement / escrow / policy engine | consume an attestation envelope | §2 below |
| a supply-chain auditor | produce a **policy hint** | §3 below |
| a runtime sandbox | consume a policy hint | §3 below |

The 10-minute path is §1 + §2. §3 is optional.

---

## 1. Produce an envelope (producer side)

### 1.1 Digest the artifact

`sha256(` the **exact bytes** you executed or delivered. The result must be
lowercase hex and must equal the delivery manifest digest the consumer holds;
otherwise the consumer rejects with `artifact_digest_mismatch`.

```text
artifact_sha256 = lower_hex( sha256( artifact_bytes ) )   # 64 chars
```

### 1.2 Fill the envelope template

`additionalProperties: false`, so do not add fields. Replace every `<...>`; the
finished object must validate against the schema.

```json
{
  "artifact_sha256": "<64 lowercase hex sha-256 of the artifact bytes>",
  "issuer_did": "did:key:z<base58btc multicodec Ed25519 public key>",
  "tool": "agent-sandbox",
  "receipt": {
    "success": true
  },
  "issued_at": "2026-12-11T00:00:00.000000Z",
  "signature": "<128 lowercase hex Ed25519 signature>"
}
```

The `receipt` object is tool-specific. The consumer accepts **either** shape:

```json
{"success": true}
```

```json
{"checks_passed": true, "verdict": "allow", "note": "optional tool data"}
```

A correctly signed receipt that says `success: false`, or
`checks_passed: false` / `verdict: "deny"`, is rejected with
`attestation_denied`. A denial is a valid envelope; it simply cannot release
escrow.

> **Draft limitation:** in v0.1 the schema pins `tool` to the constant
> `"agent-sandbox"`. If you are a different producer, either set that value for
> compatibility with the current consumer, or say so in an issue — widening
> `tool` is a deliberate future change, not an accident.

### 1.3 Canonicalize and sign

The signature domain is the **envelope with `signature` removed**, encoded with
RFC 8785:

```text
payload = JCS( envelope without the "signature" key )
signature = lower_hex( Ed25519_sign( private_key, payload ) )   # 128 chars
```

JCS details that bite implementations:

- sort object keys by **UTF-16 code units** (not byte order);
- no insignificant whitespace;
- UTF-8 bytes on the wire;
- integers only — no floats, no `NaN`/`Infinity`;
- `null`, booleans, strings, arrays and objects are allowed.

A JCS library that already implements RFC 8785 can be used as-is; do not
hand-roll "sort keys and strip spaces" unless you also handle escaping and
UTF-16 ordering.

### 1.4 Self-check before you hand it over

Run the language-agnostic vectors: load `conformance-tests/cases.json`, apply
your parser + JCS + Ed25519 to each fixture, and compare with `expected`. You
should reproduce `valid: true` for `envelope-valid.json`,
`bad_attestation_signature` for `envelope-invalid-signature.json`, and
`artifact_digest_mismatch` for `envelope-artifact-mismatch.json`. The fixtures
carry no private key; they are test vectors, not production identities.

---

## 2. Consume an envelope (consumer side)

Verify in this exact order and stop at the first failure:

1. **Schema + required fields.** Reject anything that is not an object, or that
   lacks `artifact_sha256`, `issuer_did`, `tool`, `receipt`, `issued_at`,
   `signature`.
2. **Artifact binding.** `artifact_sha256` must equal the delivery's
   `manifest_sha256`; otherwise reject as `artifact_digest_mismatch`.
3. **Issuer policy.** `issuer_did` must parse as `did:key` and be on your
   allowlist; otherwise `issuer_not_allowed`. Never trust a self-asserted DID.
4. **Signature.** Verify Ed25519 over `JCS(envelope without signature)`;
   otherwise `bad_attestation_signature`.
5. **Affirmative receipt.** Accept `receipt.success == true`, or
   `receipt.checks_passed == true` **and** `receipt.verdict == "allow"`.
   Anything else is `attestation_denied`.
6. **Evidence handling.** Store the exact envelope bytes content-addressed; the
   signature binds the JSON object, not the file name.

Reference reasons, if you implement the same predicate surface:

| Failure | Reason string |
|---|---|
| artifact digest differs from the manifest | `artifact_digest_mismatch` |
| issuer not on the allowlist | `issuer_not_allowed` |
| signature invalid | `bad_attestation_signature` |
| signed but not affirmative | `attestation_denied` |
| malformed / missing required field | reject as invalid (the reference consumer raises a contract error) |

What this predicate proves and does not prove:

- **proves**: a holder of the `issuer_did` key signed this exact JSON, this
  artifact digest, and this receipt verdict;
- **does not prove**: kernel-level isolation, that a public transparency log
  accepted the receipt, or that the artifact was actually executed. Those are
  separate layers; do not claim them.

---

## 3. Policy hint (optional, supply-chain → sandbox)

A hint is a *narrowing suggestion*, never a grant. Minimum shape:

```json
{
  "version": 1,
  "source": "<who produced this hint, e.g. manifest+ast>",
  "filesystem": {"read_only": ["src/**"], "write": []},
  "network": {"enabled": false},
  "shell": {"enabled": false},
  "denied_capabilities": []
}
```

Consumer rules (all of them matter):

- relative paths are rooted at `/workspace`;
- glob patterns are reduced to their non-glob parent for prefix checks, so
  `config/*.json` becomes read root `/workspace/config`;
- `denied_capabilities` (subset of `shell`, `network`, `file_read`,
  `file_write`) overrides `enabled: true`; it never widens;
- `version` must be `1`; an unknown version is rejected;
- a hint can only remove permissions relative to the host policy.

---

## 4. The 10-minute checklist

- [ ] SHA-256 of the exact artifact bytes, lowercase hex.
- [ ] Envelope has exactly the six schema fields, `tool` as above.
- [ ] Canonical JSON = RFC 8785 of envelope minus `signature`.
- [ ] Ed25519 over those bytes; lowercase hex, 128 chars.
- [ ] `issuer_did` is a `did:key` whose key you control; consumer has it on an
      allowlist.
- [ ] Receipt is affirmative (`success: true`, or `checks_passed: true` +
      `verdict: "allow"`).
- [ ] Vectors from `conformance-tests/cases.json` pass on your implementation.
- [ ] You are not claiming kernel isolation or transparency-log inclusion.

## 5. Where to stop, and what to tell us

This draft is deliberately narrow: single reference implementation, reference
Ed25519 (not constant-time, not for production secrets), no real funds, no
network-level enforcement. If you build an adapter:

- open an issue with the bug-report template if a vector fails;
- open a feature request if you need `tool` widened or another field clarified;
- send the SHA-256 of your implementation's output for a vector, so the result
  is reproducible.

That is the whole integration. No ATS code is imported on your side.
