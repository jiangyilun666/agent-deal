"""Built-in predicates and arbiters (no code execution, no network)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from agent_deal.canonical import canonical_json
from agent_deal.errors import EvidenceStoreError, ManualArbiterPendingError, PolicyContractError
from agent_deal.evidence.models import Evidence
from agent_deal.evidence.store import EvidenceStore
from agent_deal.models.did import DID, DIDError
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
    "SandboxAttestationPredicate",
    "ManifestBindingPredicate",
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


class SandboxAttestationPredicate:
    """Pass only on a **signed** sandbox attestation receipt.

    The ``test_report`` predicate trusts a JSON the seller wrote.  This one
    trusts a receipt an *independent* sandbox issuer signed:

        {"artifact_sha256": "<64 hex>", "issuer_did": "did:key:...",
         "tool": "agent-sandbox", "receipt": {...}, "issued_at": "...",
         "signature": "<128 hex>"}

    It checks the artifact digest against the delivery manifest, checks the
    issuer is on the allow-list, and verifies the Ed25519 signature over the
    canonical receipt.
    """

    name = "sandbox.attestation"
    version = "1.0.0"
    __test__ = False  # pytest must not collect this class as a test

    def __init__(
        self,
        evidence_store: EvidenceStore,
        *,
        allowed_issuers: Sequence[str],
        tool: str = "agent-sandbox",
    ) -> None:
        if not allowed_issuers:
            raise ValueError("allowed_issuers must not be empty")
        self._evidence_store = evidence_store
        self._allowed = frozenset(str(DID.parse(item)) for item in allowed_issuers)
        self._tool = tool

    def verify(
        self, trade: TradeView, delivery: Delivery, evidence: Sequence[Evidence]
    ) -> VerificationResult:
        blobs = [item for item in evidence if item.kind == "sandbox_attestation"]
        if not blobs:
            raise PolicyContractError("no sandbox_attestation evidence was provided")
        blob = blobs[0]
        try:
            raw = self._evidence_store.get(blob)
        except EvidenceStoreError as exc:
            raise PolicyContractError(f"attestation evidence cannot be read: {exc}") from exc
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            raise PolicyContractError(f"attestation is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise PolicyContractError("attestation must be a JSON object")

        for field in ("artifact_sha256", "issuer_did", "tool", "receipt", "signature"):
            if field not in data:
                raise PolicyContractError(f"attestation is missing {field!r}")
        if data["tool"] != self._tool:
            raise PolicyContractError(f"attestation tool must be {self._tool!r}")
        if data["artifact_sha256"] != delivery.manifest_sha256:
            return VerificationResult(
                passed=False, reason="artifact_digest_mismatch", evidence_refs=(blob.sha256_hex,)
            )

        issuer = data["issuer_did"]
        if not isinstance(issuer, str):
            raise PolicyContractError("attestation issuer_did must be a string")
        try:
            did = DID.parse(issuer)
        except DIDError as exc:
            raise PolicyContractError(f"attestation issuer is not a DID: {exc}") from exc
        if str(did) not in self._allowed:
            return VerificationResult(
                passed=False, reason="issuer_not_allowed", evidence_refs=(blob.sha256_hex,)
            )

        signature_hex = data["signature"]
        try:
            signature = bytes.fromhex(str(signature_hex))
        except ValueError as exc:
            raise PolicyContractError("attestation signature is not hex") from exc
        payload = canonical_json({k: v for k, v in data.items() if k != "signature"})
        if not did.verify(payload, signature):
            return VerificationResult(
                passed=False, reason="bad_attestation_signature", evidence_refs=(blob.sha256_hex,)
            )

        receipt = data["receipt"]
        if not isinstance(receipt, dict):
            raise PolicyContractError("attestation receipt must be a JSON object")
        success = receipt.get("success")
        if success is None:
            # agent-sandbox's rich receipt carries ``checks_passed`` + ``verdict``
            # rather than a top-level ``success``; both shapes are signed by the
            # same issuer, so accept either only when it says "allow".
            success = receipt.get("checks_passed") is True and receipt.get("verdict") == "allow"
        if success is not True:
            return VerificationResult(
                passed=False,
                reason="attestation_denied",
                evidence_refs=(blob.sha256_hex,),
                metadata={"issuer": str(did), "verdict": receipt.get("verdict")},
            )

        return VerificationResult(
            passed=True,
            reason="",
            evidence_refs=(blob.sha256_hex,),
            metadata={"issuer": str(did)},
        )


class ManifestBindingPredicate:
    """Bind every delivered artifact to the manifest digest (anti-swap).

    A delivery can carry several artifacts; a receipt from a sandbox may only
    vouch for one of them.  This predicate rejects the delivery unless *every*
    artifact's sha256 is listed in the receipt's ``artifacts`` map and the
    receipt's own ``manifest_sha256`` equals the delivery manifest -- so a
    seller cannot swap a good artifact in for a bad one after the receipt was
    signed.
    """

    name = "manifest.binding"
    version = "1.0.0"
    __test__ = False  # pytest must not collect this class as a test

    def __init__(self, evidence_store: EvidenceStore) -> None:
        self._evidence_store = evidence_store

    def verify(
        self, trade: TradeView, delivery: Delivery, evidence: Sequence[Evidence]
    ) -> VerificationResult:
        blobs = [item for item in evidence if item.kind == "sandbox_attestation"]
        if not blobs:
            raise PolicyContractError("no sandbox_attestation evidence was provided")
        blob = blobs[0]
        try:
            raw = self._evidence_store.get(blob)
        except EvidenceStoreError as exc:
            raise PolicyContractError(f"attestation evidence cannot be read: {exc}") from exc
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            raise PolicyContractError(f"attestation is not valid JSON: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("receipt"), dict):
            raise PolicyContractError("attestation must carry a receipt object")
        receipt = data["receipt"]
        bound = receipt.get("artifacts")
        if not isinstance(bound, dict):
            raise PolicyContractError("receipt.artifacts must be a path -> sha256 map")
        if data.get("artifact_sha256") != delivery.manifest_sha256:
            return VerificationResult(
                passed=False, reason="manifest_digest_mismatch", evidence_refs=(blob.sha256_hex,)
            )
        for artifact in delivery.artifacts:
            if bound.get(artifact.path) != artifact.sha256:
                return VerificationResult(
                    passed=False, reason="artifact_not_bound", evidence_refs=(blob.sha256_hex,)
                )
        return VerificationResult(
            passed=True, reason="", evidence_refs=(blob.sha256_hex,),
            metadata={"bound": len(delivery.artifacts)},
        )
