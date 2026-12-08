"""Policy contracts: the two protocols and their result/decision value objects."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from agent_deal.errors import EvidenceStoreError, PolicyContractError
from agent_deal.evidence.models import Evidence
from agent_deal.evidence.store import EvidenceStore
from agent_deal.models.enums import ArbitrationAction
from agent_deal.models.money import MAX_SELLER_BPS
from agent_deal.models.state import Delivery, Dispute, TradeView

__all__ = [
    "ArbitrationDecision",
    "Arbiter",
    "VerificationPredicate",
    "VerificationResult",
    "validate_arbitration_decision",
    "validate_verification_result",
]


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """The outcome of a verification predicate.

    Attributes:
        passed: whether the delivery satisfies the predicate.
        reason: human-readable explanation (empty string when ``passed``).
        evidence_refs: sha256 digests of the evidence the decision rests on;
            each must resolve in the :class:`EvidenceStore`.
        infrastructure_error: True when the predicate itself crashed or timed
            out, **not** when the delivery is bad.  The P5 engine must treat
            ``infrastructure_error=True`` as "refuse to append an event and
            surface the error", never as "advance to DISPUTED".
        metadata: free-form extras (e.g. failed test names).
    """

    passed: bool
    reason: str
    evidence_refs: tuple[str, ...]
    infrastructure_error: bool = False
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.passed, bool):
            raise TypeError("VerificationResult.passed must be bool")
        if not isinstance(self.reason, str):
            raise TypeError("VerificationResult.reason must be str")
        if not isinstance(self.evidence_refs, tuple):
            raise TypeError("VerificationResult.evidence_refs must be a tuple")
        for ref in self.evidence_refs:
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError("VerificationResult.evidence_refs entries must be non-empty")
        if not isinstance(self.infrastructure_error, bool):
            raise TypeError("VerificationResult.infrastructure_error must be bool")
        if not isinstance(self.metadata, dict):
            raise TypeError("VerificationResult.metadata must be dict")
        object.__setattr__(self, "metadata", dict(self.metadata))


@dataclass(frozen=True, slots=True)
class ArbitrationDecision:
    """An arbiter's call: release, refund, or split."""

    action: ArbitrationAction
    seller_bps: int | None
    reason: str
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.action, ArbitrationAction):
            raise TypeError("ArbitrationDecision.action must be ArbitrationAction")
        if self.seller_bps is not None and (
            isinstance(self.seller_bps, bool) or not isinstance(self.seller_bps, int)
        ):
            raise TypeError("ArbitrationDecision.seller_bps must be int or None")
        if not isinstance(self.reason, str):
            raise TypeError("ArbitrationDecision.reason must be str")
        if not isinstance(self.metadata, dict):
            raise TypeError("ArbitrationDecision.metadata must be dict")
        object.__setattr__(self, "metadata", dict(self.metadata))


@runtime_checkable
class VerificationPredicate(Protocol):
    """A pluggable rule that judges whether a delivery is acceptable."""

    def verify(
        self,
        trade: TradeView,
        delivery: Delivery,
        evidence: Sequence[Evidence],
    ) -> VerificationResult: ...


@runtime_checkable
class Arbiter(Protocol):
    """A pluggable rule that resolves a dispute into an arbitration decision."""

    def resolve(
        self,
        trade: TradeView,
        dispute: Dispute,
        evidence: Sequence[Evidence],
    ) -> ArbitrationDecision: ...


def validate_verification_result(
    result: VerificationResult, evidence_store: EvidenceStore
) -> None:
    """Raise :class:`PolicyContractError` if any referenced digest is missing.

    An empty ``evidence_refs`` passes (a predicate may pass with no evidence).
    """
    if not isinstance(result, VerificationResult):
        raise PolicyContractError(f"expected VerificationResult, got {type(result).__name__}")
    for ref in result.evidence_refs:
        try:
            evidence_store.verify_digest(ref)
        except EvidenceStoreError as exc:
            raise PolicyContractError(f"evidence ref {ref} does not resolve: {exc}") from exc


def validate_arbitration_decision(decision: ArbitrationDecision) -> None:
    """Raise :class:`PolicyContractError` if the decision is malformed."""
    if not isinstance(decision, ArbitrationDecision):
        raise PolicyContractError(f"expected ArbitrationDecision, got {type(decision).__name__}")
    if decision.action is ArbitrationAction.SPLIT:
        if decision.seller_bps is None:
            raise PolicyContractError("split decision must carry seller_bps")
        if not 0 <= decision.seller_bps <= MAX_SELLER_BPS:
            raise PolicyContractError(f"seller_bps {decision.seller_bps} is out of range")
    elif decision.seller_bps is not None:
        raise PolicyContractError(f"{decision.action.value} decision must not carry seller_bps")
