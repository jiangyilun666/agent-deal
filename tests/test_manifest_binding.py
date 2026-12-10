"""T-BIND: ManifestBindingPredicate binds every delivery artifact to the receipt."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from agent_deal import PolicyContractError
from agent_deal.evidence.models import Evidence
from agent_deal.policies.builtin import ManifestBindingPredicate
from tests.test_engine import make_delivery
from tests.test_sandbox_attestation import _blob, _setup


def _data(**overrides) -> dict:
    data = {
        "artifact_sha256": "b" * 64,
        "receipt": {"artifacts": {"src/x.py": "a" * 64}},
    }
    data.update(overrides)
    return data


def test_bound_artifact_passes(tmp_path) -> None:
    store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = ManifestBindingPredicate(store)
    result = predicate.verify(None, delivery, [_blob(store, _data())])
    assert result.passed is True
    assert result.metadata == {"bound": 1}


def test_missing_or_unreadable_evidence_raises(tmp_path) -> None:
    store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = ManifestBindingPredicate(store)
    with pytest.raises(PolicyContractError, match="no sandbox_attestation"):
        predicate.verify(None, delivery, [])
    ghost = Evidence(
        sha256_hex="0" * 64,
        kind="sandbox_attestation",
        size_bytes=1,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    with pytest.raises(PolicyContractError, match="cannot be read"):
        predicate.verify(None, delivery, [ghost])


def test_malformed_json_and_receipts_raise(tmp_path) -> None:
    store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = ManifestBindingPredicate(store)
    bad_json = store.put(b"not json", kind="sandbox_attestation",
                         media_type="application/json")
    with pytest.raises(PolicyContractError, match="not valid JSON"):
        predicate.verify(None, delivery, [bad_json])
    non_object = store.put(b"[]", kind="sandbox_attestation",
                           media_type="application/json")
    with pytest.raises(PolicyContractError, match="receipt object"):
        predicate.verify(None, delivery, [non_object])
    no_receipt = store.put(json.dumps({"artifact_sha256": "b" * 64}).encode(),
                           kind="sandbox_attestation", media_type="application/json")
    with pytest.raises(PolicyContractError, match="receipt object"):
        predicate.verify(None, delivery, [no_receipt])
    bad_map = _data(receipt={"artifacts": []})
    with pytest.raises(PolicyContractError, match="path -> sha256"):
        predicate.verify(None, delivery, [_blob(store, bad_map)])


def test_digest_and_artifact_mismatches_fail(tmp_path) -> None:
    store = _setup(tmp_path)
    delivery = make_delivery()
    predicate = ManifestBindingPredicate(store)
    wrong_digest = _data(artifact_sha256="c" * 64)
    result = predicate.verify(None, delivery, [_blob(store, wrong_digest)])
    assert result.passed is False
    assert result.reason == "manifest_digest_mismatch"

    unbound = _data(receipt={"artifacts": {"other.py": "a" * 64}})
    result = predicate.verify(None, delivery, [_blob(store, unbound)])
    assert result.passed is False
    assert result.reason == "artifact_not_bound"
