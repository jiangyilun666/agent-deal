"""T-STATE: the transition matrix (8 statuses x every event type).

The matrix is generated from the catalog and the table, so a new edge or a new
event type cannot be added without this suite noticing.
"""

from __future__ import annotations

from itertools import product

import pytest

from agent_deal import InvalidTransition, TradeStatus
from agent_deal.events import EVENT_TYPES
from agent_deal.machine import FACT_EVENTS, GUARD_NAMES, TRANSITIONS, is_allowed, resolve
from agent_deal.models import ArbitrationAction

ALL_STATUSES = tuple(TradeStatus)
NON_ARB_EVENTS = tuple(name for name in EVENT_TYPES if name != "ArbitrationDecided")

_TARGETS = {
    (row.from_status, row.event_type): row.to_status for row in TRANSITIONS if row.action is None
}
_FACT_CELLS = {
    (status, event_type) for event_type, states in FACT_EVENTS.items() for status in states
}
LEGAL_NON_ARB = set(_TARGETS) | _FACT_CELLS

ILLEGAL_REASONS = frozenset({"terminal_state", "fact_not_allowed_in_state", "no_such_edge"})


# --- table shape ----------------------------------------------------------


def test_table_has_twelve_edges_over_ten_keys() -> None:
    # The design's 17 rows collapse: 5 of them are timeout variants of an
    # existing edge (same (from, event) key, same target), see transitions.py.
    assert len(TRANSITIONS) == 12
    assert len({(row.from_status, row.event_type) for row in TRANSITIONS}) == 10


def test_every_guard_name_resolves() -> None:
    for row in TRANSITIONS:
        for name in row.guards:
            assert name in GUARD_NAMES, f"{row.event_type} references {name}"


def test_table_has_no_rows_from_terminal_or_to_proposed() -> None:
    for row in TRANSITIONS:
        assert not row.from_status.is_terminal
        assert row.to_status is not TradeStatus.PROPOSED
        assert row.to_status is not row.from_status
        assert row.event_type in EVENT_TYPES


def test_arbitration_rows_are_action_discriminated() -> None:
    arb = [row for row in TRANSITIONS if row.event_type == "ArbitrationDecided"]
    assert {row.action for row in arb} == set(ArbitrationAction)
    assert len(arb) == 3
    assert {row.to_status for row in arb} == {TradeStatus.SETTLED, TradeStatus.REFUNDED}


def test_fact_events_cover_every_non_terminal_state() -> None:
    assert set(FACT_EVENTS) <= set(EVENT_TYPES)
    non_terminal = {status for status in ALL_STATUSES if not status.is_terminal}
    assert set(FACT_EVENTS["EvidenceAttached"]) == non_terminal


# --- the full matrix ------------------------------------------------------


@pytest.mark.parametrize("status", ALL_STATUSES)
@pytest.mark.parametrize("event_type", NON_ARB_EVENTS)
def test_matrix_cell(status: TradeStatus, event_type: str) -> None:
    legal = (status, event_type) in LEGAL_NON_ARB
    assert is_allowed(status, event_type) is legal

    if legal:
        transition = resolve(status, event_type)
        assert transition.from_status is status
        assert transition.event_type == event_type
        expected = _TARGETS.get((status, event_type), status)
        assert transition.to_status is expected
    else:
        with pytest.raises(InvalidTransition) as excinfo:
            resolve(status, event_type)
        err = excinfo.value
        assert err.from_status == status.value
        assert err.event_type == event_type
        assert err.reason in ILLEGAL_REASONS


@pytest.mark.parametrize("status", ALL_STATUSES)
@pytest.mark.parametrize("action", tuple(ArbitrationAction))
def test_arbitration_matrix_cell(status: TradeStatus, action: ArbitrationAction) -> None:
    legal = status is TradeStatus.DISPUTED
    assert is_allowed(status, "ArbitrationDecided", action) is legal

    if legal:
        transition = resolve(status, "ArbitrationDecided", action)
        expected = {
            ArbitrationAction.RELEASE: TradeStatus.SETTLED,
            ArbitrationAction.REFUND: TradeStatus.REFUNDED,
            ArbitrationAction.SPLIT: TradeStatus.SETTLED,
        }[action]
        assert transition.to_status is expected
        assert transition.action is action
    else:
        with pytest.raises(InvalidTransition) as excinfo:
            resolve(status, "ArbitrationDecided", action)
        assert excinfo.value.reason in ILLEGAL_REASONS


def test_matrix_counts() -> None:
    """8 statuses x (10 plain events + 3 arbitration actions) = 104 cells."""
    legal = 0
    illegal = 0
    for status, event_type in product(ALL_STATUSES, NON_ARB_EVENTS):
        legal += is_allowed(status, event_type)
        illegal += not is_allowed(status, event_type)

    for status, action in product(ALL_STATUSES, tuple(ArbitrationAction)):
        legal += is_allowed(status, "ArbitrationDecided", action)
        illegal += not is_allowed(status, "ArbitrationDecided", action)

    assert (legal, illegal) == (22, 82)
    assert legal + illegal == 104


# --- specific reasons -----------------------------------------------------


@pytest.mark.parametrize("status", [s for s in ALL_STATUSES if s.is_terminal])
@pytest.mark.parametrize("event_type", EVENT_TYPES)
def test_terminal_states_reject_every_event(status: TradeStatus, event_type: str) -> None:
    assert is_allowed(status, event_type) is False
    with pytest.raises(InvalidTransition) as excinfo:
        resolve(status, event_type, ArbitrationAction.RELEASE)
    assert excinfo.value.reason == "terminal_state"


def test_unknown_event_type_has_its_own_reason() -> None:
    with pytest.raises(InvalidTransition) as excinfo:
        resolve(TradeStatus.PROPOSED, "Nope")
    assert excinfo.value.reason == "unknown_event_type"
    assert is_allowed(TradeStatus.PROPOSED, "Nope") is False


def test_arbitration_without_action_is_rejected() -> None:
    with pytest.raises(InvalidTransition) as excinfo:
        resolve(TradeStatus.DISPUTED, "ArbitrationDecided")
    assert excinfo.value.reason == "missing_action"


def test_evidence_is_a_fact_not_a_transition() -> None:
    transition = resolve(TradeStatus.DELIVERED, "EvidenceAttached")
    assert transition.to_status is TradeStatus.DELIVERED
    assert transition.guards == ("evidence.attachable",)


def test_error_message_names_origin_and_event() -> None:
    with pytest.raises(InvalidTransition) as excinfo:
        resolve(TradeStatus.VERIFIED, "DisputeOpened")
    message = str(excinfo.value)
    assert "VERIFIED" in message
    assert "DisputeOpened" in message
    assert "no_such_edge" in message
