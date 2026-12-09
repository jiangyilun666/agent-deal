"""The transition table: the only place that says what may follow what.

Each row is ``(from_status, event_type[, action]) -> to_status`` plus the guard
names that must pass.  The table is data, not ``if`` chains, so the matrix test
can exhaustively enumerate it.

Two modelling notes (both deliberate, both documented in DESIGN.md §5.3):

* ``EvidenceAttached`` is a *fact*, not a transition: it is allowed in every
  non-terminal state and leaves the status unchanged (``FACT_EVENTS``).
* The design lists 17 rows, but five of them are *timeout variants* of an
  existing edge (``tick`` emits the same event with ``trigger="timeout"``).
  Modelling those as separate edges would give one ``(from, event)`` key two
  different targets, so they are merged: 12 edges over 10 distinct keys, with
  the three arbitration actions discriminated by ``action``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from agent_deal.errors import InvalidTransition
from agent_deal.events.catalog import EVENT_TYPES
from agent_deal.models.enums import TERMINAL_STATUSES, ArbitrationAction, TradeStatus

__all__ = [
    "FACT_EVENTS",
    "TRANSITIONS",
    "Transition",
    "is_allowed",
    "resolve",
]

_FACT_EVENT_TYPES = frozenset(
    {"EvidenceAttached", "SecurityViolation", "CommandCompensated"}
)


@dataclass(frozen=True, slots=True)
class Transition:
    """One legal edge of the state machine."""

    from_status: TradeStatus
    event_type: str
    to_status: TradeStatus
    guards: tuple[str, ...] = ()
    action: ArbitrationAction | None = None


#: All legal state-changing edges, in design order (T02..T13 without the
#: timeout duplicates).  ``TradeProposed`` is absent on purpose: it creates the
#: trade (``replay`` handles ``PROPOSED`` as the initial state).
TRANSITIONS: tuple[Transition, ...] = (
    Transition(
        TradeStatus.PROPOSED,
        "EscrowFunded",
        TradeStatus.ESCROWED,
        ("identity.buyer", "fund.amount_matches_terms"),
    ),
    Transition(
        TradeStatus.PROPOSED,
        "TradeCancelled",
        TradeStatus.CANCELLED,
        ("identity.counterparty", "cancel.no_funds"),
    ),
    Transition(
        TradeStatus.ESCROWED,
        "DeliverySubmitted",
        TradeStatus.DELIVERED,
        ("identity.seller", "delivery.before_deadline", "delivery.evidence_complete"),
    ),
    Transition(
        TradeStatus.ESCROWED,
        "TradeCancelled",
        TradeStatus.CANCELLED,
        ("identity.buyer", "cancel.refunds_full_escrow"),
    ),
    Transition(
        TradeStatus.DELIVERED,
        "VerificationPassed",
        TradeStatus.VERIFIED,
        ("identity.buyer", "verification.within_timeout", "verification.policy_matches_terms"),
    ),
    Transition(
        TradeStatus.DELIVERED,
        "VerificationFailed",
        TradeStatus.DISPUTED,
        ("identity.buyer", "verification.within_timeout", "verification.policy_matches_terms"),
    ),
    Transition(
        TradeStatus.DELIVERED,
        "DisputeOpened",
        TradeStatus.DISPUTED,
        ("identity.buyer", "dispute.within_window"),
    ),
    Transition(
        TradeStatus.DELIVERED,
        "TradeCancelled",
        TradeStatus.CANCELLED,
        ("cancel.mutual_consent", "cancel.refunds_full_escrow"),
    ),
    Transition(
        TradeStatus.VERIFIED,
        "SettlementReleased",
        TradeStatus.SETTLED,
        ("identity.buyer", "settlement.releases_full_amount"),
    ),
    Transition(
        TradeStatus.DISPUTED,
        "ArbitrationDecided",
        TradeStatus.SETTLED,
        ("identity.arbiter", "arbitration.sums_to_escrow"),
        action=ArbitrationAction.RELEASE,
    ),
    Transition(
        TradeStatus.DISPUTED,
        "ArbitrationDecided",
        TradeStatus.REFUNDED,
        ("identity.arbiter", "arbitration.sums_to_escrow"),
        action=ArbitrationAction.REFUND,
    ),
    Transition(
        TradeStatus.DISPUTED,
        "ArbitrationDecided",
        TradeStatus.SETTLED,
        ("identity.arbiter", "arbitration.sums_to_escrow", "arbitration.split_is_consistent"),
        action=ArbitrationAction.SPLIT,
    ),
)

#: Guards a fact event still has to satisfy (empty = unconditional fact).
_FACT_GUARDS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "EvidenceAttached": ("evidence.attachable",),
        "SecurityViolation": (),
        "CommandCompensated": (),
    }
)

#: Fact events: allowed in these states, status unchanged.
FACT_EVENTS: Mapping[str, frozenset[TradeStatus]] = MappingProxyType(
    {
        "EvidenceAttached": frozenset(
            {
                TradeStatus.PROPOSED,
                TradeStatus.ESCROWED,
                TradeStatus.DELIVERED,
                TradeStatus.VERIFIED,
                TradeStatus.DISPUTED,
            }
        ),
        "SecurityViolation": frozenset(
            {
                TradeStatus.PROPOSED,
                TradeStatus.ESCROWED,
                TradeStatus.DELIVERED,
                TradeStatus.VERIFIED,
                TradeStatus.DISPUTED,
            }
        ),
        "CommandCompensated": frozenset(
            {
                TradeStatus.PROPOSED,
                TradeStatus.ESCROWED,
                TradeStatus.DELIVERED,
                TradeStatus.VERIFIED,
                TradeStatus.DISPUTED,
            }
        ),
    }
)


def _build_index() -> Mapping[tuple[TradeStatus, str], tuple[Transition, ...]]:
    groups: dict[tuple[TradeStatus, str], list[Transition]] = {}
    for row in TRANSITIONS:
        groups.setdefault((row.from_status, row.event_type), []).append(row)
    return MappingProxyType({key: tuple(rows) for key, rows in groups.items()})


_ROWS_BY_KEY = _build_index()


def is_allowed(
    from_status: TradeStatus,
    event_type: str,
    action: ArbitrationAction | None = None,
) -> bool:
    """True if the machine has an edge (or allows this fact event) here."""
    try:
        resolve(from_status, event_type, action)
    except InvalidTransition:
        return False
    return True


def resolve(
    from_status: TradeStatus,
    event_type: str,
    action: ArbitrationAction | None = None,
) -> Transition:
    """Return the edge for this move or raise :class:`InvalidTransition`.

    ``reason`` is one of: ``unknown_event_type``, ``terminal_state``,
    ``fact_not_allowed_in_state``, ``no_such_edge``, ``missing_action``,
    ``no_such_edge_for_action``.
    """
    if event_type not in EVENT_TYPES:
        raise InvalidTransition(str(from_status), event_type, "unknown_event_type")

    if from_status in TERMINAL_STATUSES:
        raise InvalidTransition(str(from_status), event_type, "terminal_state")

    if event_type in _FACT_EVENT_TYPES:
        allowed_states = FACT_EVENTS[event_type]
        # FACT_EVENTS covers every non-terminal state; kept as defence in depth.
        if from_status not in allowed_states:  # pragma: no cover
            raise InvalidTransition(str(from_status), event_type, "fact_not_allowed_in_state")
        return Transition(from_status, event_type, from_status, _FACT_GUARDS[event_type])

    rows = _ROWS_BY_KEY.get((from_status, event_type))
    if not rows:
        raise InvalidTransition(str(from_status), event_type, "no_such_edge")

    if len(rows) == 1 and rows[0].action is None:
        return rows[0]

    if action is None:
        raise InvalidTransition(str(from_status), event_type, "missing_action")
    for row in rows:
        if row.action is action:
            return row
    raise InvalidTransition(  # pragma: no cover - action is a closed enum
        str(from_status), event_type, "no_such_edge_for_action"
    )
