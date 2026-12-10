"""T-EVENT: payload validation, catalog, envelope and strict decoding."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from agent_deal import (
    CanonicalizationError,
    SchemaVersionError,
    UnknownEventType,
    UnknownFieldError,
    canonical_json,
    from_canonical_json,
)
from agent_deal.events import (
    EVENT_CATALOG,
    EVENT_TYPES,
    SCHEMA_VERSION,
    ArbitrationDecided,
    EscrowFunded,
    EventDraft,
    PayloadBase,
    SettlementReleased,
    TradeCancelled,
    TradeEvent,
    decode_payload,
    payload_class,
)
from agent_deal.models import Amount, ArbitrationAction, Role
from tests.factories import (
    ARBITER,
    BUYER,
    NOW,
    SELLER,
    arbitration_payload,
    cancelled_payload,
    delivered_payload,
    dispute_payload,
    evidence_payload,
    funded_payload,
    make_draft,
    make_event,
    make_terms,
    proposed_payload,
    settled_payload,
    verification_failed_payload,
    verified_payload,
)

EXPECTED_EVENT_TYPES = (
    "TradeProposed",
    "EscrowFunded",
    "TradeCancelled",
    "DeliverySubmitted",
    "VerificationPassed",
    "VerificationFailed",
    "DisputeOpened",
    "EvidenceAttached",
    "SettlementReleased",
    "ArbitrationDecided",
    "CommandCompensated",
    "SecurityViolation",
)

_BUYER_DID = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
_SELLER_DID = "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"

SAMPLE_PAYLOADS = [
    proposed_payload(),
    funded_payload(),
    cancelled_payload(consent=(_BUYER_DID, _SELLER_DID), trigger="mutual"),
    delivered_payload(),
    verified_payload(),
    verification_failed_payload(),
    dispute_payload(),
    evidence_payload(),
    settled_payload(),
    arbitration_payload(),
    arbitration_payload(action=ArbitrationAction.SPLIT),
]


# --- catalog --------------------------------------------------------------


def test_catalog_has_the_design_events() -> None:
    assert EVENT_TYPES == EXPECTED_EVENT_TYPES
    assert len(EVENT_CATALOG) == 12


def test_catalog_keys_match_payload_event_types() -> None:
    for event_type, cls in EVENT_CATALOG.items():
        assert cls.EVENT_TYPE == event_type
        assert issubclass(cls, PayloadBase)


def test_unknown_event_type_is_rejected() -> None:
    with pytest.raises(UnknownEventType, match="Nope"):
        payload_class("Nope")
    with pytest.raises(UnknownEventType):
        decode_payload("Nope", {})


def test_decode_payload_dispatches_on_catalog() -> None:
    payload = funded_payload()
    decoded = decode_payload("EscrowFunded", payload.to_dict())
    assert isinstance(decoded, EscrowFunded)
    assert decoded == payload


# --- round trips ----------------------------------------------------------


@pytest.mark.parametrize("payload", SAMPLE_PAYLOADS, ids=lambda p: type(p).__name__)
def test_payload_round_trip(payload: PayloadBase) -> None:
    data = payload.to_dict()
    canonical_json(data)  # every payload must be canonical-JSON encodable
    assert type(payload).from_dict(data) == payload


@pytest.mark.parametrize("payload", SAMPLE_PAYLOADS, ids=lambda p: type(p).__name__)
def test_payload_rejects_unknown_field(payload: PayloadBase) -> None:
    data = payload.to_dict()
    data["surprise"] = 1
    with pytest.raises(UnknownFieldError, match="surprise"):
        type(payload).from_dict(data)


@pytest.mark.parametrize("payload", SAMPLE_PAYLOADS, ids=lambda p: type(p).__name__)
def test_payload_rejects_missing_field(payload: PayloadBase) -> None:
    data = payload.to_dict()
    data.pop(next(iter(data)))
    with pytest.raises(CanonicalizationError, match="missing_field"):
        type(payload).from_dict(data)


# --- per-payload validation ----------------------------------------------


def test_trade_proposed_requires_matching_roles() -> None:
    with pytest.raises(ValueError, match="BUYER"):
        proposed_payload(buyer=SELLER)
    with pytest.raises(ValueError, match="SELLER"):
        proposed_payload(seller=BUYER)


def test_trade_proposed_rejects_same_agent_on_both_sides() -> None:
    from agent_deal.models import Actor

    same = Actor(Role.SELLER, BUYER.did)
    with pytest.raises(ValueError, match="different agents"):
        proposed_payload(seller=same)


def test_escrow_funded_requires_amount_and_ledger_ref() -> None:
    with pytest.raises(TypeError):
        funded_payload(amount=12000)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        funded_payload(ledger_ref="")


def test_cancelled_validates_trigger_and_consent() -> None:
    with pytest.raises(ValueError, match="unsupported_value"):
        TradeCancelled.from_dict({**cancelled_payload().to_dict(), "trigger": "vibes"})
    with pytest.raises(ValueError, match="exactly two"):
        cancelled_payload(trigger="mutual", consent=(_BUYER_DID,))
    with pytest.raises(ValueError, match="distinct"):
        cancelled_payload(trigger="mutual", consent=("a", "a"))
    with pytest.raises(ValueError, match="only meaningful"):
        cancelled_payload(trigger="buyer", consent=("a", "b"))


def test_delivery_requires_at_least_one_artifact() -> None:
    with pytest.raises(ValueError, match="at least one artifact"):
        delivered_payload(artifacts=())


def test_delivery_validates_manifest_hash() -> None:
    with pytest.raises(ValueError):
        delivered_payload(manifest_sha256="nope")
    with pytest.raises(TypeError):
        delivered_payload(artifacts=("src/x.py",))


def test_delivery_rejects_naive_timestamp() -> None:
    from datetime import datetime

    with pytest.raises(ValueError):
        delivered_payload(at=datetime(2026, 1, 1))


def test_verification_failed_requires_reason_and_ordered_deadline() -> None:
    with pytest.raises(ValueError, match="empty"):
        verification_failed_payload(reason="")
    with pytest.raises(ValueError, match="after opened_at"):
        verification_failed_payload(deadline=NOW - timedelta(seconds=1))


def test_dispute_can_only_be_opened_by_the_buyer() -> None:
    with pytest.raises(ValueError, match="buyer"):
        dispute_payload(opened_by=SELLER)


def test_evidence_requires_sha256_and_kind() -> None:
    with pytest.raises(ValueError):
        evidence_payload(sha256="x" * 63)
    with pytest.raises(ValueError, match="empty"):
        evidence_payload(kind=" ")
    with pytest.raises(ValueError, match="below_minimum"):
        evidence_payload(size_bytes=-1)


def test_settlement_validates_trigger() -> None:
    with pytest.raises(ValueError, match="unsupported_value"):
        SettlementReleased.from_dict({**settled_payload().to_dict(), "trigger": "guess"})


def test_arbitration_rejects_split_without_bps() -> None:
    with pytest.raises(ValueError, match="seller_bps"):
        arbitration_payload(action=ArbitrationAction.SPLIT, seller_bps=None)


def test_arbitration_rejects_bps_out_of_range() -> None:
    with pytest.raises(ValueError, match="above_maximum"):
        arbitration_payload(action=ArbitrationAction.SPLIT, seller_bps=10001)


def test_arbitration_rejects_bps_on_non_split() -> None:
    with pytest.raises(ValueError, match="only meaningful"):
        arbitration_payload(action=ArbitrationAction.REFUND, seller_bps=4000)


def test_arbitration_release_and_refund_are_exclusive() -> None:
    with pytest.raises(ValueError, match="must not refund"):
        arbitration_payload(action=ArbitrationAction.RELEASE, refunded=Amount(1, "USD"))
    with pytest.raises(ValueError, match="must not release"):
        arbitration_payload(action=ArbitrationAction.REFUND, released=Amount(1, "USD"))


def test_arbitration_rejects_currency_mismatch() -> None:
    with pytest.raises(ValueError, match="currency"):
        arbitration_payload(action=ArbitrationAction.SPLIT, refunded=Amount(7200, "EUR"))


def test_arbitration_rejects_zero_split() -> None:
    with pytest.raises(ValueError, match="positive amount"):
        ArbitrationDecided(
            action=ArbitrationAction.SPLIT,
            reason="zero",
            decided_by="x",
            released=Amount(0, "USD"),
            refunded=Amount(0, "USD"),
            ledger_refs=("t",),
            trigger="arbiter",
            decided_at=NOW,
            seller_bps=5000,
        )


# --- envelope -------------------------------------------------------------


def test_envelope_hash_is_deterministic_and_chained() -> None:
    first = make_event(seq=1, payload=proposed_payload())
    second = make_event(seq=2, payload=funded_payload(), prev_hash=first.hash)
    assert first.hash == make_event(seq=1, payload=proposed_payload()).hash
    assert second.hash != first.hash
    assert len(first.hash) == 64


def test_envelope_hash_covers_actor_and_payload() -> None:
    base = make_event(seq=1, payload=proposed_payload())
    other_actor = make_event(seq=1, payload=proposed_payload(), actor=ARBITER)
    other_payload = make_event(seq=1, payload=proposed_payload(terms=make_terms(title="other")))
    assert base.hash != other_actor.hash
    assert base.hash != other_payload.hash


def test_global_seq_is_excluded_from_the_hash() -> None:
    event = make_event(seq=1, payload=proposed_payload())
    stored = replace(event, global_seq=42)
    assert stored.global_seq == 42
    assert stored.hash == event.hash


def test_event_type_must_match_payload() -> None:
    with pytest.raises(ValueError, match="does not match"):
        TradeEvent(
            event_id="evt_1",
            trade_id="trd_1",
            seq=1,
            event_type="EscrowFunded",
            actor=BUYER,
            payload=proposed_payload(),
            created_at=NOW,
            command_id="cmd_1",
            prev_hash="0" * 64,
        )


def test_unknown_event_type_in_envelope() -> None:
    with pytest.raises(UnknownEventType):
        TradeEvent(
            event_id="evt_1",
            trade_id="trd_1",
            seq=1,
            event_type="Mystery",
            actor=BUYER,
            payload=proposed_payload(),
            created_at=NOW,
            command_id="cmd_1",
            prev_hash="0" * 64,
        )


def test_envelope_schema_version_is_enforced() -> None:
    with pytest.raises(SchemaVersionError):
        EventDraft(
            event_id="evt_1",
            trade_id="trd_1",
            seq=1,
            event_type="TradeProposed",
            actor=BUYER,
            payload=proposed_payload(),
            created_at=NOW,
            command_id="cmd_1",
            schema_version=SCHEMA_VERSION + 1,
        )

    data = make_event(seq=1, payload=proposed_payload()).to_dict()
    data["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(SchemaVersionError) as excinfo:
        TradeEvent.from_dict(data)
    assert excinfo.value.expected == SCHEMA_VERSION
    assert excinfo.value.actual == SCHEMA_VERSION + 1


def test_envelope_rejects_unknown_field() -> None:
    data = make_event(seq=1, payload=proposed_payload()).to_dict()
    data["extra"] = True
    with pytest.raises(UnknownFieldError):
        TradeEvent.from_dict(data)


def test_envelope_round_trip_through_canonical_json() -> None:
    event = make_event(seq=1, payload=proposed_payload())
    decoded = TradeEvent.from_canonical_json(event.to_canonical_json())
    assert decoded == event
    assert decoded.to_dict() == event.to_dict()


def test_envelope_hash_is_recomputed_not_trusted() -> None:
    event = make_event(seq=1, payload=proposed_payload())
    tampered = event.to_dict()
    tampered["hash"] = "f" * 64
    assert TradeEvent.from_dict(tampered).hash == event.hash


def test_draft_to_event_matches_direct_construction() -> None:
    draft = make_draft(seq=1, payload=proposed_payload())
    assert draft.to_event().hash == make_event(seq=1, payload=proposed_payload()).hash


def test_draft_validates_prev_hash() -> None:
    with pytest.raises(ValueError, match="prev_hash"):
        EventDraft(
            event_id="evt_1",
            trade_id="trd_1",
            seq=1,
            event_type="TradeProposed",
            actor=BUYER,
            payload=proposed_payload(),
            created_at=NOW,
            command_id="cmd_1",
            prev_hash="xyz",
        )


def test_draft_rejects_bad_seq_and_ids() -> None:
    with pytest.raises(ValueError):
        make_draft(seq=0, payload=proposed_payload())

    draft = make_draft(seq=1, payload=proposed_payload())
    with pytest.raises(ValueError, match="event_id"):
        EventDraft(
            event_id="",
            trade_id=draft.trade_id,
            seq=draft.seq,
            event_type=draft.event_type,
            actor=draft.actor,
            payload=draft.payload,
            created_at=draft.created_at,
            command_id=draft.command_id,
        )


# --- strict decoding ------------------------------------------------------


def test_from_canonical_json_rejects_duplicate_keys() -> None:
    with pytest.raises(CanonicalizationError, match="duplicate_key"):
        from_canonical_json('{"a":1,"a":2}')


def test_from_canonical_json_rejects_floats() -> None:
    with pytest.raises(CanonicalizationError, match="float_not_allowed"):
        from_canonical_json('{"amount":12.0}')


def test_from_canonical_json_rejects_non_finite() -> None:
    with pytest.raises(CanonicalizationError, match="non_finite_number"):
        from_canonical_json('{"amount":NaN}')


def test_from_canonical_json_rejects_malformed_json() -> None:
    with pytest.raises(CanonicalizationError, match="invalid_json"):
        from_canonical_json('{"a":')


def test_from_canonical_json_rejects_bad_utf8() -> None:
    with pytest.raises(CanonicalizationError, match="invalid_utf8"):
        from_canonical_json(b"\xff\xfe")


def test_from_canonical_json_round_trips_the_encoder() -> None:
    value = {"b": [1, 2, None, True], "a": "粗体"}
    assert from_canonical_json(canonical_json(value)) == value


def test_payload_dict_is_canonical_json_safe() -> None:
    data = proposed_payload().to_dict()
    assert from_canonical_json(canonical_json(data)) == data
