"""A transparent Merkle log that anchors snapshots against tampering.

V4 snapshots proved only that a projection matched its own ``state_hash`` -- an
insider could rewrite both.  V5 anchors a snapshot to an append-only Merkle tree
whose leaves commit to **``(event_hash, state_hash)``**, so a forged projection
changes the leaf and can no longer reproduce the committed root.

- leaves: ``sha256(0x00 || commitment)``, internal nodes
  ``sha256(0x01 || left || right)`` (RFC 6962 domain separation);
- every append returns the **inclusion proof** (audit path) of the new leaf;
- verification recomputes the root from the leaf + path and compares.

This is the Certificate-Transparency construction: it makes a *local* forgery
detectable by anyone holding the root.  It does not stop an operator who
rewrites the whole tree, which is why the root must be published (anchor).
"""

from __future__ import annotations

import hashlib

__all__ = ["InclusionProof", "MerkleLog", "verify_inclusion"]

_LEAF_PREFIX = b"\x00"
_NODE_PREFIX = b"\x01"


def _leaf_hash(commitment: str) -> bytes:
    return hashlib.sha256(_LEAF_PREFIX + commitment.encode()).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(_NODE_PREFIX + left + right).digest()


def _split_point(size: int) -> int:
    """Largest power of two strictly smaller than ``size`` (RFC 6962)."""
    power = 1
    while power * 2 < size:
        power *= 2
    return power


def _root_hash(leaves: list[bytes]) -> bytes:
    if not leaves:
        return hashlib.sha256(b"").digest()
    if len(leaves) == 1:
        return leaves[0]
    split = _split_point(len(leaves))
    return _node_hash(_root_hash(leaves[:split]), _root_hash(leaves[split:]))


def _proof(leaves: list[bytes], index: int) -> list[tuple[str, str]]:
    """Audit path bottom-up: ``(side, sibling_root_hex)`` pairs."""
    if len(leaves) == 1:
        return []
    split = _split_point(len(leaves))
    if index < split:
        sibling = _root_hash(leaves[split:]).hex()
        return _proof(leaves[:split], index) + [("right", sibling)]
    sibling = _root_hash(leaves[:split]).hex()
    return _proof(leaves[split:], index - split) + [("left", sibling)]


class InclusionProof:
    """The audit path of one commitment, plus the root it should reproduce."""

    __slots__ = ("commitment", "index", "size", "siblings", "root")

    def __init__(
        self,
        commitment: str,
        index: int,
        size: int,
        siblings: tuple[tuple[str, str], ...],
        root: str,
    ) -> None:
        if not 0 <= index < size:
            raise ValueError("index must be within the tree")
        self.commitment = commitment
        self.index = index
        self.size = size
        self.siblings = siblings
        self.root = root

    def to_dict(self) -> dict[str, object]:
        return {
            "commitment": self.commitment,
            "index": self.index,
            "size": self.size,
            "siblings": [list(item) for item in self.siblings],
            "root": self.root,
        }

    @classmethod
    def from_dict(cls, data: dict) -> InclusionProof:
        return cls(
            commitment=str(data["commitment"]),
            index=int(data["index"]),
            size=int(data["size"]),
            siblings=tuple((str(side), str(value)) for side, value in data["siblings"]),
            root=str(data["root"]),
        )


def verify_inclusion(proof: InclusionProof) -> bool:
    """Recompute the root from the leaf + audit path and compare."""
    node = _leaf_hash(proof.commitment)
    for side, sibling_hex in proof.siblings:
        sibling = bytes.fromhex(sibling_hex)
        node = _node_hash(sibling, node) if side == "left" else _node_hash(node, sibling)
    return node.hex() == proof.root


class MerkleLog:
    """Append-only commitment log with inclusion proofs."""

    def __init__(self) -> None:
        self._commitments: list[str] = []

    def __len__(self) -> int:
        return len(self._commitments)

    def append(self, commitment: str) -> InclusionProof:
        self._commitments.append(commitment)
        return self.proof(len(self._commitments) - 1)

    def append_many(self, commitments: list[str]) -> None:
        self._commitments.extend(commitments)

    @property
    def root(self) -> str:
        return _root_hash([_leaf_hash(item) for item in self._commitments]).hex()

    def proof(self, index: int) -> InclusionProof:
        if not 0 <= index < len(self._commitments):
            raise IndexError("index outside the log")
        leaves = [_leaf_hash(item) for item in self._commitments]
        return InclusionProof(
            commitment=self._commitments[index],
            index=index,
            size=len(leaves),
            siblings=tuple(_proof(leaves, index)),
            root=_root_hash(leaves).hex(),
        )
