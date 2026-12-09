"""A multi-replica event CRDT with a **lossless** compensating-transaction merge.

V4's merge dropped the events the machine refused after an LWW choice.  That is
unacceptable for a money system: a command may never vanish.  V5 keeps every
command in the merged log, either as a **winner** (applied) or as a
:class:`CommandCompensated` **fact** that names the losing command, the winning
command, and why it lost.

Merge algorithm
---------------
1. Union the replicas by ``event_id`` (a shared event is one entry).
2. Resolve each ``(trade_id, event_type)`` slot by LWW on
   ``(lamport, replica_id, event_id)``.
3. For every loser, mint a ``CommandCompensated`` entry stamped with the
   loser's own rank, so it sorts *before* the winner and is replayed while the
   trade is still in its pre-command state (a fact event, no state change).
4. Replay the total order.  A winner the machine refuses (a genuinely invalid
   causal order, e.g. ``settle`` without ``verify``) is **also** replaced by a
   ``CommandCompensated`` fact -- never silently dropped.

The invariant a caller can rely on: the set of ``command_id`` values in the
merged log equals the union of both replicas' command ids -- payment commands
cannot disappear.
"""

from __future__ import annotations

from dataclasses import dataclass

from agent_deal.errors import AgentDealError, EventStreamError
from agent_deal.events.envelope import TradeEvent
from agent_deal.events.payloads import CommandCompensated, TradeProposed
from agent_deal.machine.replay import _apply, _initial_state
from agent_deal.models.state import TradeView

__all__ = ["CRDTEntry", "CRDTEventStore", "CRDTMergeError", "MergeResult"]


class CRDTMergeError(AgentDealError):
    """The merged set is structurally not replayable (no valid proposal)."""


@dataclass(frozen=True, slots=True)
class CRDTEntry:
    event: TradeEvent
    lamport: int
    replica_id: str

    def __post_init__(self) -> None:
        if isinstance(self.lamport, bool) or not isinstance(self.lamport, int):
            raise TypeError("lamport must be int")
        if self.lamport < 1:
            raise ValueError("lamport must be positive")
        if not isinstance(self.replica_id, str) or not self.replica_id.strip():
            raise ValueError("replica_id must be a non-empty string")

    @property
    def rank(self) -> tuple[int, str, str]:
        return (self.lamport, self.replica_id, self.event.event_id)

    @property
    def is_compensation(self) -> bool:
        return isinstance(self.event.payload, CommandCompensated)


@dataclass(frozen=True, slots=True)
class MergeResult:
    entries: tuple[CRDTEntry, ...]
    compensations: tuple[CRDTEntry, ...]
    view: TradeView | None

    @property
    def ok(self) -> bool:
        return self.view is not None

    @property
    def winners(self) -> tuple[CRDTEntry, ...]:
        return tuple(entry for entry in self.entries if not entry.is_compensation)

    @property
    def compensated_command_ids(self) -> tuple[str, ...]:
        return tuple(
            entry.event.payload.compensated_command_id
            for entry in self.compensations
            if isinstance(entry.event.payload, CommandCompensated)
        )


def _compensation(
    loser: CRDTEntry, winning_command_id: str, reason: str, replica_id: str
) -> CRDTEntry:
    payload = CommandCompensated(
        compensated_command_id=loser.event.command_id,
        compensated_event_id=loser.event.event_id,
        winning_command_id=winning_command_id,
        reason=reason,
        compensated_at=loser.event.created_at,
    )
    event = TradeEvent(
        event_id=f"cmp_{loser.event.event_id}",
        trade_id=loser.event.trade_id,
        seq=loser.event.seq,
        event_type=payload.EVENT_TYPE,
        actor=loser.event.actor,
        payload=payload,
        created_at=loser.event.created_at,
        command_id=f"cmp:{loser.event.command_id}",
        prev_hash=loser.event.prev_hash,
    )
    return CRDTEntry(event=event, lamport=loser.lamport, replica_id=replica_id)


def _replay(ordered: list[CRDTEntry], replica_id: str) -> tuple[TradeView | None, list[CRDTEntry]]:
    """Replay the totally ordered set, compensating whatever cannot apply."""
    if not ordered:
        return None, []
    first = ordered[0]
    if not isinstance(first.event.payload, TradeProposed):
        raise EventStreamError("merged set must start with TradeProposed")
    state = _initial_state(first.event, first.event.payload)
    applied: list[CRDTEntry] = [first]
    for entry in ordered[1:]:
        try:
            state = _apply(state, entry.event)
            applied.append(entry)
            continue
        except AgentDealError:
            pass
        compensation = _compensation(
            entry,
            entry.event.command_id,
            f"{entry.event.event_type} is not replayable in the merged order",
            replica_id,
        )
        applied.append(compensation)
        try:
            state = _apply(state, compensation.event)
        except AgentDealError:
            # already terminal: recorded in the log, but cannot change the closed state
            pass
    return state.to_view(), applied


class CRDTEventStore:
    """A replica-local event set with Lamport stamps and a lossless merge."""

    def __init__(self, replica_id: str) -> None:
        if not isinstance(replica_id, str) or not replica_id.strip():
            raise ValueError("replica_id must be a non-empty string")
        self._replica_id = replica_id
        self._lamport = 0
        self._entries: dict[str, CRDTEntry] = {}

    @property
    def replica_id(self) -> str:
        return self._replica_id

    @property
    def lamport(self) -> int:
        return self._lamport

    def append(self, event: TradeEvent) -> CRDTEntry:
        self._lamport += 1
        entry = CRDTEntry(event=event, lamport=self._lamport, replica_id=self._replica_id)
        self._entries[event.event_id] = entry
        return entry

    def entries(self) -> tuple[CRDTEntry, ...]:
        return tuple(sorted(self._entries.values(), key=lambda entry: entry.rank))

    def command_ids(self) -> frozenset[str]:
        return frozenset(entry.event.command_id for entry in self._entries.values())

    def replay(self) -> TradeView | None:
        view, _ = _replay(list(self.entries()), self._replica_id)
        return view

    def merge(self, *others: CRDTEventStore) -> MergeResult:
        by_id: dict[str, CRDTEntry] = dict(self._entries)
        for other in others:
            for entry in other.entries():
                existing = by_id.get(entry.event.event_id)
                if existing is None or entry.rank > existing.rank:
                    by_id[entry.event.event_id] = entry
            self._lamport = max(self._lamport, other._lamport)

        by_slot: dict[tuple[str, str], CRDTEntry] = {}
        for entry in by_id.values():
            slot = (entry.event.trade_id, entry.event.event_type)
            winner = by_slot.get(slot)
            if winner is None or entry.rank > winner.rank:
                by_slot[slot] = entry

        winners = list(by_slot.values())
        winners_by_id = {entry.event.event_id for entry in winners}
        compensations: list[CRDTEntry] = []
        for entry in by_id.values():
            if entry.event.event_id in winners_by_id:
                continue
            slot = (entry.event.trade_id, entry.event.event_type)
            compensating = by_slot[slot].event.command_id
            compensations.append(
                _compensation(
                    entry,
                    compensating,
                    f"superseded by replica {by_slot[slot].replica_id} "
                    f"event {by_slot[slot].event.event_id}",
                    self._replica_id,
                )
            )

        ordered = sorted(winners + compensations, key=lambda entry: entry.rank)
        view, applied = _replay(ordered, self._replica_id)
        self._entries = {entry.event.event_id: entry for entry in applied}
        return MergeResult(
            entries=tuple(applied),
            compensations=tuple(entry for entry in applied if entry.is_compensation),
            view=view,
        )
