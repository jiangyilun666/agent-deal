"""Snapshot + incremental replay, anchored to a Merkle transparency log.

A snapshot freezes the derived state at ``seq N`` so loading applies only the
tail ``N+1..M`` -- O(1) in the snapshotted event count.  V5 adds an anchor:
the snapshot commits to ``(at_hash, state_hash)`` as a leaf in a
:class:`agent_deal.merkle.MerkleLog`, and :meth:`SnapshotEngine.load` refuses a
snapshot whose commitment does not reproduce the log root.  A forged projection
changes ``state_hash``, which changes the leaf, which breaks the proof.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from agent_deal.events.envelope import TradeEvent
from agent_deal.machine.replay import _apply, replay
from agent_deal.merkle import InclusionProof, MerkleLog, verify_inclusion
from agent_deal.models.state import TradeView

__all__ = ["SnapshotEngine", "SnapshotTamperedError", "TradeSnapshot"]


class SnapshotTamperedError(Exception):
    """The snapshot does not match the transparency log it claims to be anchored to."""


@dataclass(frozen=True, slots=True)
class TradeSnapshot:
    """A frozen view at ``at_seq`` plus its Merkle anchor."""

    trade_id: str
    at_seq: int
    at_hash: str
    event_count: int
    state_hash: str
    projection: dict[str, Any]
    merkle_root: str = ""
    inclusion_proof: dict[str, Any] | None = None

    @property
    def commitment(self) -> str:
        return f"{self.at_hash}:{self.state_hash}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "trade_id": self.trade_id,
            "at_seq": self.at_seq,
            "at_hash": self.at_hash,
            "event_count": self.event_count,
            "state_hash": self.state_hash,
            "projection": self.projection,
            "merkle_root": self.merkle_root,
            "inclusion_proof": self.inclusion_proof,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TradeSnapshot:
        return cls(
            trade_id=data["trade_id"],
            at_seq=data["at_seq"],
            at_hash=data["at_hash"],
            event_count=data["event_count"],
            state_hash=data["state_hash"],
            projection=data["projection"],
            merkle_root=data.get("merkle_root", ""),
            inclusion_proof=data.get("inclusion_proof"),
        )


class SnapshotEngine:
    """Take anchored snapshots every ``interval`` events and load from them."""

    def __init__(self, interval: int = 1000) -> None:
        if interval < 1:
            raise ValueError("snapshot interval must be positive")
        self._interval = interval

    @property
    def interval(self) -> int:
        return self._interval

    def should_snapshot(self, event_count: int) -> bool:
        return event_count > 0 and event_count % self._interval == 0

    def take(
        self, events: Sequence[TradeEvent], *, log: MerkleLog | None = None
    ) -> TradeSnapshot:
        """Freeze the view after the last event, anchoring it when ``log`` is given."""
        view = replay(events)
        snapshot = TradeSnapshot(
            trade_id=view.trade_id,
            at_seq=view.version,
            at_hash=events[-1].hash,
            event_count=len(events),
            state_hash=view.state_hash,
            projection=view.projection(),
        )
        if log is None:
            return snapshot
        proof = log.append(snapshot.commitment)
        return replace(
            snapshot, merkle_root=proof.root, inclusion_proof=proof.to_dict()
        )

    def restore(self, snapshot: TradeSnapshot) -> TradeView:
        """Rebuild the view from a snapshot alone (no events replayed)."""
        view = TradeView.from_projection(snapshot.projection)
        if view.state_hash != snapshot.state_hash:
            raise SnapshotTamperedError("snapshot projection does not reproduce state_hash")
        return view

    def verify_anchor(
        self, snapshot: TradeSnapshot, *, log: MerkleLog | None = None
    ) -> None:
        """Raise unless the snapshot's Merkle anchor verifies against the log."""
        if snapshot.inclusion_proof is None:
            raise SnapshotTamperedError("snapshot is not anchored to a Merkle log")
        proof = InclusionProof.from_dict(snapshot.inclusion_proof)
        if proof.commitment != snapshot.commitment:
            raise SnapshotTamperedError(
                "snapshot state_hash does not match its anchored commitment"
            )
        if not verify_inclusion(proof):
            raise SnapshotTamperedError("inclusion proof does not reproduce the root")
        if snapshot.merkle_root and snapshot.merkle_root != proof.root:
            raise SnapshotTamperedError("snapshot root does not match its proof")
        if log is not None and log.root != proof.root:
            raise SnapshotTamperedError("snapshot is not anchored to the trusted log root")

    def load(
        self,
        snapshot: TradeSnapshot,
        tail: Sequence[TradeEvent],
        *,
        log: MerkleLog | None = None,
    ) -> TradeView:
        """Verify the anchor, restore, then apply only the events after the snapshot."""
        self.verify_anchor(snapshot, log=log)
        state = self.restore(snapshot).to_state()
        for event in tail:
            state = _apply(state, event)
        return state.to_view()

    def load_from(
        self,
        snapshot: TradeSnapshot,
        events: Sequence[TradeEvent],
        *,
        log: MerkleLog | None = None,
    ) -> TradeView:
        tail = [event for event in events if event.seq > snapshot.at_seq]
        return self.load(snapshot, tail, log=log)
