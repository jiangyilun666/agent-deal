"""Built-in predicates and arbiters (no code execution, no network)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from agent_deal.errors import EvidenceStoreError, ManualArbiterPendingError, PolicyContractError
from agent_deal.evidence.models import Evidence
from agent_deal.evidence.store import EvidenceStore
from agent_deal.models.enums import ArbitrationAction
from agent_deal.models.state import Delivery, Dispute, TradeView
from agent_deal.policies.protocol import (
    ArbitrationDecision,
    VerificationResult,
    validate_arbitration_decision,
)

__all__ = [
    "AlwaysFailPredicate",
    "AlwaysPassPredicate",
    "FixedArbiter",
    "ManifestHashPredicate",
    "ManualArbiter",
    "PytestPredicate",
    "TestReportPredicate",
]


class AlwaysPassPredicate:
    """Passes everything; for wiring tests and the demo."""

    name = "always.pass"
    version = "1.0.0"

    def verify(
        self,
        trade: TradeView,
        delivery: Delivery,
        evidence: Sequence[Evidence],
    ) -> VerificationResult:
        return VerificationResult(passed=True, reason="", evidence_refs=(), metadata={})


class AlwaysFailPredicate:
    """Fails everything; for wiring tests and the demo."""

    name = "always.fail"
    version = "1.0.0"

    def verify(
        self,
        trade: TradeView,
        delivery: Delivery,
        evidence: Sequence[Evidence],
    ) -> VerificationResult:
        return VerificationResult(passed=False, reason="always_fail", evidence_refs=(), metadata={})


class TestReportPredicate:
    """Judge a delivery from a ``test_report`` evidence JSON.

    Reads the blob ``{"failures": N, "total": M}`` and passes when
    ``failures <= required_failures_max``.  It only reads JSON -- it never
    executes the delivered code.
    """

    name = "tests.report"
    version = "1.0.0"
    __test__ = False  # pytest must not collect this class as a test

    def __init__(self, evidence_store: EvidenceStore, required_failures_max: int = 0) -> None:
        if isinstance(required_failures_max, bool) or not isinstance(required_failures_max, int):
            raise TypeError("required_failures_max must be int")
        if required_failures_max < 0:
            raise ValueError("required_failures_max must be non-negative")
        self._evidence_store = evidence_store
        self._required_failures_max = required_failures_max

    def verify(
        self,
        trade: TradeView,
        delivery: Delivery,
        evidence: Sequence[Evidence],
    ) -> VerificationResult:
        reports = [item for item in evidence if item.kind == "test_report"]
        if not reports:
            raise PolicyContractError("no test_report evidence was provided")
        report = reports[0]

        try:
            raw = self._evidence_store.get(report)
        except EvidenceStoreError as exc:
            raise PolicyContractError(f"test_report evidence cannot be read: {exc}") from exc
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            raise PolicyContractError(f"test_report evidence is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise PolicyContractError("test_report evidence must be a JSON object")
        if "failures" not in data or "total" not in data:
            raise PolicyContractError("test_report must carry 'failures' and 'total'")

        failures = data["failures"]
        total = data["total"]
        if isinstance(failures, bool) or not isinstance(failures, int) or failures < 0:
            raise PolicyContractError("test_report 'failures' must be a non-negative int")
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise PolicyContractError("test_report 'total' must be a non-negative int")

        passed = failures <= self._required_failures_max
        return VerificationResult(
            passed=passed,
            reason="" if passed else "tests_failed",
            evidence_refs=(report.sha256_hex,),
            metadata={"failures": failures, "total": total},
        )


class ManifestHashPredicate:
    """Pass when the ``manifest`` evidence digest equals the terms' ``artifact_hash``."""

    name = "manifest.hash"
    version = "1.0.0"

    def __init__(self, evidence_store: EvidenceStore) -> None:
        self._evidence_store = evidence_store

    def verify(
        self,
        trade: TradeView,
        delivery: Delivery,
        evidence: Sequence[Evidence],
    ) -> VerificationResult:
        if trade.terms.artifact_hash is None:
            raise PolicyContractError("terms do not declare an artifact_hash")
        manifests = [item for item in evidence if item.kind == "manifest"]
        if not manifests:
            raise PolicyContractError("no manifest evidence was provided")
        manifest = manifests[0]

        if manifest.sha256_hex != trade.terms.artifact_hash:
            return VerificationResult(
                passed=False,
                reason="manifest_mismatch",
                evidence_refs=(manifest.sha256_hex,),
                metadata={
                    "expected": trade.terms.artifact_hash,
                    "actual": manifest.sha256_hex,
                },
            )
        return VerificationResult(
            passed=True, reason="", evidence_refs=(manifest.sha256_hex,), metadata={}
        )


class FixedArbiter:
    """Always returns the same (validated) decision."""

    def __init__(self, action: ArbitrationAction, seller_bps: int | None = None) -> None:
        decision = ArbitrationDecision(
            action=action,
            seller_bps=seller_bps,
            reason=f"fixed:{action.value}",
            metadata={},
        )
        validate_arbitration_decision(decision)
        self._decision = decision

    def resolve(
        self,
        trade: TradeView,
        dispute: Dispute,
        evidence: Sequence[Evidence],
    ) -> ArbitrationDecision:
        return self._decision


class ManualArbiter:
    """A human-in-the-loop arbiter: decisions are queued, then consumed FIFO.

    ``resolve`` raises :class:`ManualArbiterPendingError` when the queue is
    empty, so the caller (P5) cannot mistake "no decision yet" for a decision.
    """

    def __init__(self) -> None:
        self._pending: list[ArbitrationDecision] = []

    def submit_decision(self, decision: ArbitrationDecision) -> None:
        validate_arbitration_decision(decision)
        self._pending.append(decision)

    def resolve(
        self,
        trade: TradeView,
        dispute: Dispute,
        evidence: Sequence[Evidence],
    ) -> ArbitrationDecision:
        if not self._pending:
            raise ManualArbiterPendingError("no decision has been submitted")
        return self._pending.pop(0)


class PytestPredicate:
    """Placeholder only.  Executing the delivered code is arbitrary code execution.

    This is deliberately **not** implemented in P4: it needs an explicit
    sandboxing policy (container, no network, timeout, memory cap) before it can
    be registered safely.  Constructing it raises ``NotImplementedError`` so it
    can never be wired up by accident.
    """

    name = "pytest.runner"
    version = "0.0.0"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            "PytestPredicate executes the delivered code and is out of scope for P4"
        )
