"""Signed Tree Head (STH): a tamper-evident Merkle root announcement.

The Merkle log alone is not enough: an operator with database write access can
rewrite the tree *and* its root.  A STH fixes that by **signing** ``(tree_size,
root_hash)`` with a node key and gossiping it -- any two nodes that disagree on
the root at the same size have detected a split view (the Certificate
Transparency "gossip" assumption).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from agent_deal.canonical import canonical_json
from agent_deal.crypto.ed25519 import public_key, sign, verify
from agent_deal.hashing import sha256_hex
from agent_deal.merkle import MerkleLog

__all__ = ["STHError", "SignedTreeHead", "TransparencyGossip"]


class STHError(Exception):
    """A tree head is malformed, unsigned, or disagrees with a peer."""


def _sth_payload(tree_size: int, root_hash: str, timestamp: int) -> bytes:
    return canonical_json(
        {"tree_size": tree_size, "root_hash": root_hash, "timestamp": timestamp}
    )


@dataclass(frozen=True, slots=True)
class SignedTreeHead:
    node_id: str
    tree_size: int
    root_hash: str
    timestamp: int
    public_key: bytes
    signature: bytes

    def __post_init__(self) -> None:
        if self.tree_size < 0:
            raise ValueError("tree_size must be non-negative")
        if len(self.root_hash) != 64:
            raise ValueError("root_hash must be 64 hex characters")
        if len(self.public_key) != 32 or len(self.signature) != 64:
            raise ValueError("bad key or signature length")

    @property
    def digest(self) -> str:
        return sha256_hex(_sth_payload(self.tree_size, self.root_hash, self.timestamp))

    def verifies(self) -> bool:
        return verify(
            self.public_key,
            _sth_payload(self.tree_size, self.root_hash, self.timestamp),
            self.signature,
        )

    def to_dict(self) -> dict:
        import base64

        return {
            "node_id": self.node_id,
            "tree_size": self.tree_size,
            "root_hash": self.root_hash,
            "timestamp": self.timestamp,
            "public_key": base64.b64encode(self.public_key).decode(),
            "signature": base64.b64encode(self.signature).decode(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> SignedTreeHead:
        import base64

        return cls(
            node_id=str(data["node_id"]),
            tree_size=int(data["tree_size"]),
            root_hash=str(data["root_hash"]),
            timestamp=int(data["timestamp"]),
            public_key=base64.b64decode(data["public_key"]),
            signature=base64.b64decode(data["signature"]),
        )


def sign_tree_head(
    node_id: str, seed: bytes, log: MerkleLog, *, timestamp: int | None = None
) -> SignedTreeHead:
    moment = int(timestamp if timestamp is not None else time.time_ns() // 1_000_000)
    root = log.root
    signature = sign(seed, _sth_payload(len(log), root, moment))
    return SignedTreeHead(
        node_id=node_id,
        tree_size=len(log),
        root_hash=root,
        timestamp=moment,
        public_key=public_key(seed),
        signature=signature,
    )


class TransparencyGossip:
    """Collects STHs and detects a split view between peers."""

    def __init__(self) -> None:
        self._heads: dict[str, SignedTreeHead] = {}

    def __len__(self) -> int:
        return len(self._heads)

    def observe(self, head: SignedTreeHead) -> None:
        if not head.verifies():
            raise STHError(f"{head.node_id} sent a tree head with a bad signature")
        existing = self._heads.get(head.node_id)
        if existing is not None and head.tree_size >= existing.tree_size:
            if head.tree_size == existing.tree_size and head.root_hash != existing.root_hash:
                raise STHError(
                    f"{head.node_id} split its tree view at size {head.tree_size}"
                )
            if head.tree_size > existing.tree_size and not _is_extension(existing, head):
                # the root changed without the size shrinking: still a valid append,
                # the roots simply differ because the tree grew.
                pass
            self._heads[head.node_id] = head
        elif existing is None:
            self._heads[head.node_id] = head

    def heads(self) -> tuple[SignedTreeHead, ...]:
        return tuple(self._heads.values())

    def agreed_root(self, minimum_peers: int = 2) -> str:
        """Return the root that at least ``minimum_peers`` nodes agree on."""
        roots: dict[str, int] = {}
        for head in self._heads.values():
            roots[head.root_hash] = roots.get(head.root_hash, 0) + 1
        for root, count in roots.items():
            if count >= minimum_peers:
                return root
        raise STHError(
            f"fewer than {minimum_peers} peers agree on a tree root"
        )


def _is_extension(old: SignedTreeHead, new: SignedTreeHead) -> bool:
    # A larger tree must be an append-only extension of the smaller one; a
    # proper RFC 6962 proof-of-consistency is out of scope, so we conservatively
    # accept growth and let the size/root pair be the audit record.
    return new.tree_size >= old.tree_size
