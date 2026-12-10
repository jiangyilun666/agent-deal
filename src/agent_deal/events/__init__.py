"""Events: the ten payloads, their catalog, and the envelope."""

from __future__ import annotations

from agent_deal.events.catalog import EVENT_CATALOG, EVENT_TYPES, decode_payload, payload_class
from agent_deal.events.envelope import (
    SCHEMA_VERSION,
    EventDraft,
    TradeEvent,
    sign_event,
    signing_payload,
    verify_event_signature,
)
from agent_deal.events.payloads import (
    ArbitrationDecided,
    DeliverySubmitted,
    DisputeOpened,
    EscrowFunded,
    EvidenceAttached,
    PayloadBase,
    SecurityViolation,
    SettlementReleased,
    TradeCancelled,
    TradeProposed,
    VerificationFailed,
    VerificationPassed,
)

__all__ = [
    "EVENT_CATALOG",
    "EVENT_TYPES",
    "SCHEMA_VERSION",
    "ArbitrationDecided",
    "DeliverySubmitted",
    "DisputeOpened",
    "EscrowFunded",
    "EventDraft",
    "EvidenceAttached",
    "PayloadBase",
    "SecurityViolation",
    "SettlementReleased",
    "TradeCancelled",
    "TradeEvent",
    "TradeProposed",
    "VerificationFailed",
    "VerificationPassed",
    "decode_payload",
    "sign_event",
    "signing_payload",
    "verify_event_signature",
    "payload_class",
]
