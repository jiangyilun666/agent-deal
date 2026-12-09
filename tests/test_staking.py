"""T-ECON: staking bonds and reputation."""

from __future__ import annotations

import pytest

from agent_deal import AgentDealError, ArbitrationAction, PolicyRef
from agent_deal.economics import (
    InsufficientStake,
    ReputationLedger,
    StakeError,
    StakingLedger,
    StakingService,
)
from agent_deal.policies.protocol import ArbitrationDecision
from tests.factories import ARBITER, BUYER, SELLER, TRADE_ID, make_terms
from tests.test_engine import make_delivery, make_engine

_TERMS = make_terms(
    required_evidence_kinds=(),
    verification_policy=PolicyRef("always.pass", "1.0.0"),
    arbitration_policy=PolicyRef("fixed.refund", "1.0.0"),
    stake_bps=1000,
)


def _service(tmp_path):
    engine, store, *_rest = make_engine(tmp_path)
    staking = StakingLedger()
    reputation = ReputationLedger()
    service = StakingService(engine, staking, reputation, stake_bps=1000)
    return engine, store, staking, reputation, service


def test_stake_is_ten_percent(tmp_path) -> None:
    _, _, _, _, service = _service(tmp_path)
    assert service.stake_for(12000) == 1200
    assert service.stake_for(999) == 99


def test_insufficient_stake_blocks_propose(tmp_path) -> None:
    engine, store, staking, _, service = _service(tmp_path)
    with pytest.raises(InsufficientStake) as caught:
        service.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p"
        )
    assert caught.value.required == 1200
    assert caught.value.available == 0
    assert store.list_trades() == []  # the trade was never created
    assert staking.locked(TRADE_ID) == 0


def test_funded_stake_is_locked_at_propose(tmp_path) -> None:
    _, _, staking, _, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 5000)
    service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p")
    assert staking.locked(TRADE_ID) == 1200
    assert staking.balance(str(SELLER.did)) == 3800


def test_arbitration_refund_slashes_the_stake(tmp_path) -> None:
    engine, store, staking, reputation, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 5000)
    service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="d")
    engine.dispute(
        trade_id=TRADE_ID, actor=BUYER, reason_code="x", claim="y", command_id="dsp"
    )
    view = service.arbitrate(
        trade_id=TRADE_ID,
        actor=ARBITER,
        command_id="a",
        decision=ArbitrationDecision(action=ArbitrationAction.REFUND, seller_bps=None,
            reason="test"),
    )
    assert view.status.value == "REFUNDED"
    assert staking.locked(TRADE_ID) == 0
    assert staking.balance(str(SELLER.did)) == 3800  # the bond was not returned
    assert reputation.score(str(SELLER.did)) == 950


def test_arbitration_release_returns_the_stake(tmp_path) -> None:
    engine, store, staking, reputation, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 5000)
    service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="d")
    engine.dispute(
        trade_id=TRADE_ID, actor=BUYER, reason_code="x", claim="y", command_id="dsp"
    )
    service.arbitrate(
        trade_id=TRADE_ID,
        actor=ARBITER,
        command_id="a",
        decision=ArbitrationDecision(action=ArbitrationAction.RELEASE, seller_bps=None,
            reason="test"),
    )
    assert staking.locked(TRADE_ID) == 0
    assert staking.balance(str(SELLER.did)) == 5000
    assert reputation.score(str(SELLER.did)) == 1010


def test_reputation_moves_per_outcome(tmp_path) -> None:
    _, _, _, reputation, _ = _service(tmp_path)
    seller = str(SELLER.did)
    assert reputation.score(seller) == 1000
    reputation.record(seller, -50)
    assert reputation.score(seller) == 950
    reputation.record(seller, 10)
    assert reputation.score(seller) == 960


def test_deposit_and_lock_validation(tmp_path) -> None:
    _, _, staking, _, _ = _service(tmp_path)
    with pytest.raises(StakeError):
        staking.deposit("did:key:x", 0)
    with pytest.raises(StakeError):
        staking.lock("trd", "did:key:x", 0)
    staking.deposit("did:key:x", 100)
    staking.lock("trd", "did:key:x", 100)
    with pytest.raises(StakeError):
        staking.lock("trd", "did:key:x", 1)
    with pytest.raises(StakeError):
        staking.settle("trd", to_seller=1, to_buyer=1)


def test_stake_bps_validation(tmp_path) -> None:
    engine, *_ = make_engine(tmp_path)
    with pytest.raises(ValueError):
        StakingService(engine, StakingLedger(), ReputationLedger(), stake_bps=20000)


def test_arbitration_split_divides_the_stake(tmp_path) -> None:
    engine, store, staking, reputation, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 5000)
    service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="d")
    engine.dispute(trade_id=TRADE_ID, actor=BUYER, reason_code="x", claim="y",
                   command_id="dsp")
    view = service.arbitrate(
        trade_id=TRADE_ID, actor=ARBITER, command_id="a",
        decision=ArbitrationDecision(action=ArbitrationAction.SPLIT, seller_bps=4000,
                                     reason="test"),
    )
    assert view.status.value == "SETTLED"
    assert staking.locked(TRADE_ID) == 0
    # 4800 of 12000 released to the seller -> 40% of the 1200 bond back to the seller.
    assert staking.balance(str(SELLER.did)) == 3800 + 480
    assert reputation.score(str(SELLER.did)) == 980


def test_cancel_returns_the_stake(tmp_path) -> None:
    engine, store, staking, _, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 5000)
    service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
    view = engine.cancel(trade_id=TRADE_ID, actor=BUYER, reason="stop", command_id="c")
    service.settle_cancelled(view)
    assert staking.locked(TRADE_ID) == 0
    assert staking.balance(str(SELLER.did)) == 5000


def test_failed_propose_unlocks_the_stake(tmp_path) -> None:
    _, _, staking, _, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 5000)
    service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p")
    with pytest.raises(AgentDealError):
        service.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS,
                        command_id="p2")
    # the second lock was rolled back; only the first stake remains locked
    assert staking.balance(str(SELLER.did)) == 3800
    assert staking.locked(TRADE_ID) == 1200


def test_low_reputation_demands_full_stake(tmp_path) -> None:
    _, _, staking, reputation, service = _service(tmp_path)
    seller = str(SELLER.did)
    reputation.record(seller, -1000)  # score 0 -> 100% bond
    staking.deposit(seller, 5000)  # not enough for 12000
    with pytest.raises(InsufficientStake) as caught:
        service.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER,
            terms=make_terms(required_evidence_kinds=()), command_id="p",
        )
    assert caught.value.required == 12000


def test_high_reputation_posts_less(tmp_path) -> None:
    _, _, staking, _, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 1000)
    service.propose(
        trade_id=TRADE_ID, buyer=BUYER, seller=SELLER,
        terms=make_terms(required_evidence_kinds=()), command_id="p",
    )
    assert staking.locked(TRADE_ID) == 240  # 2% for a trusted seller


def test_trade_terms_can_override_the_rate(tmp_path) -> None:
    _, _, staking, _, service = _service(tmp_path)
    staking.deposit(str(SELLER.did), 7000)
    service.propose(
        trade_id=TRADE_ID, buyer=BUYER, seller=SELLER,
        terms=make_terms(required_evidence_kinds=(), stake_bps=5000), command_id="p",
    )
    assert staking.locked(TRADE_ID) == 6000  # 50% override from the terms
