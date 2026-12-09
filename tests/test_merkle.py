"""T-MERKLE: RFC 6962 inclusion proofs for snapshot anchoring."""

from __future__ import annotations

import hashlib

import pytest

from agent_deal.merkle import InclusionProof, MerkleLog, verify_inclusion


def test_empty_log_root() -> None:
    assert MerkleLog().root == hashlib.sha256(b"").hexdigest()


def test_every_leaf_has_a_verifying_proof() -> None:
    log = MerkleLog()
    for index in range(10):
        proof = log.append(f"commit-{index}")
        assert proof.index == index
        assert proof.size == index + 1
        assert verify_inclusion(proof)
    assert len(log) == 10
    assert log.root == log.proof(9).root


def test_single_leaf_has_an_empty_path() -> None:
    log = MerkleLog()
    proof = log.append("only")
    assert proof.siblings == ()
    assert verify_inclusion(proof)


def test_proof_survives_later_appends() -> None:
    log = MerkleLog()
    first = log.append("a")
    log.append("b")
    log.append("c")
    assert first.root != log.root  # the log moved on
    assert verify_inclusion(first)  # still valid for its own (historical) root
    assert verify_inclusion(log.proof(0))


def test_forged_commitment_is_rejected() -> None:
    log = MerkleLog()
    for index in range(4):
        log.append(f"commit-{index}")
    proof = log.proof(2)
    forged = InclusionProof(
        commitment="forged",
        index=proof.index,
        size=proof.size,
        siblings=proof.siblings,
        root=proof.root,
    )
    assert not verify_inclusion(forged)


def test_proof_round_trips_through_json(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    log = MerkleLog()
    for index in range(5):
        proof = log.append(f"c{index}")
    restored = InclusionProof.from_dict(json.loads(json.dumps(proof.to_dict())))
    assert verify_inclusion(restored)


def test_out_of_range_index() -> None:
    log = MerkleLog()
    log.append("a")
    with pytest.raises(IndexError):
        log.proof(1)
    with pytest.raises(ValueError):
        InclusionProof(commitment="a", index=1, size=1, siblings=(), root="00")
