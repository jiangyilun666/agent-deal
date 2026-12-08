"""Ledger contracts: the protocol and the value objects it moves."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from agent_deal.models.money import Amount
from agent_deal.models.state import TradeView

__all__ = ["Ledger", "LedgerOp", "LedgerTxn", "ReconcileReport"]

LedgerOp = Literal["reserve", "release", "refund"]


@dataclass(frozen=True, slots=True)
class LedgerTxn:
    """One ledger entry.

    ``key`` is the idempotency key, scoped to the trade: a repeat of the same
    operation under the same key returns the original txn instead of moving
    money twice.
    """

    txn_id: str
    trade_id: str
    op: LedgerOp
    amount: Amount
    account_from: str
    account_to: str
    key: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    """Compare the event stream's inline money to the ledger's escrow buckets."""

    ok: bool
    expected_released: int
    actual_released: int
    expected_refunded: int
    actual_refunded: int
    mismatches: tuple[str, ...]


@runtime_checkable
class Ledger(Protocol):
    """Escrow accounting for agent-to-agent deals (mock; no real funds)."""

    def reserve(self, trade_id: str, amount: Amount, key: str) -> LedgerTxn: ...
    def release(self, trade_id: str, amount: Amount, key: str) -> LedgerTxn: ...
    def refund(self, trade_id: str, amount: Amount, key: str) -> LedgerTxn: ...

    def balance(self, account: str, currency: str | None = None) -> Amount: ...
    def entries(self, trade_id: str) -> list[LedgerTxn]: ...
    def reconcile(self, trade_id: str, view: TradeView) -> ReconcileReport: ...
