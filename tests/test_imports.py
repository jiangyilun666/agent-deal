"""P0: the package imports, exposes the documented surface, and errors nest."""

from __future__ import annotations

import importlib

import pytest

import agent_deal
from agent_deal import errors

PLACEHOLDER_ERRORS = [
    errors.InvalidTransition,
    errors.GuardViolation,
    errors.MissingRequiredEvidence,
    errors.IdempotencyConflict,
    errors.PolicyContractError,
    errors.EvidenceIntegrityError,
    errors.CanonicalizationError,
    errors.HashingError,
]


def test_version_matches_pyproject() -> None:
    assert agent_deal.__version__ == "1.0.0-rc.1"


def test_every_public_name_is_exported() -> None:
    for name in agent_deal.__all__:
        assert hasattr(agent_deal, name), f"{name} in __all__ but missing"


@pytest.mark.parametrize(
    "name",
    ["agent_deal.canonical", "agent_deal.clock", "agent_deal.errors", "agent_deal.hashing"],
)
def test_submodules_are_importable(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__name__ == name


@pytest.mark.parametrize("error_cls", PLACEHOLDER_ERRORS)
def test_all_errors_derive_from_base(error_cls: type[Exception]) -> None:
    assert issubclass(error_cls, errors.AgentDealError)


def test_base_error_is_an_exception() -> None:
    assert issubclass(errors.AgentDealError, Exception)


def test_missing_required_evidence_is_a_guard_violation() -> None:
    # Design decision: a missing-evidence rejection is a guard failure, not an
    # illegal transition.  The two branches must stay distinguishable.
    assert issubclass(errors.MissingRequiredEvidence, errors.GuardViolation)


def test_placeholder_errors_are_raisable() -> None:
    with pytest.raises(errors.InvalidTransition):
        raise errors.InvalidTransition("DELIVERED", "Settle", "no_such_edge")


def test_invalid_transition_carries_structured_fields() -> None:
    err = errors.InvalidTransition("DELIVERED", "Settle", "no_such_edge")
    assert err.from_status == "DELIVERED"
    assert err.event_type == "Settle"
    assert err.reason == "no_such_edge"


def test_canonicalization_error_carries_reason_and_path() -> None:
    err = errors.CanonicalizationError("float_not_allowed", "$.amount")
    assert err.reason == "float_not_allowed"
    assert err.path == "$.amount"
    assert "$.amount" in str(err)
