"""Lightweight BFT confirmation: 2/3 multisig over critical transactions.

Gossip is enough for a delivery, but a ``Fund`` or an ``Arbitrate`` must not be
final because one node said so.  V7 adds a two-phase flow:

1. the proposer broadcasts a :class:`TransactionProposal`;
2. every validator re-checks the business logic (state-machine legality plus
   balance) and returns a :class:`VoteSignature` over the proposal digest;
3. once ``votes * 3 >= validators * 2`` the proposer aggregates them into a
   :class:`BFTConfirmation`.  **Only then** may the transaction enter the DAG.

This is not Byzantine-fault-tolerant against a *colluding* majority of
``n/3 + 1`` nodes -- no BFT protocol is -- but it removes the single signer: a
lonely malicious node cannot finalize a fund.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from agent_deal.canonical import canonical_json
from agent_deal.hashing import sha256_hex
from agent_deal.models.did import DID, DIDError

__all__ = [
    "BFTConfirmation",
    "BFTGate",
    "ConsensusEngine",
    "ConsensusError",
    "CRITICAL_EVENT_TYPES",
    "TransactionProposal",
    "VoteSignature",
    "is_critical",
]

#: Event types that move money and therefore need a 2/3 confirmation.
CRITICAL_EVENT_TYPES = frozenset(
    {"EscrowFunded", "ArbitrationDecided", "SettlementReleased", "TradeCancelled"}
)

QUORUM_NUMERATOR = 2
QUORUM_DENOMINATOR = 3


class ConsensusError(Exception):
    """A proposal is invalid or has not reached the 2/3 quorum."""


def is_critical(event_type: str) -> bool:
    return event_type in CRITICAL_EVENT_TYPES


def _proposal_digest(
    proposal_id: str, kind: str, trade_id: str, payload: dict, proposer: str
) -> str:
    return sha256_hex(
        canonical_json(
            {
                "proposal_id": proposal_id,
                "kind": kind,
                "trade_id": trade_id,
                "payload": payload,
                "proposer": proposer,
            }
        )
    )


def _vote_payload(digest: str) -> bytes:
    return canonical_json({"proposal_digest": digest})


@dataclass(frozen=True, slots=True)
class TransactionProposal:
    proposal_id: str
    kind: str
    trade_id: str
    payload: dict
    proposer: str

    def __post_init__(self) -> None:
        if not self.proposal_id:
            raise ValueError("proposal_id must not be empty")
        if not self.trade_id:
            raise ValueError("trade_id must not be empty")
        if not isinstance(self.payload, dict):
            raise TypeError("payload must be a dict")

    @property
    def digest(self) -> str:
        return _proposal_digest(
            self.proposal_id, self.kind, self.trade_id, self.payload, self.proposer
        )

    def to_dict(self) -> dict:
        return {
            "proposal_id": self.proposal_id,
            "kind": self.kind,
            "trade_id": self.trade_id,
            "payload": self.payload,
            "proposer": self.proposer,
        }

    @classmethod
    def from_dict(cls, data: dict) -> TransactionProposal:
        return cls(
            proposal_id=str(data["proposal_id"]),
            kind=str(data["kind"]),
            trade_id=str(data["trade_id"]),
            payload=dict(data["payload"]),
            proposer=str(data["proposer"]),
        )


@dataclass(frozen=True, slots=True)
class VoteSignature:
    voter: str
    proposal_digest: str
    signature: bytes

    def verifies(self) -> bool:
        try:
            did = DID.parse(self.voter)
        except DIDError:
            return False
        return did.is_key() and did.verify(_vote_payload(self.proposal_digest), self.signature)

    def to_dict(self) -> dict:
        import base64

        return {
            "voter": self.voter,
            "proposal_digest": self.proposal_digest,
            "signature": base64.b64encode(self.signature).decode("ascii"),
        }

    @classmethod
    def from_dict(cls, data: dict) -> VoteSignature:
        import base64

        return cls(
            voter=str(data["voter"]),
            proposal_digest=str(data["proposal_digest"]),
            signature=base64.b64decode(data["signature"]),
        )


@dataclass(frozen=True, slots=True)
class BFTConfirmation:
    proposal: TransactionProposal
    votes: tuple[VoteSignature, ...]

    def verify(self, validator_count: int) -> None:
        """Raise unless every vote is valid and the quorum is met."""
        if validator_count < 1:
            raise ConsensusError("validator_count must be positive")
        seen: set[str] = set()
        for vote in self.votes:
            if vote.proposal_digest != self.proposal.digest:
                raise ConsensusError("vote is for a different proposal digest")
            if vote.voter in seen:
                raise ConsensusError(f"duplicate vote from {vote.voter}")
            if not vote.verifies():
                raise ConsensusError(f"invalid vote signature from {vote.voter}")
            seen.add(vote.voter)
        if len(seen) * QUORUM_DENOMINATOR < validator_count * QUORUM_NUMERATOR:
            raise ConsensusError(
                f"quorum not reached: {len(seen)}/{validator_count} votes"
            )

    def to_dict(self) -> dict:
        return {
            "proposal": self.proposal.to_dict(),
            "votes": [vote.to_dict() for vote in self.votes],
        }

    @classmethod
    def from_dict(cls, data: dict) -> BFTConfirmation:
        return cls(
            proposal=TransactionProposal.from_dict(data["proposal"]),
            votes=tuple(VoteSignature.from_dict(item) for item in data["votes"]),
        )


class ConsensusEngine:
    """The proposer/validator side of a multisig round."""

    def __init__(
        self,
        identity,
        *,
        validator_count: int,
        validate: Callable[[TransactionProposal], bool],
    ) -> None:
        if validator_count < 1:
            raise ValueError("validator_count must be positive")
        self._identity = identity
        self._validator_count = validator_count
        self._validate = validate
        self._counter = 0

    def propose(self, *, kind: str, trade_id: str, payload: dict) -> TransactionProposal:
        self._counter += 1
        return TransactionProposal(
            proposal_id=f"{self._identity.node_id}:p{self._counter}",
            kind=kind,
            trade_id=trade_id,
            payload=payload,
            proposer=self._identity.node_id,
        )

    def vote(self, proposal: TransactionProposal, *, voter_identity=None) -> VoteSignature:
        """Validate the business logic and sign a vote."""
        voter = voter_identity or self._identity
        if not self._validate(proposal):
            raise ConsensusError("business validation failed")
        digest = proposal.digest
        return VoteSignature(
            voter=voter.node_id,
            proposal_digest=digest,
            signature=voter.sign(_vote_payload(digest)),
        )

    def aggregate(
        self, proposal: TransactionProposal, votes: Iterable[VoteSignature]
    ) -> BFTConfirmation:
        confirmation = BFTConfirmation(proposal=proposal, votes=tuple(votes))
        confirmation.verify(self._validator_count)
        return confirmation

    def verify(self, confirmation: BFTConfirmation) -> None:
        confirmation.verify(self._validator_count)


class BFTGate:
    """Only lets a *confirmed* critical event into the DAG."""

    def __init__(self, dag, engine: ConsensusEngine) -> None:
        self._dag = dag
        self._engine = engine

    def add(self, node, confirmation: BFTConfirmation | None = None) -> None:
        if is_critical(node.event.event_type):
            if confirmation is None:
                raise ConsensusError(
                    f"{node.event.event_type} requires a 2/3 BFT confirmation"
                )
            self._engine.verify(confirmation)
            if confirmation.proposal.trade_id != node.event.trade_id:
                raise ConsensusError("confirmation is for a different trade")
        self._dag.add(node)
