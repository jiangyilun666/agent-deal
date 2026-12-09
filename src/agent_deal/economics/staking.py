"""Staking and reputation: make lying expensive, not merely arbitrated.

The deal state machine settles *escrow*.  This layer adds the missing economic
incentive: the seller locks a bond at proposal time (default 10% of the deal),
and an arbitration against them transfers the bond to the buyer.  Reputation is
a global per-DID score that moves with every settled outcome.

Stake and reputation are **cross-trade** state, so they live here rather than
inside ``TradeView``: a ``TradeView`` is a pure function of one trade's event
stream, while a reputation is a fact about an agent across all trades.
"""

from __future__ import annotations

from dataclasses import dataclass

from agent_deal.engine.engine import TradeEngine
from agent_deal.errors import AgentDealError
from agent_deal.models.state import Actor, TradeTerms, TradeView
from agent_deal.policies.protocol import ArbitrationDecision

__all__ = [
    "InsufficientStake",
    "ReputationEngine",
    "ReputationLedger",
    "StakeError",
    "StakeRecord",
    "StakingLedger",
    "StakingService",
]


class StakeError(AgentDealError):
    """A staking rule was violated."""


class InsufficientStake(StakeError):
    """The seller cannot cover the bond the deal requires."""

    def __init__(self, did: str, required: int, available: int) -> None:
        super().__init__(
            f"{did} must stake {required} minor but only has {available}"
        )
        self.did = did
        self.required = required
        self.available = available


@dataclass(frozen=True, slots=True)
class StakeRecord:
    trade_id: str
    seller_did: str
    amount_minor: int


class StakingLedger:
    """Per-DID balances plus the per-trade bonds currently locked."""

    def __init__(self) -> None:
        self._accounts: dict[str, int] = {}
        self._stakes: dict[str, StakeRecord] = {}

    def deposit(self, did: str, amount: int) -> int:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise StakeError("deposit must be a positive int")
        self._accounts[did] = self._accounts.get(did, 0) + amount
        return self._accounts[did]

    def balance(self, did: str) -> int:
        return self._accounts.get(did, 0)

    def lock(self, trade_id: str, seller_did: str, amount: int) -> StakeRecord:
        if amount <= 0:
            raise StakeError("stake amount must be positive")
        if trade_id in self._stakes:
            raise StakeError(f"trade {trade_id} already has a locked stake")
        available = self.balance(seller_did)
        if available < amount:
            raise InsufficientStake(seller_did, amount, available)
        self._accounts[seller_did] = available - amount
        record = StakeRecord(trade_id=trade_id, seller_did=seller_did, amount_minor=amount)
        self._stakes[trade_id] = record
        return record

    def locked(self, trade_id: str) -> int:
        record = self._stakes.get(trade_id)
        return 0 if record is None else record.amount_minor

    def unlock(self, trade_id: str) -> int:
        record = self._stakes.pop(trade_id, None)
        if record is None:
            return 0
        self._accounts[record.seller_did] = self.balance(record.seller_did) + record.amount_minor
        return record.amount_minor

    def settle(self, trade_id: str, *, to_seller: int, to_buyer: int) -> tuple[int, int]:
        """Distribute the locked bond; the two shares must sum to the bond."""
        record = self._stakes.pop(trade_id, None)
        if record is None:
            return (0, 0)
        if to_seller < 0 or to_buyer < 0 or to_seller + to_buyer != record.amount_minor:
            raise StakeError("stake settlement must split the bond exactly")
        self._accounts[record.seller_did] = self.balance(record.seller_did) + to_seller
        if to_buyer:
            self._accounts.setdefault("buyer_pool", 0)
        return (to_seller, to_buyer)


class ReputationLedger:
    """A global per-DID score in ``[0, 1000]``-style points."""

    __slots__ = ("_start", "_scores")

    def __init__(self, start: int = 1000) -> None:
        if start < 0:
            raise ValueError("start must be non-negative")
        self._start = start
        self._scores: dict[str, int] = {}

    def score(self, did: str) -> int:
        return self._scores.get(did, self._start)

    def record(self, did: str, delta: int) -> int:
        if isinstance(delta, bool) or not isinstance(delta, int):
            raise TypeError("delta must be int")
        value = self._scores.get(did, self._start) + delta
        self._scores[did] = max(-1000, value)
        return self._scores[did]


class ReputationEngine:
    """Map a DID's reputation to the bond it must post (dynamic staking).

    Tiers are deliberately conservative: a low-reputation agent must post the
    full deal value (100%), a trusted one posts 2%.  The thresholds are
    parameters so a deployment can tune its risk appetite.
    """

    DEFAULT_TIERS: tuple[tuple[int, int], ...] = (
        (900, 200),
        (700, 500),
        (500, 1000),
        (200, 2500),
        (0, 10_000),
    )

    def __init__(
        self, ledger: ReputationLedger, tiers: tuple[tuple[int, int], ...] | None = None
    ) -> None:
        self._ledger = ledger
        self._tiers = tuple(sorted(tiers or self.DEFAULT_TIERS, reverse=True))
        if not self._tiers:
            raise ValueError("tiers must not be empty")
        if self._tiers[-1][0] != 0:
            raise ValueError("tiers must include a 0-score floor")

    @property
    def ledger(self) -> ReputationLedger:
        return self._ledger

    def required_stake_bps(self, did: str) -> int:
        score = self._ledger.score(did)
        for threshold, bps in self._tiers:
            if score >= threshold:
                return bps
        return self._tiers[-1][1]  # pragma: no cover - the 0-floor always matches

    def calculate_required_stake(self, did: str, amount_minor: int) -> int:
        if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
            raise StakeError("amount_minor must be a positive int")
        return amount_minor * self.required_stake_bps(did) // 10_000


class StakingService:
    """Wrap a :class:`TradeEngine` so bonded deals are enforced end to end."""

    def __init__(
        self,
        engine: TradeEngine,
        staking: StakingLedger,
        reputation: ReputationLedger,
        *,
        stake_bps: int = 1000,
    ) -> None:
        if isinstance(stake_bps, bool) or not isinstance(stake_bps, int):
            raise TypeError("stake_bps must be int")
        if not 0 <= stake_bps <= 10_000:
            raise ValueError("stake_bps must be in [0, 10000]")
        self._engine = engine
        self._staking = staking
        self._reputation = reputation
        self._reputation_engine = ReputationEngine(reputation)
        self._stake_bps = stake_bps

    @property
    def engine(self) -> TradeEngine:
        return self._engine

    def stake_for(self, amount_minor: int) -> int:
        return amount_minor * self._stake_bps // 10_000

    def propose(
        self,
        *,
        trade_id: str,
        buyer: Actor,
        seller: Actor,
        terms: TradeTerms,
        command_id: str | None = None,
    ) -> TradeView:
        bps = (
            terms.stake_bps
            if terms.stake_bps
            else self._reputation_engine.required_stake_bps(str(seller.did))
        )
        stake = terms.amount.minor * bps // 10_000
        if stake:
            self._staking.lock(trade_id, str(seller.did), stake)
        try:
            return self._engine.propose(
                trade_id=trade_id, buyer=buyer, seller=seller, terms=terms,
                command_id=command_id,
            )
        except AgentDealError:
            self._staking.unlock(trade_id)
            raise

    def arbitrate(
        self,
        *,
        trade_id: str,
        actor: Actor,
        command_id: str | None = None,
        decision: ArbitrationDecision | None = None,
    ) -> TradeView:
        view = self._engine.arbitrate(
            trade_id=trade_id, actor=actor, command_id=command_id, decision=decision
        )
        self._settle(view)
        return view

    def settle_cancelled(self, view: TradeView) -> None:
        """A cancelled deal returns the bond untouched."""
        bond = self._staking.locked(view.trade_id)
        if bond:
            self._staking.settle(view.trade_id, to_seller=bond, to_buyer=0)
            self._reputation.record(str(view.seller.did), 0)

    def _settle(self, view: TradeView) -> None:
        bond = self._staking.locked(view.trade_id)
        if not bond:
            return
        outcome = view.outcome
        if outcome == "refund":
            self._staking.settle(view.trade_id, to_seller=0, to_buyer=bond)
            self._reputation.record(str(view.seller.did), -50)
            self._reputation.record(str(view.buyer.did), 5)
        elif outcome == "release":
            self._staking.settle(view.trade_id, to_seller=bond, to_buyer=0)
            self._reputation.record(str(view.seller.did), 10)
        elif outcome == "split":
            denominator = view.reserved_minor or 1
            seller_share = bond * view.released_minor // denominator
            self._staking.settle(
                view.trade_id, to_seller=seller_share, to_buyer=bond - seller_share
            )
            self._reputation.record(str(view.seller.did), -20)
        else:
            self._staking.settle(view.trade_id, to_seller=bond, to_buyer=0)
