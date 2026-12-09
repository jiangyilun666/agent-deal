"""MockLedger: an in-memory escrow ledger with per-currency buckets.

No real funds move.  This is a projection of the event stream's inline money
numbers, kept honest by one invariant: **escrow can never be overdrawn** --
``released + refunded <= reserved`` for every (trade, currency) bucket.
"""

from __future__ import annotations

from dataclasses import dataclass

from agent_deal.canonical import canonical_json
from agent_deal.clock import Clock, SystemClock
from agent_deal.errors import (
    LedgerCurrencyMismatch,
    LedgerIdempotencyConflict,
    LedgerInvariantError,
)
from agent_deal.hashing import sha256_hex
from agent_deal.ledger.protocol import LedgerOp, LedgerTxn, ReconcileReport
from agent_deal.models.money import Amount
from agent_deal.models.state import TradeView

__all__ = ["MockLedger"]

_BUYER = "buyer"
_SELLER = "seller"
_ESCROW = "escrow"


def _require_id(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


@dataclass
class _EscrowBucket:
    reserved: int = 0
    released: int = 0
    refunded: int = 0


class MockLedger:
    """Accounts ``buyer`` / ``seller`` / ``escrow``, each bucketed by currency.

    Account balances are **non-negative cumulative counters** (``Amount`` is
    unsigned by design):

    * ``buyer``: total the buyer has ever moved into escrow (sum of reserves).
    * ``seller``: total ever released to the seller.
    * ``escrow``: amount currently held = ``reserved - released - refunded``,
      which the invariant keeps non-negative.

    Idempotency is scoped to ``(trade_id, key)``: a repeat of the same operation
    (same fingerprint) returns the original :class:`LedgerTxn`; a different
    operation under a reused key raises :class:`LedgerIdempotencyConflict`.
    """

    def __init__(self, clock: Clock | None = None) -> None:
        self._clock = clock if clock is not None else SystemClock()
        self._txns: dict[str, LedgerTxn] = {}
        self._by_trade: dict[str, list[str]] = {}
        self._idem: dict[tuple[str, str], tuple[str, str]] = {}
        self._escrow: dict[tuple[str, str], _EscrowBucket] = {}
        self._trade_currency: dict[str, str] = {}
        self._balances: dict[str, dict[str, int]] = {
            _BUYER: {},
            _SELLER: {},
            _ESCROW: {},
        }
        self._txn_counter = 0

    # -- public operations -------------------------------------------------

    def reserve(self, trade_id: str, amount: Amount, key: str) -> LedgerTxn:
        return self._apply(trade_id, "reserve", amount, key, _BUYER, _ESCROW)

    def release(self, trade_id: str, amount: Amount, key: str) -> LedgerTxn:
        return self._apply(trade_id, "release", amount, key, _ESCROW, _SELLER)

    def refund(self, trade_id: str, amount: Amount, key: str) -> LedgerTxn:
        return self._apply(trade_id, "refund", amount, key, _ESCROW, _BUYER)

    def balance(self, account: str, currency: str | None = None) -> Amount:
        if account not in self._balances:
            raise ValueError(f"unknown account {account!r} (expected buyer/seller/escrow)")
        buckets = self._balances[account]
        if currency is not None:
            return Amount(buckets.get(currency, 0), currency)
        if not buckets:
            raise LedgerInvariantError(f"account {account!r} has no balance")
        if len(buckets) > 1:
            raise LedgerInvariantError(
                f"account {account!r} holds several currencies; pass `currency`"
            )
        only = next(iter(buckets))
        return Amount(buckets[only], only)

    def entries(self, trade_id: str) -> list[LedgerTxn]:
        return [self._txns[txn_id] for txn_id in self._by_trade.get(trade_id, [])]

    def reconcile(self, trade_id: str, view: TradeView) -> ReconcileReport:
        """Compare the view's inline money to the escrow buckets.  Read-only."""
        currency = view.terms.amount.currency
        bucket = self._escrow.get((trade_id, currency))
        actual_released = bucket.released if bucket else 0
        actual_refunded = bucket.refunded if bucket else 0
        expected_released = view.released_minor
        expected_refunded = view.refunded_minor

        mismatches: list[str] = []
        if actual_released != expected_released:
            mismatches.append(
                f"released: events say {expected_released}, ledger says {actual_released}"
            )
        if actual_refunded != expected_refunded:
            mismatches.append(
                f"refunded: events say {expected_refunded}, ledger says {actual_refunded}"
            )
        return ReconcileReport(
            ok=not mismatches,
            expected_released=expected_released,
            actual_released=actual_released,
            expected_refunded=expected_refunded,
            actual_refunded=actual_refunded,
            mismatches=tuple(mismatches),
        )

    # -- internals ---------------------------------------------------------

    def _apply(
        self,
        trade_id: str,
        op: LedgerOp,
        amount: Amount,
        key: str,
        account_from: str,
        account_to: str,
    ) -> LedgerTxn:
        trade_id = _require_id(trade_id, "trade_id")
        key = _require_id(key, "key")
        if not isinstance(amount, Amount):
            raise TypeError(f"amount must be Amount, got {type(amount).__name__}")

        fingerprint = sha256_hex(
            canonical_json(
                {
                    "op": op,
                    "trade_id": trade_id,
                    "currency": amount.currency,
                    "minor": amount.minor,
                }
            )
        )
        hit = self._idem.get((trade_id, key))
        if hit is not None:
            txn_id, stored_fingerprint = hit
            if stored_fingerprint != fingerprint:
                raise LedgerIdempotencyConflict(trade_id, key)
            return self._txns[txn_id]

        currency = self._trade_currency.get(trade_id)
        if currency is None:
            self._trade_currency[trade_id] = amount.currency
        elif currency != amount.currency:
            raise LedgerCurrencyMismatch(
                f"trade {trade_id} uses {currency}, cannot apply {amount.currency}"
            )

        bucket = self._escrow.setdefault((trade_id, amount.currency), _EscrowBucket())
        if op == "reserve":
            bucket.reserved += amount.minor
        elif op == "release":
            if bucket.released + bucket.refunded + amount.minor > bucket.reserved:
                raise LedgerInvariantError(
                    f"release overdraws escrow for trade {trade_id}"
                )
            bucket.released += amount.minor
        elif op == "refund":
            if bucket.released + bucket.refunded + amount.minor > bucket.reserved:
                raise LedgerInvariantError(
                    f"refund overdraws escrow for trade {trade_id}"
                )
            bucket.refunded += amount.minor
        else:  # pragma: no cover - op is a closed set of three literals
            raise LedgerInvariantError(f"unknown ledger operation {op!r}")

        self._txn_counter += 1
        txn = LedgerTxn(
            txn_id=f"txn_{self._txn_counter:04d}",
            trade_id=trade_id,
            op=op,
            amount=amount,
            account_from=account_from,
            account_to=account_to,
            key=key,
            created_at=self._clock.now(),
        )
        self._txns[txn.txn_id] = txn
        self._by_trade.setdefault(trade_id, []).append(txn.txn_id)
        self._idem[(trade_id, key)] = (txn.txn_id, fingerprint)
        self._record_balances(op, amount.currency, amount.minor)
        return txn

    def _record_balances(self, op: LedgerOp, currency: str, minor: int) -> None:
        if op == "reserve":
            self._bump(_BUYER, currency, minor)
            self._bump(_ESCROW, currency, minor)
        elif op == "release":
            self._bump(_SELLER, currency, minor)
            self._bump(_ESCROW, currency, -minor)
        else:  # refund
            self._bump(_ESCROW, currency, -minor)

    def _bump(self, account: str, currency: str, delta: int) -> None:
        bucket = self._balances[account]
        bucket[currency] = bucket.get(currency, 0) + delta
