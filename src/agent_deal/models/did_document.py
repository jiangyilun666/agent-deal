"""W3C DID Document generation for ``did:key`` identities.

A ``did:key`` is self-certifying: the identifier *is* the public key, so the
document needs no resolver and no network.  This is the JSON a verifier would
fetch from a DID resolver; here it is generated locally from the key material.
"""

from __future__ import annotations

from typing import Any

from agent_deal.models.did import DID, DIDError, multibase_ed25519

__all__ = ["did_document"]

_CONTEXT = [
    "https://www.w3.org/ns/did/v1",
    "https://w3id.org/security/suites/ed25519-2020/v1",
]


def did_document(did: DID, public_key: bytes) -> dict[str, Any]:
    """Build the Ed25519 DID Document for ``did``."""
    if did.method != "key":
        raise DIDError("did_document only supports did:key (did:web needs an HTTPS host)")
    if did.public_key_bytes() != public_key:
        raise DIDError("public key does not match the DID")
    key_id = f"{did}#key-1"
    return {
        "@context": _CONTEXT,
        "id": str(did),
        "verificationMethod": [
            {
                "id": key_id,
                "type": "Ed25519VerificationKey2020",
                "controller": str(did),
                "publicKeyMultibase": multibase_ed25519(public_key),
            }
        ],
        "authentication": [key_id],
        "assertionMethod": [key_id],
    }
