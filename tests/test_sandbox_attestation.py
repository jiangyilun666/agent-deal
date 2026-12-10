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
