"""T-IDENTITY: did:key node identities and the peer trust store."""

from __future__ import annotations

import pytest

from agent_deal.net import NodeIdentity, PeerTrustStore


def test_generate_sign_and_verify() -> None:
    identity = NodeIdentity.generate()
    assert identity.node_id.startswith("did:key:")
    signature = identity.sign(b"hello")
    assert identity.verify(b"hello", signature)
    assert not identity.verify(b"other", signature)


def test_from_seed_is_deterministic() -> None:
    seed = bytes(range(32))
    assert NodeIdentity.from_seed(seed).node_id == NodeIdentity.from_seed(seed).node_id


def test_did_must_match_the_seed() -> None:
    seed = bytes(range(32))
    other = NodeIdentity.generate()
    with pytest.raises(ValueError):
        NodeIdentity(seed=seed, did=other.did)


def test_bad_seed_rejected() -> None:
    with pytest.raises(ValueError):
        NodeIdentity.from_seed(b"short")


def test_trust_store_allow_list() -> None:
    a, b = NodeIdentity.generate(), NodeIdentity.generate()
    trust = PeerTrustStore([b.did])
    assert trust.is_trusted(b.did)
    assert not trust.is_trusted(a.did)
    assert a.node_id not in trust
    trust.add(a.did)
    assert a.node_id in trust
    trust.remove(a.did)
    assert a.node_id not in trust


def test_trust_store_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        PeerTrustStore(["not-a-did"])
