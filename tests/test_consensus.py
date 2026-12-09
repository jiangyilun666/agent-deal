"""T-CONSENSUS: 2/3 multisig over critical transactions."""

from __future__ import annotations

import pytest

from agent_deal.net import (
    BFTConfirmation,
    ConsensusEngine,
    ConsensusError,
    NodeIdentity,
    is_critical,
)


def _engine(identity, count: int = 3, valid: bool = True) -> ConsensusEngine:
    return ConsensusEngine(identity, validator_count=count, validate=lambda _p: valid)


def test_quorum_of_two_of_three() -> None:
    a, b, _c = (NodeIdentity.generate() for _ in range(3))
    engine = _engine(a, 3)
    proposal = engine.propose(kind="EscrowFunded", trade_id="trd_1", payload={"amount": 12000})
    votes = [engine.vote(proposal, voter_identity=a), engine.vote(proposal, voter_identity=b)]
    confirmation = engine.aggregate(proposal, votes)
    engine.verify(confirmation)
    assert len(confirmation.votes) == 2


def test_insufficient_votes_are_refused() -> None:
    a, _b, c = (NodeIdentity.generate() for _ in range(3))
    engine = _engine(a, 3)
    proposal = engine.propose(kind="EscrowFunded", trade_id="trd_1", payload={})
    with pytest.raises(ConsensusError):
        engine.aggregate(proposal, [engine.vote(proposal, voter_identity=c)])


def test_failed_business_validation_blocks_the_vote() -> None:
    a, _b, _c = (NodeIdentity.generate() for _ in range(3))
    engine = _engine(a, 3, valid=False)
    proposal = engine.propose(kind="EscrowFunded", trade_id="trd_1", payload={})
    with pytest.raises(ConsensusError):
        engine.vote(proposal)


def test_duplicate_votes_are_refused() -> None:
    a, b, _c = (NodeIdentity.generate() for _ in range(3))
    engine = _engine(a, 3)
    proposal = engine.propose(kind="EscrowFunded", trade_id="trd_1", payload={})
    vote = engine.vote(proposal, voter_identity=a)
    with pytest.raises(ConsensusError):
        engine.aggregate(proposal, [vote, vote])


def test_confirmation_round_trips() -> None:
    a, b, _c = (NodeIdentity.generate() for _ in range(3))
    engine = _engine(a, 3)
    proposal = engine.propose(kind="EscrowFunded", trade_id="trd_1", payload={})
    votes = [engine.vote(proposal, voter_identity=a), engine.vote(proposal, voter_identity=b)]
    confirmation = engine.aggregate(proposal, votes)
    restored = BFTConfirmation.from_dict(confirmation.to_dict())
    assert restored.proposal.digest == proposal.digest
    restored.verify(3)


def test_critical_event_types() -> None:
    assert is_critical("EscrowFunded")
    assert is_critical("ArbitrationDecided")
    assert not is_critical("DeliverySubmitted")
