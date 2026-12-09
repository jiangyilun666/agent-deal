"""Registry mapping ``event_type`` strings to payload classes."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from agent_deal.errors import UnknownEventType
from agent_deal.events.payloads import (
    ArbitrationDecided,
    CommandCompensated,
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

__all__ = ["EVENT_CATALOG", "EVENT_TYPES", "decode_payload", "payload_class"]

#: Design order (E01..E10), used by the transition matrix so failures are
#: reported in a stable order.
EVENT_CATALOG: Mapping[str, type[PayloadBase]] = MappingProxyType(
    {
        cls.EVENT_TYPE: cls
        for cls in (
            TradeProposed,
            EscrowFunded,
            TradeCancelled,
            DeliverySubmitted,
            VerificationPassed,
            VerificationFailed,
            DisputeOpened,
            EvidenceAttached,
            SettlementReleased,
            ArbitrationDecided,
            CommandCompensated,
            SecurityViolation,
        )
    }
)

EVENT_TYPES: tuple[str, ...] = tuple(EVENT_CATALOG)


def payload_class(event_type: str) -> type[PayloadBase]:
    """Return the payload class registered for ``event_type``."""
    try:
        return EVENT_CATALOG[event_type]
    except KeyError as exc:
        raise UnknownEventType(str(event_type)) from exc


def decode_payload(event_type: str, data: object) -> PayloadBase:
    """Strictly decode ``data`` into the payload class for ``event_type``."""
    return payload_class(event_type).from_dict(data)
