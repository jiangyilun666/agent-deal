"""T-DID-DOC: real Ed25519-backed DID identities and DID Documents."""

from __future__ import annotations

import pytest

from agent_deal import DID, DIDError
from agent_deal.crypto import generate_keypair, sign
from agent_deal.models.did_document import did_document


def test_from_public_key_round_trips() -> None:
    seed, public = generate_keypair(bytes(range(32)))
    did = DID.from_key(public)
    assert did.public_key_bytes() == public
    assert DID.parse(str(did)) == did


def test_did_verifies_a_real_signature() -> None:
    seed, public = generate_keypair(bytes(range(32)))
    did = DID.from_key(public)
    message = b"fund trd_1"
    assert did.verify(message, sign(seed, message))
    assert not did.verify(b"other", sign(seed, message))


def test_did_key_has_no_private_material() -> None:
    seed, public = generate_keypair(bytes(range(32)))
    did = DID.from_key(public)
    assert seed not in str(did).encode()
    assert public.hex() not in str(did)


def test_did_web_cannot_verify() -> None:
    with pytest.raises(DIDError):
        DID.parse("did:web:example.com").public_key_bytes()


def test_did_document_structure() -> None:
    _, public = generate_keypair(bytes(range(32)))
    did = DID.from_key(public)
    document = did_document(did, public)
    assert document["id"] == str(did)
    assert "@context" in document
    method = document["verificationMethod"][0]
    assert method["type"] == "Ed25519VerificationKey2020"
    assert method["controller"] == str(did)
    assert method["publicKeyMultibase"].startswith("z")
    assert document["authentication"] == [f"{did}#key-1"]
    assert document["assertionMethod"] == [f"{did}#key-1"]


def test_did_document_rejects_key_mismatch() -> None:
    _, public = generate_keypair(bytes(range(32)))
    _, other = generate_keypair(bytes(range(1, 33)))
    did = DID.from_key(public)
    with pytest.raises(DIDError):
        did_document(did, other)


def test_did_document_rejects_did_web() -> None:
    _, public = generate_keypair(bytes(range(32)))
    with pytest.raises(DIDError):
        did_document(DID.parse("did:web:example.com"), public)
