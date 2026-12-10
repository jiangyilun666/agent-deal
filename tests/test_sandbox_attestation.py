"""T-ATTEST: the sandbox.attestation predicate only trusts a signed receipt."""

from __future__ import annotations

import json

import pytest

from agent_deal import EvidenceStore, PolicyContractError
from agent_deal.canonical import canonical_json
from agent_deal.net import NodeIdentity
from agent_deal.policies.builtin import SandboxAttestationPredicate
from tests.test_engine import make_delivery


def _setup(tmp_path):
    from tests.test_engine import make_engine

    _engine, _store, _ledger, evidence_store, *_rest = make_engine(tmp_path)
    return evidence_store


def _attestation(issuer, artifact: str, **overrides) -> dict:
    data = {
        "artifact_sha256": artifact,
        "issuer_did": issuer.node_id,
        "tool": "agent-sandbox",
        "receipt": {"success": True},
        "issued_at": "2024-01-01T00:00:00.000000Z",
    }
    data.update(overrides)
    data["signature"] = issuer.sign(canonical_json(data)).hex()
    return data


def _blob(evidence_store: EvidenceStore, data: dict):
    return evidence_store.put(
        json.dumps(data).encode(), kind="sandbox_attestation", media_type="application/json"
    )


def test_signed_attestation_passes(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    blob = _blob(evidence_store, _attestation(issuer, delivery.manifest_sha256))
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])
    result = predicate.verify(None, delivery, [blob])
    assert result.passed is True


def test_tampered_attestation_fails(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    data = _attestation(issuer, delivery.manifest_sha256)
    data["receipt"] = {"success": False}  # edited after signing
    blob = _blob(evidence_store, data)
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])
    result = predicate.verify(None, delivery, [blob])
    assert result.passed is False
    assert result.reason == "bad_attestation_signature"


def test_signed_but_denied_attestation_fails(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    data = _attestation(issuer, delivery.manifest_sha256, receipt={"success": False})
    blob = _blob(evidence_store, data)
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])
    result = predicate.verify(None, delivery, [blob])
    assert result.passed is False
    assert result.reason == "attestation_denied"


def test_wrong_artifact_digest_fails(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    blob = _blob(evidence_store, _attestation(issuer, "0" * 64))
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])
    result = predicate.verify(None, delivery, [blob])
    assert result.passed is False
    assert result.reason == "artifact_digest_mismatch"


def test_untrusted_issuer_fails(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    other = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    blob = _blob(evidence_store, _attestation(issuer, delivery.manifest_sha256))
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[other.node_id])
    result = predicate.verify(None, delivery, [blob])
    assert result.passed is False
    assert result.reason == "issuer_not_allowed"


def test_missing_evidence_raises(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])
    with pytest.raises(PolicyContractError):
        predicate.verify(None, make_delivery(), [])


def test_constructor_rejects_empty_allowlist(tmp_path) -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        SandboxAttestationPredicate(_setup(tmp_path), allowed_issuers=[])


def test_missing_or_unreadable_or_invalid_evidence_raises(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])

    with pytest.raises(PolicyContractError, match="no sandbox_attestation"):
        predicate.verify(None, delivery, [])

    from datetime import UTC, datetime

    from agent_deal.evidence.models import Evidence

    ghost = Evidence(
        sha256_hex="0" * 64,
        kind="sandbox_attestation",
        size_bytes=1,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    with pytest.raises(PolicyContractError, match="cannot be read"):
        predicate.verify(None, delivery, [ghost])

    bad = evidence_store.put(b"not json", kind="sandbox_attestation",
                             media_type="application/json")
    with pytest.raises(PolicyContractError, match="not valid JSON"):
        predicate.verify(None, delivery, [bad])

    non_object = evidence_store.put(b"[]", kind="sandbox_attestation",
                                    media_type="application/json")
    with pytest.raises(PolicyContractError, match="must be a JSON object"):
        predicate.verify(None, delivery, [non_object])


def test_missing_fields_wrong_tool_and_bad_did_raise(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])

    for field in ("artifact_sha256", "issuer_did", "tool", "receipt", "signature"):
        data = _attestation(issuer, delivery.manifest_sha256)
        del data[field]
        blob = _blob(evidence_store, data)
        with pytest.raises(PolicyContractError, match="missing"):
            predicate.verify(None, delivery, [blob])

    wrong_tool = _attestation(issuer, delivery.manifest_sha256, tool="other")
    with pytest.raises(PolicyContractError, match="tool must be"):
        predicate.verify(None, delivery, [_blob(evidence_store, wrong_tool)])

    bad_type = _attestation(issuer, delivery.manifest_sha256, issuer_did=123)
    with pytest.raises(PolicyContractError, match="issuer_did must be a string"):
        predicate.verify(None, delivery, [_blob(evidence_store, bad_type)])

    bad_did = _attestation(issuer, delivery.manifest_sha256, issuer_did="not-a-did")
    with pytest.raises(PolicyContractError, match="issuer is not a DID"):
        predicate.verify(None, delivery, [_blob(evidence_store, bad_did)])


def test_bad_signature_hex_and_non_object_receipt_raise(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])

    bad_hex = _attestation(issuer, delivery.manifest_sha256)
    bad_hex["signature"] = "zz"
    with pytest.raises(PolicyContractError, match="not hex"):
        predicate.verify(None, delivery, [_blob(evidence_store, bad_hex)])

    bad_receipt = _attestation(issuer, delivery.manifest_sha256, receipt=[])
    with pytest.raises(PolicyContractError, match="receipt must be a JSON object"):
        predicate.verify(None, delivery, [_blob(evidence_store, bad_receipt)])


def test_rich_sandbox_receipt_shape_is_supported(tmp_path) -> None:
    issuer = NodeIdentity.generate()
    evidence_store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer.node_id])

    allowed = _attestation(
        issuer,
        delivery.manifest_sha256,
        receipt={"checks_passed": True, "verdict": "allow"},
    )
    assert predicate.verify(None, delivery, [_blob(evidence_store, allowed)]).passed is True

    denied = _attestation(
        issuer,
        delivery.manifest_sha256,
        receipt={"checks_passed": False, "verdict": "deny"},
    )
    result = predicate.verify(None, delivery, [_blob(evidence_store, denied)])
    assert result.passed is False
    assert result.reason == "attestation_denied"
