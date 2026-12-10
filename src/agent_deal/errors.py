"""Exception hierarchy for agent-deal.

Every error the library raises on purpose derives from :class:`AgentDealError`,
so a host application can wrap the whole dependency in one ``except`` clause.

The hierarchy separates three kinds of "no":

* :class:`InvalidTransition` -- the state machine has no such edge at all.
* :class:`GuardViolation` -- the edge exists, but a precondition rejected it
  (wrong actor, expired window, missing evidence).  Callers can tell
  "you asked for the impossible" from "not yet, or not by you".
* :class:`AgentDealError` subclasses for decoding, ordering and policy
  contract failures, which are bugs on the caller's side.
"""

from __future__ import annotations

from datetime import datetime

__all__ = [
    "AgentDealError",
    "CanonicalizationError",
    "ConcurrencyError",
    "CommandRejectedError",
    "DeliveryTooLate",
    "DisputeWindowClosed",
    "EventStreamError",
    "EngineError",
    "EngineInvariantError",
    "EvidenceIntegrityError",
    "EvidenceNotFound",
    "EvidencePathError",
    "EvidenceStoreError",
    "GuardViolation",
    "HashingError",
    "IdempotencyConflict",
    "InvalidTransition",
    "LedgerCurrencyMismatch",
    "LedgerError",
    "LedgerIdempotencyConflict",
    "LedgerInvariantError",
    "MissingMutualConsent",
    "MissingRequiredEvidence",
    "ManualArbiterPendingError",
    "PolicyAlreadyRegisteredError",
    "PolicyContractError",
    "PolicyError",
    "PolicyVersionMismatchError",
    "PredicateInfrastructureError",
    "SchemaVersionError",
    "StoreError",
    "StoreSchemaError",
    "UnknownEventType",
    "UnknownFieldError",
    "UnknownPolicyError",
    "VerificationTooLate",
]


class AgentDealError(Exception):
    """Base class for every error raised by agent-deal."""


class InvalidTransition(AgentDealError):
    """The state machine has no edge for (current status, event type).

    Illegal transitions are never silently ignored and never "repaired": the
    command fails, nothing is written.

    Attributes:
        from_status: current status as its string value, or ``None`` when the
            trade does not exist yet (e.g. a stream that does not start with
            ``TradeProposed``).
        event_type: the event type that was attempted.
        reason: machine-readable cause, e.g. ``terminal_state``,
            ``no_such_edge``, ``unknown_event_type``, ``missing_action``.
    """

    def __init__(self, from_status: str | None, event_type: str, reason: str) -> None:
        self.from_status = from_status
        self.event_type = event_type
        self.reason = reason
        origin = from_status if from_status is not None else "<none>"
        super().__init__(f"illegal transition from {origin} via {event_type}: {reason}")


class GuardViolation(AgentDealError):
    """An edge exists, but a precondition rejected the command.

    Examples: the seller tries to fund, the dispute window has closed, the
    delivery deadline has passed.  A guard never mutates state; it either
    returns ``None`` or raises one of the subclasses below.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _iso(value: datetime) -> str:
    return value.isoformat()


class DisputeWindowClosed(GuardViolation):
    """``DisputeOpened`` arrived after ``delivered_at + dispute_window``.

    The window is inclusive: an event exactly at ``ends_at`` is accepted, one
    microsecond later is not (see ``machine.guards`` and T-GUARD-01).
    """

    def __init__(self, ends_at: datetime, attempted_at: datetime) -> None:
        self.ends_at = ends_at
        self.attempted_at = attempted_at
        super().__init__(
            f"dispute window closed at {_iso(ends_at)}; dispute attempted at {_iso(attempted_at)}"
        )


class DeliveryTooLate(GuardViolation):
    """``DeliverySubmitted`` arrived after the terms' ``delivery_deadline``."""

    def __init__(self, deadline: datetime, attempted_at: datetime) -> None:
        self.deadline = deadline
        self.attempted_at = attempted_at
        super().__init__(
            f"delivery deadline was {_iso(deadline)}; delivery arrived at {_iso(attempted_at)}"
        )


class VerificationTooLate(GuardViolation):
    """A verification result arrived after ``delivered_at + verification_timeout``."""

    def __init__(self, deadline: datetime, attempted_at: datetime) -> None:
        self.deadline = deadline
        self.attempted_at = attempted_at
        super().__init__(
            f"verification deadline was {_iso(deadline)}; result arrived at {_iso(attempted_at)}"
        )


class MissingMutualConsent(GuardViolation):
    """Cancelling a delivered trade needs both parties' consent on the event."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)


class MissingRequiredEvidence(GuardViolation):
    """The delivery arrived without one of the evidence kinds the terms require.

    Attributes:
        missing: required kinds that were never attached, sorted.
        required: the full set the terms asked for, sorted.
    """

    def __init__(self, missing: tuple[str, ...], required: tuple[str, ...]) -> None:
        self.missing = missing
        self.required = required
        super().__init__(
            f"missing required evidence kinds {list(missing)} (terms require {list(required)})"
        )


class StoreError(AgentDealError):
    """Persistence-layer failure: corrupt trade state, missing event, bad key."""


class StoreSchemaError(StoreError):
    """Schema migrations are missing, out of order, or failed to apply."""


class IdempotencyConflict(StoreError):
    """Same ``(trade_id, idempotency_key)``, different command fingerprint.

    A repeat of the *same* command is a no-op that replays the first result.
    A different command under the same key is a client bug, and it must not
    produce any side effect.

    Attributes:
        trade_id: the trade the command was addressed to.
        idempotency_key: the key that was reused.
    """

    def __init__(self, trade_id: str, idempotency_key: str) -> None:
        self.trade_id = trade_id
        self.idempotency_key = idempotency_key
        super().__init__(
            f"idempotency key {idempotency_key!r} on trade {trade_id} "
            "was already used by a different command"
        )


class ConcurrencyError(StoreError):
    """The caller expected a different trade version than the store holds.

    Attributes:
        expected: version the caller required (``None`` never reaches this error).
        actual: version the trade is at.
    """

    def __init__(self, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(f"expected version {expected}, but the trade is at version {actual}")


class PolicyError(AgentDealError):
    """Base for policy-registry and policy-contract failures."""


class PolicyContractError(PolicyError):
    """A predicate or arbiter returned something the engine cannot accept."""


class UnknownPolicyError(PolicyError):
    """No policy is registered under this ``(name, version)``.

    Attributes:
        name: the policy name that was looked up.
        version: the version that was looked up.
    """

    def __init__(self, name: str, version: str) -> None:
        self.name = name
        self.version = version
        super().__init__(f"no policy registered as {name}@{version}")


class PolicyAlreadyRegisteredError(PolicyError):
    """Two factories were registered under the same ``(name, version)``."""

    def __init__(self, name: str, version: str) -> None:
        self.name = name
        self.version = version
        super().__init__(f"policy {name}@{version} is already registered")


class PolicyVersionMismatchError(PolicyError):
    """An event referenced a policy version the terms do not declare."""

    def __init__(self, name: str, declared: str, referenced: str) -> None:
        self.name = name
        self.declared = declared
        self.referenced = referenced
        super().__init__(
            f"policy {name}: terms declare version {declared}, event references {referenced}"
        )


class ManualArbiterPendingError(PolicyError):
    """A :class:`ManualArbiter` was asked to resolve before a decision was queued."""


class EvidenceStoreError(AgentDealError):
    """Base for content-addressed evidence storage failures."""


class EvidenceIntegrityError(EvidenceStoreError):
    """A recomputed sha256 does not match the recorded digest."""


class EvidencePathError(EvidenceStoreError):
    """An evidence path escapes the CAS root, or the digest is malformed."""


class EvidenceNotFound(EvidenceStoreError):
    """No bytes are stored under the given digest."""


class SchemaVersionError(AgentDealError):
    """An event was written by a newer (or older) schema than this code reads.

    Attributes:
        expected: schema version this build understands.
        actual: version found in the payload.
    """

    def __init__(self, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"event schema_version {actual} is not supported (this build speaks {expected})"
        )


class UnknownEventType(AgentDealError):
    """The catalog has no payload class registered for this event type."""

    def __init__(self, event_type: str) -> None:
        self.event_type = event_type
        super().__init__(f"unknown event type: {event_type!r}")


class EventStreamError(AgentDealError):
    """A sequence of events cannot be replayed as one trade.

    Reasons: ``empty``, ``must_start_with_proposed``, ``trade_mismatch``,
    ``non_contiguous_seq``, ``hash_chain_broken``, ``bad_until_seq``.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"cannot replay event stream: {reason}")


class CanonicalizationError(AgentDealError):
    """Object cannot be encoded as (or decoded from) canonical JSON.

    Attributes:
        reason: machine-readable cause, e.g. ``float_not_allowed``,
            ``non_finite_number``, ``non_string_key``,
            ``unsupported_type:datetime``, ``max_depth_exceeded``,
            ``duplicate_key:amount``.
        path: dotted JSON path of the offending value, starting at ``$``.
    """

    def __init__(self, reason: str, path: str = "$") -> None:
        self.reason = reason
        self.path = path
        super().__init__(f"cannot canonicalize {path}: {reason}")


class UnknownFieldError(CanonicalizationError):
    """A payload mapping carried a field this schema version does not define."""

    def __init__(self, field: str, path: str = "$payload") -> None:
        self.field = field
        super().__init__(f"unknown_field:{field}", path)


class LedgerError(AgentDealError):
    """Base for mock-ledger failures."""


class LedgerIdempotencyConflict(LedgerError):
    """Same ``(trade_id, key)``, different ledger operation."""

    def __init__(self, trade_id: str, key: str) -> None:
        self.trade_id = trade_id
        self.key = key
        super().__init__(
            f"ledger key {key!r} on trade {trade_id} was already used by a different operation"
        )


class LedgerInvariantError(LedgerError):
    """A ledger invariant (escrow can never go negative) was violated."""


class LedgerCurrencyMismatch(LedgerError):
    """A trade tried to mix two currencies."""


class EngineError(AgentDealError):
    """Base for command-engine failures."""


class CommandRejectedError(EngineError):
    """A guard rejected the command.

    The original :class:`GuardViolation` is preserved in ``guard`` so the
    caller can tell *why* the command was refused (wrong actor, closed window,
    missing evidence ...) without losing the machine-readable reason.
    """

    def __init__(self, guard: GuardViolation) -> None:
        self.guard = guard
        super().__init__(f"command rejected by guard: {guard}")


class PredicateInfrastructureError(EngineError):
    """A verification predicate crashed or timed out (``infrastructure_error``).

    This is *not* "the delivery is bad": the engine must surface it and refuse
    to append an event, never advance the trade to DISPUTED on its account.
    """


class EngineInvariantError(EngineError):
    """The engine found the trade in a state it cannot legally process."""


class SigningRequiredError(EngineError):
    """An event reached the write path without a signature (fail-closed)."""


class IdentityMismatchError(EngineError):
    """The signer's did:key does not match the actor the event claims."""


class SignatureVerificationError(EngineError):
    """The actor signature does not verify against the signer's key."""


class SecurityViolationError(EngineError):
    """A delivery was rejected by the prompt-injection sanitizer."""

    def __init__(self, rule: str, excerpt: str) -> None:
        self.rule = rule
        self.excerpt = excerpt
        super().__init__(f"delivery rejected by sanitizer rule {rule!r}: {excerpt!r}")


class HashingError(AgentDealError):
    """Input handed to the hashing helpers does not have the required shape."""
