# Conformance tests

These files are the executable part of the spec. They contain no Python-specific
data: a verifier only needs JSON, canonical JSON, and Ed25519.

`cases.json` is the index. For each `envelope_cases` entry:

1. Load the named JSON object.
2. Validate it against `../attestation-envelope.schema.json`.
3. Check `artifact_sha256` against `delivery_manifest_sha256` when present.
4. Verify the Ed25519 signature over canonical JSON minus `signature`.
5. Compare the result with `expected.valid` and `expected.reason`.

For each `policy_hint_cases` entry, validate against
`../policy-hint.schema.json`, apply the mapping rules in `../README.md`, and
compare `read_roots`, `write_roots`, `network_enabled`, and `shell_enabled`.

The valid envelope's `issuer_did` is the public key; there is no private key in
this directory. A conforming verifier must reject the tampered signature and the
artifact mismatch fixtures. A conforming policy-hint consumer must reject the
version-2 fixture and must clear all paths/flags for the denied fixture.
