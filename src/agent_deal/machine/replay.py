"""Pure replay: ``Sequence[TradeEvent] -> TradeView``.

This module is the heart of the "no direct state mutation" rule.  It imports no
clock and no ledger, reads nothing from disk, and mutates nothing: given the same
events it always returns the same view with the same ``state_hash``.

``until_seq`` replays a prefix, which is how an audit answers "what did the trade
look like just before the dispute was opened?".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from agent_deal.errors import EventStreamError, InvalidTransition
from agent_deal.events.envelope import TradeEvent
from agent_deal.events.payloads import (
    ArbitrationDecided,
    CommandCompensated,
    DeliverySubmitted,
    DisputeOpened,
    EscrowFunded,
    EvidenceAttached,
    SecurityViolation,
    SettlementReleased,
    TradeCancelled,
    TradeProposed,
    VerificationFailed,
    VerificationPassed,
)
from agent_deal.machine.guards import run_guards
from agent_deal.machine.transitions import resolve
from agent_deal.models.enums import TradeStatus
from agent_deal.models.state import EvidenceRef, TradeState, TradeView

__all__ = ["replay", "replay_snapshots"]


def replay(
    events: Sequence[TradeEvent],
    until_seq: int | None = None,
) -> TradeView:
    """Replay ``events`` into the current :class:`TradeView`.

    An empty stream raises :class:`EventStreamError` (reason ``empty``) instead
    of inventing an initial state: a trade that was never proposed does not
    exist, and silently returning "PROPOSED" would let a caller fabricate one.

    Raises:
        EventStreamError: empty stream, wrong first event, sequence gap,
            trade mismatch, or a broken hash chain.
        InvalidTransition: the stream asks for an edge the machine does not have.
        GuardViolation: a guard rejects one of the events.
    """
    return replay_snapshots(events, until_seq=until_seq)[-1]


def replay_snapshots(
    events: Sequence[TradeEvent],
    until_seq: int | None = None,
) -> tuple[TradeView, ...]:
    """Replay and return the view after every applied event (time travel)."""
    selected = _select(events, until_seq)
    first = selected[0]
    first_payload = first.payload
    if not isinstance(first_payload, TradeProposed):
        raise EventStreamError("must_start_with_proposed")
    if first.seq != 1:
        raise EventStreamError("non_contiguous_seq")

    state = _initial_state(first, first_payload)
    snapshots: list[TradeView] = [state.to_view()]
    previous = first

    for event in selected[1:]:
        if event.trade_id != state.trade_id:
            raise EventStreamError("trade_mismatch")
        if event.seq != previous.seq + 1:
            raise EventStreamError("non_contiguous_seq")
        if event.prev_hash != previous.hash:
            raise EventStreamError("hash_chain_broken")
        state = _apply(state, event)
        snapshots.append(state.to_view())
        previous = event

    return tuple(snapshots)


def _select(events: Sequence[TradeEvent], until_seq: int | None) -> list[TradeEvent]:
    if not isinstance(events, Sequence) or len(events) == 0:
        raise EventStreamError("empty")
    if until_seq is None:
        return list(events)
    if isinstance(until_seq, bool) or not isinstance(until_seq, int) or until_seq < 1:
        raise EventStreamError("bad_until_seq")
    selected = [event for event in events if event.seq <= until_seq]
    if not selected:  # pragma: no cover - seq >= 1 and until_seq >= 1 make this unreachable
        raise EventStreamError("empty")
    return selected


def _initial_state(first: TradeEvent, payload: TradeProposed) -> TradeState:
    return TradeState(
        trade_id=first.trade_id,
        status=TradeStatus.PROPOSED,
        terms=payload.terms,
        buyer=payload.buyer,
        seller=payload.seller,
        version=first.seq,
        created_at=first.created_at,
        updated_at=first.created_at,
    )


def _apply(state: TradeState, event: TradeEvent) -> TradeState:
    payload = event.payload
    action = payload.action if isinstance(payload, ArbitrationDecided) else None
    transition = resolve(state.status, event.event_type, action)
    run_guards(transition, state.to_view(), event)

    changes: dict[str, Any] = {
        "status": transition.to_status,
        "version": event.seq,
        "updated_at": event.created_at,
    }

    if isinstance(payload, EscrowFunded):
        changes["reserved_minor"] = payload.amount.minor
    elif isinstance(payload, DeliverySubmitted):
        changes["delivered_at"] = payload.submitted_at
        changes["delivery_id"] = payload.delivery_id
    elif isinstance(payload, VerificationPassed):
        changes["verified_at"] = payload.verified_at
    elif isinstance(payload, (VerificationFailed, DisputeOpened)):
        changes["disputed_at"] = payload.opened_at
        changes["dispute_id"] = payload.dispute_id
    elif isinstance(payload, EvidenceAttached):
        changes["evidence"] = state.evidence + (
            EvidenceRef(evidence_id=payload.evidence_id, kind=payload.kind),
        )
    elif isinstance(payload, SettlementReleased):
        changes["released_minor"] = payload.released.minor
        changes["outcome"] = "release"
    elif isinstance(payload, ArbitrationDecided):
        changes["released_minor"] = state.released_minor + payload.released.minor
        changes["refunded_minor"] = state.refunded_minor + payload.refunded.minor
        changes["outcome"] = payload.action.value
    elif isinstance(payload, (SecurityViolation, CommandCompensated)):
        pass  # audit fact: logged, no state change
    elif isinstance(payload, TradeCancelled):
        changes["refunded_minor"] = payload.refund.minor
        changes["outcome"] = "cancelled"
    elif isinstance(payload, TradeProposed):  # pragma: no cover - resolve rejects it earlier
        raise InvalidTransition(str(state.status), event.event_type, "no_such_edge")

    return replace(state, **changes)
