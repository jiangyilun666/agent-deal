"""Replay ledger entries from an event stream (audit / recovery)."""

from __future__ import annotations

from collections.abc import Sequence

from agent_deal.events.envelope import TradeEvent
from agent_deal.events.payloads import (
    ArbitrationDecided,
    EscrowFunded,
    SettlementReleased,
    TradeCancelled,
)
from agent_deal.ledger.protocol import Ledger, LedgerTxn

__all__ = ["repair_ledger_from_events"]


def repair_ledger_from_events(
    events: Sequence[TradeEvent], ledger: Ledger
) -> list[LedgerTxn]:
    """Replay the inline ledger movements into ``ledger``, in ``seq`` order.

    Every movement is replayed under the idempotency key ``<command_id>:<step>``
    -- the same key the engine used -- so running this against an
    already-populated ledger is a no-op (each op idempotently returns the
    original txn).  The reconstructed stream must match the ledger that
    originally executed the commands, field for field.
    """
    txns: list[LedgerTxn] = []
    for event in events:
        payload = event.payload
        key = event.command_id
        if isinstance(payload, EscrowFunded):
            txns.append(ledger.reserve(event.trade_id, payload.amount, key=f"{key}:reserve"))
        elif isinstance(payload, SettlementReleased):
            txns.append(ledger.release(event.trade_id, payload.released, key=f"{key}:release"))
        elif isinstance(payload, TradeCancelled):
            if payload.refund.minor > 0:
                txns.append(ledger.refund(event.trade_id, payload.refund, key=f"{key}:refund"))
        elif isinstance(payload, ArbitrationDecided):
            if payload.released.minor > 0:
                txns.append(ledger.release(event.trade_id, payload.released, key=f"{key}:release"))
            if payload.refunded.minor > 0:
                txns.append(ledger.refund(event.trade_id, payload.refunded, key=f"{key}:refund"))
    return txns
