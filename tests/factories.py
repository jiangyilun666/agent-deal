"""Shared builders for the P1 suites.

Keeping the constructors here means the replay, guard and transition tests all
talk about the same trade instead of each inventing its own fixture.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agent_deal.demo_keys import (
    ARBITER_DID as demo_arbiter_did,
)
from agent_deal.demo_keys import (
    BUYER_DID as demo_buyer_did,
)
from agent_deal.demo_keys import (
    SELLER_DID as demo_seller_did,
)
from agent_deal.demo_keys import (
    demo_signers,
)
from agent_deal.events import (
    ArbitrationDecided,
    DeliverySubmitted,
    DisputeOpened,
    EscrowFunded,
    EventDraft,
    EvidenceAttached,
    PayloadBase,
    SettlementReleased,
    TradeCancelled,
    TradeEvent,
    TradeProposed,
    VerificationFailed,
    VerificationPassed,
)
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.models import (
    DID,
    Actor,
    Amount,
    ArbitrationAction,
    ArtifactRef,
    PolicyRef,
    Role,
    TradeTerms,
)

NOW = datetime(2026, 12, 7, 12, 0, 0, 123456, tzinfo=UTC)
TRADE_ID = "trd_0001"

SHA_REPORT = "a" * 64
SHA_MANIFEST = "b" * 64
SHA_LOG = "c" * 64

# Actor identities are derived from fixed seeds so the tests can *sign* for
# them: a did:key is self-certifying, so the private seed must exist somewhere.
BUYER_DID = demo_buyer_did
SELLER_DID = demo_seller_did
ARBITER_DID = demo_arbiter_did
SIGNERS = demo_signers()

BUYER = Actor(Role.BUYER, DID.parse(BUYER_DID))
SELLER = Actor(Role.SELLER, DID.parse(SELLER_DID))
ARBITER = Actor(Role.ARBITER, DID.parse(ARBITER_DID))

AMOUNT = Amount(12000, "USD")


def make_terms(**overrides: Any) -> TradeTerms:
    params: dict[str, Any] = {
        "title": "implement rate limiter",
        "amount": AMOUNT,
        "dispute_window": timedelta(hours=24),
        "verification_timeout": timedelta(hours=24),
        "settlement_timeout": timedelta(hours=72),
        "arbitration_timeout": timedelta(hours=72),
        "verification_policy": PolicyRef("tests.report", "1.0.0", {"max_failures": 0}),
        "arbitration_policy": PolicyRef("evidence.weight", "1.0.0"),
        "required_evidence_kinds": ("test_report",),
    }
    params.update(overrides)
    return TradeTerms(**params)


def proposed_payload(**overrides: Any) -> TradeProposed:
    params: dict[str, Any] = {"buyer": BUYER, "seller": SELLER, "terms": make_terms()}
    params.update(overrides)
    return TradeProposed(**params)


def funded_payload(*, at: datetime = NOW, **overrides: Any) -> EscrowFunded:
    params: dict[str, Any] = {"amount": AMOUNT, "ledger_ref": "txn_0001", "reserved_at": at}
    params.update(overrides)
    return EscrowFunded(**params)


def delivered_payload(*, at: datetime = NOW, **overrides: Any) -> DeliverySubmitted:
    params: dict[str, Any] = {
        "delivery_id": "dly_0001",
        "commit": "7f3c2d1",
        "summary": "rate limiter with tests",
        "artifacts": (ArtifactRef("src/rate_limiter.py", SHA_REPORT, 100),),
        "manifest_sha256": SHA_MANIFEST,
        "evidence_refs": ("evd_0001",),
        "submitted_at": at,
    }
    params.update(overrides)
    return DeliverySubmitted(**params)


def verified_payload(*, at: datetime = NOW, **overrides: Any) -> VerificationPassed:
    params: dict[str, Any] = {
        "predicate": PolicyRef("tests.report", "1.0.0", {"max_failures": 0}),
        "reason": "12 tests passed",
        "evidence_refs": ("evd_0001",),
        "metadata": {"failed": 0},
        "duration_ms": 812,
        "verified_at": at,
    }
    params.update(overrides)
    return VerificationPassed(**params)


def verification_failed_payload(*, at: datetime = NOW, **overrides: Any) -> VerificationFailed:
    params: dict[str, Any] = {
        "predicate": PolicyRef("tests.report", "1.0.0", {"max_failures": 0}),
        "reason": "2 tests failed",
        "evidence_refs": ("evd_0002",),
        "metadata": {"failed": 2},
        "duration_ms": 900,
        "dispute_id": "dsp_0001",
        "opened_at": at,
        "deadline": at + timedelta(hours=72),
    }
    params.update(overrides)
    return VerificationFailed(**params)


def dispute_payload(*, at: datetime = NOW, **overrides: Any) -> DisputeOpened:
    params: dict[str, Any] = {
        "dispute_id": "dsp_0001",
        "opened_by": BUYER,
        "reason_code": "tests_failed",
        "claim": "the delivered code fails two acceptance tests",
        "evidence_refs": ("evd_0002",),
        "opened_at": at,
        "deadline": at + timedelta(hours=72),
    }
    params.update(overrides)
    return DisputeOpened(**params)


def evidence_payload(*, at: datetime = NOW, **overrides: Any) -> EvidenceAttached:
    params: dict[str, Any] = {
        "evidence_id": "evd_0001",
        "sha256": SHA_REPORT,
        "kind": "test_report",
        "uri": "cas://sha256/aa/aaaa",
        "media_type": "application/json",
        "size_bytes": 512,
        "submitted_by": BUYER,
        "description": "pytest report",
        "attached_at": at,
    }
    params.update(overrides)
    return EvidenceAttached(**params)


def settled_payload(*, at: datetime = NOW, **overrides: Any) -> SettlementReleased:
    params: dict[str, Any] = {
        "released": AMOUNT,
        "ledger_ref": "txn_0002",
        "trigger": "verification",
        "settled_at": at,
    }
    params.update(overrides)
    return SettlementReleased(**params)


def arbitration_payload(
    *, action: ArbitrationAction = ArbitrationAction.REFUND, at: datetime = NOW, **overrides: Any
) -> ArbitrationDecided:
    if action is ArbitrationAction.REFUND:
        released, refunded, bps = Amount(0, "USD"), AMOUNT, None
    elif action is ArbitrationAction.RELEASE:
        released, refunded, bps = AMOUNT, Amount(0, "USD"), None
    else:
        released, refunded, bps = Amount(4800, "USD"), Amount(7200, "USD"), 4000
    params: dict[str, Any] = {
        "action": action,
        "reason": "decided by rules",
        "decided_by": "evidence.weight",
        "released": released,
        "refunded": refunded,
        "ledger_refs": ("txn_0002",),
        "trigger": "arbiter",
        "evidence_refs": ("evd_0002",),
        "seller_bps": bps,
        "decided_at": at,
    }
    params.update(overrides)
    return ArbitrationDecided(**params)


def cancelled_payload(*, at: datetime = NOW, **overrides: Any) -> TradeCancelled:
    params: dict[str, Any] = {
        "reason": "delivery deadline passed",
        "trigger": "timeout",
        "refund": Amount(0, "USD"),
        "ledger_ref": "txn_0003",
    }
    params.update(overrides)
    return TradeCancelled(**params)


def make_event(
    *,
    seq: int,
    payload: PayloadBase,
    actor: Actor = BUYER,
    prev_hash: str = GENESIS_PREV_HASH,
    created_at: datetime | None = None,
    trade_id: str = TRADE_ID,
    event_id: str | None = None,
    command_id: str | None = None,
) -> TradeEvent:
    return TradeEvent(
        event_id=event_id or f"evt_{seq:04d}",
        trade_id=trade_id,
        seq=seq,
        event_type=payload.EVENT_TYPE,
        actor=actor,
        payload=payload,
        created_at=created_at or NOW + timedelta(minutes=seq),
        command_id=command_id or f"cmd_{seq:04d}",
        prev_hash=prev_hash,
    )


def make_draft(
    *,
    seq: int,
    payload: PayloadBase,
    actor: Actor = BUYER,
    created_at: datetime | None = None,
    trade_id: str = TRADE_ID,
) -> EventDraft:
    return EventDraft(
        event_id=f"evt_{seq:04d}",
        trade_id=trade_id,
        seq=seq,
        event_type=payload.EVENT_TYPE,
        actor=actor,
        payload=payload,
        created_at=created_at or NOW + timedelta(minutes=seq),
        command_id=f"cmd_{seq:04d}",
    )


def build_stream(
    steps: list[tuple[PayloadBase, Actor]],
    *,
    trade_id: str = TRADE_ID,
    start: datetime = NOW,
    step: timedelta = timedelta(minutes=1),
) -> list[TradeEvent]:
    """Chain payloads into a hash-linked event stream."""
    events: list[TradeEvent] = []
    prev_hash = GENESIS_PREV_HASH
    for index, (payload, actor) in enumerate(steps, start=1):
        event = make_event(
            seq=index,
            payload=payload,
            actor=actor,
            prev_hash=prev_hash,
            created_at=start + step * index,
            trade_id=trade_id,
        )
        events.append(event)
        prev_hash = event.hash
    return events


def happy_path_steps() -> list[tuple[PayloadBase, Actor]]:
    """propose -> evidence -> fund -> deliver -> verify -> settle."""
    return [
        (proposed_payload(), BUYER),
        (evidence_payload(), BUYER),
        (funded_payload(), BUYER),
        (delivered_payload(at=NOW + timedelta(minutes=4)), SELLER),
        (verified_payload(at=NOW + timedelta(minutes=5)), BUYER),
        (settled_payload(at=NOW + timedelta(minutes=6)), BUYER),
    ]


def dispute_path_steps() -> list[tuple[PayloadBase, Actor]]:
    """propose -> evidence -> fund -> deliver -> verification failed -> refund."""
    return [
        (proposed_payload(), BUYER),
        (evidence_payload(), BUYER),
        (funded_payload(), BUYER),
        (delivered_payload(at=NOW + timedelta(minutes=4)), SELLER),
        (verification_failed_payload(at=NOW + timedelta(minutes=5)), BUYER),
        (
            arbitration_payload(
                action=ArbitrationAction.REFUND, at=NOW + timedelta(minutes=6)
            ),
            ARBITER,
        ),
    ]
