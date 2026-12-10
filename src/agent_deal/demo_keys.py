"""Deterministic *demo* keyring. Never use these keys for real value.

The reference CLI and the test-suite need to sign events, and a ``did:key`` is
self-certifying: signing requires the private seed.  This module derives four
fixed seeds so a demo can be reproduced byte-for-byte.  In production the keys
come from an HSM / KMS and these constants must never be used.

The public DIDs are pinned as constants and the ``NodeIdentity`` objects are
built without the (intentionally expensive) seed -> public-key validation.  The
seeds are test constants, not attacker input, and pinning them keeps the CLI
tests practical: otherwise every subprocess spends seconds re-deriving the same
four keys.  ``test_identity`` still exercises the validating constructor.
"""

from __future__ import annotations

import hashlib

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

# did:key derived from the four fixed seeds above.
BUYER_DID = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
SELLER_DID = "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"
ARBITER_DID = "did:key:z6MkhVcdx8KznZk87x4JZsqiMMr3FP9BaqDpJzA6zSrSgqRg"
TIMEOUT_DID = "did:key:z6MkopHg1pRt8urb461bCPHFVVMxpgZfmxAGA7QshswwFeVT"

TIMEOUT_ACTOR = Actor(Role.ARBITER, DID.parse(TIMEOUT_DID))


def _identity(seed: bytes, did: str) -> NodeIdentity:
    """Build a demo signer without re-deriving its public key.

    The DID/seed pair is a pinned test constant; full validation belongs to
    production key loading, not to every CLI test subprocess.
    """
    identity = NodeIdentity.__new__(NodeIdentity)
    object.__setattr__(identity, "seed", seed)
    object.__setattr__(identity, "did", DID.parse(did))
    return identity


def demo_signers() -> dict[str, NodeIdentity]:
    """A DID -> NodeIdentity map for the four demo actors."""
    return {
        BUYER_DID: _identity(_BUYER_SEED, BUYER_DID),
        SELLER_DID: _identity(_SELLER_SEED, SELLER_DID),
        ARBITER_DID: _identity(_ARBITER_SEED, ARBITER_DID),
        TIMEOUT_DID: _identity(_TIMEOUT_SEED, TIMEOUT_DID),
    }
