"""Pluggable verification predicates and dispute arbiters."""

from __future__ import annotations

from agent_deal.policies.builtin import (
    AlwaysFailPredicate,
    AlwaysPassPredicate,
    FixedArbiter,
    ManifestHashPredicate,
    ManualArbiter,
    PytestPredicate,
    TestReportPredicate,
)
from agent_deal.policies.protocol import (
    Arbiter,
    ArbitrationDecision,
    VerificationPredicate,
    VerificationResult,
    validate_arbitration_decision,
    validate_verification_result,
)
from agent_deal.policies.registry import PolicyRegistry, validate_policy_ref

__all__ = [
    "AlwaysFailPredicate",
    "AlwaysPassPredicate",
    "ArbitrationDecision",
    "Arbiter",
    "FixedArbiter",
    "ManifestHashPredicate",
    "ManualArbiter",
    "PolicyRegistry",
    "PytestPredicate",
    "TestReportPredicate",
    "VerificationPredicate",
    "VerificationResult",
    "validate_arbitration_decision",
    "validate_policy_ref",
    "validate_verification_result",
]
