"""T-GUARD: every guard, including the three-way dispute-window boundary."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from agent_deal import (
    DeliveryTooLate,
    DisputeWindowClosed,
    GuardViolation,
    MissingMutualConsent,
    MissingRequiredEvidence,
    VerificationTooLate,
    replay,
    resolve,
    run_guards,
)
from agent_deal.events import TradeEvent
from agent_deal.machine import GUARDS
from agent_deal.machine.transitions import Transition
from agent_deal.models import Actor, Amount, ArbitrationAction, PolicyRef, TradeStatus
from tests.factories import (
    AMOUNT,
    ARBITER,
    BUYER,
    NOW,
    SELLER,
    arbitration_payload,
    build_stream,
    cancelled_payload,
    delivered_payload,
    dispute_payload,
    evidence_payload,
    funded_payload,
    make_event,
    make_terms,
    proposed_payload,
    settled_payload,
    verification_failed_payload,
    verified_payload,
)

DELIVERED_AT = NOW + timedelta(minutes=5)


_BUYER_DID = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
_SELLER_DID = "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"

def _delivered_stream(**term_overrides: Any) -> list[TradeEvent]:
    """proposed -> evidence -> funded -> delivered, every guard satisfied."""
    steps = [
        (proposed_payload(terms=make_terms(**term_overrides)), BUYER),
        (evidence_payload(), BUYER),
        (funded_payload(), BUYER),
        (delivered_payload(at=DELIVERED_AT), SELLER),
    ]
    return build_stream(steps)


def _verified_stream() -> list[TradeEvent]:
    steps = [
        (proposed_payload(), BUYER),
        (evidence_payload(), BUYER),
        (funded_payload(), BUYER),
        (delivered_payload(at=DELIVERED_AT), SELLER),
        (verified_payload(at=DELIVERED_AT + timedelta(minutes=1)), BUYER),
    ]
    return build_stream(steps)


def _disputed_stream() -> list[TradeEvent]:
    steps = [
        (proposed_payload(), BUYER),
        (evidence_payload(), BUYER),
        (funded_payload(), BUYER),
        (delivered_payload(at=DELIVERED_AT), SELLER),
        (verification_failed_payload(at=DELIVERED_AT + timedelta(minutes=1)), BUYER),
    ]
    return build_stream(steps)


def _next_event(
    stream: list[TradeEvent],
    payload: Any,
    actor: Actor,
    at: datetime | None = None,
) -> TradeEvent:
    return make_event(
        seq=len(stream) + 1,
        payload=payload,
        actor=actor,
        prev_hash=stream[-1].hash,
        created_at=at or stream[-1].created_at + timedelta(minutes=1),
    )


def _check(stream: list[TradeEvent], event: TradeEvent) -> None:
    view = replay(stream)
    action = getattr(event.payload, "action", None)
    run_guards(resolve(view.status, event.event_type, action), view, event)


def _first_violation(stream: list[TradeEvent], event: TradeEvent) -> GuardViolation:
    with pytest.raises(GuardViolation) as excinfo:
        _check(stream, event)
    return excinfo.value


# --- dispute window: -1µs / exact / +1µs ---------------------------------


def test_dispute_window_boundary() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    assert view.delivered_at == DELIVERED_AT
    ends_at = view.delivered_at + view.terms.dispute_window

    inside_t = ends_at - timedelta(microseconds=1)
    exact_t = ends_at
    outside_t = ends_at + timedelta(microseconds=1)

    _check(stream, _next_event(stream, dispute_payload(at=inside_t), BUYER, at=inside_t))
    _check(stream, _next_event(stream, dispute_payload(at=exact_t), BUYER, at=exact_t))

    err = _first_violation(
        stream, _next_event(stream, dispute_payload(at=outside_t), BUYER, at=outside_t)
    )
    assert isinstance(err, DisputeWindowClosed)
    assert err.ends_at == ends_at
    assert err.attempted_at == outside_t


def test_dispute_before_delivery_is_rejected() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    view = replay(stream)
    event = _next_event(stream, dispute_payload(at=NOW + timedelta(minutes=3)), BUYER)
    with pytest.raises(GuardViolation, match="before anything was delivered"):
        GUARDS["dispute.within_window"](view, event)


def test_dispute_guard_reads_event_time_not_payload_time() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    ends_at = view.delivered_at + view.terms.dispute_window

    # The payload claims it was opened inside the window, the event is late.
    lying = _next_event(
        stream,
        dispute_payload(at=ends_at - timedelta(seconds=1)),
        BUYER,
        at=ends_at + timedelta(seconds=1),
    )
    with pytest.raises(DisputeWindowClosed):
        _check(stream, lying)

    # The payload looks late, the event arrived inside the window.
    prompt = _next_event(
        stream,
        dispute_payload(at=ends_at + timedelta(hours=5)),
        BUYER,
        at=ends_at - timedelta(seconds=1),
    )
    _check(stream, prompt)


# --- delivery -------------------------------------------------------------


def test_delivery_after_deadline_is_rejected() -> None:
    deadline = NOW + timedelta(hours=1)
    stream = build_stream(
        [
            (proposed_payload(terms=make_terms(delivery_deadline=deadline)), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
        ]
    )
    late_t = deadline + timedelta(seconds=1)
    err = _first_violation(
        stream, _next_event(stream, delivered_payload(at=late_t), SELLER, at=late_t)
    )
    assert isinstance(err, DeliveryTooLate)
    assert err.deadline == deadline


def test_delivery_exactly_at_deadline_is_accepted() -> None:
    deadline = NOW + timedelta(hours=1)
    stream = build_stream(
        [
            (proposed_payload(terms=make_terms(delivery_deadline=deadline)), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
        ]
    )
    _check(stream, _next_event(stream, delivered_payload(at=deadline), SELLER, at=deadline))


def test_missing_required_evidence_is_rejected() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    err = _first_violation(
        stream,
        _next_event(stream, delivered_payload(at=DELIVERED_AT), SELLER, at=DELIVERED_AT),
    )
    assert isinstance(err, MissingRequiredEvidence)
    assert err.missing == ("test_report",)
    assert err.required == ("test_report",)


def test_delivery_must_come_from_the_seller() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    with pytest.raises(GuardViolation, match="SELLER"):
        _check(
            stream,
            _next_event(stream, delivered_payload(at=DELIVERED_AT), BUYER, at=DELIVERED_AT),
        )


@pytest.mark.parametrize(
    ("delta", "accepted"),
    [
        (-timedelta(microseconds=1), True),
        (timedelta(0), True),
        (timedelta(microseconds=1), False),
    ],
)
def test_delivery_deadline_accepts_within_and_rejects_after(
    delta: timedelta, accepted: bool
) -> None:
    deadline = NOW + timedelta(hours=1)
    stream = build_stream(
        [
            (proposed_payload(terms=make_terms(delivery_deadline=deadline)), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
        ]
    )
    at = deadline + delta
    event = _next_event(stream, delivered_payload(at=at), SELLER, at=at)
    if accepted:
        _check(stream, event)
    else:
        with pytest.raises(DeliveryTooLate):
            _check(stream, event)


def test_delivery_guard_reads_event_time_not_payload_time() -> None:
    deadline = NOW + timedelta(hours=1)
    stream = build_stream(
        [
            (proposed_payload(terms=make_terms(delivery_deadline=deadline)), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
        ]
    )
    # The payload claims it was submitted in time, but the event is late.
    lying = _next_event(
        stream,
        delivered_payload(at=deadline - timedelta(minutes=5)),
        SELLER,
        at=deadline + timedelta(seconds=1),
    )
    with pytest.raises(DeliveryTooLate):
        _check(stream, lying)

    # The payload looks late, but the command arrived before the deadline.
    prompt = _next_event(
        stream,
        delivered_payload(at=deadline + timedelta(hours=5)),
        SELLER,
        at=deadline,
    )
    _check(stream, prompt)


# --- funding --------------------------------------------------------------


def test_funding_must_match_the_terms() -> None:
    stream = build_stream([(proposed_payload(), BUYER)])
    with pytest.raises(GuardViolation, match="does not match"):
        _check(stream, _next_event(stream, funded_payload(amount=Amount(12001, "USD")), BUYER))


def test_funding_must_come_from_the_buyer() -> None:
    stream = build_stream([(proposed_payload(), BUYER)])
    with pytest.raises(GuardViolation, match="BUYER"):
        _check(stream, _next_event(stream, funded_payload(), SELLER))


# --- cancellation ---------------------------------------------------------


def test_cancel_before_funding_moves_no_money() -> None:
    stream = build_stream([(proposed_payload(), BUYER)])
    _check(stream, _next_event(stream, cancelled_payload(trigger="buyer"), BUYER))

    with pytest.raises(GuardViolation, match="nothing can be refunded"):
        _check(
            stream,
            _next_event(
                stream, cancelled_payload(trigger="buyer", refund=Amount(1, "USD")), BUYER
            ),
        )


def test_cancel_after_funding_must_refund_everything() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    _check(stream, _next_event(stream, cancelled_payload(refund=AMOUNT), BUYER))

    with pytest.raises(GuardViolation, match="whole escrow"):
        _check(
            stream,
            _next_event(stream, cancelled_payload(refund=Amount(0, "USD")), BUYER),
        )


def test_cancel_after_delivery_needs_both_parties() -> None:
    stream = _delivered_stream()
    with pytest.raises(MissingMutualConsent, match="both parties"):
        _check(stream, _next_event(stream, cancelled_payload(refund=AMOUNT), BUYER))

    consented = cancelled_payload(
        refund=AMOUNT,
        trigger="mutual",
        consent=(_BUYER_DID, _SELLER_DID),
    )
    _check(stream, _next_event(stream, consented, BUYER))


def test_cancel_from_proposed_can_come_from_either_party() -> None:
    stream = build_stream([(proposed_payload(), BUYER)])
    _check(stream, _next_event(stream, cancelled_payload(trigger="buyer"), SELLER))


def test_cancel_by_arbiter_is_not_a_counterparty() -> None:
    stream = build_stream([(proposed_payload(), BUYER)])
    with pytest.raises(GuardViolation, match="counterparty"):
        _check(stream, _next_event(stream, cancelled_payload(trigger="buyer"), ARBITER))


# --- verification ---------------------------------------------------------


def test_verification_after_timeout_is_rejected() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    deadline = view.delivered_at + view.terms.verification_timeout

    _check(stream, _next_event(stream, verified_payload(at=deadline), BUYER, at=deadline))

    late_t = deadline + timedelta(microseconds=1)
    err = _first_violation(
        stream, _next_event(stream, verified_payload(at=late_t), BUYER, at=late_t)
    )
    assert isinstance(err, VerificationTooLate)
    assert err.deadline == deadline


def test_verification_policy_must_match_the_terms() -> None:
    stream = _delivered_stream()
    other = verified_payload(predicate=PolicyRef("tests.report", "2.0.0", {"max_failures": 0}))
    with pytest.raises(GuardViolation, match="not the one agreed"):
        _check(stream, _next_event(stream, other, BUYER))


@pytest.mark.parametrize(
    ("delta", "accepted"),
    [
        (-timedelta(microseconds=1), True),
        (timedelta(0), True),
        (timedelta(microseconds=1), False),
    ],
)
def test_verification_deadline_accepts_within_and_rejects_after(
    delta: timedelta, accepted: bool
) -> None:
    stream = _delivered_stream()
    view = replay(stream)
    deadline = view.delivered_at + view.terms.verification_timeout
    at = deadline + delta
    event = _next_event(stream, verified_payload(at=at), BUYER, at=at)
    if accepted:
        _check(stream, event)
    else:
        with pytest.raises(VerificationTooLate):
            _check(stream, event)


def test_verification_guard_reads_event_time_not_payload_time() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    deadline = view.delivered_at + view.terms.verification_timeout

    lying = _next_event(
        stream,
        verified_payload(at=deadline - timedelta(hours=1)),
        BUYER,
        at=deadline + timedelta(seconds=1),
    )
    with pytest.raises(VerificationTooLate):
        _check(stream, lying)

    prompt = _next_event(
        stream,
        verified_payload(at=deadline + timedelta(hours=1)),
        BUYER,
        at=deadline,
    )
    _check(stream, prompt)


def test_verification_needs_a_delivery_timestamp() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    view = replay(stream)
    event = _next_event(stream, verified_payload(), BUYER)
    with pytest.raises(GuardViolation, match="delivered trade"):
        GUARDS["verification.within_timeout"](view, event)


def test_verification_guard_rejects_non_verification_payload() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    event = _next_event(stream, funded_payload(), BUYER)
    with pytest.raises(GuardViolation, match="expected a verification event"):
        GUARDS["verification.policy_matches_terms"](view, event)


# --- settlement / arbitration --------------------------------------------


def test_settlement_must_release_everything() -> None:
    stream = _verified_stream()
    with pytest.raises(GuardViolation, match="whole escrow"):
        _check(
            stream, _next_event(stream, settled_payload(released=Amount(10000, "USD")), BUYER)
        )
    _check(stream, _next_event(stream, settled_payload(), BUYER))


def test_arbitration_must_distribute_the_whole_escrow() -> None:
    stream = _disputed_stream()
    short = arbitration_payload(action=ArbitrationAction.REFUND, refunded=Amount(9000, "USD"))
    with pytest.raises(GuardViolation, match="whole escrow"):
        _check(stream, _next_event(stream, short, ARBITER))

    refund = arbitration_payload(action=ArbitrationAction.REFUND)
    _check(stream, _next_event(stream, refund, ARBITER))


def test_arbitration_must_come_from_the_arbiter() -> None:
    stream = _disputed_stream()
    event = _next_event(stream, arbitration_payload(action=ArbitrationAction.REFUND), BUYER)
    with pytest.raises(GuardViolation, match="ARBITER"):
        _check(stream, event)


def test_split_arithmetic_must_match_seller_bps() -> None:
    stream = _disputed_stream()
    split = arbitration_payload(action=ArbitrationAction.SPLIT)
    _check(stream, _next_event(stream, split, ARBITER))

    skewed = arbitration_payload(
        action=ArbitrationAction.SPLIT,
        released=Amount(4801, "USD"),
        refunded=Amount(7199, "USD"),
    )
    with pytest.raises(GuardViolation, match="inconsistent"):
        _check(stream, _next_event(stream, skewed, ARBITER))


def test_split_guard_rejects_a_non_split_payload() -> None:
    stream = _disputed_stream()
    view = replay(stream)
    event = _next_event(stream, arbitration_payload(action=ArbitrationAction.REFUND), ARBITER)
    with pytest.raises(GuardViolation, match="non-split"):
        GUARDS["arbitration.split_is_consistent"](view, event)


# --- evidence ------------------------------------------------------------


def test_duplicate_evidence_is_rejected() -> None:
    stream = _delivered_stream()
    with pytest.raises(GuardViolation, match="already attached"):
        _check(stream, _next_event(stream, evidence_payload(), BUYER))


# --- defensive branches (unreachable through the table, still enforced) ---


def test_fund_guard_rejects_a_second_funding() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    view = replay(stream)  # ESCROWED, reserved = 12000
    event = _next_event(stream, funded_payload(ledger_ref="txn_0002"), BUYER)
    with pytest.raises(GuardViolation, match="already funded"):
        GUARDS["fund.amount_matches_terms"](view, event)


def test_cancel_no_funds_guard_rejects_a_funded_escrow() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    view = replay(stream)
    event = _next_event(stream, cancelled_payload(trigger="buyer"), BUYER)
    with pytest.raises(GuardViolation, match="cannot cancel for free"):
        GUARDS["cancel.no_funds"](view, event)


def test_cancel_refund_currency_must_match() -> None:
    stream = build_stream([(proposed_payload(), BUYER), (funded_payload(), BUYER)])
    view = replay(stream)
    event = _next_event(stream, cancelled_payload(refund=Amount(12000, "EUR")), BUYER)
    with pytest.raises(GuardViolation, match="refund currency"):
        GUARDS["cancel.refunds_full_escrow"](view, event)


def test_verification_requires_a_delivery_timestamp() -> None:
    from dataclasses import replace

    stream = _delivered_stream()
    view = replace(replay(stream), delivered_at=None)
    event = _next_event(stream, verified_payload(), BUYER)
    with pytest.raises(GuardViolation, match="delivery timestamp"):
        GUARDS["verification.within_timeout"](view, event)


def test_settlement_rejects_a_second_release() -> None:
    from dataclasses import replace

    stream = _verified_stream()
    view = replace(replay(stream), released_minor=12000)
    event = _next_event(stream, settled_payload(), BUYER)
    with pytest.raises(GuardViolation, match="already released"):
        GUARDS["settlement.releases_full_amount"](view, event)


def test_settlement_release_currency_must_match() -> None:
    stream = _verified_stream()
    view = replay(stream)
    event = _next_event(stream, settled_payload(released=Amount(12000, "EUR")), BUYER)
    with pytest.raises(GuardViolation, match="release currency"):
        GUARDS["settlement.releases_full_amount"](view, event)


def test_arbitration_decision_currency_must_match() -> None:
    stream = _disputed_stream()
    view = replay(stream)
    event = _next_event(
        stream,
        arbitration_payload(
            action=ArbitrationAction.REFUND,
            released=Amount(0, "EUR"),
            refunded=Amount(12000, "EUR"),
        ),
        ARBITER,
    )
    with pytest.raises(GuardViolation, match="decision currency"):
        GUARDS["arbitration.sums_to_escrow"](view, event)


# --- guard plumbing ------------------------------------------------------


def test_guard_payload_type_mismatch_is_rejected() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    event = _next_event(stream, funded_payload(), BUYER)
    with pytest.raises(GuardViolation, match="guard expected"):
        GUARDS["delivery.evidence_complete"](view, event)


def test_unknown_guard_name_is_a_wiring_error() -> None:
    stream = _delivered_stream()
    view = replay(stream)
    event = _next_event(stream, funded_payload(), BUYER)
    doomed = Transition(TradeStatus.DELIVERED, "EscrowFunded", TradeStatus.VERIFIED, ("nope",))
    with pytest.raises(KeyError, match="unknown guard"):
        run_guards(doomed, view, event)


def test_all_guard_names_are_registered() -> None:
    assert set(GUARDS) == {
        "identity.buyer",
        "identity.seller",
        "identity.arbiter",
        "identity.counterparty",
        "fund.amount_matches_terms",
        "cancel.no_funds",
        "cancel.refunds_full_escrow",
        "cancel.mutual_consent",
        "delivery.before_deadline",
        "delivery.evidence_complete",
        "verification.within_timeout",
        "verification.policy_matches_terms",
        "dispute.within_window",
        "settlement.releases_full_amount",
        "arbitration.sums_to_escrow",
        "arbitration.split_is_consistent",
        "evidence.attachable",
    }
    assert all(callable(fn) for fn in GUARDS.values())
