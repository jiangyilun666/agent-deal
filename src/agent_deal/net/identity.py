"""Node identity: a ``did:key`` derived from an Ed25519 keypair.

V6 let a node claim any ``node_id`` it liked.  V7 derives the id from a public
key: ``did:key:z6Mk...`` *is* the public key, so a peer's signature can be
verified against the id it claims -- there is nothing to impersonate.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass

from agent_deal.crypto.ed25519 import public_key, sign, verify
from agent_deal.models.did import DID, DIDError

__all__ = ["NodeIdentity", "PeerTrustStore"]


@dataclass(frozen=True, slots=True)
class NodeIdentity:
    """A local node's signing key and its self-certifying DID."""

    seed: bytes
    did: DID

    def __post_init__(self) -> None:
        if not isinstance(self.seed, bytes) or len(self.seed) != 32:
            raise TypeError("seed must be 32 bytes")
        if not isinstance(self.did, DID) or not self.did.is_key():
            raise TypeError("did must be a did:key")
        if self.did.public_key_bytes() != public_key(self.seed):
            raise ValueError("did does not match the seed")

    @classmethod
    def generate(cls) -> NodeIdentity:
        seed = os.urandom(32)
        return cls(seed=seed, did=DID.from_key(public_key(seed)))

    @classmethod
    def from_seed(cls, seed: bytes) -> NodeIdentity:
        if len(seed) != 32:
            raise ValueError("seed must be 32 bytes")
        return cls(seed=seed, did=DID.from_key(public_key(seed)))

    @property
    def node_id(self) -> str:
        return str(self.did)

    def sign(self, data: bytes) -> bytes:
        return sign(self.seed, data)

    def verify(self, data: bytes, signature: bytes) -> bool:
        return verify(public_key(self.seed), data, signature)


class PeerTrustStore:
    """An explicit allow-list of peer DIDs (zero-trust by default)."""

    __slots__ = ("_trusted",)

    def __init__(self, dids: Iterable[str | DID] = ()) -> None:
        self._trusted: set[str] = set()
        for did in dids:
            self.add(did)

    @staticmethod
    def _normalise(did: str | DID) -> str:
        if isinstance(did, DID):
            return str(did)
        if not isinstance(did, str):
            raise TypeError("did must be str or DID")
        try:
            parsed = DID.parse(did)
        except DIDError as exc:
            raise ValueError(f"not a valid DID: {did!r}") from exc
        if not parsed.is_key():
            raise ValueError("only did:key peers can be authenticated")
        return str(parsed)

    def add(self, did: str | DID) -> None:
        self._trusted.add(self._normalise(did))

    def remove(self, did: str | DID) -> None:
        self._trusted.discard(self._normalise(did))

    def is_trusted(self, did: str | DID) -> bool:
        try:
            return self._normalise(did) in self._trusted
        except (TypeError, ValueError):
            return False

    def __contains__(self, did: object) -> bool:
        return isinstance(did, (str, DID)) and self.is_trusted(did)

    def __len__(self) -> int:
        return len(self._trusted)

    def __iter__(self):
        return iter(sorted(self._trusted))
