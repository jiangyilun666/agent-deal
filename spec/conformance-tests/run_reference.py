#!/usr/bin/env python3
"""Optional reference runner for the JSON conformance vectors.

The vectors themselves are language-agnostic; this script only demonstrates one
way to execute them from Python. It is not imported by the test suite.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "src"))

from agent_deal.canonical import canonical_json  # noqa: E402
from agent_deal.models.did import DID  # noqa: E402


def _load(name: str) -> dict:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main() -> int:
    cases = _load("cases.json")
    checked = 0
    for case in cases["envelope_cases"]:
        envelope = _load(case["file"])
        did = DID.parse(envelope["issuer_did"])
        payload = canonical_json({k: v for k, v in envelope.items() if k != "signature"})
        signature = bytes.fromhex(envelope["signature"])
        is_valid = did.verify(payload, signature)
        if case["file"] == "envelope-valid.json":
            assert is_valid, "valid fixture failed signature verification"
        elif case["file"] == "envelope-invalid-signature.json":
            assert not is_valid, "tampered fixture verified"
        elif case["file"] == "envelope-artifact-mismatch.json":
            assert is_valid, "artifact fixture must be signed correctly"
            assert envelope["artifact_sha256"] != case["delivery_manifest_sha256"]
        checked += 1

    for case in cases["policy_hint_cases"]:
        hint = _load(case["file"])
        expected = case["expected"]
        if expected["valid"]:
            assert hint["version"] == 1
            assert set(hint["denied_capabilities"]).issubset(
                {"shell", "network", "file_read", "file_write"}
            )
        else:
            assert hint["version"] != 1
        checked += 1
    print(f"conformance: {checked} cases checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
