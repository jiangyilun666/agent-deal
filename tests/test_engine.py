"""T-E2E / T-TIME / T-ORDER / T-REPAIR: the command engine."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from agent_deal import (
    AlwaysFailPredicate,
    AlwaysPassPredicate,
    Amount,
    ArbitrationAction,
    ArbitrationDecision,
    ArtifactRef,
    CommandRejectedError,
    Delivery,
    DeterministicIdGenerator,
    EngineInvariantError,
    EvidenceStore,
    FakeClock,
    FixedArbiter,
    MockLedger,
    PolicyRef,
    PolicyRegistry,
    PredicateInfrastructureError,
    SqliteStore,
    TestReportPredicate,
    TradeEngine,
    TradeStatus,
    VerificationResult,
    format_event_time,
    repair_ledger_from_events,
)
from tests.factories import ARBITER, BUYER, NOW, SELLER, TRADE_ID, make_terms


def usd(minor: int) -> Amount:
    return Amount(minor, "USD")


def make_delivery() -> Delivery:
    return Delivery(
        delivery_id="dly_1",
        summary="rate limiter",
        artifacts=(ArtifactRef("src/x.py", "a" * 64, 1),),
        manifest_sha256="b" * 64,
        evidence_refs=(),
        submitted_at=NOW,
    )


def make_engine(tmp_path: Path):
    clock = FakeClock(NOW)
    ids = DeterministicIdGenerator()
    store = SqliteStore(tmp_path / "trades.db", clock=clock, id_generator=ids)
    ledger = MockLedger(clock=clock)
    evidence_store = EvidenceStore(tmp_path / "cas", clock=clock, index=store)
    registry = PolicyRegistry()
    registry.register("always.pass", "1.0.0", lambda: AlwaysPassPredicate())
    registry.register("always.fail", "1.0.0", lambda: AlwaysFailPredicate())
    registry.register("tests.report", "1.0.0", lambda: TestReportPredicate(evidence_store))
    registry.register("fixed.refund", "1.0.0", lambda: FixedArbiter(ArbitrationAction.REFUND))
    registry.register("fixed.release", "1.0.0", lambda: FixedArbiter(ArbitrationAction.RELEASE))
    registry.register(
        "fixed.split", "1.0.0",
        lambda: FixedArbiter(ArbitrationAction.SPLIT, seller_bps=4000),
    )
    from agent_deal.demo_keys import TIMEOUT_ACTOR
    from tests.factories import SIGNERS

    engine = TradeEngine(
        store, ledger, evidence_store, registry, clock, ids,
        signers=SIGNERS, timeout_actor=TIMEOUT_ACTOR,
    )
    return engine, store, ledger, evidence_store, registry, clock, ids


def _terms(**overrides):
    params = {"required_evidence_kinds": ()}
    params.update(overrides)
    return make_terms(**params)


class _CrashingPredicate:
    """A predicate whose infrastructure blows up (not a verdict on the delivery)."""

    def verify(self, trade, delivery, evidence) -> VerificationResult:
        return VerificationResult(
            passed=False, reason="boom", evidence_refs=(), infrastructure_error=True
        )


# --- T-E2E-01: success path ----------------------------------------------


def test_success_path_reaches_settled(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(arbitration_policy=PolicyRef("fixed.refund", "1.0.0"))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.attach_evidence(
        trade_id=TRADE_ID, actor=BUYER,
        data=b'{"failures": 0, "total": 12}', kind="test_report", command_id="c4",
    )
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c5")
    view = engine.settle(trade_id=TRADE_ID, actor=BUYER, command_id="c6")

    assert view.status is TradeStatus.SETTLED
    assert view.released_minor == 12000
    assert view.refunded_minor == 0
    assert ledger.balance("escrow", "USD") == usd(0)
    assert ledger.balance("seller", "USD") == usd(12000)
    assert store.verify_chain(TRADE_ID).ok is True


# --- T-E2E-02: dispute -> refund -----------------------------------------


def test_dispute_path_reaches_refunded(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(
        verification_policy=PolicyRef("always.fail", "1.0.0"),
        arbitration_policy=PolicyRef("fixed.refund", "1.0.0"),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    view = engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")
    assert view.status is TradeStatus.DISPUTED  # failed verification auto-disputes

    engine.attach_evidence(trade_id=TRADE_ID, actor=BUYER, data=b"log", kind="log", command_id="c5")
    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c6")

    assert view.status is TradeStatus.REFUNDED
    assert view.outcome == "refund"
    assert view.refunded_minor == 12000
    assert ledger.balance("escrow", "USD") == usd(0)
    assert store.verify_chain(TRADE_ID).ok is True


# --- T-E2E-03: split -----------------------------------------------------


def test_split_path_settles_with_two_amounts(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(
        verification_policy=PolicyRef("always.fail", "1.0.0"),
        arbitration_policy=PolicyRef("fixed.split", "1.0.0"),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")
    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c5")

    assert view.status is TradeStatus.SETTLED
    assert view.outcome == "split"
    assert view.released_minor == 4800
    assert view.refunded_minor == 7200
    assert ledger.balance("escrow", "USD") == usd(0)
    assert ledger.balance("seller", "USD") == usd(4800)
    assert store.verify_chain(TRADE_ID).ok is True


# --- T-E2E-04: cancellation ----------------------------------------------


def test_cancel_from_proposed_moves_no_money(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")
    view = engine.cancel(trade_id=TRADE_ID, actor=BUYER, reason="changed my mind", command_id="c2")
    assert view.status is TradeStatus.CANCELLED
    assert view.refunded_minor == 0
    assert ledger.entries(TRADE_ID) == []


def test_cancel_from_escrowed_refunds_in_full(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    view = engine.cancel(trade_id=TRADE_ID, actor=BUYER, reason="no delivery", command_id="c3")
    assert view.status is TradeStatus.CANCELLED
    assert view.refunded_minor == 12000
    assert ledger.balance("escrow", "USD") == usd(0)


def test_cancel_from_delivered_requires_consent(tmp_path: Path) -> None:
    engine, store, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")

    with pytest.raises(CommandRejectedError, match="consent"):
        engine.cancel(trade_id=TRADE_ID, actor=BUYER, reason="both agree", command_id="c4")

    view = engine.cancel(
        trade_id=TRADE_ID, actor=BUYER, reason="both agree",
        consent=(BUYER.agent_id, SELLER.agent_id), command_id="c5",
    )
    assert view.status is TradeStatus.CANCELLED
    assert view.refunded_minor == 12000


# --- T-TIME --------------------------------------------------------------


def test_tick_delivery_timeout_cancels(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    deadline = NOW + timedelta(hours=1)
    terms = _terms(delivery_deadline=deadline)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")

    clock.advance(timedelta(hours=2))
    results = engine.tick()

    assert len(results) == 1
    assert results[0].deadline_kind == "delivery"
    assert results[0].command_id == f"tick:{TRADE_ID}:delivery:{format_event_time(deadline)}"
    assert store.replay(TRADE_ID).status is TradeStatus.CANCELLED
    assert ledger.balance("escrow", "USD") == usd(0)


def test_tick_verification_timeout_opens_a_dispute(tmp_path: Path) -> None:
    engine, store, _, _, _, clock, _ = make_engine(tmp_path)
    terms = _terms(verification_timeout=timedelta(hours=1), dispute_window=timedelta(hours=24))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")

    clock.advance(timedelta(hours=2))
    results = engine.tick()

    assert [r.deadline_kind for r in results] == ["verification"]
    assert store.replay(TRADE_ID).status is TradeStatus.DISPUTED


def test_tick_arbitration_timeout_refunds(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    terms = _terms(
        verification_policy=PolicyRef("always.fail", "1.0.0"),
        arbitration_timeout=timedelta(hours=1),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")

    clock.advance(timedelta(hours=2))
    results = engine.tick()

    assert [r.deadline_kind for r in results] == ["arbitration"]
    assert store.replay(TRADE_ID).status is TradeStatus.REFUNDED
    assert ledger.balance("escrow", "USD") == usd(0)


def test_tick_settlement_timeout_releases(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    terms = _terms(settlement_timeout=timedelta(hours=1))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.attach_evidence(
        trade_id=TRADE_ID, actor=BUYER,
        data=b'{"failures": 0, "total": 12}', kind="test_report", command_id="c4",
    )
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c5")

    clock.advance(timedelta(hours=2))
    results = engine.tick()

    assert [r.deadline_kind for r in results] == ["settlement"]
    assert store.replay(TRADE_ID).status is TradeStatus.SETTLED
    assert ledger.balance("escrow", "USD") == usd(0)


def test_tick_is_idempotent(tmp_path: Path) -> None:
    engine, store, _, _, _, clock, _ = make_engine(tmp_path)
    terms = _terms(delivery_deadline=NOW + timedelta(hours=1))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")

    clock.advance(timedelta(hours=2))
    first = engine.tick()
    second = engine.tick()

    assert len(first) == 1
    assert second == []  # the trade is terminal; the deadline cannot fire again


def test_tick_scans_multiple_trades(tmp_path: Path) -> None:
    engine, store, _, _, _, clock, _ = make_engine(tmp_path)
    terms = _terms(delivery_deadline=NOW + timedelta(hours=1))
    for trade_id in ("trd_a", "trd_b"):
        engine.propose(
            trade_id=trade_id, buyer=BUYER, seller=SELLER, terms=terms,
            command_id=f"{trade_id}:p",
        )
        engine.fund(trade_id=trade_id, actor=BUYER, command_id=f"{trade_id}:f")

    clock.advance(timedelta(hours=2))
    results = engine.tick()

    assert {r.trade_id for r in results} == {"trd_a", "trd_b"}
    assert store.replay("trd_a").status is TradeStatus.CANCELLED
    assert store.replay("trd_b").status is TradeStatus.CANCELLED


# --- T-ORDER -------------------------------------------------------------


def test_infrastructure_error_appends_nothing(tmp_path: Path) -> None:
    engine, store, _, _, registry, *_ = make_engine(tmp_path)
    registry.register("crash", "1.0.0", lambda: _CrashingPredicate())
    terms = _terms(verification_policy=PolicyRef("crash", "1.0.0"))

    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")

    with pytest.raises(PredicateInfrastructureError):
        engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")

    assert len(store.load_events(TRADE_ID)) == 3  # no verification event was appended
    assert store.replay(TRADE_ID).status is TradeStatus.DELIVERED


def test_ledger_before_append_retry_is_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")

    original = store.append_event
    calls = {"n": 0}

    def flaky(draft, idempotency_key, expected_version=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated append failure")
        return original(draft, idempotency_key, expected_version)

    monkeypatch.setattr(store, "append_event", flaky)
    with pytest.raises(RuntimeError):
        engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="fund")
    monkeypatch.undo()

    assert len(ledger.entries(TRADE_ID)) == 1  # reserve committed, event not

    view = engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="fund")  # retry
    assert view.status is TradeStatus.ESCROWED
    assert len(ledger.entries(TRADE_ID)) == 1  # idempotent hit, no new txn


def test_split_arbitration_append_atomicity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(
        verification_policy=PolicyRef("always.fail", "1.0.0"),
        arbitration_policy=PolicyRef("fixed.split", "1.0.0"),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")

    def boom(draft, idempotency_key, expected_version=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(store, "append_event", boom)
    with pytest.raises(RuntimeError):
        engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="arb")
    monkeypatch.undo()

    assert len(ledger.entries(TRADE_ID)) == 3  # reserve + release + refund

    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="arb")  # retry
    assert view.status is TradeStatus.SETTLED
    assert view.outcome == "split"
    assert len(ledger.entries(TRADE_ID)) == 3  # both steps idempotently hit


# --- T-REPAIR ------------------------------------------------------------


def test_repair_rebuilds_the_ledger_from_events(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    terms = _terms(
        verification_policy=PolicyRef("always.fail", "1.0.0"),
        arbitration_policy=PolicyRef("fixed.split", "1.0.0"),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")
    engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c5")

    fresh = MockLedger(clock=clock)
    repair_ledger_from_events(store.load_events(TRADE_ID), fresh)

    assert fresh.entries(TRADE_ID) == ledger.entries(TRADE_ID)


# --- additional branches -------------------------------------------------


def test_verify_requires_a_delivery(tmp_path: Path) -> None:
    engine, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    with pytest.raises(EngineInvariantError, match="no delivery"):
        engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c3")


def test_arbitrate_requires_a_dispute(tmp_path: Path) -> None:
    engine, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    with pytest.raises(EngineInvariantError, match="no dispute"):
        engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c4")


def test_manual_dispute_then_arbitrate(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(arbitration_policy=PolicyRef("fixed.refund", "1.0.0"))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.dispute(
        trade_id=TRADE_ID, actor=BUYER, reason_code="not_as_specified", claim="x",
        command_id="c4",
    )
    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c5")
    assert view.status is TradeStatus.REFUNDED
    assert ledger.balance("escrow", "USD") == usd(0)
    assert store.replay(TRADE_ID).status is TradeStatus.REFUNDED


def test_arbitrate_release(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(
        verification_policy=PolicyRef("always.fail", "1.0.0"),
        arbitration_policy=PolicyRef("fixed.release", "1.0.0"),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")
    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c5")
    assert view.status is TradeStatus.SETTLED
    assert view.released_minor == 12000
    assert view.refunded_minor == 0
    assert ledger.balance("escrow", "USD") == usd(0)


def test_arbitrate_with_an_explicit_decision(tmp_path: Path) -> None:
    engine, store, ledger, *_ = make_engine(tmp_path)
    terms = _terms(verification_policy=PolicyRef("always.fail", "1.0.0"))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="c3")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="c4")

    decision = ArbitrationDecision(ArbitrationAction.REFUND, None, "manual refund", {})
    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="c5", decision=decision)

    assert view.status is TradeStatus.REFUNDED
    assert view.outcome == "refund"
    assert view.refunded_minor == 12000
    assert ledger.balance("escrow", "USD") == usd(0)


def test_tick_with_no_due_deadline_is_a_noop(tmp_path: Path) -> None:
    engine, store, *_ = make_engine(tmp_path)
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c1")
    assert engine.tick() == []  # PROPOSED has no deadline to fire
    assert store.replay(TRADE_ID).status is TradeStatus.PROPOSED


def test_tick_is_quiet_before_any_deadline(tmp_path: Path) -> None:
    engine, store, *_ = make_engine(tmp_path)

    def propose(tid: str, **overrides) -> None:
        engine.propose(
            trade_id=tid, buyer=BUYER, seller=SELLER, terms=_terms(**overrides),
            command_id=f"{tid}:p",
        )

    # ESCROWED with a delivery deadline still in the future.
    propose("trd_escrow", delivery_deadline=NOW + timedelta(hours=24))
    engine.fund(trade_id="trd_escrow", actor=BUYER, command_id="trd_escrow:f")
    # DELIVERED, verification timeout not reached.
    propose("trd_delivered")
    engine.fund(trade_id="trd_delivered", actor=BUYER, command_id="trd_delivered:f")
    engine.deliver(
        trade_id="trd_delivered", actor=SELLER, delivery=make_delivery(),
        command_id="trd_delivered:d",
    )
    # VERIFIED, settlement timeout not reached.
    propose("trd_verified")
    engine.fund(trade_id="trd_verified", actor=BUYER, command_id="trd_verified:f")
    engine.deliver(
        trade_id="trd_verified", actor=SELLER, delivery=make_delivery(),
        command_id="trd_verified:d",
    )
    engine.attach_evidence(
        trade_id="trd_verified", actor=BUYER, data=b'{"failures":0,"total":1}',
        kind="test_report", command_id="trd_verified:e",
    )
    engine.verify(trade_id="trd_verified", actor=BUYER, command_id="trd_verified:v")
    # DISPUTED, arbitration timeout not reached.
    propose("trd_disputed", verification_policy=PolicyRef("always.fail", "1.0.0"))
    engine.fund(trade_id="trd_disputed", actor=BUYER, command_id="trd_disputed:f")
    engine.deliver(
        trade_id="trd_disputed", actor=SELLER, delivery=make_delivery(),
        command_id="trd_disputed:d",
    )
    engine.verify(trade_id="trd_disputed", actor=BUYER, command_id="trd_disputed:v")

    assert engine.tick() == []  # nothing is due yet


def test_repair_covers_settlement_and_cancellation(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    # a settled trade: reserve + release
    engine.propose(trade_id="trd_s", buyer=BUYER, seller=SELLER, terms=_terms(), command_id="s:p")
    engine.fund(trade_id="trd_s", actor=BUYER, command_id="s:f")
    engine.deliver(trade_id="trd_s", actor=SELLER, delivery=make_delivery(), command_id="s:d")
    engine.attach_evidence(
        trade_id="trd_s", actor=BUYER, data=b'{"failures":0,"total":1}', kind="test_report",
        command_id="s:e"
    )
    engine.verify(trade_id="trd_s", actor=BUYER, command_id="s:v")
    engine.settle(trade_id="trd_s", actor=BUYER, command_id="s:set")
    # a cancelled trade: reserve + refund
    engine.propose(trade_id="trd_c", buyer=BUYER, seller=SELLER, terms=_terms(), command_id="c:p")
    engine.fund(trade_id="trd_c", actor=BUYER, command_id="c:f")
    engine.cancel(trade_id="trd_c", actor=BUYER, reason="no delivery", command_id="c:cx")

    fresh = MockLedger(clock=clock)
    events = store.load_events("trd_s") + store.load_events("trd_c")
    repair_ledger_from_events(events, fresh)

    assert fresh.entries("trd_s") == ledger.entries("trd_s")
    assert fresh.entries("trd_c") == ledger.entries("trd_c")


def test_repair_covers_refund_and_release_arbitration(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    # refund arbitration: reserve + refund (released == 0)
    engine.propose(
        trade_id="trd_r", buyer=BUYER, seller=SELLER,
        terms=_terms(
            verification_policy=PolicyRef("always.fail", "1.0.0"),
            arbitration_policy=PolicyRef("fixed.refund", "1.0.0"),
        ),
        command_id="r:p",
    )
    engine.fund(trade_id="trd_r", actor=BUYER, command_id="r:f")
    engine.deliver(trade_id="trd_r", actor=SELLER, delivery=make_delivery(), command_id="r:d")
    engine.verify(trade_id="trd_r", actor=BUYER, command_id="r:v")
    engine.arbitrate(trade_id="trd_r", actor=ARBITER, command_id="r:a")
    # release arbitration: reserve + release (refunded == 0)
    engine.propose(
        trade_id="trd_l", buyer=BUYER, seller=SELLER,
        terms=_terms(
            verification_policy=PolicyRef("always.fail", "1.0.0"),
            arbitration_policy=PolicyRef("fixed.release", "1.0.0"),
        ),
        command_id="l:p",
    )
    engine.fund(trade_id="trd_l", actor=BUYER, command_id="l:f")
    engine.deliver(trade_id="trd_l", actor=SELLER, delivery=make_delivery(), command_id="l:d")
    engine.verify(trade_id="trd_l", actor=BUYER, command_id="l:v")
    engine.arbitrate(trade_id="trd_l", actor=ARBITER, command_id="l:a")

    fresh = MockLedger(clock=clock)
    events = store.load_events("trd_r") + store.load_events("trd_l")
    repair_ledger_from_events(events, fresh)

    assert fresh.entries("trd_r") == ledger.entries("trd_r")
    assert fresh.entries("trd_l") == ledger.entries("trd_l")


def test_repair_skips_a_zero_refund_cancellation(tmp_path: Path) -> None:
    engine, store, ledger, _, _, clock, _ = make_engine(tmp_path)
    engine.propose(trade_id="trd_p", buyer=BUYER, seller=SELLER, terms=_terms(), command_id="p:p")
    engine.cancel(trade_id="trd_p", actor=BUYER, reason="never funded", command_id="p:c")

    fresh = MockLedger(clock=clock)
    repair_ledger_from_events(store.load_events("trd_p"), fresh)

    assert fresh.entries("trd_p") == []
    assert ledger.entries("trd_p") == []
