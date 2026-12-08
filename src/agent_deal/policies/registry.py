"""Policy registry: ``(name, version)`` -> zero-argument instance factory."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agent_deal.errors import (
    PolicyAlreadyRegisteredError,
    PolicyVersionMismatchError,
    UnknownPolicyError,
)
from agent_deal.models.state import PolicyRef, TradeTerms

__all__ = ["PolicyRegistry", "validate_policy_ref"]

Factory = Callable[[], Any]


def _require_key(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"policy {label} must be a non-empty string")
    return value


class PolicyRegistry:
    """Maps ``(name, version)`` to a factory that builds one policy instance.

    The factory is a zero-argument callable, so stateful policies (a
    ``TestReportPredicate`` that already holds its :class:`EvidenceStore`) are
    constructed outside the registry and returned by a lambda.
    """

    def __init__(self) -> None:
        self._factories: dict[tuple[str, str], Factory] = {}

    def register(self, name: str, version: str, factory: Factory) -> None:
        _require_key(name, "name")
        _require_key(version, "version")
        if not callable(factory):
            raise TypeError("factory must be callable")
        key = (name, version)
        if key in self._factories:
            raise PolicyAlreadyRegisteredError(name, version)
        self._factories[key] = factory

    def get(self, ref: PolicyRef) -> Any:
        factory = self._factories.get((ref.name, ref.version))
        if factory is None:
            raise UnknownPolicyError(ref.name, ref.version)
        return factory()

    def list(self) -> list[tuple[str, str]]:
        return sorted(self._factories)


def validate_policy_ref(terms: TradeTerms, event_policy_ref: PolicyRef) -> None:
    """Raise if the event's policy ref is not a policy the terms declare.

    The name must match one of the two policies in ``terms``; the version must
    equal the declared version.  This is the pure, P5-reusable counterpart of
    the ``verification.policy_matches_terms`` guard.
    """
    declared = (terms.verification_policy, terms.arbitration_policy)
    for expected in declared:
        if expected.name == event_policy_ref.name:
            if expected.version != event_policy_ref.version:
                raise PolicyVersionMismatchError(
                    event_policy_ref.name, expected.version, event_policy_ref.version
                )
            return
    raise UnknownPolicyError(event_policy_ref.name, event_policy_ref.version)
