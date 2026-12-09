"""T-POL: policy registry, contracts, and the built-in predicates / arbiters."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from agent_deal import (
    AlwaysFailPredicate,
    AlwaysPassPredicate,
    Arbiter,
    ArbitrationAction,
    ArbitrationDecision,
    ArtifactRef,
    Delivery,
    Dispute,
    Evidence,
    EvidenceStore,
    FixedArbiter,
    ManifestHashPredicate,
    ManualArbiter,
    ManualArbiterPendingError,
    PolicyAlreadyRegisteredError,
    PolicyContractError,
    PolicyRef,
    PolicyRegistry,
    PolicyVersionMismatchError,
    TestReportPredicate,
    TradeStatus,
    TradeView,
    UnknownPolicyError,
    VerificationPredicate,
    VerificationResult,
    validate_arbitration_decision,
    validate_policy_ref,
    validate_verification_result,
)
from tests.factories import BUYER, NOW, SELLER, TRADE_ID, make_terms


def make_view(**term_overrides: object) -> TradeView:
    return TradeView(
        trade_id=TRADE_ID,
        status=TradeStatus.DELIVERED,
        version=3,
        terms=make_terms(**term_overrides),
        buyer=BUYER,
        seller=SELLER,
        reserved_minor=12000,
        released_minor=0,
        refunded_minor=0,
        created_at=NOW,
        updated_at=NOW,
    )


def make_delivery() -> Delivery:
    return Delivery(
        delivery_id="dly_1",
        summary="rate limiter",
        artifacts=(ArtifactRef("src/x.py", "a" * 64, 1),),
        manifest_sha256="b" * 64,
        evidence_refs=(),
        submitted_at=NOW,
    )


def make_dispute() -> Dispute:
    return Dispute(
        dispute_id="dsp_1",
        opened_by=BUYER,
        reason_code="tests_failed",
        claim="two tests fail",
        evidence_refs=(),
        opened_at=NOW,
        deadline=NOW + timedelta(hours=72),
    )


def make_store(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "cas")


# --- pre-check B: VerificationResult -------------------------------------


def test_verification_result_defaults_to_no_infrastructure_error() -> None:
    result = VerificationResult(passed=True, reason="", evidence_refs=())
    assert result.infrastructure_error is False


def test_verification_result_can_flag_infrastructure_error() -> None:
    result = VerificationResult(
        passed=False, reason="predicate crashed", evidence_refs=(), infrastructure_error=True
    )
    assert result.infrastructure_error is True
    assert result.passed is False


def test_verification_result_is_not_an_event_payload() -> None:
    from agent_deal.events import PayloadBase

    assert not issubclass(VerificationResult, PayloadBase)
    assert not hasattr(VerificationResult, "EVENT_TYPE")


# --- T-POL-01: registry --------------------------------------------------


def test_registry_register_get_and_list() -> None:
    registry = PolicyRegistry()
    registry.register("a", "1.0.0", lambda: "instance-a")
    registry.register("b", "2.0.0", lambda: "instance-b")
    assert registry.get(PolicyRef("a", "1.0.0")) == "instance-a"
    assert registry.list() == [("a", "1.0.0"), ("b", "2.0.0")]

    with pytest.raises(UnknownPolicyError):
        registry.get(PolicyRef("a", "9.9.9"))
    with pytest.raises(UnknownPolicyError):
        registry.get(PolicyRef("missing", "1.0.0"))


def test_registry_rejects_a_duplicate() -> None:
    registry = PolicyRegistry()
    registry.register("a", "1.0.0", lambda: None)
    with pytest.raises(PolicyAlreadyRegisteredError):
        registry.register("a", "1.0.0", lambda: None)


def test_registry_rejects_a_non_callable_factory() -> None:
    registry = PolicyRegistry()
    with pytest.raises(TypeError):
        registry.register("a", "1.0.0", "not callable")  # type: ignore[arg-type]


def test_validate_policy_ref_matches_by_name_and_version() -> None:
    terms = make_terms(verification_policy=PolicyRef("tests.report", "1.0.0"))
    validate_policy_ref(terms, PolicyRef("tests.report", "1.0.0"))  # no raise
    # the arbitration policy is equally valid
    validate_policy_ref(terms, PolicyRef("evidence.weight", "1.0.0"))


def test_validate_policy_ref_rejects_a_version_mismatch() -> None:
    terms = make_terms(verification_policy=PolicyRef("tests.report", "1.0.0"))
    with pytest.raises(PolicyVersionMismatchError) as excinfo:
        validate_policy_ref(terms, PolicyRef("tests.report", "2.0.0"))
    assert excinfo.value.declared == "1.0.0"
    assert excinfo.value.referenced == "2.0.0"


def test_validate_policy_ref_rejects_an_unknown_name() -> None:
    with pytest.raises(UnknownPolicyError):
        validate_policy_ref(make_terms(), PolicyRef("nope", "1.0.0"))


# --- T-POL-02: interface consistency -------------------------------------


def test_builtin_predicates_satisfy_the_protocol() -> None:
    assert isinstance(AlwaysPassPredicate(), VerificationPredicate)
    assert isinstance(AlwaysFailPredicate(), VerificationPredicate)


def test_builtin_arbiters_satisfy_the_protocol() -> None:
    assert isinstance(FixedArbiter(ArbitrationAction.REFUND), Arbiter)
    assert isinstance(ManualArbiter(), Arbiter)


# --- T-POL-03: Always pass / fail ----------------------------------------


def test_always_pass_and_fail() -> None:
    view = make_view()
    delivery = make_delivery()

    passed = AlwaysPassPredicate().verify(view, delivery, ())
    assert passed.passed is True
    assert passed.reason == ""

    failed = AlwaysFailPredicate().verify(view, delivery, ())
    assert failed.passed is False
    assert failed.reason == "always_fail"


# --- T-POL-04: TestReportPredicate ---------------------------------------


def test_test_report_passes_on_zero_failures(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    report = store.put(json.dumps({"failures": 0, "total": 12}).encode(), "test_report")
    result = TestReportPredicate(store).verify(make_view(), make_delivery(), [report])
    assert result.passed is True
    assert result.metadata == {"failures": 0, "total": 12}
    assert result.evidence_refs == (report.sha256_hex,)


def test_test_report_fails_on_two_failures(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    report = store.put(json.dumps({"failures": 2, "total": 12}).encode(), "test_report")
    result = TestReportPredicate(store).verify(make_view(), make_delivery(), [report])
    assert result.passed is False
    assert result.reason == "tests_failed"
    assert result.metadata["failures"] == 2


def test_test_report_missing_evidence(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(PolicyContractError, match="no test_report"):
        TestReportPredicate(store).verify(make_view(), make_delivery(), [])


def test_test_report_corrupt_json(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    report = store.put(b"not json", "test_report")
    with pytest.raises(PolicyContractError, match="valid JSON"):
        TestReportPredicate(store).verify(make_view(), make_delivery(), [report])


def test_test_report_missing_fields(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    report = store.put(json.dumps({"failures": 0}).encode(), "test_report")
    with pytest.raises(PolicyContractError, match="failures"):
        TestReportPredicate(store).verify(make_view(), make_delivery(), [report])


def test_test_report_respects_a_nonzero_threshold(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    report = store.put(json.dumps({"failures": 1, "total": 12}).encode(), "test_report")
    assert TestReportPredicate(store, required_failures_max=1).verify(
        make_view(), make_delivery(), [report]
    ).passed is True
    assert TestReportPredicate(store, required_failures_max=0).verify(
        make_view(), make_delivery(), [report]
    ).passed is False


# --- T-POL-05: ManifestHashPredicate -------------------------------------


def test_manifest_hash_matches(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    manifest = store.put(b"anything", "manifest")
    result = ManifestHashPredicate(store).verify(
        make_view(artifact_hash=manifest.sha256_hex), make_delivery(), [manifest]
    )
    assert result.passed is True


def test_manifest_hash_mismatches(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    manifest = store.put(b"anything", "manifest")
    result = ManifestHashPredicate(store).verify(
        make_view(artifact_hash="c" * 64), make_delivery(), [manifest]
    )
    assert result.passed is False
    assert result.reason == "manifest_mismatch"


def test_manifest_hash_requires_terms_artifact_hash(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    manifest = store.put(b"anything", "manifest")
    with pytest.raises(PolicyContractError, match="artifact_hash"):
        ManifestHashPredicate(store).verify(make_view(), make_delivery(), [manifest])


# --- T-POL-06: arbiters --------------------------------------------------


def test_fixed_arbiter_three_actions() -> None:
    view = make_view()
    dispute = make_dispute()

    refund = FixedArbiter(ArbitrationAction.REFUND).resolve(view, dispute, ())
    assert refund.action is ArbitrationAction.REFUND
    assert refund.seller_bps is None

    release = FixedArbiter(ArbitrationAction.RELEASE).resolve(view, dispute, ())
    assert release.action is ArbitrationAction.RELEASE

    split = FixedArbiter(ArbitrationAction.SPLIT, seller_bps=4000).resolve(view, dispute, ())
    assert split.action is ArbitrationAction.SPLIT
    assert split.seller_bps == 4000


def test_manual_arbiter_pending_then_submitted() -> None:
    view = make_view()
    dispute = make_dispute()
    arbiter = ManualArbiter()

    with pytest.raises(ManualArbiterPendingError):
        arbiter.resolve(view, dispute, ())

    decision = ArbitrationDecision(ArbitrationAction.REFUND, None, "refund it")
    arbiter.submit_decision(decision)
    assert arbiter.resolve(view, dispute, ()) is decision

    with pytest.raises(ManualArbiterPendingError):
        arbiter.resolve(view, dispute, ())


# --- T-POL-07: validate_verification_result ------------------------------


def test_validate_verification_result_resolves(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    evidence = store.put(b"data", "log")
    result = VerificationResult(passed=True, reason="", evidence_refs=(evidence.sha256_hex,))
    validate_verification_result(result, store)  # no raise


def test_validate_verification_result_rejects_an_unresolvable_ref(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    result = VerificationResult(passed=True, reason="", evidence_refs=("d" * 64,))
    with pytest.raises(PolicyContractError, match="does not resolve"):
        validate_verification_result(result, store)


def test_validate_verification_result_accepts_empty_refs(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    result = VerificationResult(passed=True, reason="", evidence_refs=())
    validate_verification_result(result, store)  # no raise


# --- T-POL-08: validate_arbitration_decision -----------------------------


def test_validate_arbitration_decision_accepts_valid_decisions() -> None:
    validate_arbitration_decision(ArbitrationDecision(ArbitrationAction.REFUND, None, "r"))
    validate_arbitration_decision(ArbitrationDecision(ArbitrationAction.RELEASE, None, "r"))
    validate_arbitration_decision(ArbitrationDecision(ArbitrationAction.SPLIT, 5000, "r"))


@pytest.mark.parametrize("action", [ArbitrationAction.RELEASE, ArbitrationAction.REFUND])
def test_validate_arbitration_decision_rejects_bps_on_non_split(action: ArbitrationAction) -> None:
    with pytest.raises(PolicyContractError):
        validate_arbitration_decision(ArbitrationDecision(action, 4000, "r"))


def test_validate_arbitration_decision_rejects_split_bps_out_of_range() -> None:
    with pytest.raises(PolicyContractError):
        validate_arbitration_decision(ArbitrationDecision(ArbitrationAction.SPLIT, 10001, "r"))


def test_validate_arbitration_decision_rejects_split_without_bps() -> None:
    with pytest.raises(PolicyContractError):
        validate_arbitration_decision(ArbitrationDecision(ArbitrationAction.SPLIT, None, "r"))


# --- PytestPredicate placeholder -----------------------------------------


def test_pytest_predicate_cannot_be_constructed() -> None:
    from agent_deal import PytestPredicate

    with pytest.raises(NotImplementedError):
        PytestPredicate()


def test_evidence_record_has_a_uri_and_media_type(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    evidence = store.put(b"x", "log", media_type="application/json")
    assert evidence.uri == f"cas://sha256/{evidence.sha256_hex[:2]}/{evidence.sha256_hex}"
    assert evidence.media_type == "application/json"
    assert Evidence("a" * 64, "log", 0, NOW).media_type is None


# --- value-object validation ---------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"passed": "yes", "reason": "", "evidence_refs": ()}, TypeError),
        ({"passed": True, "reason": 1, "evidence_refs": ()}, TypeError),
        ({"passed": True, "reason": "", "evidence_refs": ["a"]}, TypeError),
        ({"passed": True, "reason": "", "evidence_refs": ("",)}, ValueError),
        (
            {"passed": True, "reason": "", "evidence_refs": (), "infrastructure_error": "x"},
            TypeError,
        ),
        ({"passed": True, "reason": "", "evidence_refs": (), "metadata": []}, TypeError),
    ],
)
def test_verification_result_validation(kwargs: dict, error: type[Exception]) -> None:
    with pytest.raises(error):
        VerificationResult(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"action": "refund", "seller_bps": None, "reason": "r"}, TypeError),
        ({"action": ArbitrationAction.REFUND, "seller_bps": "x", "reason": "r"}, TypeError),
        ({"action": ArbitrationAction.REFUND, "seller_bps": None, "reason": 1}, TypeError),
        (
            {"action": ArbitrationAction.REFUND, "seller_bps": None, "reason": "r", "metadata": []},
            TypeError,
        ),
    ],
)
def test_arbitration_decision_validation(kwargs: dict, error: type[Exception]) -> None:
    with pytest.raises(error):
        ArbitrationDecision(**kwargs)  # type: ignore[arg-type]


def test_validate_verification_result_rejects_a_wrong_type(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(PolicyContractError):
        validate_verification_result("not a result", store)  # type: ignore[arg-type]


def test_validate_arbitration_decision_rejects_a_wrong_type() -> None:
    with pytest.raises(PolicyContractError):
        validate_arbitration_decision("not a decision")  # type: ignore[arg-type]


# --- remaining predicate / arbiter branches ------------------------------


def test_test_report_constructor_validation(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(TypeError):
        TestReportPredicate(store, required_failures_max="x")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        TestReportPredicate(store, required_failures_max=-1)


def test_test_report_evidence_missing_from_the_store(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    missing = Evidence(sha256_hex="e" * 64, kind="test_report", size_bytes=0, created_at=NOW)
    with pytest.raises(PolicyContractError, match="cannot be read"):
        TestReportPredicate(store).verify(make_view(), make_delivery(), [missing])


def test_test_report_json_not_an_object(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    report = store.put(b"[1, 2]", "test_report")
    with pytest.raises(PolicyContractError, match="JSON object"):
        TestReportPredicate(store).verify(make_view(), make_delivery(), [report])


@pytest.mark.parametrize(
    "payload",
    [
        {"failures": "x", "total": 12},
        {"failures": -1, "total": 12},
        {"failures": 0, "total": -1},
        {"failures": 0, "total": "x"},
    ],
)
def test_test_report_invalid_counts(tmp_path: Path, payload: dict) -> None:
    store = make_store(tmp_path)
    report = store.put(json.dumps(payload).encode(), "test_report")
    with pytest.raises(PolicyContractError):
        TestReportPredicate(store).verify(make_view(), make_delivery(), [report])


def test_manifest_hash_requires_manifest_evidence(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    with pytest.raises(PolicyContractError, match="no manifest"):
        ManifestHashPredicate(store).verify(
            make_view(artifact_hash="a" * 64), make_delivery(), []
        )


def test_registry_rejects_empty_name_and_version() -> None:
    registry = PolicyRegistry()
    with pytest.raises(ValueError):
        registry.register("", "1.0.0", lambda: None)
    with pytest.raises(ValueError):
        registry.register("a", "  ", lambda: None)
