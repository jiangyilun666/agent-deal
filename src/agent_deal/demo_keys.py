"""Deterministic *demo* keyring. Never use these keys for real value.

The reference CLI and the test-suite need to sign events, and a ``did:key`` is
self-certifying: signing requires the private seed.  This module derives three
fixed seeds so a demo can be reproduced byte-for-byte.  In production the keys
come from an HSM / KMS and these constants must never be used.
"""

from __future__ import annotations

import hashlib

from agent_deal.crypto import public_key
from agent_deal.models import Actor, Role
from agent_deal.models.did import DID
from agent_deal.net.identity import NodeIdentity

__all__ = [
    "ARBITER_DID",
    "BUYER_DID",
    "SELLER_DID",
    "TIMEOUT_ACTOR",
    "TIMEOUT_DID",
    "demo_signers",
]

_BUYER_SEED = hashlib.sha256(b"agent-deal/test/buyer").digest()
_SELLER_SEED = hashlib.sha256(b"agent-deal/test/seller").digest()
_ARBITER_SEED = hashlib.sha256(b"agent-deal/test/arbiter").digest()
_TIMEOUT_SEED = hashlib.sha256(b"agent-deal/test/timeout").digest()

BUYER_DID = str(DID.from_key(public_key(_BUYER_SEED)))
SELLER_DID = str(DID.from_key(public_key(_SELLER_SEED)))
ARBITER_DID = str(DID.from_key(public_key(_ARBITER_SEED)))
TIMEOUT_DID = str(DID.from_key(public_key(_TIMEOUT_SEED)))
TIMEOUT_ACTOR = Actor(Role.ARBITER, DID.parse(TIMEOUT_DID))


def demo_signers() -> dict[str, NodeIdentity]:
    """A DID -> NodeIdentity map for the three demo actors."""
    return {
        BUYER_DID: NodeIdentity.from_seed(_BUYER_SEED),
        SELLER_DID: NodeIdentity.from_seed(_SELLER_SEED),
        ARBITER_DID: NodeIdentity.from_seed(_ARBITER_SEED),
        TIMEOUT_DID: NodeIdentity.from_seed(_TIMEOUT_SEED),
    }
