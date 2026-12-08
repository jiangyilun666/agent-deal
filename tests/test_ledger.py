"""T-LEDGER: MockLedger operations, idempotency, invariants and reconciliation."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from agent_deal import (
    Amount,
    Ledger,
    LedgerCurrencyMismatch,
    LedgerIdempotencyConflict,
    LedgerInvariantError,
    MockLedger,
    replay,
)
from agent_deal.clock import FakeClock
from tests.factories import TRADE_ID, build_stream, happy_path_steps

NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


def usd(minor: int) -> Amount:
    return Amount(minor, "USD")


# --- T-LEDGER-01 ----------------------------------------------------------


def test_reserve_release_and_refund_paths() -> None:
    ledger = MockLedger(FakeClock(NOW))

    ledger.reserve("t1", usd(12000), "c1:reserve")
    ledger.release("t1", usd(12000), "c1:release")

    ledger.reserve("t2", usd(500), "c2:reserve")
    ledger.refund("t2", usd(500), "c2:refund")

    # split: release + refund == reserved
    ledger.reserve("t3", usd(12000), "c3:reserve")
    ledger.release("t3", usd(4800), "c3:release")
    ledger.refund("t3", usd(7200), "c3:refund")

    assert ledger.balance("escrow", "USD") == usd(0)
    assert ledger.balance("seller", "USD") == usd(12000 + 4800)
    assert ledger.balance("buyer", "USD") == usd(12000 + 500 + 12000)


def test_ledger_satisfies_the_protocol() -> None:
    assert isinstance(MockLedger(), Ledger)


def test_balance_account_validation() -> None:
    ledger = MockLedger()
    with pytest.raises(ValueError, match="unknown account"):
        ledger.balance("nope", "USD")

    ledger.reserve("t1", usd(100), "r1")
    assert ledger.balance("escrow") == usd(100)  # a single currency resolves itself

    ledger.reserve("t2", Amount(50, "EUR"), "r2")
    with pytest.raises(LedgerInvariantError, match="several currencies"):
        ledger.balance("escrow")
    assert ledger.balance("escrow", "USD") == usd(100)
    assert ledger.balance("escrow", "EUR") == Amount(50, "EUR")


# --- T-LEDGER-02 ----------------------------------------------------------


def test_idempotency_replays_and_conflicts() -> None:
    ledger = MockLedger()
    first = ledger.reserve("t1", usd(100), "k")
    again = ledger.reserve("t1", usd(100), "k")
    assert again.txn_id == first.txn_id
    assert again == first

    with pytest.raises(LedgerIdempotencyConflict):
        ledger.release("t1", usd(100), "k")  # same key, different operation

    assert ledger.entries("t1") == [first]  # no new txn was written


def test_idempotency_is_scoped_per_trade() -> None:
    ledger = MockLedger()
    a = ledger.reserve("t1", usd(100), "shared")
    b = ledger.reserve("t2", usd(100), "shared")
    assert a.txn_id != b.txn_id
    assert len(ledger.entries("t1")) == 1
    assert len(ledger.entries("t2")) == 1


# --- T-LEDGER-03 ----------------------------------------------------------


def test_escrow_cannot_be_overdrawn() -> None:
    ledger = MockLedger()
    ledger.reserve("t1", usd(100), "r")
    with pytest.raises(LedgerInvariantError):
        ledger.release("t1", usd(101), "l")
    with pytest.raises(LedgerInvariantError):
        ledger.refund("t1", usd(101), "f")
    assert ledger.balance("escrow", "USD") == usd(100)  # untouched


def test_currency_mismatch_is_rejected() -> None:
    ledger = MockLedger()
    ledger.reserve("t1", usd(100), "r")
    with pytest.raises(LedgerCurrencyMismatch):
        ledger.release("t1", Amount(100, "EUR"), "l")


# --- T-LEDGER-04 ----------------------------------------------------------


def test_reconcile_matches_and_detects_drift() -> None:
    ledger = MockLedger()
    stream = build_stream(happy_path_steps())
    view = replay(stream)  # SETTLED: released 12000, refunded 0

    ledger.reserve(TRADE_ID, usd(12000), "c:reserve")
    ledger.release(TRADE_ID, usd(12000), "c:release")

    report = ledger.reconcile(TRADE_ID, view)
    assert report.ok is True
    assert report.expected_released == 12000
    assert report.actual_released == 12000
    assert report.mismatches == ()

    drifted = replace(view, released_minor=13000)
    bad = ledger.reconcile(TRADE_ID, drifted)
    assert bad.ok is False
    assert bad.expected_released == 13000
    assert bad.actual_released == 12000
    assert any("released" in mismatch for mismatch in bad.mismatches)


# --- T-LEDGER-05 ----------------------------------------------------------


def test_split_uses_two_distinct_step_keys_and_replays_both() -> None:
    ledger = MockLedger()
    ledger.reserve("t1", usd(12000), "cmd:reserve")
    released = ledger.release("t1", usd(4800), "cmd:release")
    refunded = ledger.refund("t1", usd(7200), "cmd:refund")
    assert released.txn_id != refunded.txn_id

    # Replay the whole command: each step idempotently hits its own key.
    assert ledger.release("t1", usd(4800), "cmd:release").txn_id == released.txn_id
    assert ledger.refund("t1", usd(7200), "cmd:refund").txn_id == refunded.txn_id
    assert len(ledger.entries("t1")) == 3


# --- additional validation branches --------------------------------------


def test_ledger_rejects_empty_ids() -> None:
    ledger = MockLedger()
    with pytest.raises(ValueError):
        ledger.reserve("", usd(1), "k")
    with pytest.raises(ValueError):
        ledger.reserve("t1", usd(1), "   ")


def test_ledger_rejects_a_non_amount() -> None:
    ledger = MockLedger()
    with pytest.raises(TypeError):
        ledger.reserve("t1", "not an amount", "k")  # type: ignore[arg-type]


def test_balance_on_an_empty_account_without_currency_raises() -> None:
    ledger = MockLedger()
    with pytest.raises(LedgerInvariantError, match="no balance"):
        ledger.balance("escrow")


def test_reconcile_detects_refunded_drift() -> None:
    ledger = MockLedger()
    view = replay(build_stream(happy_path_steps()))
    ledger.reserve(TRADE_ID, usd(12000), "c:reserve")
    ledger.release(TRADE_ID, usd(12000), "c:release")

    drifted = replace(view, refunded_minor=1)
    bad = ledger.reconcile(TRADE_ID, drifted)
    assert bad.ok is False
    assert any("refunded" in mismatch for mismatch in bad.mismatches)
