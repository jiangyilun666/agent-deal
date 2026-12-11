# Agent Trust Stack — Draft Interop Spec (v0.1)

> **Status: draft (`0.1.0`).** This contract has **one reference implementation**
> and **no external adopter yet**. It is published so a second implementation can
> be written against it and disagree with us in public; it is not a stable
> standard and the name is not a conformance claim.

This directory is the language-agnostic contract between the four components.
It is deliberately independent of Python: an implementation in any language can
produce or verify the documents below without importing this repository.

## Documents

| File | Direction | Purpose |
|---|---|---|
| `attestation-envelope.schema.json` | producer: `agent-sandbox`; consumer: `agent-deal` | Signed execution attestation used as settlement evidence. |
| `policy-hint.schema.json` | producer: `agent-supply`; consumer: `agent-sandbox` | Least-privilege policy suggestion for a sandbox. |
| `conformance-tests/` | any implementation | Input/expected-output JSON vectors. |

Start with **[ADOPTION_GUIDE.md](ADOPTION_GUIDE.md)** if you are implementing
this in another language: it contains the envelope JSON template, the RFC 8785 +
Ed25519 signing steps, the consumer verification order with every failure
reason, and a 10-minute checklist.

The canonical JSON encoding is RFC 8785 (JCS): object keys sort by UTF-16 code
units, there is no insignificant whitespace, and only `null`, booleans, integers,
strings, arrays, and objects are allowed. The signature domain is the UTF-8 JSON
object with `signature` removed, encoded by JCS.

## Attestation envelope

Required fields: `artifact_sha256`, `issuer_did`, `tool`, `receipt`, `issued_at`,
`signature`. `signature` is lowercase hex for a 64-byte Ed25519 signature.
`artifact_sha256` is the SHA-256 of the exact artifact bytes and must equal the
delivery manifest digest.

A consumer should verify in this order:

1. Schema and required fields.
2. `artifact_sha256` equals the delivery manifest digest.
3. `issuer_did` is on the verifier's allowlist; the DID carries the Ed25519 key.
4. The Ed25519 signature over canonical JSON minus `signature` verifies.
5. The receipt is affirmative: `receipt.success == true`, or
   `receipt.checks_passed == true` and `receipt.verdict == "allow"`.

A correctly signed receipt that attests a denial is rejected. The envelope is
not a kernel-isolation proof and does not by itself prove that a public
transparency log accepted the receipt.

## Policy hint

Required fields: `version` (1), `source`, `filesystem` (`read_only`, `write`),
`network.enabled`, `shell.enabled`, and `denied_capabilities`. Relative paths are
rooted at `/workspace`; glob patterns are reduced to their non-glob parent for
prefix-based filesystem checks. A capability listed in `denied_capabilities`
overrides an `enabled: true` flag. The hint only narrows permissions; it never
grants import rights.

## Conformance tests

`conformance-tests/cases.json` names every fixture and its expected result.
Implementers can run the fixtures with their own JSON parser, JCS encoder, and
Ed25519 verifier. The expected reasons are part of the contract:

- changed signature → `bad_attestation_signature`
- signed envelope for a different artifact → `artifact_digest_mismatch`
- unsupported policy-hint version → rejected as invalid

The fixtures use a fixed public DID and a fixed test timestamp; no private key is
published. They are test vectors, not production identities.

## Versioning

This is draft spec version `0.1.0`. The version marks "first draft published",
not "stable": while only one implementation exists, additive and clarifying
changes may land in a new `0.1.x` draft revision. Optional fields are not
allowed under the current `additionalProperties: false` schemas; a later version
must change the schema `$id` and the envelope/policy `version` fields. Breaking
changes require a new draft revision and new conformance vectors.
