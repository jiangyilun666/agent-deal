"""T-REPLAY: purity, determinism, time travel and stream validation."""

from __future__ import annotations

import ast
import inspect
from datetime import timedelta

import pytest

from agent_deal import (
    EventStreamError,
    GuardViolation,
    InvalidTransition,
    TradeStatus,
    replay,
    replay_snapshots,
)
from agent_deal.events import TradeEvent
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.models import Amount, ArbitrationAction, Role
from tests.factories import (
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
    happy_path_steps,
    make_event,
    make_terms,
    proposed_payload,
    verification_failed_payload,
    verified_payload,
)

_BUYER_DID = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
_SELLER_DID = "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"

def _happy() -> list[TradeEvent]:
    return build_stream(happy_path_steps())


# --- happy paths ----------------------------------------------------------


def test_happy_path_reaches_settled() -> None:
    view = replay(_happy())
    assert view.status is TradeStatus.SETTLED
    assert view.outcome == "release"
    assert view.reserved_minor == 12000
    assert view.released_minor == 12000
    assert view.refunded_minor == 0
    assert view.version == 6
    assert view.delivered_at is not None
    assert view.verified_at is not None
    assert view.dispute_id is None


def test_dispute_path_reaches_refunded() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=5)), SELLER),
            (verification_failed_payload(at=NOW + timedelta(minutes=6)), BUYER),
            (arbitration_payload(action=ArbitrationAction.REFUND), ARBITER),
        ]
    )
    view = replay(stream)
    assert view.status is TradeStatus.REFUNDED
    assert view.outcome == "refund"
    assert view.refunded_minor == 12000
    assert view.released_minor == 0
    assert view.dispute_id == "dsp_0001"


def test_split_path_settles_with_two_amounts() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=5)), SELLER),
            (dispute_payload(at=NOW + timedelta(minutes=6)), BUYER),
            (arbitration_payload(action=ArbitrationAction.SPLIT), ARBITER),
        ]
    )
    view = replay(stream)
    assert view.status is TradeStatus.SETTLED
    assert view.outcome == "split"
    assert view.released_minor == 4800
    assert view.refunded_minor == 7200
    assert view.released_minor + view.refunded_minor == view.reserved_minor


def test_arbitration_release_settles() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=5)), SELLER),
            (dispute_payload(at=NOW + timedelta(minutes=6)), BUYER),
            (arbitration_payload(action=ArbitrationAction.RELEASE), ARBITER),
        ]
    )
    view = replay(stream)
    assert view.status is TradeStatus.SETTLED
    assert view.released_minor == 12000
    assert view.refunded_minor == 0


def test_cancel_from_proposed() -> None:
    stream = build_stream(
        [(proposed_payload(), BUYER), (cancelled_payload(trigger="buyer"), BUYER)]
    )
    view = replay(stream)
    assert view.status is TradeStatus.CANCELLED
    assert view.refunded_minor == 0
    assert view.outcome == "cancelled"


def test_cancel_from_escrowed_refunds() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (funded_payload(), BUYER),
            (cancelled_payload(refund=Amount(12000, "USD"), trigger="buyer"), BUYER),
        ]
    )
    view = replay(stream)
    assert view.status is TradeStatus.CANCELLED
    assert view.refunded_minor == 12000


def test_cancel_from_delivered_with_consent() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=5)), SELLER),
            (
                cancelled_payload(
                    refund=Amount(12000, "USD"),
                    trigger="mutual",
                    consent=(_BUYER_DID, _SELLER_DID),
                ),
                BUYER,
            ),
        ]
    )
    assert replay(stream).status is TradeStatus.CANCELLED


# --- determinism ----------------------------------------------------------


def test_two_replays_produce_the_same_hash() -> None:
    stream = _happy()
    assert replay(stream).state_hash == replay(stream).state_hash


def test_replay_accepts_a_tuple() -> None:
    stream = _happy()
    assert replay(tuple(stream)) == replay(stream)


def test_state_hash_is_stable_across_rebuilds() -> None:
    first = replay(_happy())
    rebuilt = replay(list(_happy()))
    assert first.state_hash == rebuilt.state_hash


# --- snapshots and time travel -------------------------------------------


def test_snapshots_cover_every_event() -> None:
    stream = _happy()
    snapshots = replay_snapshots(stream)
    assert len(snapshots) == len(stream)
    assert [view.version for view in snapshots] == [1, 2, 3, 4, 5, 6]
    assert snapshots[-1] == replay(stream)


def test_until_seq_returns_the_prefix_state() -> None:
    stream = _happy()
    assert replay(stream, until_seq=4).status is TradeStatus.DELIVERED
    assert replay(stream, until_seq=2).status is TradeStatus.PROPOSED
    assert replay(stream, until_seq=3).reserved_minor == 12000
    assert replay(stream, until_seq=4).verified_at is None


def test_until_seq_beyond_the_end_clamps_to_the_full_stream() -> None:
    stream = _happy()
    assert replay(stream, until_seq=999) == replay(stream)


def test_until_seq_must_be_positive() -> None:
    for bad in (0, -1, True, "3"):
        with pytest.raises(EventStreamError) as excinfo:
            replay(_happy(), until_seq=bad)  # type: ignore[arg-type]
        assert excinfo.value.reason == "bad_until_seq"


# --- stream validation ----------------------------------------------------


def test_empty_stream_is_an_error_not_an_initial_state() -> None:
    with pytest.raises(EventStreamError) as excinfo:
        replay([])
    assert excinfo.value.reason == "empty"


def test_stream_must_start_with_trade_proposed() -> None:
    stream = [make_event(seq=1, payload=funded_payload(), actor=BUYER)]
    with pytest.raises(EventStreamError) as excinfo:
        replay(stream)
    assert excinfo.value.reason == "must_start_with_proposed"


def test_first_event_must_carry_seq_one() -> None:
    orphan = make_event(seq=5, payload=proposed_payload(), actor=BUYER)
    with pytest.raises(EventStreamError) as excinfo:
        replay([orphan])
    assert excinfo.value.reason == "non_contiguous_seq"


def test_sequence_gap_is_rejected() -> None:
    stream = _happy()
    gapped = [stream[0], stream[2], *stream[3:]]
    with pytest.raises(EventStreamError) as excinfo:
        replay(gapped)
    assert excinfo.value.reason == "non_contiguous_seq"


def test_broken_hash_chain_is_rejected() -> None:
    stream = _happy()
    tampered = make_event(
        seq=3,
        payload=funded_payload(),
        actor=BUYER,
        prev_hash=GENESIS_PREV_HASH,  # wrong: does not point at event 2
        created_at=stream[2].created_at,
    )
    with pytest.raises(EventStreamError) as excinfo:
        replay([stream[0], stream[1], tampered, *stream[3:]])
    assert excinfo.value.reason == "hash_chain_broken"


def test_trade_mismatch_is_rejected() -> None:
    stream = _happy()
    foreign = make_event(
        seq=2,
        payload=evidence_payload(),
        actor=BUYER,
        prev_hash=stream[0].hash,
        created_at=stream[1].created_at,
        trade_id="trd_other",
    )
    with pytest.raises(EventStreamError) as excinfo:
        replay([stream[0], foreign])
    assert excinfo.value.reason == "trade_mismatch"


def test_illegal_transition_surfaces_as_invalid_transition() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=2)), SELLER),
        ]
    )
    with pytest.raises(InvalidTransition) as excinfo:
        replay(stream)
    assert excinfo.value.reason == "no_such_edge"
    assert excinfo.value.from_status == "PROPOSED"


def test_guard_violation_propagates_out_of_replay() -> None:
    stream = build_stream(
        [(proposed_payload(), BUYER), (funded_payload(), SELLER)]
    )
    with pytest.raises(GuardViolation, match="BUYER"):
        replay(stream)


def test_deadline_guard_is_evaluated_with_the_event_timestamp() -> None:
    stream = build_stream(
        [
            (proposed_payload(), BUYER),
            (evidence_payload(), BUYER),
            (funded_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=4)), SELLER),
        ]
    )
    late = make_event(
        seq=5,
        payload=verified_payload(at=NOW + timedelta(days=30)),
        actor=BUYER,
        prev_hash=stream[-1].hash,
        created_at=NOW + timedelta(days=30),
    )
    with pytest.raises(GuardViolation):
        replay([*stream, late])


# --- purity ---------------------------------------------------------------


def test_replay_module_imports_no_clock_and_no_ledger() -> None:
    from importlib import import_module

    source = inspect.getsource(import_module("agent_deal.machine.replay"))
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)

    offenders = [name for name in imported if "clock" in name or "ledger" in name]
    assert offenders == []
    assert "datetime.now" not in source
    assert "time.time" not in source
    assert "open(" not in source


def test_replay_never_consults_the_system_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_deal.clock import SystemClock

    def explode(self: SystemClock) -> None:
        raise AssertionError("replay must not read the clock")

    monkeypatch.setattr(SystemClock, "now", explode)
    view = replay(_happy())
    assert view.status is TradeStatus.SETTLED


def test_replay_does_not_mutate_its_input() -> None:
    stream = _happy()
    before = list(stream)
    replay(stream)
    assert stream == before


def test_replay_view_is_frozen() -> None:
    from dataclasses import FrozenInstanceError

    view = replay(_happy())
    with pytest.raises(FrozenInstanceError):
        view.status = TradeStatus.PROPOSED  # type: ignore[misc]


# --- roles are enforced end to end ---------------------------------------


def test_role_mismatch_on_delivery_is_blocked() -> None:
    stream = build_stream(
        [
            (proposed_payload(terms=make_terms(required_evidence_kinds=())), BUYER),
            (funded_payload(), BUYER),
            (delivered_payload(at=NOW + timedelta(minutes=3)), BUYER),
        ]
    )
    assert Role.SELLER.value == "SELLER"
    with pytest.raises(GuardViolation, match="SELLER"):
        replay(stream)
